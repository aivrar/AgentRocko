# Claude audit: harness C127

2026-09-28. This audits `2026-09-28-HARNESS-C127-CLAUDE-AUDIT-HANDOFF.md`: saved-reply recovery for long conversations and removed build candidates.

**Scope and rules followed:**
- No build, package, install, activation, model call, sandbox run, browser run or download.
- No source changes. The ledger, handoffs and historical receipts are unchanged.

Evidence is in `artifacts/maintenance/claude-harness-c127-review-20260928/`.

## Verdict

- **No defects found; no changes made.** C127 fixes both issues from my C124–C125 audit (O1, O2) without widening authority.
- **Identity checks:**
  - all 5 files match their C127 after-hashes, and the saved originals match their before-hashes;
  - all are LF;
  - `pyproject.toml` is still `2a7c5871…`;
  - my C124–C125 fixes are still present and recorded in C126.

## Verified

1. **Replay no longer needs a fresh context.**
   - Both replay paths (ordinary chat and workflow notification) return before any projection, checkpoint, summary, model, tool or new canonical event.
   - The prompt and authority-context checks, and the notification provenance and cancellation checks, all still run first. I confirmed the order in the source.
   - The replay context is empty and carries the request's last receipt hash.
   - A side benefit: replay responses no longer carry the whole conversation context, so they are smaller.
2. **Nothing depended on the old replay context.**
   - The app never reads the chat context.
   - `served_ui` reports it as a receipt only.
   - Observability records the replay as phase `chat_replay` with 0 bytes, which is accurate because no model received any input.
   - Nothing validates `source_heads`.
3. **Build-grant replay:**
   - The candidate lookup is skipped only when all of these hold:
     - the saved grant exactly matches (options, prompt hash, grantor, original timestamps);
     - the request has a durable completion;
     - it has exactly one canonical user message equal to the prompt.
   - New requests, unfinished requests, changed prompts and changed options still fail. Manual workflow grants are unchanged.
   - Lease order is unchanged, and the candidate lookup only reads.
4. **New tests:**
   - Both use temporary stores.
   - The large-history case appends real canonical events that genuinely overflow the projector.
   - The build case covers unfinished, new, changed-prompt and changed-options denial through the real application service.
   - The two changed existing tests reverse only the intended full-context expectation; their no-second-call, provenance and receipt checks stay.

## Independent regression check

Codex's run did not include the replay- and notification-adjacent files below, so I ran them against current source. **124 passed** (223 s), in `replay-adjacent-tests.txt`:

- `test_chat_prompt_artifact_mailbox.py`
- `test_fabric_workflow_notification.py`
- `test_notification_mediated_admission.py`
- `test_notification_model_admission.py`
- `test_queued_notification_cancel.py`
- `test_workflow_completion_delivery.py`
- `test_workflow_notification_context.py`

## Observations (no change)

- Replay still reads the whole session stream through `_ensure_session`, for its policy check, and needs a running harness. That is correct, and it stays within the existing event-store bounds.
- The build-candidate lookup now runs while the owner's chat lock is held. It adds a short read to a lock the chat holds anyway; not worth changing.
- Any metrics dashboard that averages context size without grouping by phase would now include replays at 0 bytes. Grouping by phase avoids that.
