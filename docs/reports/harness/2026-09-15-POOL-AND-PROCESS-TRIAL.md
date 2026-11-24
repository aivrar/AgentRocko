# BUUN pool and AR Process-tab trial

Current installed baseline is source404/native197/guardian171/routing2.32.0.
This report supplements the authoritative overall readiness scorecard; it does
not add a readiness rating or claim full donor completion.

## Pool verified

- User explicitly skipped LM Studio Flash. No LM model load was issued.
- Cached Qwen27B Q4_K_M, BUUN b10888.tq-cuda, Turbo4 K/V, RTX3090 only.
- Route `local.pool397-buun`, four slots,65536 total tokens,16384 per slot
  confirmed by runtime properties. Observed18356–18420MiB VRAM (about18GiB),
  with RTX3060 left for the desktop.
- Initial load225.186s including service overhead; runtime model load220.351s,
  mostly reading weights from disk. No runtime download/rebuild.
- Four independent native AR inference requests overlapped, all answers correct,
  peak active4. Observation wall7.041s includes status sampling. This establishes
  concurrency capacity, not full16K saturation or general coding quality.
- Two local Qwen workers later ran concurrently on real workflow tasks. Observed
  GPU utilization85%, CPU resident memory about3GiB, no process swap at that sample.
- The resident route intentionally owns one lease/process when idle. Do not
  confuse expected idle resident counts1/0/1/0 with leaked work.

## AR work and limitations

Trial397: main created its own four-capsule team and workflow. Grok4.6 xhigh
author completed20 read-only tools/four model exchanges but reached its300s
deadline without assessment/proposal/candidate. Audit151 events/59 artifacts.
Dependent checking/review did not run. Blocked result delivered; no replay.

Trial398: Codex author reused the same app scope and produced
`candidate-plan-3de24f8c5bdd0adf92104b4bc276d593`. Changes add task summaries,
native instruction disclosures and bounded retention, with a packaged JS-driven
regression. Qwen correctly invoked qualification: all three gates passed,
94 candidate/6 host tests. Its final response exhausted4096 tokens after the
successful tool call. Actual6064-token prompt plus4096 output stayed below16K.
Completed qualification survives this failure and must not be rerun blindly.

The second Qwen worker was incorrectly assigned by Codex's test setup to
`operation.repository-analysis.worker`, which analyzes supplied material without
tools. No candidate content had been supplied. Qwen honestly reported missing
evidence. This is a test-profile error, not proof of poor tool-review ability.
The main also recovered three identical assignment-page limit input errors itself.
Audit398 verified199 events/68 artifacts. Workflow blocked/delivered; Grok final
review did not run because of the failed handoff dependency.

Native preview398: collapsed task copy drops from7233 to1077 characters and all
four instruction disclosures start closed. Expanded instructions do not wrap:
1102px area with17003px of content. No page errors, no installed source changes.
Candidate is not accepted for installation. The existing model-level/regression
checks did not cover real CSS layout; native inspection caught it.

## Repair399/400 recovery and accepted review403

Workflow `native-main-process-repair-20260915-399`, request
`chat-f7f20058-931b-48a8-b5de-5cd222feabfb`, was issued once in native Chat.
Codex author was asked to carry the exact AR candidate changes and add only scoped
instruction wrapping in app.css. Grok handled qualification and independent
review in separate roles. No further Qwen retry, old candidate requalification,
new runtime load or active-source change was requested during that workflow.

Terminal outcomes and partial actions were preserved. Only reviewed bytes were
admitted after visual checks, as recorded below.
The broader recent/active workflow navigation gap remains A384-03.

Main399 reached its eight-model-step bound after saving but before running. Its
final answer reported this accurately. Codex verified no run existed and used the
native Run control once. Receipt:
process399-operator-run.json. This is operator-assisted, not unattended success.
The observer now recognizes a completed main with an unrun saved workflow.

399 ended blocked/delivered at467.178s observation. Audit133 events/49 artifacts:
the tester asked the author to use reviewer-only review_provenance. Lookup failed
recoverably; the author continued reading and honestly reported missing proposal
bytes. Its final prose then failed strict candidate_id validation, causing the
generic ValueError. There was no new candidate or check execution. This was a
test-input error plus weak failure classification, not a model or GPU crash.

400 supplied the hash-verified exact saved proposal as evidence and reused existing
Codex author/Grok checker/reviewer. Request chat-be88b50b-c0f9-4988-b0e1-824fd6a3a88a.
No provenance authority expansion, model reload or old workflow replay. Codex's
direct harness diagnostic fix distinguishes malformed candidate output while
preserving strict validation/privacy/no retry. Source401 qualification was separate;
installation waited until review403 finished against396. Focused401/402 passed32 cases;
401 caught an obsolete discovery22 test assertion, corrected to installed24 in402.
No authority change. Actual staged preparation/validation/review and rejection
passed; no leftover test threads.

