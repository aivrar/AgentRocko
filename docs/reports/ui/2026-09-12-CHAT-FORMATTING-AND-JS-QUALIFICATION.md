<!-- source188-installed-final -->
CURRENT CHECKPOINT - 2026-09-12: source188 / native141 / guardian171 is installed
and accepted. Routing 2.13.0 / discovery7. Runtime stays portable on E:.
Installation passed in 30.241s; installed verification exit0. Source manifest:
b7c775ae8e9b0a2e615fecc6274ed72b6e15375ce0a112d000140793e23dcfd5.
Launcher17736 started 2026-09-12T21:39:38.1629606Z. Native Ready188.881s,
full acceptance231.894s, no page errors, all four resource counts zero.
Chat is restored to Rocko at its original1441x901 window; composer is empty,
QA fixtures removed and isolated-build permission cleared. No model task,
qualification, install or observation helper remains active. No overall10/10 claim.

CLOSED / INSTALLED IN THIS SLICE
- JAVASCRIPT-QUALIFICATION-RUNTIME-184: pinned, hash-verified Node interpreter and
  license inside the portable Linux runtime. Actual JavaScript regressions execute
  under existing containment/resource limits, with JIT disabled for the1GiB bound.
  Normal startup does not download it. Installer rejection/containment tests passed.
- UI-REGRESSION-GATE-185: UI JS/MJS/CSS/HTML changes now require an executable direct
  regression test. Test relevance still requires independent review and visual QA.
- TASK-HANDOFF-CONTEXT-49: coordinator guidance explicitly explains full verified
  original_request.content alongside the4096-character assignment. No authority or
  context limit increased; large-request reconstruction/repair regression passed.
- REVIEW-DIFF-CAPACITY-51: bounded input limits now cover actual served UI files
  (512KiB/16384lines); output limits/hashes are unchanged. All five real diffs passed
  native reads and Grok52tool execution. No verification bypass or speculative cache.
- CHAT-MARKDOWN-ASSET-48: exact five AR-authored files are installed after independent
  approval. Completed assistant replies render basic bold/code/lists/paragraphs;
  user and streaming text stays literal. Raw HTML is inert; malformed/long replies
  remain readable. New module is served with the correct JavaScript MIME type.
- MASTER-BOOTSTRAP-DUPLICATE-184 removes one redundant cached snapshot head query.
  It does NOT remove a full replay and has no demonstrated startup speed gain.

AR SELF-BUILD / REVIEW EVIDENCE
Candidate candidate-plan-9b3c8577a8dcfe82a91f13866f567764, tree
f3a08a68c27d169dec821a5c9527d1c238f9f54f9047f885d85eca24e5eadc5c.
AR51 baseline1test/1failure reproduced the defect;89candidate+6host checks passed.
AR53 reused that exact candidate without build/baseline/qualification reruns. Main
created a Grok4.6 xhigh evidence worker (76.645s) and fresh independent Codex reviewer
(93.836s), using supported per-capsule routes without changing the global profile.
Reviewer inspected summary/all five complete diffs and recorded approval:
capsule/native-chat-format53-reviewer / native-chat-format53-reviewer-independent-verdict.
Workflow native-main-chat-format-review-20260912-53 accepted263.606s, completion
fully delivered385.887s/all resources0. Final idle audit131events/45artifacts,
no missing operations or canonical audit writes, indexed SQL snapshot2.034ms.
This was an ASSISTED recovery and explicit reviewer rerouting, not automatic failover
or proof that arbitrary unattended coding is complete. AR authored the app changes;
Codex directly repaired the harness and integrated only the exact approved app bytes.

VALIDATION / VISUAL LIMITS
31 distinct focused harness checks184-187 plus four affected integration tests188
passed, no surviving threads. The four integration tests took7.290s overall
(pytest5.52s); the95candidate/host qualification checks were not repeated.
Native188visual check passed:46 actual formatted assistant messages,33strong/143code
nodes, zero formatted user messages; native1441x901 and940x760 fixtures showed local
code scrolling and zero document horizontal overflow, preserved draft/code whitespace,
inert HTML and readable malformed/long input.135,000-character fallback used one node
and measured0.1ms in that observation. Three screenshots were visually inspected.
These checks establish formatting behavior, not a complete UI or four-distro pass.
The temporary fixture's labels contained tester-authored mojibake; they were removed
and the helper labels corrected to ASCII. This was not app-text corruption.

