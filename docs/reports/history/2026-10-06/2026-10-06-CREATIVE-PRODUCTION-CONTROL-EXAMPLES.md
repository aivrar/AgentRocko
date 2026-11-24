# Production control examples: C581

Two published examples now teach Rocko the existing production cancel and resume actions. Cancel stops owned automatic continuation without deleting completed media. Resume reuses saved work; a fresh completed notice requires a new canonical Full auto enrollment after explicit stop or expiry. A live root does not reset a failed notice. The examples distinguish production IDs from workflow/root IDs and leave failed-child retries off unless specifically authorized.

All 240 earlier examples remain exact. The API manifest and OpenAPI package were regenerated; no production handler, routing policy, tool catalog, effect approval, global limit or existing saved request changed.

Meaningful verification: the new integration test failed on the old examples, then the final test plus API contract suite passed 18 cases in 12.16 seconds. It drives the actual published payloads through canonical Full auto, restores a completed notification and proves all saved production fields except enrollment/stop marker remain unchanged. Ruff is clean. These successful tests were not rerun. Live model qualification follows separately.

Evidence: `artifacts/maintenance/creative-production-control-examples-20261006/manifest.json`. New test: `tests/foundation/test_production_control_examples.py`. No build, install, download or activation.
