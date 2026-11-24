# Self-model request cost — source209

Harness-only work directly authored by Codex. Source209 is installed with verified file identities; native197,
guardian171, routing2.14.0. Acceptance results are recorded below.

## Findings and change

- COLD-SELFMODEL-205 remains open. The exact UI request completed server-side
  after 30.281s; initial/final audit delivery was 0.539s/0.832s. No client timeout
  increase, automatic retry, or model call is part of this change.
- SELFMODEL-CATALOG-RESCAN-209: one report scanned every capability three times
  for service status, mediated-tool summary, and chat tool construction. The
  report now passes one request-local catalog observation to its two projections.
  Scope filters and recursive-chat exclusions remain; real invocation always
  uses live registry preflight. There is no cross-request availability cache.
- A bounded diagnostic event records ten assembly stage durations and the UI
  request ID. This is needed to distinguish cold storage/probe cost from CPU
  assembly; prior timings did not expose these stages.
- A read-only isolated measurement found donor verification took 2.902s under
  cProfile; implementation verification took 0.003s (generation0, empty index).
  These were warm standalone measurements, not proof of cold request cost.
- SELFMODEL-ROUTING-TEST-209: the reporting test still expected routing2.13,
  18 roles and30 phases. Current installed policy2.14 has20 roles and32 phases,
  including repository author and validation. The expectations now match that
  existing policy; no routing change was made in this slice.

## Qualification

Source209:33 focused checks passed in5.850s including runner overhead, no extra
threads. Earlier206 test used the wrong exception expectation;207/208 exposed
the stale routing expectations. Those failed receipts remain and were never
installed. Production code is identical across these four candidate bundles.

Native acceptance: **PASSED**.

```json
{
  "accepted": true,
  "page_errors": [],
  "model_calls_issued_by_tester": 0,
  "source_batch": "209",
  "native_host": "197",
  "ready_seconds": 113.156,
  "policy_version": "2.14.0",
  "resources": {
    "active_count": 0,
    "active_activity_count": 0,
    "active_process_count": 0,
    "cleanup_required_count": 0
  },
  "seconds": 146.933
}
```

Installation completed in 23.137s and installed-runtime
identity verification passed. Self-model assembly took 15.379s;
server lifecycle completion took 16.493s.

| Assembly stage | Seconds |
| --- | ---: |
| donor_verification | 14.285 |
| learning | 0.785 |
| response_assembly | 0.200 |
| tool_projection | 0.052 |
| manifest_graph_and_implementation | 0.044 |
| service_catalog | 0.008 |
| skill_routes | 0.002 |
| donor_summaries | 0.001 |
| resources | 0.001 |
| containment_and_manifest | 0.001 |

One cold operational run; host filesystem caches are uncontrolled. The prior
source205 request exceeded its 30s client deadline. Startup/storage performance
and broader unattended coding qualification remain open. No 10/10 claim.

**COLD-DONOR-VERIFY-209 OPEN:** first-use retained donor verification accounts for
14.285s of the 15.379s assembly.
The service catalog costs only 7.779ms in this run, so
removing duplicate scans does not explain the large change from source205.
Ready latency fell before self-model ran; the reporting change cannot account
for that improvement either. The warm isolated donor profile (2.902s under
cProfile) and this cold measurement are different conditions, not an A/B proof.
The next performance decision should address first-use donor evidence loading
without making unverified preservation claims or raising request deadlines.

Native Chat screenshot was visually inspected: the app is rendered, Ready,
with an empty draft. The already-recorded stale completion prose still says
`delivering` above the actual Turn complete indicator; that remains open.
All four resource counters were zero. No further self-model retry was issued.

Evidence: artifacts/qa/harness-readiness-20260907/{selfmodel206-component-profile.json,
linux-preflight209.json,candidate-source-209.json}. No live canonical state was
changed by the component profiler, and no models were invoked.
