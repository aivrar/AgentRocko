# Claude audit: harness C222–C224

2026-09-29. This audits `2026-09-29-HARNESS-C222-C224-CLAUDE-HANDOFF.md`, covering:
- C222: audit intake and attribution corrections;
- C223: completing the shared-round warning;
- C224: Sol's independent review of the saved C220 Astra note.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run. None were needed: the 7-case log postdates the one-line change.
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, a line-ending comparison, reading the diff and the helper, and reading the saved exports against the C220 export.

## Verdict

- **No defects found; no changes made.**
- **Identity.**
  - All 14 files match `final-source-identities.json`.
  - Only `workflow_failure_recovery.py` differs from C221: C221 → C223, and its original matches the before-hash.
  - `pyproject.toml` is unchanged. The C222–C224 rows are unique; only C223 has a source change.
  - C222 cites my C219–C221 report at its exact hash (`71052c82…`). Its attribution corrections match my report.
- **The diff.** It is one changed LF line: the warning adds "or review repair". Zero unchanged lines changed their ending.
- **Earlier fixes survive.** My C168 guard and the C221 sort are intact.
- **Evidence manifest:** 34/34 re-hash. Lint is clean.
- **Tested bytes.** The source was saved at 21:01:30.9, and the 7-case run ended at 21:01:55 after 10.25 s, so it started after the save.
  - The tests check only whether the warning is present, not its text, so their result is unaffected by the wording.
- **No catalog change.** The string is preview result content, not a tool definition.

## C224: saved-result review (verified from saved exports)

**Exact input.**
- `saved-worker-output.txt` hashes to `e4d3cc69…`, byte-identical to C220's `output-inspect-listing.txt`.
- The helper asserts that the reviewer prompt's dependency output equals those bytes and that the evidence hashes are exactly `[e4d3cc69…]`.
- The appended reviewer text is neutral ("prior success or failure is not evidence of correctness") and supplies no expected conclusions.

**Independence, checked on the recorded routes.**
- C220's actual fallback route receipt for `inspect-listing` is `openai.codex-cli` / `gpt-6-astra`.
- C224's reviewer route receipt is `openai.codex-cli` / `gpt-5.6-sol`.
- Both parts of AR's identity rule differ (endpoint and model, and the route-activity key), so the reviewer is independent under AR's rule.

**Only the reviewer ran.**
- From the helper's first stage onward, the export has one `recursive.model.accepted/started/completed` for `review-listing`, two model turns, and no worker, lead or workflow events.
- There were two Sol calls (21.81 s + 16.44 s):
  1. one full read (`f99af2d6…`, 102 lines, `full_content: true`);
  2. an approved verdict whose `evidence_sha256` is `[e4d3cc69…]`.
- The review file hashes to `9a96ae20…`. Usage was 35,926 + 752 tokens, matching the handoff.

**C220 is untouched.**
- All 1,378 events from the C220 export are present and unchanged in the new export (1,405 events, all re-hashing, with intact chains in the new window).
- No `listing-guidance220` workflow event was added, so it remains blocked.

**Preflights.**
- `review224` failed at broker construction because the budget differed. That is the broker correctly refusing, and no events were written.
- `review224b` failed at the chat-only capsule accessor. Its only effect was one `agent_graph.capsule_created`.
- Neither reached inference, as reported.

**Cleanup.** It is consistent: zero resources and activities, the credential removed, 0 model loads, LM Studio untouched, the 3090 idle, Omni the only running WSL distro, and the guardian not started.

**Quality.** Sol's approval is correct: I found the note accurate against the source in my C219–C221 audit.

## Observations (no change)

1. **The helper's independence check is only incidentally right.**
   - `inspection_route` returns the capsule's **current** route and falls back to recorded history only when that route is unavailable. The helper passed only because it deliberately kept `model-route:reviewer` bound to Astra (`review_saved.py:87-89`).
   - The recorded receipts (above) confirm the conclusion, so C224 stands.
   - If saved-output review becomes a product path, compare the reviewer with the author's **recorded route receipt**. Rebinding a fixed route could otherwise make the check compare the wrong model.
2. **"Independent" here means a different model from the same vendor.**
   - Sol and Astra are both OpenAI models reached through the same Codex CLI. AR's rule accepts that, and this handoff doesn't claim more.
   - A cross-vendor reviewer (Grok) would give stronger independence, if that is the goal.
3. **Sol's verdict is a topic-level summary.**
   - It lists the areas it found supported but cites no lines and makes no branch-level argument, unlike Grok's C218 review. It also doesn't mention the note's two harmless off-by-one citations.
   - The approval is correct, but on its own it shows little about how carefully each claim was checked. That makes Codex's next step, a deliberately defective answer, the right one.
4. **The C224b preflight left an unused reviewer capsule in the isolated test state (`/tmp/ar-pool186a`).** It is harmless and read-only, but it should not be mistaken for part of a run.

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence.
