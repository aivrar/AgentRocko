# Local coding follow-through: accepted, with measured limits

C1097 is one accepted autonomous coding task on final C1096 source. A single visible UI request asked Rocko to finish two label-organizer helpers using local workers, run the supplied checks and obtain independent review. No operator repair, follow-up, implementation, model retry or task-budget increase followed Send.

## What actually happened

The operator supplied the isolated workspace, two stub interfaces, README, ten frozen tests, available routes and a six-write/three-test grant. Sol 6.1 low chose two parallel Qwen3.8-27B workers, one dependent integration assignment and an independent Sol 6.1 low reviewer. The lead supplied detailed contracts, file locations and exact grants, but no implementation bodies. Qwen made two writes and one integration test; all ten tests passed. No repair was needed. The reviewer read the complete current files, baseline and tests, and checked the matching source identity before approval. It correctly flagged a worker's erroneous illustrative Unicode example without confusing it with a code defect.

The workflow accepted and delivered automatically. The visible UI shows reviewed work and the completed final chat. Both untouched fixture files retain their frozen hashes; only labels.py and recent.py changed in the managed copy. Exact final files are in this packet's deliverable directory. Neither AR production code nor the source fixture was edited by the model.

## Timing and cost

- Run requested at 131.076 seconds; final answer at 481.831 seconds (8m02s).
- 21 planning tool calls; 50 total tool calls; 26 model calls.
- 14 local calls: 125,208 reported input tokens, 2,977 output tokens and 356.809 summed call-seconds. The two implementation lanes overlap for 118.358 seconds at the provider-call boundary.
- 12 Codex calls: 385,216 reported input tokens, 4,900 output tokens and 183.048 summed call-seconds.
- The earlier no-generation setup is separate: plan/preflight 252.644s and model load 224.838s, nearly eight minutes together. It is not hidden in task timing. The same loaded setup was reused for C1098.

This is a different task/profile from C1077, not a matched speedup. Overlapping provider intervals do not measure GPU utilization or guarantee more delivered quality per second on other work.

C1095's new numeric diagnostic is exercised by all twelve Codex calls. It identifies buffered completed-agent-message observations, not true first-generated-token timing. The provider reports 8,192 cached input tokens and 138 reasoning output tokens in total; these are provider counters, not a billing reconstruction. Fourteen local engine observations report zero cached tokens, 160.828s prompt processing and 187.968s prediction in total. Zero cache counts alone do not prove a cache bug or explain slot assignment. Effective temperature, top_p and seed were not independently qualified; reasoning-off is pinned in the launch profile.

## Verification and limitations

verify_acceptance.py checks the saved authority/workload attribution, exact artifact hashes, current-source test identity, full reviewer reads, two local author writes, acceptance and delivery. It does not rerun the model or tests. qualification.json preserves the wider call evidence. The compact export preserves 11,179 earlier events in 707 streams exactly and validates 290 new events and 92 referenced artifacts.

The nominal 600-second observation loop was not a hard Send-to-cleanup wall-clock bound; blocking reads and collection can add time. This task finished within it. This is one operator-prepared coding task, not general research, an all-local lead/reviewer qualification, held-out learning benefit, installed-app acceptance or a competitor benchmark.

C155 and C156 full letters and main reports were read, SHA-acknowledged and archived. Supporting probes were not claimed read. Their conditional cache and timing suggestions do not justify changing engine settings without request/slot evidence. Optional extra stdout-phase metadata is deferred.

## Cleanup and next work

C1097 and C1098 share one source app, one visible AR-governed Edge and one local load. After both tasks, the owned route was released through the UI and the app shut down through its normal confirmation. The first release-readiness read inspected the page's default stopped h1 row; it had no effect. The actual release selected only s6-qwen27b, generation19, with zero active invocations. Browser cleanup, zero source processes/listener and zero active broker work/process/activity/quota counts are saved. Resource configuration is unchanged; no global WSL stop or Omni mutation occurred. No distro build, install or credentials operation occurred.

Evidence: artifacts/maintenance/harness-efficient-code-followthrough-20261013/. C1098 is a separate small-request outcome, not an extension of this task or a controlled comparison.
