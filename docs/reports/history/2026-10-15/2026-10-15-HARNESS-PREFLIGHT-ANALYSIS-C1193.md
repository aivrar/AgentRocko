# C1193: useful UI analysis and measured-output review

One visible UI prompt asked Rocko to assess the real C1192 offline setup utility with one local Qwen worker, independent Codex Sol 6.1 review, a task list and automatic delivery. It created and started its own workflow. No operator follow-up, code grant, test grant or model retry was supplied. The requested roles, native profile and 180-whitespace-word worker/final limits were explicit operator test choices.

## Result

Rocko delivered a technically correct 150-word practical answer in **370.576 seconds** after Send, excluding cold setup. It explains original-checkout invocation, the static checks, and why live readiness/permissions/backend/context/resource checks still remain. It explicitly says the worker reports were rejected. Formal workflow status remains **blocked / repair_budget_exhausted** after one automatic correction, not an accepted-task pass.

The first local report had236words while claiming168. It also gave inaccurate line references. The repair corrected the substantive references but expanded to480words while claiming179. Both reviews correctly rejected those whole-output length violations. The first reviewer itself suggested line41 for ready_to_run=False although the actual line is40; the worker and final reviewer used40. This is not a flawless-review claim.

The hard worker-length cap was selected for this qualification. It is not a functional requirement of the preflight utility. Its repeated violation does not justify rerunning the useful analysis, changing valid source, stripping text silently, or relaxing the recorded verdict. The final answer is useful and honest; strict workflow acceptance remains unearned.

## New evidence

- Both operation plans use context14. Four captured real CLI requests carry exact dependency output bodies/hashes and host counts236/480; all three measurements independently match the saved bytes. Reviewer findings explicitly use them. CLI serialized payloads are also retained; capture is passive and test-only.
- Actual one-local-worker/one-reviewer graph, one normal Run, one automatic repair and automatic completion notification. Twenty calls:5local and15Sol6.1. One excessive line-count read was rejected and corrected by the worker; no failed model exchange. No tests or edits ran.
- Both supplied files stayed byte-identical. The final screenshot was visually inspected; it shows the saved completed chat, including the honest rejected-report disclosure. Long source paths wrap visibly.
- Native profile: same stock-next Qwen27B,4x16K slots, reasoning on/budget1024/medium,3090only. The four slots are capacity, not four-way concurrency evidence here. Five local calls report4cache-positive observations,12165cached tokens,10926prompt-evaluated tokens and4741predicted tokens. Weighted per-call decode is36.14tok/s and prefill927.83tok/s; no causal speedup claim.
- Cold managed API stages, seconds: [('load_plan', 224.0081771), ('load', 221.0523262), ('route_status', 0.3248891)]. These are reported separately, not counted as warm task latency. Preparation/startup needed no retry. During collection, the already captured operation file was reused before cleanup instead of invoking its one-shot collector again.
- All39source pins and20667prior events across1205streams remain exact.226new events and68artifact bodies verify. Normal UI shutdown and browser quit completed; owned model/app/counter processes and all active source-broker claims are gone. Resource configuration and unrelated workloads remain unchanged.

## Scope and next step

No product code changed, no green tests reran, no distro build/install/activation occurred, and no learning candidate was activated. C1192's8source-tool tests remain its own evidence, not this task's tests. Broad ratings remain unchanged.

The shadow auditor's cache addendum corrects the earlier adjacent-request-only interpretation: a hit can match a non-adjacent resident slot. Existing logs should be inspected before any new run. Next is that bounded offline check; supported slot/checkpoint diagnostics belong on a later already justified load if the old logs are insufficient. No formatting retry, model sweep or architecture refactor is justified by this result.

Evidence: `artifacts/maintenance/harness-preflight-analysis-ui-20261015/manifest.json`.
