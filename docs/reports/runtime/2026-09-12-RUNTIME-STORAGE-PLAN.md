# Runtime storage diagnosis and proposed migration

Status: user decided **Keep it portable** on 2026-09-12. The active runtime stays
on E: with the application. The SSD proposal below is not selected. No runtime
move, WSL update, registration change, export, or deletion has been performed.
Continue measured software optimization within the existing portable layout.

AR's registered WSL2 distribution is `linbox-Agent_Rocko`. Its BasePath is
`E:\AgentRocko`, on a 4 TB WD Elements USB HDD. The active `ext4.vhdx` occupies
69,728,206,848 bytes (64.94 GiB). The internal C: Kingston SATA SSD has
154,153,320,448 bytes (143.57 GiB) free at observation time.

Source182's real native startup separates the resource phase as follows:

| Stage | Time |
| --- | ---: |
| Shell handoff to Python main, including imports | 0.159 s |
| Configuration load | 0.054 s |
| Database opening and transaction setup after configuration load | 0.611 s |
| Full SQLite integrity check | 29.058 s |
| Configuration digest verification and completion after integrity check | < 0.001 s |
| Complete resource preparation | 29.943 s |
| Native UI Ready | 162.550 s |

The USB HDD is a plausible major cold-read constraint. No SSD comparison or
full-startup improvement has yet been measured. Integrity checks stay enabled.
Other startup stages still require their own evidence; this does not attribute
all startup time to storage.

The proposed destination is a dedicated directory below
`C:\Users\chris\AppData\Local\AgentRocko`, with app binaries/source remaining
on E:. A single runtime copy would leave roughly 79 GiB on C: at the observed
size. Reserve additional working space and recheck capacity before any export.
The active runtime would no longer live entirely in the portable E: folder.

The current installed WSL help lists `--manage --set-sparse`, but no direct
`--manage --move`. It supports VHD export and import-in-place. Microsoft's
[documented relocation procedure](https://learn.microsoft.com/en-us/windows/wsl/faq#how-can-i-move-my-wsl-distribution-to-a-different-drive-or-location)
uses export/import and unregistering the old distribution; unregistering deletes
the old distribution's data. This step must not be improvised against the current
BasePath, which also contains the AR workspace.

Before an actual switch:

1. Resolve the storage preference and select a supported relocation method.
   Updating WSL is a separate system change and may affect containment behavior;
   do not silently update it or edit its registration paths in the registry.
2. Normally stop AR after all four resource/cleanup counts reach zero. Preserve
   the exact installed manifest, registration, and canonical state identities.
3. Create and verify a complete rollback copy outside any location the chosen
   method can remove. Verify a destination image before switching registration.
   Do not invoke unregister merely because an export file exists.
4. Preserve the distribution name: the native app derives it from its app name
   and uses the registered distribution. Native startup does not require its
   BasePath to remain on E: (`native/windows_host/src/main.c` and
   `src/linux/wsl_backend.c`).
5. Start through the normal native launcher and check the installed manifest,
   history/resource retention, idle cleanup, and the same startup timing markers.
   Do not replay completed workflows or claim speed improvement before measurement.

Evidence: `artifacts/qa/harness-readiness-20260907/runtime-storage182.json`,
`startup182-resource-timings.json`, and `native182-acceptance.json`.

## Portable-storage follow-up

A bounded read-only comparison used the existing private SQLite snapshot, with an
OS DONTNEED hint before each full integrity check. A 2 MiB SQLite cache took
1.559619 s; 16 MiB took 1.375217 s. Read calls fell from 5,955 to 2,969, but both
performed 12,124,160 bytes of physical reads. That modest difference does not explain
the real 29-second startup check or establish a worthwhile product change.
No cache-size change was installed. The private snapshot does not reproduce live
VHD fragmentation; no global cache drop, live database rewrite, integrity bypass,
or filesystem tuning was used. Evidence: `integrity-cache183-profile.json` in the
same QA directory. Further work must preserve the user's E: portability choice.
