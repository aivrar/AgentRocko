# F5 compatibility and Work inventory continuation

Date: 2026-09-05. This continuation is complete; the overall creative-library
and UI campaign remains in progress. It does
not establish all-library installation, a complete donor port, or a promoted
portable. Agent Rocko authors product changes through actual Codex CLI chat;
external Codex reviews, applies the exact replies as bootstrap changes and
tests them. No donor changes or local agent inference occurred.

## F5 dependency candidate

Rocko authored a narrow datasets 5.0.1 compatibility wheel. The source archive
SHA-256 is ce22bb851efd7494f08aad33b940803784434f6e77763d00679a0dc45fcf686a.
The only source edits pin fsspec[http] to the existing 2026.7.0 version and set
the package and module version to 5.0.1+agentrocko.1. Algorithms, training,
extras and license remain upstream. This replaces datasets 1.1.1, whose import
used the removed PyArrow PyExtensionType API, without aliasing that API.

In the exact retained disposable candidate, the wheel built and installed,
pip check passed, no packages were added, and the only pre-existing version
change was datasets 1.1.1 to 5.0.1+agentrocko.1. PyArrow remains 25.0.1;
fsspec remains 2026.7.0. Wheel SHA-256:
308f9a974dd23eda6a538713f5386ab70dd8f01eccff56ac186afe2dbe7dd56c.

Actual runtime checks passed:

- Dataset construction, mapping, disk save/load, JSONL and Parquet round trips.
- The memory filesystem save/load path.
- Local HTTP streaming and a cached HTTP download.
- F5 API and Trainer imports, followed by a small untrained DiT forward pass
  producing a finite tensor of shape [1, 8, 4].

The complete runtime probe took 135.48 seconds including imports, with two CPU
affinity, two computation threads, nice 10 and no GPU. The process was reaped.
No pretrained F5 weights were downloaded or synthesized. The candidate still
requires reproducible packaging and immutable rootfs/engine qualification
before live activation.

Two QA setup errors are retained separately: an initial assertion expected
PyArrow 25.0.0 instead of the actual 25.0.1 and stopped before installation;
the first runtime probe enabled offline mode while also testing local HTTP.
The latter passed local/memory checks then correctly refused HTTP access.
Correcting that test setting produced the complete pass above; it did not
change library code or credentials.

Evidence: artifacts/qa/creative-campaign-20260905/datasets-compat/ contains the
source inspection, exact Rocko replacement plan, wheel, resolver and install
reports, candidate-install.json, runtime.json, runtime-stages.json and logs.
offline-fixture-* preserves the unsuccessful test setup. The raw authoring
reply is artifacts/qa/chat-canvas-20260904/codex-datasets-compat.json.

The candidate registration linbox-Agent_Rocko-build-8592-20260905-045726 was
stopped after ps confirmed only WSL init and the inspection process remained.
The initial empty QA work directory and the successful build directory are
retained; no candidate export or live pip operation occurred.

## Work inventory repair

The native inventory previously showed only its first 25 lexicographically
ordered entries, with has_more=true but no paging controls. A new beat job was
therefore absent from the visible inventory despite remaining in durable state.
Rocko has authored an OperationsClient.readInventory reader with bounded
provider reads, exact cursor binding and stale/nonadvancing cursor rejection.
Its first draft used a nonexistent cursor property; external review rejected
that draft and Rocko corrected it before application. The reader and existing
client/view-model regression batch initially passed 14 tests.

The installed paging UI subsequently traversed all 231 operations across ten
pages and reached the previously hidden saved beat analysis. Previous and
First page returned correctly, and 400/700/1000/1500-pixel layouts contained
the controls. Page clicks in the complete pass took 0.423 to 2.993 seconds.
Earlier native attempts encountered two transient read failures and retained
the visible page. Their precise root cause is unconfirmed; the successful
retry is not a startup or latency repair. The complete pre-focus record is
work-paging-native-before-focus.json. One earlier QA scroll used a detached
element during redraw and was corrected to resolve the locator when scrolling.

The native check caught selected detail opening below the long list without
scrolling into view. Rocko authored focus/scroll on explicit selection and
preserved the Read details disclosure through redraw. The first focus tests
passed, but the independent review caught a remaining same-ID/resume race.
Two new regressions reproduce that defect before correction. Rocko's narrow
follow-up binds the reveal callback to the existing request epoch captured
after readSelected starts. The corrected installed focus checks pass below.

