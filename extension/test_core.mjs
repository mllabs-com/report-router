import { readFileSync } from "node:fs";
import { equal, deepEqual } from "node:assert/strict";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("core.js", import.meta.url), "utf8");
const origin = "chrome-extension://fixture/";
const marker = (id, windowId, tag) => ({ id, windowId, pinned: true, url: `${origin}marker.html#${tag}` });
const request = (fields = {}) => ({ type: "open", version: 2, id: 1, tag: "research",
  url: "https://example.com/report", file: false, budgetMs: 7000, expiresAt: Date.now() + 7000, ...fields });

function fixture(queries, { file = true, tab = {}, deniedUpdate = false, win = {}, onGet = () => {} } = {}) {
  const calls = [];
  const blank = { id: 42, windowId: 7, url: "about:blank", ...tab };
  let query = 0;
  const chrome = {
    runtime: { getURL: (p) => origin + p },
    tabs: {
      async query() { return queries[Math.min(query++, queries.length - 1)]; },
      async get() { onGet(); return blank; },
      async create(params) { calls.push(["create", params]); return blank; },
      async update(id, params) {
        calls.push(["update", id, params]);
        if (deniedUpdate) throw new Error("missing acknowledgement");
        return blank;
      },
      async remove(id) { calls.push(["remove", id]); },
    },
    windows: { async get() { return { type: "normal", incognito: false, ...win }; } },
    extension: { async isAllowedFileSchemeAccess() { return file; } },
    permissions: { async contains() { return true; } },
  };
  const clock = { elapsed: 0, wallOffset: 0 };
  const context = { chrome, URL, TextEncoder, decodeURIComponent,
    Date: { now: () => Date.now() + clock.wallOffset }, performance: { now: () => clock.elapsed } };
  runInNewContext(source, context);
  return { methods: context.ReportRouter, calls, clock };
}

test("opens an inactive tab in the exact live tagged window", async () => {
  const { methods, calls } = fixture([[marker(11, 7, "research")]]);
  equal((await methods.open(request())).result, "opened");
  deepEqual(JSON.parse(JSON.stringify(calls)), [
    ["create", { windowId: 7, url: "about:blank", active: false }],
    ["update", 42, { url: "https://example.com/report" }],
  ]);
});

test("untagged, ambiguous, incognito and pending markers fail closed", async () => {
  for (const marks of [[], [marker(11, 7, "research"), marker(12, 8, "research")],
    [{ ...marker(11, 7, "research"), incognito: true }],
    [{ ...marker(11, 7, "research"), pendingUrl: "https://example.com" }]]) {
    const { methods, calls } = fixture([marks]);
    equal((await methods.open(request())).result, "rejected");
    equal(calls.length, 0);
  }
});

test("unsafe schemes, user info, malformed requests and remote file hosts fail", async () => {
  const { methods, calls } = fixture([[marker(11, 7, "research")]]);
  for (const options of [{ url: "javascript:placeholder" }, { url: "https://user@example.com/" },
    { url: "file://host/home/report.md", file: true }, { tag: "research\n" },
    { allowFallback: true }, { version: 1 }]) {
    equal((await methods.open(request(options))).result, "rejected");
  }
  equal(calls.length, 0);
});

test("Chrome file toggle is required even when the origin is listed", async () => {
  const denied = fixture([[marker(11, 7, "research")]], { file: false });
  const file = request({ url: "file:///home/demo/weekly%20%23.html", file: true });
  equal((await denied.methods.open(file)).reason, "file-access-disabled");
  equal(denied.calls.length, 0);
  const allowed = fixture([[marker(11, 7, "research")]]);
  equal((await allowed.methods.open(file)).result, "opened");
  equal(allowed.calls.at(-1)[2].url, file.url);
});

test("rechecks the exact marker and leaves the blank tab in place on rejection", async () => {
  const tags = [marker(11, 7, "research")];
  const moved = fixture([tags, [marker(11, 8, "research")]]);
  equal((await moved.methods.open(request())).reason, "destination-changed");
  equal(moved.calls.map(([name]) => name).join(","), "create");
  const userChanged = fixture([tags], { tab: { url: "https://example.com/already-there" } });
  equal((await userChanged.methods.open(request())).reason, "destination-changed");
  equal(userChanged.calls.map(([name]) => name).join(","), "create");
  const userSelected = fixture([tags], { tab: { active: true } });
  equal((await userSelected.methods.open(request())).reason, "destination-changed");
  equal(userSelected.calls.map(([name]) => name).join(","), "create");
});

test("a failed update acknowledgement is unknown and does not remove the tab", async () => {
  const { methods, calls } = fixture([[marker(11, 7, "research")]], { deniedUpdate: true });
  equal((await methods.open(request())).result, "unknown");
  equal(calls.map(([name]) => name).join(","), "create,update");
});

test("a marker move after dispatch cannot be reported as confirmed", async () => {
  const tags = [marker(11, 7, "research")];
  const { methods, calls } = fixture([tags, tags, [marker(11, 8, "research")]]);
  equal((await methods.open(request())).result, "unknown");
  equal(calls.map(([name]) => name).join(","), "create,update");
});

test("a second tag in the same destination blocks routing before and during dispatch", async () => {
  const alone = [marker(11, 7, "research")];
  const mixed = [...alone, marker(12, 7, "finance")];
  const existing = fixture([mixed]);
  equal((await existing.methods.open(request())).reason, "ambiguous-tag");
  equal(existing.calls.length, 0);
  const moved = fixture([alone, mixed]);
  equal((await moved.methods.open(request())).reason, "destination-changed");
  equal(moved.calls.map(([name]) => name).join(","), "create");
  const late = fixture([alone, alone, mixed]);
  equal((await late.methods.open(request())).result, "unknown");
});

test("an expired native frame creates no tab and expiry before navigation leaves its blank", async () => {
  const tags = [marker(11, 7, "research")];
  const late = fixture([tags]);
  equal((await late.methods.open(request({ expiresAt: Date.now() - 1 }))).reason,
    "request-expired-before-dispatch");
  equal(late.calls.length, 0);

  const rollback = fixture([tags]);
  rollback.clock.wallOffset = -5000;
  equal((await rollback.methods.open(request({ expiresAt: Date.now() - 10, budgetMs: 1000 }))).reason,
    "request-expired-before-dispatch");
  equal(rollback.calls.length, 0);

  const slow = fixture([tags], { onGet: () => { slow.clock.elapsed = 7001; } });
  equal((await slow.methods.open(request())).reason, "request-expired-before-dispatch");
  equal(slow.calls.map(([name]) => name).join(","), "create");
});

test("a pending duplicate or a pending second tag makes a committed destination ambiguous", async () => {
  const target = marker(11, 7, "research");
  const duplicate = { id: 12, windowId: 8, pinned: true, url: "about:blank", pendingUrl: `${origin}marker.html#research` };
  const other = { ...duplicate, windowId: 7, pendingUrl: `${origin}marker.html#finance` };
  for (const marks of [[target, duplicate], [target, other]]) {
    const result = fixture([marks]);
    equal((await result.methods.open(request())).reason, "ambiguous-tag");
    equal(result.calls.length, 0);
  }
  const pendingOnly = fixture([[duplicate]]);
  equal((await pendingOnly.methods.open(request())).reason, "destination-changed");
  equal(pendingOnly.calls.length, 0);
  const pendingLate = fixture([[target], [target, duplicate]]);
  equal((await pendingLate.methods.open(request())).reason, "destination-changed");
  equal(pendingLate.calls.map(([name]) => name).join(","), "create");
});