400 main created/dispatched in6 tools/103s with no operator Run. Author prepared
candidate-plan-6e13d15be9c7c35ed9d5a739c5e6cb47 with exact preserved JS/regression
and8 scoped CSS lines. Grok qualification passed94 candidate/6 host tests. Independent
Grok review timed out300s after9 successful reads; no verdict recorded. Audit207
events/72 artifacts. Workflow blocked/delivered743.736s with resident counts1/0/1/0.
The initial visual helper bound Playwright's Request into the response bytes;
fixed callback signature. That QA-only error did not change app source or model
work. Corrected visual preview passed1441/920px with exact wrapping and no overflow
or page errors; screenshots inspected. No model/check replay.

403 requested only saved-candidate review, reusing Codex evidence worker and
independent media393-codex-reviewer. Request chat-e7067b33-3baa-4fa7-b63c-fb990d64974f;
zero new candidates and only this exact candidate authorized for review. Keep
source396/model load fixed during review. It finished accepted/delivered216.638s;
audit123 events/41 artifacts. Main created/ran in2 tools, evidence worker read once,
independent Codex inspected summary/three diffs/context/all four provenance documents
and recorded approval plus workflow verdict. No check or candidate replay.
This is recovery assistance, not unattended success.

## Installation404

The exact three AR-authored app files were admitted after real review and native
preview, with no Codex app-code rewrite. Source404 adds the separately tested
Codex handoff-error classification and corrected profile regression. Exact AR94/6
and harness32 results were reused through verified file hashes. Bundle preparation
took0.706s; no repeated suite/model trial. Normal install33.494s verified1,190
installed source and35 native files. Native restart passed (Ready100.765s,
total125.759s), no page errors and all-zero resources. Served CSS/JS hashes match
the reviewed candidate and installed task disclosure/wrapping passed. The same
four-slot BUUN configuration was restored in223.558s; no further model trial.

The release helper expected action=release instead of the real route_release,
so its response wait expired after the actual successful release. Read-only recovery
verified the visible saved release receipt, exact stopped route/configuration and
all-zero resources. No second release was sent. This was a QA observer mismatch;
the owned process stopped normally. Helper corrected. Pool was temporarily unloaded
only for this normal installation/restart and was restored unchanged.

## Final checkpoint

Superseded by411: seedocs/reports/harness/2026-09-15-SLEEP-RESUME-HARNESS-REPAIR.md and
docs/reports/ui/2026-09-15-PROCESS-NAVIGATION-SELF-BUILD.md. The404 health snapshot below expired
during later sleep. AR409 subsequently completed navigation work; Codex corrected
its focus defect, and source411 is installed. Do not replay the older operations.

Source404 is installed and native accepted. BUUN pool397-buun generation2 is
published and healthy, capacity4/available4, actual16,384 tokens per slot,65,536
shared context. Exact original configuration/plan/model/runtime identities match.
RTX3090 uses18,356MiB of24,576MiB; RTX3060 uses2,780MiB of12,288MiB for the desktop
at the final sample. Resident resource counts1/0/1/0, no active model requests or
pending cleanup. App is open on Models > Loaded with this route selected.
Final receipt/screenshot: native404-pool-ready.json/png. No LM Studio load or
extra fork was used. Do not reload/retest merely to resume this checkpoint.

Closed: AR-authored task disclosure/readability/wrapping, direct Codex candidate
handoff diagnostic classification, stale profile regression. Remaining: recent/
active workflow navigation and technical copy, bounded main planning/dispatch
continuation, Grok author/reviewer efficiency, local Qwen final-output role fit,
and the deferred LM Studio parallel-load path. Four short concurrent requests
and the actual mixed workflow do not establish full-context saturation or general
unattended coding reliability. Preserve the original failures and successful work.

A no-effect check of Threads input retention passed across batch, offload, cache
and template edits (all retained4). The actual pool397 reviewed launch used Auto
threads and a4000-millicore reservation. Do not infer a confirmed product defect
from the initial fast QA form-fill discrepancy; no model reload was needed.

Evidence lives in `artifacts/qa/harness-readiness-20260907`: pool397 load/parallel
receipts and screenshots, autonomy397/398 analyses, candidate398 export/diff,
native398-candidate-preview.json, and the three workflow configurations/observers.
