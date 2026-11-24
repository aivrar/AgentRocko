# C217-C218: smaller local assignment — audit checkpoint

2026-09-29. Core harness only. **No production-code changes, app build, installation, activation, downloads or native compilation.** No installed settings changed. The one live workflow is finished and its owned processes/resources are cleaned up. Claude's evidence audit is next; the next development slice follows that audit.

Qwen completed a smaller, concrete source-inspection assignment at 16K context. Grok independently read the source and correctly approved its three observations. This is a qualified small-task success, not proof that the lead can choose those task boundaries itself or that Grok reliably rejects wrong work.

## References and working rules

- [Canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [execution ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md). B09-03 remains open; C217-C218 are the new receipts.
- Harness research: [entry point](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [index](side_auditor/README.md). Retain the existing backlog.
- [Accepted C214-C216 audit](2026-09-29-CLAUDE-HARNESS-C214-C216-AUDIT.md), [previous source handoff](2026-09-29-HARNESS-C214-C216-CLAUDE-HANDOFF.md).
- Evidence root: `artifacts/maintenance/harness-small-assignment-20260929/`. Paths below are relative to it.
- [Qualification](artifacts/maintenance/harness-small-assignment-20260929/run218/qualification.json), [worker answer](artifacts/maintenance/harness-small-assignment-20260929/run218/output-selector-observations.txt), [Grok verdict](artifacts/maintenance/harness-small-assignment-20260929/run218/review-1.json), [cleanup](artifacts/maintenance/harness-small-assignment-20260929/final-host-cleanup.json), [manifest](artifacts/maintenance/harness-small-assignment-20260929/evidence-manifest.json).

Implement harness repairs directly, not through AR self-modification. Make the smallest complete change; preserve permissions, replay, resource ownership and portability. Use necessary targeted tests, avoid repeated successful tests/model work and speculative refactors. Larger coherent slices are preferred, without adding unrelated work to reach a file count. Builds/installations remain separately permission-gated. Installation, creatives and native delivery are parked. Preserve user Omni and 3060 workloads. No subagents were used.

## Audit intake and scope

C217 accepted Claude's clean C214-C216 audit after verifying all 40 prior evidence entries and 12 combined source/test identities. The prior timeout/counting fixes remain unchanged. An existing saved model-call timeout also applies to managed LM Studio after restart, as the audit correctly notes. This run used the existing isolated test setting; actual installed/user settings were not read or edited.

C218 changed only the assignment and its explicit worker fallback configuration. The previous larger synthesis failed despite accurate prompt counting and adequate call duration. Rather than increase limits again, the operator asked for three specific observations from one source file, no old draft or second source. The criteria and a four-case offline source oracle were saved before inference and were not supplied as answers to either model.

No product test suite was rerun because no product source changed. The offline oracle exercised the actual pure route selector with four metadata fixtures; it made no model calls, performed no workspace commands and reserved no resources.

## The one live run

| Field | Observed value |
|---|---|
| Workflow / request | `measured-evidence218` / `measured-evidence218-operator` |
| Start | Normal durable runtime `submit`, with saved run-request event; operator-sized and dispatched |
| Worker | LM Studio Qwen3.8-27B Q4_K_S, existing model; 16,384 context, 3090 only |
| Recovery | Astra worker backup explicitly preapproved; preview compatible with Grok reviewer; no identical retry; backup unused |
| Reviewer | Grok 4.6, high reasoning; read-only independent review, no reviewer backup |
| Limits | Local call 240 s, mediated task 300 s, workflow 600 s; worker reply ceiling 8,192 unchanged |
| Qwen | Four provider calls, 18,437 reported total tokens, 70.784 provider seconds |
| Grok | Two provider calls, 55,745 reported total tokens, 110.298 provider seconds |
| Overall | 187.001 workflow seconds; six calls; 74,182 provider-reported total tokens |
| Outcome | Accepted; saved correct worker output and justified independent approval |

Token totals are the providers' reported totals, not dollar costs. The Grok review took more time and reported more tokens than the local worker; one successful run does not establish optimal review cost.

Qwen listed the copy once, requested 250 lines, received the documented 1–200-line limit, then corrected its request to 200. That returned the complete 124-line source. No operator intervened. The rejected request is recorded as `handler_failed` through the generic tool; do not report a tool-error-free run. Qwen's final call used 5,404 prompt and 3,657 completion tokens, ended normally and produced an 841-byte answer.

Grok made one complete source read, then issued its approved verdict bound to the exact worker output hash. Both full reads match the same 6,124-byte source:

`src/agent_rocko/model_route_selection.py`

SHA-256: `0a346f94ccd773c3ac4cec50145fb5246c1397308011949df07ae1d222f74204`.

## Independent quality check

Codex compared all three claims and Grok's rationale against the source, predeclared criteria and offline oracle:

1. Otherwise eligible route with no status is ineligible with `availability_unknown`. A present, published, positive-capacity status with null health remains eligible; missing status and unknown health are different cases (lines 95–110).
2. Owned local routes use status `request_context_tokens`, not catalog context. An 8,192-token request limit fails a 16,384 minimum with `context_too_small` (lines 85–94).
3. The selector reads `available_capacity`, not `available_slots`. Missing capacity yields `capacity_unknown` even when publication and health are true (lines 100–110).

All are correct. The worker made no unsupported filtering or execution claims. Grok's review explains the actual branches instead of merely approving the answer's format. The worker output hash is `cf222c4d2a39e8855620decbf5765674c3d196fca08945356034d98057e1c677`; the review cites that exact hash.

The immutable live driver's `semantic_quality` remains `pending_independent_saved_evidence_read`, which was true when it finished. The later `run218/qualification.json` records the completed independent check; no raw run record was rewritten.

## Evidence and cleanup

- `audit-acceptance.json`: prior audit/report and fingerprint verification.
- `source-identities.json`: inherited final identities, not new changes. All 12 source/test files and `pyproject.toml` stayed unchanged.
- `acceptance-criteria.json`, `source-oracle.json`: criteria, exact prompts and offline behavior oracle saved before inference.
- `run218/result.json`: operator preview, roles, normal submission, workflow result and cleanup stages.
- `run218/all-events.json`, `operation-log.json`: saved events; the aggregate includes earlier retained state, so scope claims to C218's workflow/operation.
- `run218/verified-turns.json`, `verified-tool-results.json`, `output-verification.json`: hash-checked responses, full source reads, output/review binding.
- `run218/output-selector-observations.txt`, `review-1.json`, `qualification.json`: final evidence and the independent quality assessment.
- `live218.py`, `live218-console.txt`: one live setup/run, no repeat. `export_run.py`, `summarize_run.py`, `verify_saved_outputs.py` read saved evidence only.
- `prepare.py` and `close_checkpoint.py` are one-time mutation/recording scripts; **do not rerun**.
- `final-host-cleanup.json`: ten older workflows and source/copy bytes unchanged; zero workspace test runs, active resources, active activities or copied credentials. Owned model and bridge/runtime stopped. AR test WSL stopped; Omni remains running. LM Studio has no loaded instances; 3090 at 6 MiB / 0% utilization, user 3060 workload preserved. Guardian never started.
- `evidence-manifest.json`: final artifact/document hashes. `/tmp/ar-pool186a` remains saved inside stopped AR WSL; do not automatically resume its older blocked workflows.

No UI code changed and no installed UI acceptance is claimed. No tests/commands or edits were delegated to the models.

One recording-helper mistake occurred after all live work and cleanup: the checkpoint writer used the printed summary label `complete_reads` instead of the export's `complete_file_reads` field. It stopped before changing the ledger. Only that helper was corrected and the offline closure repeated; no models or workflows were rerun. This was not an AR failure.

## Audit focus and next step

The useful audit here is offline evidence review: correct task/source/answer correspondence, truly independent review and its output binding, unused fallback honestly described, normal run request, source preservation and cleanup. Existing production tests already cover unchanged source; no broad rerun or model load is needed for this audit.

**Next: Claude audit first, then a focused lead-owned workflow qualification.** Let the lead choose useful bounded assignments and independent recovery using the existing tool/context/recovery previews. Give a real objective without dictating every call or supplying the expected conclusions. Preserve accepted work and record operator assistance explicitly.

C218 proves neither autonomous task sizing/dispatch nor fallback execution, Grok rejection of deliberately defective work, general coding reliability or installed acceptance. Earlier local coding qualifications remain valid; the larger C216 synthesis failure also remains valid. CLI compatibility/model discovery is retained separately. No blanket timeout increase, new scheduler or unrelated portability/installation work is justified by this result.