Actual AR operation work-inventory-review-01 ran a Codex worker and Grok
reviewer, completed and reaped both workloads. Worker artifact
87852b4161a75e1acfc572fba2cd5193971f16afe9ba8dd9520be1b1eb612f1a
identifies the focus race. Grok artifact
81b9ddf37e48160cb40786153ed354ec59695c6b3d425a18cf1dae0424d7ab1e
agrees, despite its verdict field saying approved. That means this review is
repair-required evidence, not acceptance of the defective code. The raw
artifacts were verified against their SHA-256 values; neither reviewer claimed
to execute our tests. See work-inventory-review-evidence.json.

Rocko authored the epoch correction in a 56.7-second Codex CLI chat. Both
regressions now pass and the complete focused batch passes 26 tests. The final
race correction was externally reviewed/applied after the review above; no
second independent verdict is claimed. Source app.js SHA-256 is
9b8fc2694bd16f0be961f1dd6efa4f668ee263ef92fda6517741f7f1e511dbca;
operations-client.js after the deadline follow-up below is
36a6e85a18c103b6443792a604fb6795624e7138b299039691976d836004fbe1.

The first normal paging launch took 182.99 seconds. The next focus launch
took 154.515 seconds. The following normal launch used work-final-launch.*
logs, wrapper 1824 and launcher 14280, started
2026-09-05T22:03:36.0413547Z, reached Ready in 131.63 seconds. All 75 then-current
source/installed hashes matched. That run exposed the remaining deadline issue.

The instrumented native trace now confirms ui.request_timeout at 5.013 seconds
on a page read; another valid request took 4.342 seconds. Rocko authored a
separate inventoryRequestTimeoutMs constructor option, default 15000 ms, with
the existing bounded integer validation. Only explicit inventory reads use
this budget; other operation/client read budgets, cancellation, concurrency
and polling behavior are unchanged. Fast reads return immediately. This is
tolerance for bounded read latency, not a claim that startup or shared-read
contention is optimized. All 27 focused tests pass, including independent
timeout configuration and invalid-value rejection.

The final normal launch for this correction uses work-verified-launch.* logs,
wrapper 19908 and launcher 10896, started 2026-09-05T22:12:29.1474381Z.
Ready took 131.518 seconds and stderr is empty. All 75 checked file hashes match
across the workspace, installed source and installed package. No qualified
portable promotion or live dependency installation occurred.

Final native verification passed after this restart:

- Traversed ten pages containing 235 current operation summaries, including
  the saved beat job vme-beat-operation-0524a2df-24d9-4dd0-81e7-ea5abd533dff.
  Previous and First page returned to the expected IDs; the final page reported
  no more entries. Only one result page is retained in the browser.
- Open details brings the selected operation into view and gives the panel
  keyboard focus. Read details stays open across an explicit page refresh.
- Controls fit at 400, 700, 1000 and 1500 CSS pixels with no document/panel
  horizontal overflow or JavaScript page errors. Wide, narrow and selected
  result screenshots were visually reviewed. This does not claim every
  individual operation-detail field was checked at every width.
- A deliberately delayed HTTP page request took 6.7594 seconds and completed
  successfully. The browser delivered 414 animation-frame callbacks while that
  request was pending, demonstrating a live renderer event loop during this
  test. The artificial delay and temporary tracing hooks were removed afterward.
  This is not a throughput or hard memory-bound benchmark.
- Regular Next-page clicks in the final traversal took 0.433 to 4.991 seconds,
  including UI observation overhead. The 15-second deadline does not claim to
  accelerate those reads; deeper read contention/startup optimization remains.

Evidence is work-paging-native.json, work-paging-{400,700,1000,1500}.png and
work-paging-target.png in the campaign QA directory. The earlier failures are
retained in work-paging-native-initial-redraw.json,
work-paging-native-first-read-failure.json, work-paging-native-page7-failure.json
and work-paging-native-timeout-trace.json. Bootstrap receipts and exact plans
use codex-work-{reader-corrected,paging,polish,focus,race,deadline} names.

Final broker integrity is SQLite OK, revision 162, with zero active leases,
processes, activities, provider reservations and cleanup backlog. All test
processes are reaped; only the live linbox-Agent_Rocko distro is running.
The disposable build registration is stopped and retained. The app remains
open on the first Tasks page under Work/Active, with device emulation cleared.

## Continuing campaign

Remaining work includes clean reproducible shared packaging and activation
for the tested libraries, the unresolved engine compatibility conflicts,
live HF/Xet SDK activation, and the remaining video/browser/Canvas donor gaps.
The actual optional engine installation path still needs end-to-end manual
and conversational qualification; candidate imports are not that proof.
Work cards and other surfaces still have overly technical copy and density;
legacy session-owned jobs and automatic context management remain unfinished.
Do not reactivate a candidate or repeat a completed install script blindly.
