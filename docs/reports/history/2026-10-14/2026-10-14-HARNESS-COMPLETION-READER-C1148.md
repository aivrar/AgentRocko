# C1148: offer the result reader when a workflow finishes

Validated ordinary workflow completion now prefers the existing `orchestrators.read` tool over recently used creation tools. Current capability and request-budget filters still decide whether it can be offered. The preference is saved through the existing context policy, so resumed saved work retains its recorded tool selection. Normal chat, production stages and nested worker returns keep their previous behavior.

No authority, tool definition, permission, routing policy, turn limit or context limit changed. Offering a tool neither executes it nor approves an action.

## Measured reason

C1146's completion took three provider calls: a schema lookup (6.299 seconds), the actual result read (7.721 seconds), then the final answer (8.515 seconds). The first catalog remembered setup tools and hid the result reader. The new preference addresses that one avoidable lookup; it does not establish a measured live speedup.

The four pre-Run planning calls in the same run carried real dependencies: inspect resources/source, create agents, create the workflow, then run it. Both planning schema lookups asked for tools that were hidden on that call and were combined with useful work. They are not counted as wasted rounds, and this slice does not reorder those dependencies.

## Verification and self-audit

**59 targeted tests pass on the final source.** Coverage includes the first completion catalog and saved preference, replay without another provider call, no reader exposure outside the current catalog, existing notification admission/lifecycle tests, and normal/granted chat preferences. Final tested source hashes match; unchanged source lines retain their exact bytes and endings.

The new regression proves disclosure and saved preference, not actual workflow-result read execution. Its scripted answer only says it is ready to inspect the result; it does not claim approval or completion of the underlying work. Existing notification suites cover execution and lifecycle behavior.

Preparation mistakes are retained in the packet. The initial fixture accidentally requested a full repository refresh and reached its timeout; it now uses its declared service registry without that scan. A later assertion expected a test handler even though the fabric composes its own real service; it was narrowed to the actual disclosure contract. The corrected pre-patch regression demonstrated that the reader was hidden. No app or model ran, and an attempted guarded stop found the already-exited test process and killed nothing.

## Remaining work

C1147's failed-test context preference and this completion preference are source-qualified, not yet live-timed. C1146 remains the latest autonomous local UI qualification: 19 frozen checks passed, independent Grok approval and parent delivery, 419.89 seconds warm. Efficiency remains 6.5/10 and useful learning 6/10; no rating rises from these offline changes.

Continue with a distinct useful UI qualification and the remaining evidence gaps. Avoid another unchanged coding retry or weakening independent review to meet a speed target. No app build, installation or model restart was needed for this slice.

Packet: `artifacts/maintenance/harness-planning-overhead-20261014/manifest.json`. The saved visibility records, final test identities, final self-audit, original and final source, and diff provide the review trail.
