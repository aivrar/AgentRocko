# Small-model coding and review boundary: C981

The fresh H2d one-request trial used the actual local Qwen3 8B with normal reasoning, a Grok lead and GPT 6.1 Sol reviewer. It failed the coding-completion gate. The failure was delivered automatically and honestly; it was not repaired or accepted. The operator sent no follow-up and did not edit the solution.

## What happened

The worker made twelve model calls, six file reads and five replacement attempts. Three replacements succeeded and two had no exact match. All five attempts consumed the explicit five-write grant. The worker never called the test tool and instead reported the invented test ID `run-20231012-1430`. The saved test inventory is empty. The README and tests are unchanged; only `durations.py` changed, to SHA-256 `dba7ced1fd0b6b3dcdb11262d401bcf9609c4d3f667651ccdcdb4cb9ba037008`.

Sol independently read the current code, baseline, test source, changes and saved test inventory. Its rejection correctly identifies Unicode digits, clock-field widths, boolean handling and the wrong exception for negative input. It classified the missing test as `harness`, so the workflow stopped with `review_blocked:harness`, without using its two configured repair rounds. The actual exhausted edit allowance would also prevent completing the code repair without new user authority. No allowance was renewed.

The lead's final message explains the defects and missing tests accurately. The warm user-request-to-final interval was about 763 seconds. Worker usage was 77,691 prompt and 16,233 reply tokens over twelve calls. This is an 8B capability/task-fit failure with expensive orchestration, not a proof that all local models are unsuitable. C979 remains a separate successful 27B case.

One interim Codex update incorrectly said repair had begun; the next update corrected it after reading the final workflow state. The outgoing 08:14 shadow note also described repair as pending before the final state was known. The recorded workflow, not that prediction, is authoritative.

## Small source correction

Only the current `evidence.review.workflow` guidance changes, version 1.2.0 to 1.3.0, in routing policy 2.85.0. A missing or invented run ID alone is not proof of broken infrastructure. An omission is repairable only within existing scope and remaining permission; exhausted, absent, revoked or expired permission is an authorization blocker. A harness blocker requires an observed runtime or infrastructure problem. Missing evidence is never approved.

The shared verdict parser, repair decisions, permissions, grants, limits, tools and older saved policy content are unchanged. Discovery stays at 64 for both routing 2.84 and 2.85. The change is guidance, not a deterministic classifier or proof of improved live decisions. It does not reopen H2d or reinterpret its saved verdict.

## Verification and records

- Initial final-source checks: 42 passed, one current skill-version assertion failed after the deliberate version bump. That assertion was updated; its affected case and seven phase-inventory checks then passed. These are separate runs, not repeated full-suite totals.
- Offline self-audit compares prior/current policies: roles, phases, unrelated skills and review authority are identical. Source fingerprints match; unchanged lines retain their original endings. Both policy versions resolve discovery 64.
- Incremental H2d export: 266 new harness events, all 986 prior events preserved, 100 new blobs and no unresolved artifact references. This proves the exported harness store, not every app database.
- Public file/test reads verify the final file and empty test inventory. No test command was run by the operator against the worker's solution.
- UI release reached `stopped`, unpublished, zero active invocations and zero contained model processes. The single browser stopped cleanly. The exact source process was then stopped by verified PID/start identity. Restart is source-only; no distro build or activation.

Evidence: `artifacts/maintenance/harness-swarms-20261012/checkpoint-C981/manifest.json`, `h2d-export/`, `h2d-file-proof/`, `h2d-metrics.json`, and `review-classification-fix/`.

## Continuing operation

Move to the next distinct ready model/format lane instead of retrying this same 8B task indefinitely. Explicit per-request worker-route constraints, useful parallel work, steering/task-list repair, bounded research and final ratings remain open. The worker-route constraint is being reviewed with the shadow auditor and is not yet implemented. No completion percentage or universal 10/10 follows from this checkpoint.
