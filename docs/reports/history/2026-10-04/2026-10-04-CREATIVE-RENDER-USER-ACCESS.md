# C465: users can inspect and control Rocko's render

The first-party user could see the generated video in Media but received 404 for
the model-owned render record. This was a real access gap, now fixed. Render
status and events use the same explicit capsule read_content grant as production
records. Cancel/recover additionally require control_lifecycle. Other models
cannot borrow the saved owner's identity, even with a visibility grant. User-owned
jobs remain private. Missing, unauthorized and revoked access stay 404.

Only the binding resolves a saved owner from the durable job record. Submit,
project selection, immutable job ownership, scopes, approvals, Full auto limits,
cancel/recover implementation and recovery deadline/stop propagation are
unchanged. CLI startup passes its existing fabric to the binding; old standalone
callers keep same-owner-only access. No new tool action, schema or policy version.

Tests: the two observed access failures reproduce on old source. Final evidence
has 25 distinct passing cases: 18 final render-access tests plus seven existing
render/replay and production-delegation cases. Four initial failures were test
setup (a grant referenced an uncreated capsule), corrected in the fixture. Both
logs are preserved; passing unrelated cases were not rerun. Final lint is clean.
Every unchanged line retains its exact ending, including cli.py's mixed endings.

Live source check, no model call: the user's authenticated session now receives
200 for the saved revision-4 render. In visible Edge, Projects -> Observatory
Story -> Render controls -> the saved Render ID -> Refresh shows Completed;
Read render events succeeds, and Open video goes to the exact existing output.
No new render, image, narration or music was generated. Saved job revision stays
6, project revision stays 4 and both output artifacts are unchanged. This operator
check is not credited to Rocko's autonomous delivery.

Timing correction to C464: the saved render reached completed about 5.276 seconds
before the final chat reply was saved. That reply truthfully reflected its last
running snapshot, but was stale by arrival. The C464 sealed report's wording that
rendering continued after the chat ended is too strong. The completion handoff
gap remains. See completion-timing-correction.json; older sealed files were not
rewritten.

The source app and visible browser were shut down cleanly; no owned survivors or
resource leases. No model calls, downloads, builds, install or activation here.
Temporary test-folder removal was rejected by automatic approval review with
"blocked by policy". Those three explicitly listed scratch folders are retained
and excluded from the sealed evidence; no alternate deletion was attempted.

References:

- artifacts/maintenance/creative-render-access-20261004/manifest.json: packet and before/final tests, explicit scratch exclusions.
- src/agent_rocko/vme_application_services.py: explicit read/control grants, original owner passed to runtime.
- src/agent_rocko/vme_render_runtime.py: bounded saved-owner lookup.
- src/agent_rocko/cli.py: existing fabric wired to render binding.
- tests/foundation/test_vme_render_delegation.py: real durable jobs and actual capsule grants.
- operator-ui-reconnect/human-render-completed-ui.png: visible successful controls.
- operator-ui-reconnect/human-saved-render-access.json: actual completed job, exact lineage.
- 2026-10-04-CREATIVE-720P-REPAIR-AND-DELIVERY.md: prior result and remaining quality/autonomy gaps.

Next: expose measured subtitle-speed warnings in the existing pre-render review,
then resolve background completion without reusing workflow provenance falsely
or introducing a second scheduler.
