# C1203: optional two-slot capacity lane and a bounded blocked task

The optional Qwen27B MTP profile ran two local invocations concurrently with32K per slot on the3090. The analysis task did **not** pass: temporary resource-recovery admission refused the CLI-evidence worker before its next model call. The other worker saved an unreviewed answer with substantive attribution errors. Sol6.1 reported the incomplete result honestly; independent review never ran.

## What ran

One visible AR source UI Send, fresh read-only evidence copy, two local checks and independent Sol6.1 review requested. The operator chose two32K slots, the240s provider bound and900s observation bound. No code/test permission, follow-up, manual model retry, model sweep, application build, installation or production-source edit. This is a new supplied-evidence task, not a matched comparison against16K or an unassisted setup claim.

The actual copy inventory, sealed old-copy cleanup, fresh session policy and visible owner selection passed before model loading. Only the completed C1188 read-only test copy was released through normal reviewed controls; checkpoint/source evidence remain. C1198 and the accepted C1201 utility are unchanged. Three cheap offline helper errors and their corrections are recorded in offline-preflight-correction.json; none started a model. The live setup itself completed without an error.

Managed plan took236.974s and load230.367s, separately from task execution. Actual flags: parallel2, total context65536, draft-mtp3, reasoning on/budget1024/effort medium. Same pinned model/runtime/reservations as the four16K candidate; no default changed. The offline C1198 sensitivity check retained all ten canonical messages plus captured host/catalog at6000reply, conservative20473tokens. It is not a new-route selector replay or proof that the old projected request necessarily fails.

## Measured outcome

-18 completed model calls: eight local and ten Sol6.1; one further local request was refused before dispatch.
-270.259s Send-to-final saved reply;299.073s to settled observation. Neither is accepted-completion time.
-Reported-call intervals overlap44.901s, maximum2. Route-status sampling independently observed2 active invocations. These are not GPU-kernel occupancy measurements.
-Target-card sampled maximum20577MiB (about20.1GiB). Samples are periodic, not an exhaustive peak or isolated-process allocation. The3060/Omni were not changed.
-Eight local calls summed5245 output tokens/108.325s decode and24513 newly evaluated prompt tokens/35.696s prefill; rates48.419 and686.707tokens/s respectively. Those sums under overlap are not aggregate throughput. Six calls reported cached tokens, total32098.
-Nine captured local request envelopes fit32K, including the refused request; four of the eight actually executed envelopes exceed the conservative16K bound at their unchanged6000reply allowance. This is context capacity evidence, not a causal quality or speed gain.

## Exact failure and next fix

Failed request model-turn-bce48b09c14293347af2ba9ed0c48be2 has a durable capacity_exhausted / ModelRouteExecutionUnavailable receipt. A fleet log records Windows CPU busy92%, then headroom recovered. The recovery controller had reduced dispatch capacity; inference_model_fleet.py immediately raised Busy when its separate recovery permit was unavailable. No model call began and no response observation exists for this request. Its prior oversized line-count tool call was refused correctly and is a separate event.

The next bounded source work is to reproduce this transition and wait for a recovery permit within the existing admission deadline. Preserve the pressure threshold, recovery hysteresis, physical capacity, exact route generation, cancellation, release and no durable claim before dispatch. Do not retry the whole analysis, change model sampling, or raise context/time limits to hide the issue.

## Output quality, kept distinct from transport

Preserved local output8ce420c1... is not approved. It subtracts local compute from a sum of all local and CLI calls and calls the difference overhead, although161.995s of that remainder is CLI process time. It also includes post-reply observation in a causal cost split, calls a cache-to-newly-evaluated ratio18.3% a cache share (represented-input share15.467%), conflates4of9 local calls with all21 calls, overgeneralizes the unprojected16K fit and gives several incorrect line references. The frozen task inputs and oracle are unchanged. The source counter semantics were not fully explained in the fixture, so denominator interpretation also needs that evidence, not confidence alone.

The independent reviewer had attempt0/dependency_failed, not a rejection. The lead explicitly labeled the report provisional and avoided the invalid detailed overhead split. No accepted quality, learning, broad concurrency superiority or rating increase is claimed.

## Integrity and cleanup

All40 source pins and all six copied files are unchanged. No test run or file edit occurred. Incremental export preserves21416 prior events across1248 streams, with203 new events and58 exact artifact blobs; every hash and prior prefix verifies. Normal UI shutdown completed, owned app/model/browser processes and resource counters are clean, and the existing resource configuration is unchanged. No global WSL shutdown.

C216/FULL286 was whole-read, retained and acknowledged. All three C217 progress messages were whole-read; they independently confirm the offline fit, actual capacity scope and output corrections. They are progress evidence, not another completed full audit. No green suite or completed utility was rerun. Ratings and the existing11open/23source-scoped closure counts remain unchanged.

Evidence: artifacts/maintenance/harness-two-slot-report-ui-20261015/manifest.json; failure-diagnosis.json; capacity-task-assessment.json; terminal-operations.json; code-export/receipt.json; actual-shutdown-receipt.json.
