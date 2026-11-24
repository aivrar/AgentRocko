# Cold-start latency: focused diagnosis and repair

This slice is limited to startup latency. Codex is modifying the harness directly;
there are no model calls, creative-library changes, or AR self-build jobs.

The retained source235 shell log establishes a real pre-server stall: resource
configuration took 110.805 seconds. Its internal stages put 109.361 seconds inside
the full SQLite integrity check, on a 15,204,352-byte resource database. The earlier
about:blank acceptance failure therefore cannot be attributed solely to QA
interception. That failed receipt remains preserved.

The resource database had 1,080 filesystem extents; the 76,296,192-byte harness
history database had 2,648. After the stopped distro was started only for an
isolated read, the resource integrity check with a 32 MiB cache took 27.006 seconds
and issued roughly 3,700 read calls. A subsequent warm read with the default cache
took 0.020 seconds but issued twice as many reads. These are differently warmed
reads, not a fair elapsed-time comparison between cache settings.

A separate read after a distro stop established that sequential reads alone still
took 14.791 seconds for resources and 40.586 seconds for harness history. Verified
graph restoration then took 0.832 seconds. A production read-ahead workaround was
not added: fragmentation was the concrete underlying issue to address.

Two changes shipped together:

- The startup configuration connection uses SQLite's ordinary, connection-local
  32 MiB page-cache setting. Full integrity checking, configuration hash checks,
  transaction rules, and synchronous durability remain. The connection closes
  before the service starts; other connections do not inherit its cache setting.
- While AR was stopped, both explicitly named database files were rewritten to
  sequentially allocated files on the same portable Linux filesystem. Each is
  now one extent. Replacement bytes matched SHA-256 exactly and passed full
  SQLite integrity checks before atomic replacement. Original files remain as
  `.before-cold236` rollback copies. There were no schema or history changes.

The offline rewrite held the normal supervisor lock, refused open database file
handles and SQLite sidecars, preserved permissions and ownership, and synced the
replacement and backup directory entries. This was a one-time repair of two
specific files, not recurring background maintenance or whole-disk tuning.

All 14 focused resource-configuration checks passed. They include retained
receipts/fencing/replay guards, rejection of changed budgets with live ownership,
configuration hash corruption, rollback recovery, connection-local cache behavior,
and full integrity rejection of a deliberately invalid CHECK constraint.

Source236 is installed and identity-verified through the normal installer, which
took22.234 seconds. Native host197, guardian171, routing2.14.0 and portable E:
installation remain. After the normal native shutdown and confirmed distro stop,
one full launch reached Ready in **52.118 seconds** from the launch timestamp.
This was a natural cold application launch, with no view reload, injected delay,
deadline increase, or manual request retry. The OS host was not rebooted or globally
cache-flushed; this does not establish first-boot-after-Windows-update timing.

| Measurement | Retained before evidence | Source236 cold launch |
|---|---:|---:|
| Full resource integrity check |109.361s in source235 stall |1.214s |
| Resource configuration main |110.345s |1.469s |
| Entire orchestration restoration |25.899s in source234 |3.287s |
| Master graph verification/restoration |19.821s in source234 |1.645s |
| Operation directory restoration |5.677s in source234 |1.342s |
| First settings HTTP fetch |source234 first read and retry failed |2.277s, succeeded |
| First status HTTP read |13–14s on earlier successful cold launches |5.508s, succeeded |
| Launch to UI Ready |~112–154s on earlier successful launches |52.118s |

These are recorded launches, not repeated controlled averages. The native acceptance
receipt also confirms no page errors, an empty Chat draft, final Ready and all four
resource/cleanup counts zero. The native screenshot was inspected. The graph journal
and archive content were preserved exactly by the offline file consolidation.

The observed long resource-check stall and graph-read bottleneck are addressed.
Total startup is substantially improved but still takes about52 seconds here. That
remaining time includes guardian/rootfs verification, portable runtime startup,
installed-package checks, service setup and initial audited UI reads. Due CLI update
checks and storage conditions can vary. This one launch does not establish a universal
latency bound or overall harness10/10 readiness. Database growth may fragment files
again; retained diagnostics make that distinguishable from a model/harness bug.
No recurring automatic consolidation or broad observability-database rewrite was
added. A separate passive native observation confirmed one automatic status poll in 0.350 seconds, final Ready, an empty draft, no page errors,150 retained selector options and no directory continuation reads. Evidence: `native236-stable.json` and `native236-stable.png`. No extra HTTP requests or application test hooks were used.

Evidence: `artifacts/qa/harness-readiness-20260907/cold236-bootstrap-details.json`,
`cold236-diagnosis.json`, `cold236-graph-profile.txt`, `cold236-integrity-cache.json`,
`cold237-readahead.json`, `cold236-file-consolidation.json`, `linux-preflight236.json`,
`install-preflight236.json`, `native236-acceptance.json`, `native236-chat.png`,
`startup236-saved-trace.json`, and `cold236-after-bootstrap-details.json`.

SQLite documents that negative `cache_size` values specify an approximate KiB
cache limit and that the setting lasts only for the connection. This change keeps
the existing full `integrity_check`:
[SQLite PRAGMA documentation](https://www.sqlite.org/pragma.html#pragma_cache_size).
