# Grok roles and creative activation checkpoint

September 6, 2026. This pass follows the [readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
and [current acceptance plan](../../../CURRENT-ACCEPTANCE-PLAN.md). All four ports remain
incomplete. **No creative installation count changed in this pass.** The baseline
remains 34 of 35 creative offers blocked live; the existing SoundFont is the one
installed creative offer. Candidate package installation is not live acceptance.

## Installed backend change

AR's native Codex child `role_builder_20260906` authored optional fixed model-route
selection for newly created children. The API and typed orchestrator tool accept
omission/null (existing behavior), `model-route:worker`, or `model-route:reviewer`.
These references follow the configured profile; they are not pinned model names.
In the normal codex-grok profile, a child may therefore use Grok while main Rocko
continues using Codex. Parent authority and independent-review constraints remain.
Invalid or unavailable explicit routes reject before creation. Validation neither
executes a model nor probes or loads the local model fleet.

External QA applied the exact AR replies with hashes and before-file receipts.
This was **external bootstrap, not autonomous portable promotion**. The final
backend checks passed: 58 creation/resolution tests, 13 existing route/authority
tests, and lint. The installed fixed behavior evaluator separately passed 6 host
and 28 contained candidate checks with clean resource cleanup. That evaluator
does not qualify GPU, model output quality, UI or portable promotion.

Installed workspace/copied/installed SHA-256 values agree:

| Module | SHA-256 |
| --- | --- |
| `orchestrator_application_services.py` | `6576c243686f1d7172b3ec4f8aa73259894696fe69fb8e7cb4d5e4d3bea015cf` |
| `mediated_orchestrator_tools.py` | `6315fc55a826b87bc40640309e4e671f23c1785db9e128826b343170d147beb1` |

Codex's independent supplied-source audit accepted this change. Grok's independent
source review reached its 300-second deadline without a verdict. The timeout is
retained as a failed review; it was not converted into approval or rerun to obtain
a favorable result. Installation rests on source audit and tests, not Grok approval.

## Actual Grok observations

| Trial | Outcome and limits |
| --- | --- |
| Creative activation diagnosis review | Grok approved the supplied diagnosis with exact worker artifact citation; about 149 seconds for its review, 209.333 seconds for the Codex/Grok operation. No installation or execution qualification. |
| Fixed-route source review | Codex audit accepted; Grok timed out at 300 seconds. Whole operation 318.655 seconds. No Grok verdict. |
| New Grok child: creative diagnosis and planning | Completed in 144.450 seconds with two actual AR tools. Both canonical result artifacts and model outputs verified. One material planning error identified below. |
| Manual route UI authoring by Grok | No usable source reply. External QA client read timed out at 331.084s; work continued until explicit AR cancellation at about 409s. Six completed model rounds, 24 repository reads, seven tool failures. This was a task overrun, not a 300s individual model-call timeout. |

The child `grok_creative_planner_20260906` uses the reviewer-configured executor
while performing ordinary chat/diagnostic work. The main capsule was unchanged
across child creation. Actual native argv recorded Grok 4.6 with `xhigh` reasoning,
read-only sandbox and plan permissions. No CLI update or default-model change occurred.

The child called `application.components.review_installation` for `tts.whisper`
and `application.components.verify_package` for `vme.audio.soundfont`. Both succeeded;
the SoundFont verification reported three verified files. The tool calls were
retained in the canonical workload even though the final model round's own
`tool_calls` array was empty. This distinction matters when auditing native CLI tools.

Grok correctly identified five missing pack-lock classifications and the distinction
between shared runtime and managed content. Its installation plan nevertheless
recommended changing `confirm_expensive` to true while retaining the digest from
the false-confirmation review. That is stale: perform a fresh review after confirmation
or prerequisite changes and use the resulting exact reference. The existing
authority rejects stale reviews. No effect was attempted. This error was fed back
to the child, and the plan is not accepted as unattended installation guidance.

One read during actual Grok activity returned in 1.180 seconds. The broker showed
one active chat lease, one process, one activity and zero cleanup-required entries,
owned by this child. This is evidence of responsiveness during one task, not a
high-concurrency or saturation benchmark.

The UI-author trial exposed a task-budget gap: 300-second individual model-call
limits do not bound a tool-driven chat end to end, and loss of the waiting client
does not cancel the durable task. The 330-second waiting limit was explicitly set
by the external QA helper; normal ConversationClient uses 15 minutes. This is not
a reproduction of a 331-second timeout in the normal Chat UI. Grok performed repository reads despite the
supplied-source/no-tools task instruction. Selected native routing skills also
include repository inspection, so task/skill fit needs examination rather than
attributing all behavior to model quality alone. Its 12 searches, five manifests
and seven range reads included five oversized root-search failures and two missing
`/usr/local/share/agent-rocko/source/tests` failures. No write or install tool ran.

AR's normal cancel action was accepted and the canonical model failure recorded
`cancelled`. Broker revision 706 subsequently showed zero active leases, processes,
activities and cleanup requirements; the read completed in 0.620s. The manual UI
control was reassigned to the native Codex author with a distinct request, not an
automatic replay of an uncertain operation. H07/H08 in the acceptance plan track
whole-task budgets and source/test-context fit.

Use Grok for bounded diagnostics, source proposals and independent review where
measured completion supports it. Its current mix of successful work, deadline
failures and a stale-reference planning error does not justify making it the sole
unattended authority. Failed reviews and rejected suggestions remain in the record.

## Creative activation delivery remains open

The initial Codex/Grok diagnosis correctly found the Python-only replacement
planner's first blocker: `tts.core` is built-in. Its next checks also reject native
shared groups and require every component to own one exclusive Python package
root. The full catalog adds a further distinction the supplied first context did
not cover: Whisper's qualified `20250625+base` target is the managed Base checkpoint,
while `openai-whisper==20250625` belongs to shared `python.speech-transcription`.
Simply allowing built-ins will not make this workflow installable.

The pack reviewer separately seeks pack locks for graph-owned Python dependencies
and native `system.media-core`, producing `pack.lock_missing`. A missing pack lock
does not alone establish either absent runtime or required rebuilding. Next work
must compose existing graph Python proof, bundled-source proof, native media proof
and managed-content locks across review/digest/build-request/activation/reconciliation
contracts. Preserve dependency checks; do not copy candidate venvs into the product,
mutate live Python, or infer installed state from imports. All libraries, selected
model outputs, native browser and video/UI acceptance remain in the current plan.

## Native restart and UI

AR's native Codex role completed the manual UI route control after requesting
one missing module path rather than guessing it. UI author requests
`codex-ui-route-author-20260906-01/02` took 39.657s (context request) and 117.216s
(source and tests). Four small production edits add optional client validation
and a labelled select in Team > Add an agent: Automatic, Configured worker,
Configured reviewer. Automatic preserves the previous payload. Changing the
selection invalidates the locally reviewed request; unrelated actions still
reject the new field. No model names are hardcoded and no extra permission is granted.

The new regressions first reproduced four failures with one pass, then all five
passed after the exact AR edits. Together with the existing governance suites,
**16 UI tests pass**, and both JavaScript syntax checks pass. The separate final
contained behavior evaluation also passed 6 host/28 candidate checks with cleanup.
These UI edits were externally applied AR replies, not Grok-authored changes or
autonomous promotion. Native installed control verification is recorded below.

| UI module | SHA-256 |
| --- | --- |
| `governance-client.js` | `da9a2939d00ebd943df4e8a6ad2a230c7cb046ac28a6d0a8dead2d320172caa9` |
| `governance-workspaces.js` | `70f301dd58c6448e853d51e7a86d95ff86824d8945a7fac4e17a91c33033dd91` |

First installation restart used normal `codex-grok`, PID 23928, started
`2026-09-06T21:00:19.0272461Z`. Source hashes matched all three locations. The native
Video Editor was restored to `#/projects/video`, dark theme, CSS 1441 by 901,
no horizontal document overflow, no open dialogs, current project revision zero.
Screenshot was inspected. Large headers/preview still place the timeline low in
the viewport; composited preview and other previously recorded video gaps remain.

Static UI observed at 111.785 seconds, Welcome Settings ready at 152.049 seconds,
restored Video ready at 156.247 seconds. A real Settings timeout/reconnecting state
recovered automatically. The monitor attached 24.015 seconds after launch, so that
CDP figure is an observation bound, not its exact availability time. Startup is
still slow; these observations are not a performance acceptance pass.

Final normal process is **PID 22080**, started **2026-09-06T21:20:03.1925221Z**.
All four changed production modules and the unchanged `app.js` match workspace,
copied source and installed package (`installed-route-final-hashes.json`). Final
startup observed static UI at 115.459s, automatic Settings recovery at 153.186s,
and restored Video at 157.031s, including 3.373s navigation. No startup speed claim.

The real native Team form passed all three option reviews and change-after-review
invalidation. One actual manual create saved `manual_route_20260906` with the
reviewer route, zero capabilities, zero descendant capacity and no model execution.
The main capsule remained byte-for-byte equal. Native screenshots were inspected;
the route select fits the existing form. Existing large controls, technical ID
fields and long JSON review still need the broader planned UI simplification.
The first external selector used a deliberately hidden duplicate H3; correcting
the QA locator to include hidden headings allowed the real form check. No product
repair or user action was needed for that QA selector mistake.

The final app is at `#/projects/video`, dark, CSS 1441x901, no horizontal document
overflow and no dialogs. Broker **revision 714** reports **zero active leases,
processes, activities and cleanup requirements**; final read 0.651s. Current project
remains revision zero. No work is left running by this pass.

## Evidence and continuation

All new evidence is in [the QA directory](../../../artifacts/qa/grok-creative-activation-20260906).
Key records: `installed-route-hashes.json`, `route-final-tests.txt`,
`existing-route-tests.txt`, `behavioral-gate.json`, both native review event files,
`grok-child-created.json`, `grok-child-verified-tools.json`, native argv observations,
and `route-install/launch-ready.json` plus `video-ready.png`.
Final UI evidence: `ui-route-after-tests.txt`, `behavioral-gate-final.json`,
`native-route-control.json`, its reviewed/restored screenshots,
`ui-route-install/launch-ready.json`, and `final-resources.json`.

Completed identities must not be replayed: `creative-activation-diagnosis-20260906-01`,
`fixed-route-author-20260906-01/02`, `fixed-route-test-correction-20260906-01`,
`fixed-route-principal-correction-20260906-01`, `fixed-route-source-review-20260906-01`,
and `grok-child-creative-plan-20260906-01`. The first UI task
`grok-ui-route-author-20260906-01` was rejected before mailbox enqueue because the
external QA prompt exceeded the 32 KiB message bound; no Grok call occurred.
The smaller new request `grok-ui-route-author-20260906-02` is a distinct authoring
trial. Do not count the external oversized request as a model failure.
Do not replay that cancelled trial or the two completed `codex-ui-route-author`
requests. The manual child creation is also already complete.

Next work: bound whole-task/model-tool loops and expose the correct source/test
context for AR self-repair, then continue the mixed runtime/content activation
delivery and library-by-library/manual/conversational acceptance. Keep C01–C05
as the creative delivery track; do not let a route control or source-only review
close any library or donor port. See the acceptance plan for all remaining UI,
video, browser, performance, archive, update and unattended-promotion outcomes.

The initial generated backend tests needed fixture corrections: avoid reindexing
the whole source per case; inject malformed dependencies only after valid harness
construction; use a chat-eligible child kind; and use `capsule/left` for the actual
capsule principal rather than user transport `left`. All corrections came from AR.
The interrupted first test process and before/after failures are retained. These
are part of the self-repair record, not evidence that the first draft was flawless.
