# ML LABS: Report Router

Open a report in its project’s Chrome window with one command. Tag each
destination in Chrome and give your local agent the matching tag.

## Set up on Linux

1. Extract the downloaded extension ZIP. In `chrome://extensions`, turn on
   **Developer mode**, choose **Load unpacked**, and select the extracted
   folder containing `manifest.json`. Pin the extension to the toolbar.
2. Extract the separate Linux companion. Use Google Chrome from a `.deb`
   or `.rpm` package and Python 3.10 or newer.
3. Copy the ID of your unpacked extension from `chrome://extensions` and
   run this command from the extracted companion directory:

   ```sh
   python3 ./report-router install --dev-extension-id YOUR_EXTENSION_ID
   ```

4. Open the extension in the Chrome profile you use for reports. Expand
   **Connect a local agent** and copy its pairing code. Run:

   ```sh
   ~/.local/bin/report-router pair CODE
   ```

5. In the Chrome window you want to tag, open the extension and enter a tag
   such as `research`. Keep the pinned marker tab Chrome adds to that window.

## Troubleshooting

- `offline-open-the-extension-popup` or after upgrade. Reopen the popup.
  Check the unpacked extension ID if the companion still cannot connect.
- `companion-busy-retry`. Wait for other calls to finish, then retry.
- `untagged`. Enable Chrome’s **Continue where you left off** or retag.
- `ambiguous-tag`. Keep one pinned marker per window and use distinct tags.
  Remove or rename one copy of a duplicated tag.
- `installation-directories-must-be-protected`. Check the named directory.
  If you own and use it privately, run `chmod go-w -- /path/to/directory`.
  Retry setup. Leave shared paths alone and use a private directory.

To switch profiles, pair the other profile. This affects subsequent requests.
A command already sent to the former profile can still open there.

Before launching a copy of your Chrome profile, clear the CLI pairing from
your terminal. Chrome can stay closed for this command:

```sh
~/.local/bin/report-router unpair
```

In the copy, select **Reset pairing code** and wait for **Companion connected**.
Then pair the profile you want to route to. Reset changes the browser’s code,
and only `unpair` clears the CLI’s saved selection.

## Give a local agent a routing command

Use `~/.local/bin/report-router` after installing the companion. For example:

```sh
~/.local/bin/report-router open research https://example.com/reports/weekly
```

To route a local report, first open the extension’s **Details** at
`chrome://extensions` and enable **Allow access to file URLs**. Then run:

```sh
~/.local/bin/report-router open research --file /absolute/path/to/weekly.html
```

A local agent can use these commands if it has a terminal tool and runs as
your Linux user on the same machine as Chrome. For example, tell it:

> After writing the report, route it to my `research` Chrome window with
> `~/.local/bin/report-router open research --file` and its absolute path.
> If the command fails, report the error. Ask before retrying a timeout.

Browser-only chats can help you pick project tags and prepare commands. Run
those commands yourself unless the chat has access to a local terminal tool.

Use `--url-stdin` or `--file-stdin` to keep a target out of the command’s
arguments. Provide one complete URL or absolute file path on standard input.

For `open`, exit code `0` means Chrome accepted navigation in the tagged
window. It cannot confirm that the report loaded. Exit code `1` means a
definite rejection or invalid usage. Exit code `2` means the outcome is unknown.
A rejected request can leave an inactive blank tab if the destination changed
after Chrome created it.
The companion checks its monotonic deadline. Chrome checks the system clock
and caps time spent in its worker after receipt. A system-clock adjustment can
affect a deadline for a queued request. Navigation already submitted to Chrome
can finish after the deadline, even if the window appears empty when you check.
Retrying an unknown result can open a duplicate.

## Remove the companion

Run `~/.local/bin/report-router uninstall` to remove the per-user companion,
its native messaging registration and pairing. Remove the extension in Chrome
separately. Closing the Chrome profile removes its runtime socket. Lock
files coordinate concurrent commands. The profile lock filename can retain
the pairing code until your runtime directory manager removes it.

If setup is interrupted, retry the same install command with the same
download. To remove an interrupted installation, run
`python3 ./report-router uninstall` from the downloaded companion folder.

## What the extension accesses

- The Tabs permission lets it find its own pinned marker tabs.
- The native companion receives the tag and target from a local command.
- The companion listens on a private Unix socket for your Linux user.
- The extension opens an inactive tab in the uniquely tagged existing window.
- Storage retains the profile pairing code. The browser’s file grant is optional.
- A missing tag, duplicate tag or disconnected companion returns an error.
- There are no uploads, telemetry, content reads or network listeners.

Each web destination receives the usual request when Chrome opens its page.
Targets can appear in terminal transcripts and Chrome history or sync. Tags
appear in pinned tab URLs and titles, which Chrome can keep in session
restore and sync. A process running as your Linux user can invoke the
companion, and `--file` does not confirm human approval. A path or window
can change between the last check and Chrome opening it.

See <a href="PRIVACY.md" target="_blank">the privacy notice</a>.

Native messaging setup follows the
<a href="https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging" target="_blank">Chrome documentation</a>.
