# Harness research recovery and resource feedback

C984, 2026-10-12 UTC. The larger [harness operation](2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md) continues. This checkpoint closes the failed S5 continuation and one material diagnostic fix; it does not qualify autonomous research.

## What happened

The earlier Ornith 9B answer was retained and was not regenerated. The operator sent one recovery message after the earlier accidental UI cancellation, then approved one exact direct Sol review call. Grok supplied a shortened draft and source excerpt, rather than the exact complete original answer. That call was refused before provider execution with `resource_not_admitted`. No independent review finished.

The public error said only “Model provider execution failed”. Grok spent more rounds inspecting history, examples, routes and authentication, then began investigating a workflow. The turn reached its 900-second deadline without a final answer. The visible chat correctly says “Task timed out”; there is no fabricated completion or approval.

Saved completed calls: 12 Grok calls, 707,470 prompt tokens, 38,520 completion tokens, 675.23 provider seconds and 37 tool calls. Thirteen calls fetched API examples, two fetched schemas, and twelve accessed execution history. Final timed-out provider work can have unreported token use; these figures cover recorded completed calls only. This is a failed autonomy/efficiency result, not a model-quality judgment about the saved local answer.

## Small source correction

`harness_application_services.py` now reports this exact admission failure as HTTP 429 with code `models.inference.resource_not_admitted` and static explanatory text. It says no provider call started, distinguishes admission from an upstream provider failure, and points delegated work toward managed worker/reviewer workflows rather than repeated direct calls.

No admission limit, resource reservation, approval, tool catalog or routing policy changed. Raw exception text, paths, endpoints and unknown provider codes remain private. Other provider failures retain their existing generic response.

Both normal and streaming service paths were tested through a real occupied resource governor. The refused call never reaches the fake provider, and it never releases the other caller's active lease. A separate check covers private diagnostic text and unknown codes. The final targeted run passes **14 tests** across the new file and two adjacent service files. The corrected new tests fail on the old implementation. The first draft of the test fixture omitted the interactive reserve needed to admit its held request; this was a test setup error, corrected before the meaningful before/after comparison.

## Resource diagnosis and limits

The captured source configuration reserves one foreground chat allocation. Direct CLI inference also requests the `chat` phase. A disposable, no-model replay using that configuration and the exact captured outer Grok request reproduces the refusal: another chat admission fails, whereas a separately admitted worker request fits. This establishes the resource-partition conflict for the captured state. It does not replay live host pressure or provider quotas, and the live detailed rejection reason was not recovered from the selected operation log.

The proper execution path still needs attention: a model-mediated direct inference call should either use a correctly bounded delegated admission path or reliably choose the existing managed workflow. This checkpoint improves the failure explanation; it does not silently reclassify requests or claim to solve that broader boundary. The shadow auditor has the exact question and evidence.

## Evidence and current work

- Packet: `artifacts/maintenance/harness-swarms-20261012/`.
- `s5-continuation-snapshot/` preserves a consistent intermediate export; `s5-continuation-export/` contains the final increment. Together they add 126 events, preserve every earlier event and validate all referenced artifacts.
- `s5-continuation-metrics.json`, `s5resume-terminal.json`, `operator-ui/s5resume-terminal-visible.json`.
- `s5-resource-diagnostic.json`, `s5-admission-replay.json`, `replay_s5_admission.py`.
- `admission-feedback-fix/`: original source, diff, identities and self-audit; `admission-feedback-before.txt` and `admission-feedback-after.txt`.
- `tests/foundation/test_inference_admission_feedback.py`.
- Shadow request: `shadow_auditor/for_shadow_auditor_20261012_095400.md`.

The source app was shut down normally and restarted with the same isolated operation state and the new feedback code. The one visible AR-controlled browser was closed cleanly and reopened. No model was left loaded, no distro was built or activated, and no credentials were copied. NInfer's already prepared optional engine is being installed through the visible UI for the next distinct worker-format trial; no new model weights are needed.

Next: continue the remaining prepared local-model lanes, qualify useful concurrency and task-list steering, and address measured instruction/lookup overhead. The user's one-request completion and steering requirement remains the acceptance standard. A working local answer inside a failed user task is not sufficient.