NEW OPEN: NARROW-COMPOSER-188
Visual inspection caught partial Send-button clipping at940x760. A separate native
check of REAL chat without fixture confirmed button bottom749.589 versus its hidden-
overflow panel bottom744.000: about5.6px clipped. Composer bottom761.589, panel
scrollHeight502 versus clientHeight484. Existing conversation-layout transcript
min-height180px plus nonshrinking composer/chrome exceeds the panel's height; those
layout rules were not changed by the formatting patch. This requires the next bounded
AR-authored UI repair, including actual vertical visibility checks, not another
formatting test. Evidence:native188-real-narrow-composer.json/png.

STILL OPEN / NEXT PRIORITIES
1. Repair short-window composer visibility and H10-DELEGATED-CHAT-STATUS-49: Chat
   reports Ready/Response complete while owned delegated work is active. Show actual
   workflow progress and failure detail; retain access to saved tools/evidence.
   Raw workflow JSON presentation is also still recorded as a UI gap.
2. GROK-REVIEW-TIMEOUT-52: summary and all five diffs succeeded (19.057s total), then
   the next model call returned no completed response for the remaining225s of its
   300s task budget. No verdict was recorded. Trace does not distinguish upstream
   reasoning latency from provider/CLI stall. Explicit53route recovery does not fix
   Grok xhigh review reliability or establish automatic fallback.
3. STARTUP-LATENCY / portable cold reads:188Ready188.881s versus187180.508s. No speed
   gain claimed. Keep integrity validation and E: portability; no storage migration,
   WSL update, cache shortcut, or speculative concurrency tuning performed.
4. Original Python interpreter crash cause remains unknown: retained fatal tracing
   is installed, but no original matching traceback/reproducer. No crash/GC workaround.
5. Broader unattended coding/repair and four-distro creative/UI backlog remain open.

TESTER CORRECTIONS / TIME ACCOUNTING
AR48scope omitted the required static-asset registration file; AR49main used an
unnecessary candidate-read path despite full original context. AR50was contaminated
by tester UTF8/cp1252 input corruption and a live full-scan audit holding a22.420s
read lock. QA JSON reads now explicitly useUTF8; audits use the existing indexed
owner-stream/correlation key, a1s read deadline, guaranteed close, and only run after
terminal completion/idle. Re-auditing49 preserved all151event hashes/50artifacts while
reducing the SQL snapshot from71,397.543ms to4.243ms. That is QA efficiency, not a
production startup improvement. Do not conceal these failed attempts or repeat them.
No local/OpenRouter inference this slice; retained OpenRouter spend$0.06470370/$4.

Evidence directory:artifacts/qa/harness-readiness-20260907/ (batch184-188, preflights,
install/launch/native188acceptance, main51-integration files, main53-reviewed-candidate,
main53-review-result, operation-audit-main53-final, main52-review-diagnosis,
native188-chat-markdown.json and screenshots, native188-real-narrow-composer.json/png).
This checkpoint supersedes older status/running text below; earlier blocks are history.

# Chat formatting and JavaScript qualification — 2026-09-12

Status: source186 installed; native acceptance is running. Source185 was accepted
with Ready166.927s, no page errors and all resource counts zero before AR48.
AR48 and AR49 both ended blocked with complete cleanup; AR50 is prepared. This continues source183 and preserves the user's
decision to keep the runtime and application portable on E:.

The immediate app defect is H10: completed assistant replies render literal bold
and code markers. The new AR task is limited to `ui/app.js`, `ui/app.css`, an
optional `ui/chat-markdown.js`, and a direct Python regression module that executes
the actual JavaScript. It must preserve literal user text, readable malformed
input, code whitespace and responsive streaming. Raw HTML must stay inert.

