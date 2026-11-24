# C214-C216: configured local call deadline — Claude audit checkpoint

2026-09-29. Core AR harness, source only. No app build, native compilation, installation, activation, dependency installation or model download. No change to installed/user settings. One bounded live workflow, with no model retry. The batch is stopped for audit.

**Result:** managed LM Studio now honors the existing saved/launch model-call timeout. A configured 240-second limit let the actual second call complete in **132.09 seconds**, past its previous 120-second cutoff. The SDK measured **7,196 prompt tokens** and the inference server reported **7,193 for that same turn**. These two mechanisms are now qualified together for this case.

**Still open:** Qwen consumed its entire **8,192 completion-token allowance** without an answer (`finish_reason: length`). AR correctly classified `output_budget_exhausted` and kept the workflow blocked. No reviewer ran. Do not describe the task as completed, the answer as correct, or Grok review quality as proven.

## Canonical references and rules

- [Canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [execution ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness-only research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md). Active item B09-03 remains open; C214-C216 are the new receipts.
- Research: [entry point](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [report index](side_auditor/README.md). Retain the existing backlog; do not invent a second scorecard.
- [Previous source handoff](2026-09-29-HARNESS-C205-C213-CLAUDE-HANDOFF.md) and [accepted independent audit](2026-09-29-CLAUDE-HARNESS-C205-C213-AUDIT.md).
- Evidence root: `artifacts/maintenance/harness-local-call-timeout-20260929/`. All relative evidence names below use this root.
- [Source identities](artifacts/maintenance/harness-local-call-timeout-20260929/source-identities.json), [diff](artifacts/maintenance/harness-local-call-timeout-20260929/source.diff), [live qualification](artifacts/maintenance/harness-local-call-timeout-20260929/run216/qualification.json), [cleanup](artifacts/maintenance/harness-local-call-timeout-20260929/final-host-cleanup.json), [evidence manifest](artifacts/maintenance/harness-local-call-timeout-20260929/evidence-manifest.json).

Implement the harness directly, not through AR self-modification. Make the smallest complete change; keep authority, replay and portability intact. Use necessary targeted tests and full execution-path coverage for configuration/capability propagation. Avoid speculative refactors, unrelated features, repeated successful tests, blanket timeout increases and blind model retries. Larger coherent batches are preferred over audits of individual lines. Builds/installations remain separately permission-gated. Installation/creatives/native delivery remain parked. Preserve user Omni and 3060 workloads. No subagents were used.

## What changed and why

The saved `model_timeout_seconds` setting already reached fixed coding/review adapters through `AR_HARNESS_MODEL_TIMEOUT_SECONDS`. Managed LM Studio construction ignored it and always inherited the adapter's 120-second default. The UI also incorrectly described this setting as the limit for all model/tool steps in a task; mediated tasks have a separate existing 300-second bound.

| File | Change |
|---|---|
| `src/agent_rocko/lm_studio_lifecycle.py` | Validated startup request-timeout value and `from_environment` composition. Snapshot once into the owner and use it as the default for its adapters. Validation occurs before files/ownership/SDK work. |
| `src/agent_rocko/cli.py` | Normal app startup now calls that factory; optional-LM configuration failure help includes the timeout setting. |
| `src/agent_rocko/harness_settings.py` | Validation message says “Model call timeout” instead of “Model task timeout”; no settings fields, bounds or storage format changed. |
| `src/agent_rocko/ui/endpoint-settings.js` | Corrected the control's label and scope: per-call default, managed LM Studio included, separate API-pool limits and shorter enclosing deadlines. No layout change. |
| `tests/foundation/test_lm_studio_call_timeout.py` | Twelve cases covering the actual settings-store → startup environment → owner → production resolver → HTTP control path, validation before effects, and cancellation/deadline cleanup. |

Defaults stay at **120 seconds**. The saved UI setting remains integer 1–3600; explicit launch configuration retains precedence. Existing direct adapter/lifecycle callers can still supply their supported per-executor override. Existing API-pool route settings and CLI-specific limits are unchanged. Editing the environment after an owner/executor is composed does not change an active call; saved startup changes require the normal restart. No dynamic rate estimator or new deadline scheduler was added.

The per-call limit does not enlarge the mediated task or parent workflow deadline. Existing cancellation is checked during HTTP I/O; shorter task/workflow deadlines and user cancellation still close the connection and release the active slot. No permissions, tools, catalogs, model request bytes or dependencies changed.

## Receipts and tests

- **C214:** accepted Claude's clean C205-C213 audit. Rechecked eight final source and 104 evidence fingerprints before changing the ledger. `audit-acceptance.json` pins the report. No test/model reruns for audit intake.
- **C215:** implementation above. `targeted-tests.txt`: **110 passed in 14.21 seconds**, covering the new file plus LM Studio lifecycle, saved harness settings and mediated task budgets. `ui-tests.txt`: **50 existing model-workspace cases passed**. All ran after the final relevant edits; no full suite.
- **C216:** the one live qualification below. No further production changes or tests after C215.

`lint.txt` is clean; Node syntax check passed. `line-ending-verification.json` records zero altered endings on unchanged lines. Existing CRLF and the mixed endings in `cli.py` were retained. `pyproject.toml` is unchanged. Final source hashes were checked before live use and after cleanup. No browser/screenshot check was needed for this text-only settings correction; no installed UI acceptance is claimed.

The integration tests use an owned loopback HTTP peer and SDK stand-ins; they make no model calls. They observe the actual HTTP control limit after saved/default/launch precedence. Four real blocked-I/O cases check call timeout, shorter task deadline, shorter workflow deadline and explicit cancellation through the full managed route, including slot/resource cleanup. Startup parsing accepts the same supported numeric limit; invalid nonnumeric/nonfinite/out-of-range values fail before ownership begins.

Audit clarification retained: the C205-C213 mediator policy is new-run gated, but its final HTTP context guard can use a supported measured count on older requests. This only relaxes a conservative refusal; it does not change the request sent.

## C216 live qualification

Acceptance criteria were saved before inspecting answers in `acceptance-criteria.json`. The prior accepted draft and exact source files are unchanged. The operator selected the existing saved setting in isolated `/tmp/ar-pool186a`, then used the same factory as app startup. Actual user/installed settings were not modified.

| Field | Observed value |
|---|---|
| Workflow / run | `measured-evidence216` / `measured-evidence216-operator` |
| Dispatch | Normal `BoundedWorkflowRuntime.submit`, with durable `workflow.run_requested`; operator-started, not an autonomous lead test |
| Local model | Existing `qwen3.8-27b` Q4_K_S in LM Studio; 16,384 context; 3090 only, 3060 excluded |
| Limits | Explicit local call 240 s; mediated task unchanged 300 s; workflow unchanged 600 s; requested output 8,192 |
| Preflight | Complete production route/public SDK counted both-source fixture without inference |
| Source access | Two real full reads; no tool failures, archive recalls, writes or commands |
| Turn 1 | 3,674 prompt + 528 completion = 4,202 tokens; 11.688 s; two tool calls |
| Turn 2 | SDK count 7,196; server usage 7,193 prompt + 8,192 completion = 15,385; 132.091 s; `length`, empty answer |
| Total | Two inference calls; 19,587 reported tokens; 143.779 provider seconds; 150.812 workflow seconds |
| Outcome | Blocked with `output_budget_exhausted`; no Qwen final result or Grok/Astra review |

For the same measured turn, actual usage plus the existing reserve was **7,193 + 8,192 + 512 = 15,897**, below 16,384. The count slightly overestimated by three tokens. This is agreement for one real model/template/tool transcript, not universal tokenizer certification.

Both complete source results match their original fingerprints:

- `model_route_selection.py`: 6,124 bytes, 124 lines; `0a346f94ccd773c3ac4cec50145fb5246c1397308011949df07ae1d222f74204`.
- `workspace_file_listing.py`: 5,065 bytes, 102 lines; `f99af2d6ab49112e096f2259ac5a14ff6f1184012ab9c6e7bc0948cf9188aee9`.

The worker had no automatic retry or fallback, deliberately, to qualify local completion. The configured independent reviewer fallback was never reached. The same-model retry would not increase an exhausted output allowance. Earlier successful local coding qualifications remain valid; this result only shows failure on this heavier synthesis assignment.

### Evidence and cleanup index

- `originals/`, `source-identities.json`, `source.diff`, `line-ending-verification.json`: exact source changes and byte identities.
- `audit-acceptance.json`: accepted audit/report and prior evidence checks.
- `targeted-tests.txt`, `ui-tests.txt`, `lint.txt`: final source verification.
- `run216/result.json`, `run216/all-events.json`, `run216/operation-log.json`: normal workflow/ownership/deadline events and immutable receipts.
- `run216/verified-turns.json`, `run216/verified-tool-results.json`, `run216/output-verification.json`: hash-checked actual model responses, complete source reads, prior accepted output and absence of final worker/reviewer output.
- `run216/qualification.json`: same-stream/same-turn count comparison and reported usage; `canonical-observations.json` provides additional summaries.
- `live216.py`, `live216-console.txt`: saved one-run setup/result. `export_run.py`, `summarize_run.py`, `verify_saved_outputs.py` only read the saved evidence. No changed test prompt, model/context expansion or second live attempt was used.
- `edit_source.py`, `record_source.py`, `close_checkpoint.py` are one-time mutation/evidence scripts. **Do not rerun** them against current source or ledger.
- `final-host-cleanup.json`: nine prior workflow journals and source/copy bytes unchanged; zero workspace commands, active resources, active activities or credential copies; owned model unloaded and runtime stopped. AR test WSL is stopped; only Omni remained running. 3090 was released and the user 3060 workload preserved. Guardian never started.
- `/tmp/ar-pool186a` is retained inside stopped AR WSL with a test-only saved 240-second setting. Do not mistake it for installed user state or automatically resume its blocked workflows.

## Audit focus and next step

Review settings propagation through actual app composition and the managed route; explicit launch precedence; default/backward compatibility; earlier cancellation/ownership safety; and truthful classification of the live result. All relevant tests cover final source bytes, so no blanket rerun or model load is needed just to audit.

The observed timeout/count questions are resolved for this path. Next use existing workflow controls to give Qwen a smaller, concrete assignment (for example, one source and its three cases) or deliberately authorize a capable, independently reviewed fallback. Do not keep raising time/output limits or invent generic recovery machinery to force this one model to finish. Preserve the failed record and the prior accepted work. Full local answer quality and Grok evidence-grounded review are still unqualified for this assignment. CLI compatibility/model discovery and other retained harness gaps stay separate; no unrelated installation or creative work.
