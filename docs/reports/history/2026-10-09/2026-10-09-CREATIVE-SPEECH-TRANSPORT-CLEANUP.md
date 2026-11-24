# C823: exact cleanup after ambiguous Speech transport failure

2026-10-09. Addresses shadow SA-SPEECH-TRANSPORT-RELEASE-01 / CL93. Source only; the visible music-video run continues on loaded C821 and uses retained assets, not Speech inference.

## Change

Synthesis and Whisper verification now distinguish failures known to precede request transmission (HTTPX connect/connect-timeout/pool-timeout) from uncertain completion (read/write errors or timeouts, protocol disconnect, or another exception while the request was in flight). Unsent failures release only the exact reservation. An ambiguous request atomically fences the captured worker object, job reservation, PID and birth token, then invokes the existing canonical verified process/group cleanup. No ready state is exposed first.

A failed or unconfirmed stop keeps the worker excluded, with its resource ownership and port retained for normal health/shutdown cleanup. It ends the pipeline with a resource/cleanup error instead of spending generation-quality retries on an unsettled worker. A successful verified stop permits existing recovery to choose an available worker. A definite completed HTTP response, including a native failure response, is not reclassified as a safe no-effect retry. C821's typed fresh-headroom wait remains separate.

The canonical worker removal now checks the exact registered object, preventing a late cleanup from unregistering a replacement with the same handle or freeing that replacement's port. A retained dead reservation can retry canonical cleanup with its original identity; it is never made ready merely because the client disconnected.

No permissions, model settings, resource amounts, dependencies or public API contracts change. No raw worker-ID-only stop is used by this failure path. The existing private ASR receipt protocol is unchanged.

## Verification / self-audit

58 targeted cases pass on final code in12.32s, including25 new synthesis/verification transport controls, C821 no-effect pressure behavior, actual registry fencing, existing exact stop/group/port/log retention and ASR cleanup coverage. Ruff passes. Two new ReadError controls fail on the captured old gateway code and pass now; these expected failures are separate from the58-pass result.

The first run had32 passes,25 fixture setup errors because the new inert harness called a port probe without its socket dependency, and one existing test still calling the old internal finalizer signature. The fixture now reserves an inert port directly, avoiding real socket effects; the existing test supplies the captured request identity and exercises failed-then-successful cleanup. Those setup failures are not product regression evidence. No model, GPU workload, deliberate saturation or live transport fault was run.

The new controls compile the real gateway functions, registry methods and manager cleanup method into stand-in namespaces. Native stopping/transport are fake; existing lifecycle tests separately cover the canonical stop proof. Failed stop, job reassignment, changed object/birth, and replacement during cleanup all preserve later owners. Unchanged lines retain original bytes. C822 remains the preceding receipt; no sealed packet changed.

## Audit and limits

Fully read and archived083752 plus its three linked reports. C819/C820/C821 source/product credit is retained with their stated limits. The final C819 graph is8103c59b... with14,415 characters/14 auxiliaries; the16,307/20 figure belongs to an intermediate plan. Transition-prefix memory scaling remains a qualified optimization candidate, not a reason to lower the correct admission estimate or repeat the unchanged completed product.

The original CPU100% freeze remains unattributed. This closes an inherited premature-reuse boundary; it is not evidence that the reported freeze came from Speech or that all concurrent native combinations are proven. Continue the original26-row creative operation, then restart source when safe to load C822/C823 together. No build, install or activation was performed.

