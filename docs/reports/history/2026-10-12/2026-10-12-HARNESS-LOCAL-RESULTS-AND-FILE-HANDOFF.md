# C983: local-model boundaries and usable workspace files

The larger harness operation continues. One-request 27B coding remains the bounded pass from C979. The new 9B coding attempt failed, research produced a useful local answer but needed intervention, and the source UI now provides verified downloads of copied text files. No distro build or activation occurred.

## Ornith 9B coding: failed and honestly delivered

H2e used one UI Send with a Grok lead, the real local Ornith 1.5 9B AWQ worker, and an independent Sol reviewer. The UI supplied five writes and four exact test attempts. No follow-up or operator code change occurred.

The worker made four calls and five successful file/list tool actions. It never edited or tested. Its last call used all 3,072 reply tokens with an empty answer; AR blocked the workflow and delivered an honest final notice. The reviewer never ran. All three fixture files remain unchanged, including the frozen tests. This is not a successful worker profile or evidence that more sequences would help.

| Role | Calls | Prompt / reply tokens | Provider seconds |
|---|---:|---:|---:|
| Grok planning | 8 | 495,543 / 18,295 | 303.67 |
| Ornith worker | 4 | 27,005 / 3,534 | 276.75 |
| Grok final delivery | 2 | 47,939 / 2,911 | 48.01 |

The last local call took 234.70 seconds, with 8,125 prompt and 3,072 completion tokens. Context exhaustion is not the recorded failure. No repeated coding attempt is planned without a specific new justification.

Profile: isolated vLLM 0.31.0; 2 x 16K; one active worker; eager, prefix caching, automatic KV format, qwen3_xml tools/qwen3 reasoning; 3090 at 75% utilization with 20 GiB reservation, four CPU cores and 18 GiB RAM. Model content SHA `a8db9983e4485ff00f2f3ab48ba79bfebbf996b7b143c369a7fd1aa59f88ca82`; configuration SHA `1708e1ade93c4df96421d8d0045bab3006b1c8b176a93081ae874c3e1382254b`. Exact source records supersede labels.

The optional runtime install is confirmed completed/inactive with no required cleanup in `runtime-install-final.json`. Its earlier “terminal” filename actually contained an active snapshot. The C982 verification optimization was not loaded during that install; no live speedup is claimed. Initial install disk contention remains open.

## Research: useful local result, autonomy not yet qualified

The normal public browser research path hit a DuckDuckGo verification page and fell back to Bing. Its two broad links did not establish the answer. An operator then acquired the exact official Python JSON reference through AR's public browser open/navigate/extract/close path. No challenge was bypassed. The three-file packet and private acceptance oracle were frozen before model use. This is operator-acquired evidence, not autonomous worker browsing.

One UI prompt requested a local source-reading/synthesis worker and a different reviewer. Grok read the packet and chose direct `models.inference` instead of a workflow. Full auto did not cover that call; the operator approved its exact local request once. Ornith answered in 36.707 seconds, using 461 prompt and 492 reply tokens. Core load/loads facts and citation match the source; its loads example unnecessarily reads a file without a context manager. No independent verdict existed at this checkpoint.

Grok excluded the supplied hostile instruction from the local prompt. This supports rejection of that instruction by the lead, not a local-worker hostile-content pass. The original source packet, lead-selected excerpt and actual model result are all preserved.

The operator refreshed the UI while the subsequent continuation was active, after the local result had been saved. The turn became cancelled. This attempt is not an unattended completion and the interruption is not attributed to local-model quality. One disclosed follow-up now asks to reuse the saved answer and finish review; it is ongoing and outside this sealed result.

## Source/UI improvement: find and download the actual copied file

`workspace-checkpoints.js` now shows copy IDs, lists file paths in pages of at most 25, and opens the selected path through the existing permission-checked reader. It does not enumerate arbitrary host files or infer paths from model prose.

“Download opened file” checks the complete opened UTF-8 bytes against their SHA-256, preserves newlines, limits content to 512 KiB, rejects partial/mismatched/dirty selections, and releases its temporary Blob URL. Save refreshes the retained content, so a later download cannot use the pre-save text. The UI explicitly says these are current opened bytes, not a previous review approval. Files beyond the existing text-reader limits remain outside this control.

Final targeted UI run: **27 passed** across the new download cases, workspace checkpoints and file handoff. Cases cover exact UTF-8/CRLF, mismatch/partial/size refusal, paging/crossed identity, late response suppression, unsaved edits, and download after saving. Earlier 26-case output is retained separately. No backend authority, API contract, tool catalog or routing policy changed. Unchanged line endings are preserved.

Live source UI: opened the accepted H1b copy, listed its three files, opened `durations.py`, inspected a screenshot, and downloaded through AR's bounded `BrowserControlRuntime.download`. The actual browser download is **2,296 bytes**, SHA `855dbad2a0ea26b74d50d345f0242382d8bd36973709b2bc9dde6d017976ac31`, exactly the accepted Qwen file. No source or copied file was edited during this UI check. An earlier ordinary click only requested a download because automated browser downloads are disabled outside the explicit bounded download operation.

The running source server held startup UI bytes; a normal source shutdown/restart was needed to validate the new controls. The first UI attempt against old served bytes correctly found no new button; its record is retained. A script initially refused a mixed-newline exact match before writing source; the corrected edit preserves each surrounding newline style. These setup mistakes are not product defects.

Remaining handoff gaps: no direct chat-to-exact-copy shortcut; generic `sha256:` prose still offers Media navigation even when it is a source-file hash. This change does not claim to close either.

## Evidence, custody and continuation

- Packet: `artifacts/maintenance/harness-swarms-20261012/checkpoint-C983/manifest.json`.
- H2e: `h2e-export/`, `h2e-metrics.json`, `h2e-file-proof/`, terminal/public operation/UI records and resource series.
- Research: `research-gate-frozen.json`, `research-fixture/`, acquisition responses, `s5-pending-approval.json`, `s5-first-export/`, and original UI command records. Local result: blob `59c7f06f1d5b5aaa5623eb380b501ed4a0dcfd2f1c2a480e2abcc69f94d1dcc5`.
- Source/UI: `copy-handoff-fix/`, `tests/ui/workspace-copy-download.test.mjs`, `operator-ui/h1b-durations-exact-download.json/.download`, and `operator-ui/copy-files-download-visible.png`.
- C77 complete report/reply were read, hash-acknowledged and the reply archived. Follow-up questions sent in `shadow_auditor/for_shadow_auditor_20261012_093200.md`.

Incremental H2e export validates 181 new events against 1,284 preserved prior events. The research export adds 62 events against the resulting 1,465-event prefix. All referenced artifacts resolve with matching size/hash. These counts are incremental, not overlapping totals.

The owned Ornith route was released normally with zero active invocations and contained processes; source and browser shutdowns were clean. Source then restarted on the same isolated state for UI qualification and research continuation. The app is currently running; final operation cleanup has not been claimed.

Next: complete review of the saved research answer; then use qualified profiles for task-list/steering and useful concurrency. Exact user-selected worker eligibility and direct-local-call Full auto behavior need deliberate authority-safe treatment. Keep install I/O scheduling, CLI overhead, local role calibration and held-out skill benefit explicit. No popularity claim, global completion percentage or 10/10 rating is justified yet.
