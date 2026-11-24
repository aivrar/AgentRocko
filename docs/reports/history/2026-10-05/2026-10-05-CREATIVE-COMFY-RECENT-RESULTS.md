# C487-C490: compact saved-work lookup; delivery still unqualified

C487 adds optional newest_first and compact history flags using the existing
durable job store. Default ordering and full projection remain unchanged.
Compact records keep state, cleanup truth, identity, timestamps, workflow hash,
bounded failure and up to eight output summaries/artifact IDs with explicit
counts and truncation. No worker polling, output import or new SQL/schema.
The same five live records shrink from 28,172 to 4,348 bytes (84.57%), with exact
matching states and artifact IDs. One native example and recipe 9 were added.

C488's fresh Grok request found these records but timed out after excessive
discovery. It made no changes and regenerated nothing. My initial recipe
incorrectly suggested status refresh=false through the observe tool. That
projection does not offer status. This is my guidance error, not a permission
defect; the refusal worked. Subsequent waits also correctly refused unrelated
job ownership. No permission was widened to make the test pass.

C489 provides exact saved detail with history operation_id, still using the
existing read-only projection. It cannot silently combine the exact selector
with paging/newest ordering and validates the stored Comfy schema. It works
after the worker stops. New recipe 10 removes the wrong status advice, avoids
waiting/rebuilding finished work, and directs exact artifact metadata delivery.
Recipes 1-9 remain byte-identical; no catalog, routing or authority change.

33 distinct targeted cases pass across retained logs. Default/compact/paging
checks also pass after the selector change. The actual mediated projection is
tested, not only the direct service binding. Test-only inventory/version/error
assertion mistakes were corrected; successful unrelated cases were not rerun.
API files regenerate exactly, unchanged endings match, and targeted lint is clean.
Only the existing application-service E731 remains; this slice did not alter it.

C490 used a fresh Codex Sol conversation on the same natural prompt. It made four
successful reads: exact example, compact recent history, the correct completed
split operation and artifact examples. Then the CLI reported a terminal provider
failure before its final message. The sanitized diagnostic identifies no precise
cause. No Astra, auth changes or repeated unchanged provider attempts. This proves
live lookup through the corrected tool, not a completed presentation.

Both user prompts omitted job IDs/API directions and forbade regeneration.
Operator assistance: scoped fresh conversations, explicit local-user chat grants
and Full auto selection. Zero human approval clicks and zero automatic effects.
All failures and exact read results are retained. No claim of one-prompt delivery.
The source was cleanly reloaded once after the corrective code. Installed app,
guardian and unrelated Omni remain untouched; no app build or download.

Self-audit adjustment: validate published API routes and HTTP status before
operator mutations; exercise the real read projection before another model call;
retain provider failures and continue independent work. Safe malformed grant and
missing shutdown-confirmation refusals ran no action. An attempted UI log read
was correctly forbidden; only this test state's already-sanitized file diagnostic
was read afterward, with no grant change or credential access.

Next: the prepared two-GPU resource pair, real native overlap and over-capacity
refusal/cleanup; then finish the saved-output presentation and remaining creative
campaign/reuse/family qualification. The source/browser are still live for that
resource work. The broad creative plan is not finished.

Evidence: artifacts/maintenance/creative-comfy-recent-results-20261005/manifest.json.
Read live-history-comparison.json, source and followup self-audits, focused logs,
Grok/Sol operation summaries and sanitized provider diagnostic. Helpers are
one-time records, not a reason to rerun old requests or generations.