Before dispatch, direct inspection found two harness gaps:

- **JAVASCRIPT-QUALIFICATION-RUNTIME-184:** the Linux runtime contained no Node or
  Playwright interpreter. Python-only qualification could not establish JS behavior.
  Added a checksum-pinned Node24.21.0 executable and upstream license, installed
  under `/usr/local/lib/agent-rocko/javascript/v24.21.0`. The archive and both
  extracted files are hash-verified. No npm, Windows executable bridge or additional
  candidate network access is involved. The runtime stays in the portable VHD.
- **UI-REGRESSION-GATE-185:** UI-only changes bypassed the existing executable
  regression floor. JS/MJS/CSS/HTML changes under `src/agent_rocko/ui` now require
  an executable direct `self_build_tests/test_*.py` change. Self-build status exposes
  the JS subprocess recipe. Structural presence still does not prove relevance;
  independent review and native visual verification remain necessary.

The pinned [Node LTS distribution](https://nodejs.org/en/download) is31,890,184bytes;
archive SHA256 `fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6`.
`javascript_test_command()` verifies interpreter/license bytes when used and supplies
`--jitless --max-old-space-size=32`. A preliminary isolated Node invocation failed
under the existing1GiB address-space limit with JIT enabled; the documented V8
JIT-disabled mode succeeded with that same limit. No cgroup or OS limit increased.
Two real host qualification cases then proved JavaScript success and intentional
assertion failure, with inaccessible canonical state, read-only candidate source,
writable private `/tmp`, and complete resource cleanup.

Also fixed **MASTER-BOOTSTRAP-DUPLICATE-184**: `_ensure_master_capsule` read the
graph snapshot twice. The second read already used a verified in-memory cache;
this removes one redundant cached head query, not a full replay. Grant creation
still uses its exact expected revision.185master stage26.806s versus18324.355s:
no measured startup gain. A narrow read-only profile verified1955 graph events
and reconstructed239 capsules: warm SQL0.029s, hash verification0.648s and
instrumented pure replay5.705s. The profile does not explain all cold latency or
justify removing validation. An earlier full private SQLite backup stopped at its
15-second bound; no canonical writes or further full backup followed. Initial native
API requests also timed out and automatically recovered: static JS loaded within
1.28s, while the first orchestrator query took16.302s and product state hit15s.

Validation so far:10 installer integrity/ownership tests;2 actual contained JS
cases;2 master durability/snapshot checks;7 UI/Python regression-gate checks.
All21passed. No passing broad suite was repeated. Source185 install29.798s,
installed verification0; manifest
`43b02ea2967087b9f83bf869085466bf81447ac3aadd3330d9cc9486444dbab4`.

AR48 built candidate `candidate-plan-da0946097bef8e8cd8f8effc878bb239`.
Its baseline reproduced the defect with1test/1failure. Qualification ran89candidate
checks and6host checks; the new JavaScript behavior passed, but the existing import
regression caught the new `/ui/chat-markdown.js` missing from `_UI_ASSET_SPECS`.
The author reached its300-second deadline without final output, so review did not
start. The main recovered the saved receipts and accurately reported the failure.
Completion delivered at609.533s with all four resource counts zero. Final read-only
audit verified138events and48artifacts. No rejected code was integrated.

The supplied task scope allowed a new module but excluded `served_ui.py`. That was
a task-design gap, corrected for AR49; it is not a reason to weaken the import gate
or retry timed-out effects automatically. **CHAT-MARKDOWN-ASSET-48** stays open
until an approved candidate is installed and visually verified.

AR49 (`native-main-chat-format-repair-20260912-49`, request
`chat-0875f7e6-92f1-4e5f-b9fb-0e1196260fac`) reuses the exact four saved AR changes,
supplied from the hash-verified proposal, and permits only the additional static
asset entry. This is an assisted recovery, not proof of autonomous repair.
Codex authors the candidate and Grok xhigh independently reviews it. No external
steering follows dispatch. Next: inspect the resulting evidence, integrate only an
approved exact candidate, and check actual native Chat plus a labeled temporary
renderer sample at two native window sizes. Preserve the draft and restore the UI.
The workflow allows one worker, two candidates, one repair round and1200seconds;
per-task limits stay unchanged. No task list was requested.

Evidence lives in `artifacts/qa/harness-readiness-20260907/`: `batch184/185`,
`javascript184-installer-tests`, Linux preflights184/185, runtime download locks,
`install-preflight185`, `launch185`, and the AR48 request configuration.

Other open work stays recorded in the readiness scorecard: unknown original Python
crash cause, portable startup/read latency, broader unattended coding/repair evidence,
and the remaining four-distro, creative-library and general UI backlog.

AR49 result and direct handoff correction

AR49 created no candidate. The coordinator found the4096-character assignment
limit and directed the author to reviewer-only candidate_file/candidate_diff reads.
It overlooked that every child already receives the full original request as
original_request.content. That14,423-byte request included all saved source changes;
the host preserved and verified it. Grok rejected the missing-tool path as a harness
blocker, and main reported no candidate. The workflow was blocked, delivered557.854s,
all four resource counts zero; final audit151events/50artifacts verified.

TASK-HANDOFF-CONTEXT-49 clarifies the existing coordinator authorization guidance:
reference supplied data in original_request.content instead of copying large bodies
into assignments or requiring unavailable author read tools. No tool permission,
execution limit or archive contract changed. The existing reconstruction/repair test
now carries a root request larger than4096 characters; passed6.825s/no threads.
Source186 includes that guidance plus the corrected cached-query comment, installed
in30.993s with installed verification0; manifest
458644d5494480a5d9fac2c8926ac4b3b39eea5ec97f0c5e793985f98fa6e584.

AR50 is a focused assisted follow-up using the supplied code explicitly and reusing
the idle Codex/Grok capsules where available. Native acceptance and dispatch are
pending at this checkpoint. Cumulative direct qualification184-186:22checks passed.

Additional observed UI finding H10-DELEGATED-CHAT-STATUS-49: while the worker was
active, Chat displayed Ready and Response complete for the main turn. A saved main
reply mentioned queued work, but no current delegated progress appeared alongside it.
Native screenshot native185-ar49-worker-running.png confirms the misleading idle
appearance. This is recorded for the next focused feedback change, separate from
the formatting repair. Historical raw workflow-notification text also remains open.

Tester corrections and clean AR51 attempt

AR50 ended blocked with author OperationalError; completion delivered469.218s and
all resources released. It is not a clean model/harness recovery test. QA Windows
read_text defaults decoded UTF8 artifacts as cp1252, repeatedly corrupting a middle
dot in the supplied exact patch. The author copied that bad input; exact preimage
validation correctly rejected it. A subsequent safe-regex alternation request was
also invalid. Then the tester's live archive SQL audit held a read transaction for
22.420s, overlapping database-is-locked logs and the worker's harness_storage_busy
failure. No new candidate or independent review was produced.

Fixed QA-UTF8-50 with explicit UTF8 reads in the native dispatch and integration
helpers; inputs are rebuilt from the original verified artifact and byte-checked.
Fixed QA-AUDIT-LOCK-50 by adding the owner stream to correlation queries, using the
existing composite index, a1s SQL progress deadline and100ms busy bound, and always
closing the connection. Full audits now follow idle completion. Re-auditing49
retained exactly151event hashes and50artifacts: SQL snapshot4.243ms versus the old
71,397.543ms. This is a QA improvement, not a production startup-speed claim.
Final50audit after idle verified128events/42artifacts.

AR51 reuses the verified original four AR48changes plus AR50's valid asset entry.
Every preimage and added-file hash was checked before the request. No tester writes
to app source. It is still ASSISTED recovery. Main reused the49team, used2tools and
returned in81s; worker completed and independent Grok review is currently running.
Request:chat-9b1108ce-078f-4f3d-a0c4-145a259965f2; workflow
native-main-chat-format-clean-20260912-51. No live SQL audit during this run.
