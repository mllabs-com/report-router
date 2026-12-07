# ML LABS: Report Router privacy

Report Router stores your pairing code locally. Chrome can sync project tags
as part of pinned-tab URLs and titles. The extension uses Chrome’s Tabs
permission to inspect pinned-tab URLs, find its markers and read their tags.

When you run a routing command, the Linux companion passes the web address or
explicit local file path to its paired Chrome profile. The extension uses it
to open a tab in the tagged window. The companion validates local paths
without reading the report file.

ML LABS does not receive, collect, sell or share your tags, report contents,
addresses, file paths or browser data. The extension and companion have no
telemetry, remote service connection or external message listener. A website
opened by the browser receives the usual request and applies its own policy.

Chrome can record opened addresses, file paths, and pinned tab URLs or titles
in history, session restore or sync.
Operating-system tools, terminal history and agent transcripts can also
record or expose a command’s inputs. The companion accepts targets on
standard input if you want to keep them out of its command arguments.

To remove the installation and CLI pairing, uninstall the companion and remove
the extension in Chrome. The pairing code may remain in a lock filename until
your runtime directory manager removes it. Manage browser history and sync
separately in Chrome.

Contact: hello@mllabs.com
