import json
import fcntl
from concurrent.futures import ThreadPoolExecutor
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from zipfile import ZipFile

import pytest


ROOT = Path(__file__).resolve().parent
EXTENSION = "a" * 32
ORIGIN = f"chrome-extension://{EXTENSION}/"
HOST = "com.mllabs.report_router_public.json"
PROFILE_A = "a" * 32
PROFILE_B = "b" * 32
FRAME = struct.Struct("=I")
VERSION = 2
spec = spec_from_loader("router_fixture", SourceFileLoader("router_fixture", str(ROOT / "report-router")))
companion = module_from_spec(spec)
spec.loader.exec_module(companion)


def send(process, message):
    data = json.dumps(message).encode()
    process.stdin.write(FRAME.pack(len(data)) + data)
    process.stdin.flush()


def receive(process):
    assert select.select([process.stdout], [], [], 4)[0], "No native response"
    header = process.stdout.read(FRAME.size)
    assert header, "Native host exited"
    return json.loads(process.stdout.read(FRAME.unpack(header)[0]))


def socket_ask(runtime, profile, request):
    if request.get("type") == "open":
        request = {"expires_at": int(time.time() * 1000) + 6000, **request}
    path = runtime / "mllabs-router" / (profile + ".sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(6)
        client.connect(str(path))
        client.sendall(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        return json.loads(client.makefile("rb").readline())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    runtime = tempfile.TemporaryDirectory(prefix="mll-router-", dir="/tmp")
    root = Path(runtime.name)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(root))
    chrome = root / "chrome"
    binary = root / "bin" / "report-router"
    installed = subprocess.run([sys.executable, str(ROOT / "report-router"), "install",
                                "--dev-extension-id", EXTENSION, "--dev-bin-dir", str(binary.parent),
                                "--dev-chrome-dir", str(chrome)], capture_output=True, text=True)
    assert installed.returncode == 0, installed.stdout
    manifest = json.loads((chrome / "NativeMessagingHosts" / HOST).read_text())
    assert manifest["allowed_origins"] == [ORIGIN]
    assert manifest["path"] == str(binary)
    processes = []

    def start(profile):
        host = subprocess.Popen([sys.executable, str(binary), ORIGIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        processes.append(host)
        send(host, {"type": "hello", "version": VERSION, "profile": profile})
        return host

    yield binary, root, chrome, start
    for process in processes:
        if process.poll() is None:
            process.stdin.close()
            process.wait(timeout=5)
    runtime.cleanup()


def cli(binary, *args, text=None):
    return subprocess.run([sys.executable, str(binary), *args], capture_output=True, input=text, text=True)


@pytest.mark.parametrize("profiles", [(PROFILE_A, PROFILE_B), (PROFILE_B, PROFILE_A)])
def test_pairing_selects_one_profile_regardless_of_start_order(setup, profiles):
    binary, _, _, start = setup
    hosts = {profile: start(profile) for profile in profiles}
    for profile, host in hosts.items():
        assert receive(host) == {"type": "ready", "version": VERSION, "profile": profile}
    assert cli(binary, "open", "research", "https://example.com/").returncode == 1
    assert cli(binary, "pair", PROFILE_B).returncode == 0
    with subprocess.Popen([sys.executable, str(binary), "open", "research", "--url-stdin"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as call:
        call.stdin.write(b"https://example.com/reports/weekly\n")
        call.stdin.close()
        call.stdin = None
        command = receive(hosts[PROFILE_B])
        assert {k: v for k, v in command.items() if k not in ("budgetMs", "expiresAt")} == {
                           "type": "open", "version": VERSION, "id": 1, "tag": "research",
                           "url": "https://example.com/reports/weekly", "file": False}
        assert 0 < command["budgetMs"] <= 7800
        assert 0 < command["expiresAt"] - time.time() * 1000 <= 7800
        assert not select.select([hosts[PROFILE_A].stdout], [], [], 0)[0]
        send(hosts[PROFILE_B], {"result": "opened", "version": VERSION, "id": command["id"]})
        assert json.loads(call.communicate(timeout=4)[0]) == {"result": "opened"}
        assert call.returncode == 0


def test_version_and_invalid_target_are_rejected_before_dispatch(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A,
               "tag": "research", "url": "https://user@example.com/", "file": False,
               "deadline_ms": int(time.monotonic() * 1000) + 6000}
    assert socket_ask(root, PROFILE_A, {**request, "version": 8})["result"] == "rejected"
    assert socket_ask(root, PROFILE_A, request)["result"] == "rejected"
    assert not select.select([host.stdout], [], [], 0)[0]
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    assert cli(binary, "open", "research", "file:///tmp/report.md").returncode == 1


def test_expired_requests_and_multiple_stdin_lines_do_not_dispatch(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A, "tag": "research",
               "url": "https://example.com/", "file": False,
               "deadline_ms": int(time.monotonic() * 1000) - 1}
    assert socket_ask(root, PROFILE_A, request)["reason"] == "request-expired-before-dispatch"
    invalid = cli(binary, "open", "research", "--url-stdin", text="https://example.com/\nsecond\n")
    assert invalid.returncode == 1
    assert not select.select([host.stdout], [], [], 0)[0]


def test_a_queued_expired_request_is_not_forwarded(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    address = "https://example.com/" + "é" * 1900
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A,
               "tag": "research", "url": address, "file": False}
    now = int(time.monotonic() * 1000)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(socket_ask, root, PROFILE_A, {**request, "deadline_ms": now + 6000})
        dispatched = receive(host)
        assert dispatched["url"] == address
        stale = pool.submit(socket_ask, root, PROFILE_A, {**request, "tag": "stale",
                                                        "deadline_ms": now + 100})
        third = pool.submit(socket_ask, root, PROFILE_A, {**request, "tag": "next",
                                                        "deadline_ms": now + 6000})
        time.sleep(0.14)
        send(host, {"result": "opened", "version": VERSION, "id": dispatched["id"]})
        next_request = receive(host)
        assert next_request["tag"] == "next"
        send(host, {"result": "opened", "version": VERSION, "id": next_request["id"]})
        assert first.result()["result"] == third.result()["result"] == "opened"
        assert stale.result()["reason"] == "request-expired-before-dispatch"


def test_reinstall_does_not_overwrite_a_changed_executable(setup):
    binary, _, chrome, _ = setup
    binary.write_text("different file")
    denied = cli(ROOT / "report-router", "install", "--dev-extension-id", EXTENSION,
                 "--dev-bin-dir", str(binary.parent), "--dev-chrome-dir", str(chrome))
    assert denied.returncode == 1
    assert json.loads(denied.stdout)["reason"] == "installed-companion-changed"
    assert binary.read_text() == "different file"


def test_install_rejects_a_directory_other_accounts_can_replace(tmp_path):
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as private:
        writable = Path(private) / "writable"
        writable.mkdir()
        writable.chmod(0o775)
        arguments = ("install", "--dev-extension-id", EXTENSION, "--dev-bin-dir", str(writable / "bin"),
                     "--dev-chrome-dir", str(Path(private) / "chrome"))
        denied = cli(ROOT / "report-router", *arguments)
        assert denied.returncode == 1
        assert json.loads(denied.stdout)["reason"] == f"installation-directories-must-be-protected: {writable}"
        assert not (writable / "bin" / "report-router").exists()
        writable.chmod(0o755)
        assert cli(ROOT / "report-router", *arguments).returncode == 0


@pytest.mark.parametrize("choice", ["--dev-chrome-dir", "--dev-bin-dir"])
def test_install_rejects_symlink_ancestors_even_with_private_destination(choice):
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as directory:
        root = Path(directory)
        target = root / "private"
        target.mkdir(mode=0o700)
        exposed = root / "exposed"
        exposed.mkdir(mode=0o700)
        exposed.chmod(0o777)
        alias = exposed / "link"
        alias.symlink_to(target, target_is_directory=True)
        options = {"--dev-chrome-dir": root / "chrome", "--dev-bin-dir": root / "bin"}
        options[choice] = alias / "destination"
        flags = [part for key, value in options.items() for part in (key, str(value))]
        denied = cli(ROOT / "report-router", "install", "--dev-extension-id", EXTENSION, *flags)
        assert denied.returncode == 1
        assert json.loads(denied.stdout)["reason"] == f"installation-directories-must-be-protected: {exposed}"
        assert not (target / "destination").exists()


@pytest.mark.parametrize("xdg", ["", "relative/chrome", None])
def test_xdg_config_uses_default_for_unset_empty_and_relative(monkeypatch, xdg):
    monkeypatch.setattr(Path, "home", lambda: Path("/example/home"))
    if xdg is None:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
    assert companion.default_chrome_dir() == Path("/example/home/.config/google-chrome")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/example/specific")
    assert companion.default_chrome_dir() == Path("/example/specific/google-chrome")


def test_exact_file_name_passes_and_post_dispatch_disconnect_is_unknown(setup, tmp_path):
    binary, _, _, start = setup
    host = start(PROFILE_A)
    receive(host)
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    report = tmp_path / "weekly #?.html"
    report.write_text("local test")
    with subprocess.Popen([sys.executable, str(binary), "open", "research", "--file", str(report)],
                          stdout=subprocess.PIPE) as call:
        command = receive(host)
        assert command["url"] == report.as_uri() and command["file"] is True
        host.stdin.close()
        host.wait(timeout=5)
        assert json.loads(call.communicate(timeout=8)[0])["result"] == "unknown"
        assert call.returncode == 2


def test_duplicate_native_profile_does_not_replace_live_socket(setup):
    binary, root, _, start = setup
    first = start(PROFILE_A)
    assert receive(first)["type"] == "ready"
    socket_path = root / "mllabs-router" / (PROFILE_A + ".sock")
    inode = socket_path.lstat().st_ino
    duplicate = start(PROFILE_A)
    assert receive(duplicate)["reason"] == "profile-in-use"
    assert duplicate.wait(timeout=3) == 0
    assert socket_path.lstat().st_ino == inode
    assert cli(binary, "pair", PROFILE_A).returncode == 0


def test_uninstall_removes_only_companion_files(setup):
    binary, _, chrome, _ = setup
    unrelated = chrome / "NativeMessagingHosts" / "unrelated.json"
    unrelated.write_text("{}")
    assert cli(binary, "uninstall").returncode == 0
    assert not binary.exists()
    assert not (chrome / "NativeMessagingHosts" / HOST).exists()
    assert unrelated.read_text() == "{}"


@pytest.mark.parametrize("operation", ["install", "upgrade", "uninstall"])
@pytest.mark.parametrize("step", range(1, 5))
def test_interruption_recovery_after_each_mutation(monkeypatch, operation, step):
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as directory:
        root = Path(directory)
        args = SimpleNamespace(dev_bin_dir=root / "bin", dev_chrome_dir=root / "chrome",
                               dev_extension_id=EXTENSION)
        registration = args.dev_chrome_dir / "NativeMessagingHosts" / HOST
        target = args.dev_bin_dir / "report-router"
        settings = args.dev_bin_dir / companion.STATE.name
        registration.parent.mkdir(parents=True)
        unrelated = registration.parent / "unrelated.json"
        unrelated.write_text("{}")
        if operation != "install":
            companion.install(args)
        if operation == "upgrade":
            update = root / "download"
            update.write_bytes((ROOT / "report-router").read_bytes() + b"\n# upgrade fixture\n")
            monkeypatch.setattr(companion, "SCRIPT", update)
        run = companion.uninstall if operation == "uninstall" else companion.install
        calls = 0

        def interrupt_after(writer):
            def write(*parts):
                nonlocal calls
                writer(*parts)
                calls += 1
                if calls == step:
                    raise InterruptedError("simulated power loss")
            return write

        with monkeypatch.context() as injected:
            injected.setattr(companion, "atomic", interrupt_after(companion.atomic))
            injected.setattr(companion, "remove", interrupt_after(companion.remove))
            with pytest.raises(InterruptedError):
                run(args)
        run(args)
        assert unrelated.read_text() == "{}"
        assert not companion.transaction_path(settings).exists()
        if operation == "uninstall":
            assert not any(path.exists() for path in (target, settings, registration))
        else:
            companion.verify_installation(target, registration, companion.state(settings))
            assert companion.uninstall(args)["result"] == "uninstalled"


def test_concurrent_install_to_distinct_bins_claims_registration_once():
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as directory:
        root = Path(directory)
        chrome = root / "chrome"
        bins = [root / "first", root / "second"]

        def install(bin_dir):
            return cli(ROOT / "report-router", "install", "--dev-extension-id", EXTENSION,
                       "--dev-bin-dir", str(bin_dir), "--dev-chrome-dir", str(chrome)).returncode

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(install, bins))
        assert sorted(results) == [0, 1]
        winner = bins[results.index(0)] / "report-router"
        assert winner.exists() and not (bins[results.index(1)] / "report-router").exists()
        assert cli(winner, "uninstall").returncode == 0
        assert not (chrome / "NativeMessagingHosts" / HOST).exists()


def test_uninstall_finishes_interrupted_install_without_original_download(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as directory:
        root = Path(directory)
        args = SimpleNamespace(dev_bin_dir=root / "bin", dev_chrome_dir=root / "chrome",
                               dev_extension_id=EXTENSION)
        registration = args.dev_chrome_dir / "NativeMessagingHosts" / HOST
        settings = args.dev_bin_dir / companion.STATE.name
        pending = companion.transaction_path(settings)
        target = args.dev_bin_dir / "report-router"
        original = companion.atomic

        def interrupt(path, data, mode):
            original(path, data, mode)
            if path == target:
                raise InterruptedError("abort before settings are written")

        with monkeypatch.context() as injected:
            injected.setattr(companion, "atomic", interrupt)
            with pytest.raises(InterruptedError):
                companion.install(args)
        assert target.exists() and registration.exists() and pending.exists()
        assert not settings.exists()
        unrelated = registration.parent / "unrelated.json"
        unrelated.write_text("{}")
        assert companion.uninstall(args)["result"] == "uninstalled"
        assert not any(path.exists() for path in (target, registration, pending, settings))
        assert unrelated.read_text() == "{}"


@pytest.mark.parametrize("missing", ["companion", "registration"])
def test_reinstall_and_uninstall_recover_missing_verified_installation_artifact(setup, missing):
    binary, _, chrome, _ = setup
    registration = chrome / "NativeMessagingHosts" / HOST
    removed = binary if missing == "companion" else registration
    removed.unlink()
    assert cli(ROOT / "report-router", "install", "--dev-extension-id", EXTENSION,
               "--dev-bin-dir", str(binary.parent), "--dev-chrome-dir", str(chrome)).returncode == 0
    assert binary.exists() and registration.exists()
    removed.unlink()
    assert cli(ROOT / "report-router", "uninstall", "--dev-bin-dir", str(binary.parent)).returncode == 0
    assert not binary.exists() and not registration.exists()


def test_interrupted_settings_rename_leaves_only_owned_stage_for_uninstall():
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as directory:
        root = Path(directory)
        binary = root / "bin" / "report-router"
        settings = binary.parent / companion.STATE.name
        source = ROOT / "report-router"
        args = [str(source), "install", "--dev-extension-id", EXTENSION,
                "--dev-bin-dir", str(binary.parent), "--dev-chrome-dir", str(root / "chrome")]
        crash_on_rename = """
import os, runpy, sys
from pathlib import Path
replace = os.replace
def crash(source, destination):
    if Path(destination).name == ".mllabs-report-router.json":
        os._exit(77)
    replace(source, destination)
os.replace = crash
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        interrupted = subprocess.run([sys.executable, "-c", crash_on_rename, *args])
        staged = companion.staging_path(settings)
        assert interrupted.returncode == 77
        assert staged.is_file() and staged.stat().st_mode & 0o777 == 0o600
        assert not settings.exists()
        assert cli(source, "uninstall", "--dev-bin-dir", str(binary.parent)).returncode == 0
        assert not staged.exists() and not binary.exists()
        assert not (root / "chrome" / "NativeMessagingHosts" / HOST).exists()


def test_install_and_uninstall_preserve_preexisting_file_at_old_stage_name():
    with tempfile.TemporaryDirectory(prefix="mll-router-test-", dir="/tmp") as directory:
        root = Path(directory)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        chrome = root / "chrome"
        names = (bin_dir / ".report-router.mllabs-staging",
                 bin_dir / ".mllabs-report-router.json.mllabs-staging")
        for staged in names:
            staged.write_text("pre-existing data")
            staged.chmod(0o600)
        source = ROOT / "report-router"
        uninstall = ("uninstall", "--dev-bin-dir", str(bin_dir))
        assert cli(source, *uninstall).returncode == 0
        assert cli(source, "install", "--dev-extension-id", EXTENSION,
                   "--dev-bin-dir", str(bin_dir), "--dev-chrome-dir", str(chrome)).returncode == 0
        assert all(staged.read_text() == "pre-existing data" for staged in names)
        assert cli(source, *uninstall).returncode == 0
        assert all(staged.read_text() == "pre-existing data" for staged in names)


@pytest.mark.parametrize(("operation", "wrong_reply", "result"),
                         [("open", "connected", "unknown"), ("status", "opened", "rejected")])
def test_wire_success_is_specific_to_the_operation(setup, operation, wrong_reply, result):
    directory = companion.runtime_dir(create=True)
    path = companion.socket_path(directory, PROFILE_A)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        path.chmod(0o600)
        server.listen(1)

        def send_wrong_reply():
            peer, _ = server.accept()
            with peer:
                assert json.loads(peer.makefile("rb").readline())["type"] == operation
                peer.sendall(json.dumps({"result": wrong_reply}).encode() + b"\n")

        with ThreadPoolExecutor(max_workers=1) as pool:
            replied = pool.submit(send_wrong_reply)
            received = companion.ask(PROFILE_A, {"type": operation})
            assert received["result"] == result
            replied.result(timeout=3)


def test_unpair_before_starting_profile_copy_prevents_delivery(setup):
    binary, _, _, start = setup
    original = start(PROFILE_A)
    assert receive(original)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    original.stdin.close()
    assert original.wait(timeout=5) == 0
    assert json.loads(cli(binary, "unpair").stdout) == {"result": "unpaired"}
    copied_code = start(PROFILE_A)
    assert receive(copied_code)["type"] == "ready"
    denied = cli(binary, "open", "research", "https://example.com/")
    assert json.loads(denied.stdout)["reason"] == "pair-with-a-profile-first"
    assert not select.select([copied_code.stdout], [], [], 0)[0]


def test_ten_open_requests_share_one_connection_without_offline_result(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A,
               "url": "https://example.com/", "file": False,
               "deadline_ms": int(time.monotonic() * 1000) + 6000}
    with ThreadPoolExecutor(max_workers=10) as pool:
        waiting = [pool.submit(socket_ask, root, PROFILE_A, {**request, "tag": f"tag-{i}"})
                   for i in range(10)]
        observed = set()
        for _ in waiting:
            frame = receive(host)
            observed.add(frame["tag"])
            send(host, {"result": "opened", "version": VERSION, "id": frame["id"]})
        assert len(observed) == 10
        assert all(future.result()["result"] == "opened" for future in waiting)


def test_full_backlog_reports_busy_before_dispatch(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A, "tag": "first",
               "url": "https://example.com/", "file": False,
               "deadline_ms": int(time.monotonic() * 1000) + 6000}
    path = root / "mllabs-router" / (PROFILE_A + ".sock")
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(socket_ask, root, PROFILE_A, request)
        dispatch = receive(host)
        sockets = []
        try:
            for _ in range(17):
                waiting = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sockets.append(waiting)
                waiting.settimeout(1)
                waiting.connect(str(path))
            busy = cli(binary, "open", "extra", "https://example.com/")
            assert busy.returncode == 1
            assert json.loads(busy.stdout)["reason"] == "companion-busy-retry"
        finally:
            for waiting in sockets:
                waiting.close()
            send(host, {"result": "opened", "version": VERSION, "id": dispatch["id"]})
        assert first.result()["result"] == "opened"


def test_receipt_deadline_applies_across_partial_chunks():
    writer, reader = socket.socketpair()
    with writer, reader, ThreadPoolExecutor(max_workers=1) as pool:
        seen = pool.submit(companion.read_line, reader, time.monotonic() + 0.15)
        for _ in range(6):
            writer.sendall(b" ")
            time.sleep(0.035)
        with pytest.raises(TimeoutError):
            seen.result(timeout=1)


def test_repair_while_stdin_is_waiting_targets_only_current_profile(setup):
    binary, root, _, start = setup
    previous, current = start(PROFILE_A), start(PROFILE_B)
    assert receive(previous)["type"] == receive(current)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    with subprocess.Popen([sys.executable, str(binary), "open", "research", "--url-stdin"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as call:
        time.sleep(0.15)
        assert cli(binary, "pair", PROFILE_B).returncode == 0
        stale = {"type": "open", "version": VERSION, "profile": PROFILE_A, "tag": "research",
                 "url": "https://example.com/", "file": False,
                 "deadline_ms": int(time.monotonic() * 1000) + 3000}
        assert socket_ask(root, PROFILE_A, stale)["reason"] == "profile-or-installation-changed"
        call.stdin.write(b"https://example.com/\n")
        call.stdin.close()
        call.stdin = None
        dispatch = receive(current)
        assert not select.select([previous.stdout], [], [], 0)[0]
        send(current, {"result": "opened", "version": VERSION, "id": dispatch["id"]})
        assert json.loads(call.communicate(timeout=4)[0]) == {"result": "opened"}


def test_file_loop_does_not_kill_listener(setup, tmp_path, monkeypatch):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    looping = tmp_path / "loop.html"
    looping.symlink_to(looping)
    bad = cli(binary, "open", "research", "--file", str(looping))
    assert bad.returncode == 1 and "Traceback" not in bad.stderr
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A, "tag": "research",
               "url": looping.as_uri(), "file": True, "deadline_ms": int(time.monotonic() * 1000) + 3000}
    with ThreadPoolExecutor(max_workers=1) as pool:
        # A same-user request is parsed lexically on the host. The CLI above
        # rejected this loop without sending it to Chrome.
        file_open = pool.submit(socket_ask, root, PROFILE_A, request)
        retained = receive(host)
        assert retained["url"] == looping.as_uri()
        send(host, {"result": "rejected", "reason": "file-access-disabled",
                    "version": VERSION, "id": retained["id"]})
        assert file_open.result()["reason"] == "file-access-disabled"
        web_open = pool.submit(socket_ask, root, PROFILE_A, {**request, "file": False, "url": "https://example.com/"})
        retained = receive(host)
        send(host, {"result": "opened", "version": VERSION, "id": retained["id"]})
        assert web_open.result()["result"] == "opened"
    assert socket_ask(root, PROFILE_A, {"type": "status", "version": VERSION,
                                        "profile": PROFILE_A}) == {"result": "connected"}

    def old_python_loop(_path, *, strict):
        assert strict
        raise RuntimeError("Symlink loop")

    monkeypatch.setattr(Path, "resolve", old_python_loop)
    with pytest.raises(companion.Invalid, match="cannot-resolve-local-file"):
        companion.canonical_file(looping)


def test_upgrade_retires_connected_revision_without_restarting_browser(setup):
    binary, root, chrome, start = setup
    previous = start(PROFILE_A)
    assert receive(previous)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    updated = root / "downloaded"
    updated.write_bytes((ROOT / "report-router").read_bytes() + b"\n# installed update fixture\n")
    assert cli(updated, "install", "--dev-extension-id", EXTENSION,
               "--dev-bin-dir", str(binary.parent), "--dev-chrome-dir", str(chrome)).returncode == 0
    assert cli(binary, "open", "research", "https://example.com/").returncode == 1
    assert not select.select([previous.stdout], [], [], 0)[0]
    send(previous, {"type": "health", "version": VERSION})
    assert previous.wait(timeout=4) == 0
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    with subprocess.Popen([sys.executable, str(binary), "open", "research", "https://example.com/"],
                          stdout=subprocess.PIPE) as call:
        request = receive(host)
        send(host, {"result": "opened", "version": VERSION, "id": request["id"]})
        assert json.loads(call.communicate(timeout=4)[0]) == {"result": "opened"}


def test_paused_native_send_keeps_original_caller_deadline(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    end = int(time.time() * 1000) + 6000
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A, "tag": "research",
               "url": "https://example.com/", "file": False, "expires_at": end,
               "deadline_ms": int(time.monotonic() * 1000) + 6000}
    with ThreadPoolExecutor(max_workers=1) as pool:
        routed = pool.submit(socket_ask, root, PROFILE_A, request)
        frame = receive(host)
        assert frame["expiresAt"] == end
        send(host, {"result": "opened", "version": VERSION, "id": frame["id"]})
        assert routed.result() == {"result": "opened"}
    assert cli(binary, "open", "research").returncode == 1


def test_partial_native_frame_at_deadline_closes_port_and_releases_install_lock(setup):
    binary, root, _, start = setup
    host = start(PROFILE_A)
    assert receive(host)["type"] == "ready"
    assert cli(binary, "pair", PROFILE_A).returncode == 0
    assert fcntl.fcntl(host.stdout.fileno(), fcntl.F_SETPIPE_SZ, 4096) == 4096
    now = int(time.monotonic() * 1000)
    request = {"type": "open", "version": VERSION, "profile": PROFILE_A, "tag": "research",
               "url": "https://example.com/" + "x" * 4070, "file": False,
               "deadline_ms": now + 400}
    assert socket_ask(root, PROFILE_A, request)["result"] == "unknown"
    assert time.monotonic() * 1000 - now < 2000
    partial = host.stdout.read()
    assert len(partial) == 4096 and FRAME.unpack(partial[:FRAME.size])[0] > len(partial) - FRAME.size
    assert cli(binary, "uninstall").returncode == 0


def test_release_archives_are_explicit_and_deterministic(tmp_path):
    output = tmp_path / "one"
    other = tmp_path / "two"
    for directory in (output, other):
        subprocess.run([sys.executable, str(ROOT / "build.py"), str(directory)], check=True)
    for name in ("mllabs-report-router-1.0.0.zip", "mllabs-report-router-linux-1.0.0.zip"):
        assert (output / name).read_bytes() == (other / name).read_bytes()
    with ZipFile(output / "mllabs-report-router-1.0.0.zip") as package:
        manifest = json.loads(package.read("manifest.json"))
        assert manifest["name"] == "ML LABS: Report Router"
        assert len(package.namelist()) == 12
        assert "key" not in manifest and "externally_connectable" not in manifest
    with ZipFile(output / "mllabs-report-router-linux-1.0.0.zip") as package:
        assert package.namelist() == ["PRIVACY.md", "README.md", "report-router"]
        assert package.read("report-router") == (ROOT / "report-router").read_bytes()
        assert package.read("PRIVACY.md") == (ROOT / "PRIVACY.md").read_bytes()
