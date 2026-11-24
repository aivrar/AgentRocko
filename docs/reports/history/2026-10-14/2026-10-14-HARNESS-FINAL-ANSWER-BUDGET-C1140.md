# C1140: budget the actual answer-only request

New API runs stop reserving schemas on their last, already tool-forbidden turn. Previously AR sized/projected the context and checked the tool catalog with schemas, then removed every tool before sending. That needlessly reduced room for evidence or the answer.

One production file changed, mediated_model_tools.py. New saved final_answer_context1 gates the behavior; old absent-flag runs keep the previous path. This applies only to the saved last turn, not earlier work rounds or native CLI ownership. Budgeting and every normal/fallback projection check use the actual tool-free encoded request, including host instructions, exact history, caller answer ceiling, context and HTTP byte limits. Catalog authority is still checked, but zero tools/bindings are supplied. No extra turn, retry, effect, capability or permission is added. Current context/tool catalog and routing versions stay unchanged.

## Evidence and self-audit

- Before change two new regressions failed and two malformed-marker cases passed. The old final request had zero wire tools but reserved1560 schema bytes in the fixture; its reply allowance matched legacy.
- Final verified run:37passed across the new budget tests, existing final-tool boundary/history, fresh/recent allocation and workspace-window tests. These prove more answer headroom with identical four exact file contents, real encoded16K bounds, no final tools/effects, old absent-flag behavior, and crash/restart with no repeated model/tool execution.
- An initial guarded patch aborted before writing because both normal and fallback catalog checks matched one anchor. The following automatically queued run still tested old source (2failed/35passed); its misleadingly named final-tests.txt is retained as old-source evidence. verified-tests.txt is the actual final-code run. Do not combine the overlapping counts.
- All unchanged lines retain their original bytes/endings. The diff was checked against C1139's recorded source. No other source, schema, dependency, grant or model/runtime setting changed. C1139's old47 projection proofs remain applicable: projection code did not change in C1140; the new final-turn budget is separately recorded by run policy.

No live speed/completion claim yet. No app, model or browser launched in this slice. Test temporary state was placed under the Windows Temp folder; exact before/old-source/final paths are recorded in test-temporary-state.json. No test-folder deletion attempted here. The broader harness objective remains active.

A fresh host observation now shows48,847,007,744 free physical bytes; the earlier singleGPU admission refusal remains true for its original time and unchanged. Any next run must pass AR's own fresh admission. It will use current source pins, one bounded UI request, no relaxed reservation and no repeated baseline. Follow with relevant completion qualification if admitted; avoid claiming a controlled comparison across changing host/source conditions.

Evidence: artifacts/maintenance/harness-final-answer-budget-20261014/manifest.json. The new tests remain meaningful regressions, not another successful-model rerun.
