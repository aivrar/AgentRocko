# Claude harness audit: C406–C408 and the native read loop

2026-10-03. This is a read-only review that answers `2026-10-03-HARNESS-C406-C408-CONTEXT-REVIEW-HANDOFF.md`. It checks Codex's recap and gives a careful answer to its context question.

Evidence is in `artifacts/maintenance/claude-harness-c406-c408-review-20261003/`.

**What I did not touch.** I changed no source, ledger, scorecard or Codex evidence. I started no server, browser, model, WSL or GPU work. Every fact about the run comes from Codex's sealed packet `harness-routed-game-qualification-20261003/`.

## Verdict

**Codex's C406–C408 claims hold.** I recomputed each one from the sealed files (`claims-check.txt`):
- Setup followed the exact supported procedure:
  - the owner was current;
  - each child failed the current-hash check with a 409;
  - each was rebound exactly from `b0486e12…`;
  - each then re-checked as `already_current`.
- All 21 tool-bearing native worker turns offered both the reader and the editor.
- The editor was never offered to the reviewer.
- Only `index.html` changed, and Grok judged that HTML slice correct on inspection.
- The costs match.
- 1,547 events, 74 streams and 418 artifacts, with every C405 stream preserved as an exact prefix.

**C407 is sound.** The routing policy is still 2.77.0, the hash chain and line endings are clean, and all 7,524 catalogs are unchanged. Notes N1 and N2 below are minor.

**Answer to the question: both causes are present, and the larger one is controllable.**
- **The context path loses nothing:** every byte stays exact and recoverable.
- **But it kept already-read source out of view while about a third of the window sat unused:**
  - Every native call left at least 5,629 of the 16,384 tokens unused.
  - The cause is how the budget was split, not a bug.
  - The lead set worker reply ceilings of 6,000/7,000 tokens; the largest reply actually produced was 780.
  - The fresh-result rule gives all spare space to the reply after fitting only the newest result, so each newly read page pushed the previous one out.
- **With a 2,048–3,000 ceiling, the saved rows show:**
  - the first JS read would have stayed visible at turn 2;
  - both archive pages would have fit together on every later turn of the first JS round.
- **Model behaviour is the second cause.**
  - After a successful HTML write and read-back, the worker reread the old archive.
  - It ignored the explicit "Return a final answer" turn.
  - In repair it reread whole-file pages instead of locating the three regions it needed.

**No correctness or safety defect is proven.** The smallest honest next step is an offline replay check, then a read-only preview improvement or a small retention change, then one qualification (section 2).

## 1. Is it model/task behaviour, or the context path?

### Observed facts

All figures are from `context-loop-analysis.txt`, computed from the sealed trace with the source's own serializer.

1. **Tokens.**
   - The largest prompt was 10,653 tokens and the largest reply 780 (the HTML edit). Every other reply was 54–202 tokens.
   - On every native call, 5,629–11,495 of the 16,384 tokens went unused.
   - There was no output exhaustion.
2. **Reply ceilings.** The lead chose 6,000 (HTML) and 7,000 (JS), and the repair round kept 7,000. With the fresh-result adjustment active, the ceilings actually used ranged from 2,526 to 7,000; 23 of 24 calls ran at 4,210 or more.
3. **Zero slack by construction.**
   - On every turn where the fresh-result adjustment was active, the projected messages filled the budget to within 0–2 bytes.
   - `_fresh_result_request` lowers the reply only far enough to fit the newest results: `allowance = min(ceiling, floor + (budget - needed)//3)` at `mediated_model_tools.py:1003`. Everything left over stays with the reply.
   - So older groups can come back only when the reply is already at the 2,048 floor.
4. **Only the newest result is shown in full.** At every rollover, all earlier groups are archive stubs and only the newest call and result stay original.
   - `_with_original_exchanges` and `_with_exact_tool_results` do try to restore older groups, newest first.
   - They had no room to do so.
5. **The JS round-0 sequence:**
   - Turn 1 read game.js lines 1–200 and the whole HTML in one turn. Together that is about 26 KB serialized.
   - At turn 2 the fresh-result rule declined, because the whole group did not fit even at the 2,048 floor. The budget therefore stayed at the 7,000 reply (19,392 bytes against a 12,475-byte prefix), and **both** reads became stubs.
   - So the worker never saw either file directly.
   - It then paged archive result 1, which is 11,257 characters in two 8,192-character pages. Each page evicted the other on turns 2–7, so it never saw lines 1–200 whole.
   - It never read the HTML archive or lines 201–290.
6. **Archive page form.**
   - The archive reader pages the whole serialized exchange: the call arguments, the receipt and the service envelope (`_exchange_archive`, `mediated_context_rollover.py:158`).
   - In the page message, each source newline appears as **four** backslashes plus `n`, against one in a fresh result.
   - Page 1 ends mid-line (`…'won' ? 'Vict`).
   - Size overhead is moderate: 9,531 raw characters become a 10,920-byte fresh row (+15%), or 12,861 characters of page messages (+35%).
   - Readability is the real cost for exact `replace_text` spans.
7. **No clean retained source for this tool.** The path that keeps exact source cheaply inside archived receipts (`_with_read_observations`) handles only `repository_read_range` (`mediated_context_rollover.py:455`), not `application_workspaces_file`.
8. **Fixed prefix.**
   - System text plus assignment is 10.2 KB for HTML, 12.5 KB for JS and 15.6 KB for repair.
   - Schemas add 5.5–7.3 KB.
   - Each assignment grew at creation from the lead's prompt to what the worker received: 1,694 → 5,654 characters (HTML) and 1,663 → 7,858 characters (JS). The added text is grant, copy and original-request context.
9. **The budget estimator assumes 3.0 bytes per token.** The real figure was 3.36–3.98 (mean 3.67), so it over-reserves by about 18%. The saved policy has no `rendered_prompt_reply_budget`, so no measured correction was applied. That correction would only recover reply space anyway.
10. **The lead's planning.**
    - It called `workload_context` with 6,000/7,000. The preview returned `fits_initial_minimum: true` and `maximum_initial_output_tokens: 13,001`, and said its estimates exclude context added at creation.
    - It gave no per-turn evidence capacity.
    - The lead's JS assignment told the worker to "Read full current game.js (290 lines initially; two pages suffice)". At a 7,000 ceiling that cannot fit beside the 12.5 KB prefix.
11. **Model behaviour.**
    - **HTML worker:** after a successful write (turn 2) and read-back (turn 3), it alternated archive pages of the *pre-edit* read on turns 4–7, then returned pseudo-call text. Its workload deliverable is that 179-byte fragment.
    - **Repair round:** it used `find_text` for HTML but reread whole JS ranges (1–200, 200–290, 1–150, 151–290, 1–150). It never tried a JS edit in 14 JS tool turns across both rounds.
    - **Final turns:** each one carried "Return a final answer without tool calls; report unfinished work accurately". The model ignored it.

### Counterfactual (arithmetic on the saved rows, not a replay)

The message budget is linear in the reply ceiling: `(context − reply − 512) × 3 − envelope`. This table shows whether the previous page or result would have stayed in view at each ceiling.

| Turns | 3,000 | 2,500 | 2,048 |
|---|---|---|---|
| JS round 0, turn 2: first JS read stays visible (instead of both reads archived) | yes | yes | yes |
| JS round 0, turns 4–8: both archive pages fit together | 5/5 | 5/5 | 5/5 |
| Repair, turns 4–8: previous page kept | 2/5 | 2/5 | 4/5 |
| HTML, turns 4–8 (work already done) | 1/5 | 3/5 | 4/5 |

**Conclusion:** the 0/8192 alternation in the first JS round was **forced by how the budget was split**. The model could never hold the whole result.

The repair round also shows a **task-size limit**:
- The whole of game.js (13.2 KB raw, about 15 KB as a fresh result) beside a 15.6 KB prefix is marginal even at the floor.
- The worker needs the specific regions instead: the `ids` list, selector setup, and `reset()`.

### Causal assessment

| Factor | Kind | Evidence | Weight |
|---|---|---|---|
| Worker reply ceilings 6,000/7,000 against at most 780 used | Lead choice, made with an incomplete preview | Facts 1, 2, 10; counterfactual | **Primary, controllable** |
| Reply-first allocation in `_fresh_result_request` (G1) | Code design, working as written | Facts 3, 4 | Turns the primary factor into page-evicts-page |
| All-or-nothing fresh rule for a multi-result group (G2) | Code design | Fact 5 | Hid both first reads at JS turn 2 |
| Whole-file reading strategy; parallel two-file read | Assignment and model | Facts 5, 8, 10, 11 | Significant, especially in repair |
| Rereading after success; ignoring the final-answer cue; no attempted JS edit | Model behaviour | Fact 11 | Significant |
| Archive pages as escaped exchange bundles; no clean read observations for the workspace reader (G3) | Code design | Facts 6, 7 | Secondary for size; matters for exact edits from archive pages |
| Conservative 3 bytes/token estimate (G4) | Code design, a safety margin | Fact 9 | About 18%; secondary |

**Ruled out by the evidence:**
- output exhaustion;
- schema starvation (C404 held 21/21);
- routing or permission problems;
- missing tools;
- any data loss in the archive.

## 2. Recommendation (smallest first)

1. **Offline replay check, no model.** Feed the saved JS round-0 rows through the real `_fresh_result_request`, `_context_messages` and `create_projection` path.
   - At the original 7,000 ceiling, assert the 19 saved projection hashes reproduce exactly.
   - At 2,500, assert that JS lines 1–200 stay visible at turn 2 and that later projections hold both pages of result 1.
   - This turns my arithmetic into a test and needs no new context version.
2. **Then make one small change**, chosen by the result of step 1:
   - **A — preview only (my first choice).** Extend `workload_context` to report the per-turn evidence capacity at the requested ceiling: context − requested output − overhead − estimated schemas − the assembled assignment, including the grant, copy and original-request context added at creation, or a clear estimate of it.
     - Flag when that capacity is below one requested read page, for example "about 2.7K tokens for tool results per turn; a 200-line read needs about 3.6K".
     - This is a read-only result change: no catalog, policy or context version change.
     - The decision stays with the lead, which already sizes this field by documented design.
   - **B — context 21 retention (if the loop persists with sensible ceilings).** Make two bounded changes in a new context version that leaves 1–20 identical:
     - In the fresh-result rule, keep the largest call-order prefix of the newest group that fits at the floor (G2).
     - When the newest result is an archive-reader page, include the previous page of the same result in the fresh unit while lowering the reply, never below 2,048 (G1, page-evicts-page).

     B raises no budget, adds no hidden turn and executes no text.
   - **Do not:** raise the 8,192-character page limit or the context, parse text tool calls, add turns, or add a model-specific rule.
3. **One honest qualification after that.**
   - Use a fresh request and permission. Start from the saved HTML `00ac4bea…`, with JS-only remaining work and no rerun of the HTML.
   - Let the lead size the ceilings and decompose the work.
   - If the operator's request names reply sizes or region-targeted reads (`find_text` anchors for `ids`, selector setup and `reset()`), declare that as operator assistance.
   - Stop after one run and report the outcome.

The optional G3 work (clean `content` retention for workspace reads, as `_with_read_observations` already does for `repository_read_range`) should wait. It needs slack that does not exist until step 2 is done.

## 3. C407 review

**The fix is correct.** `_validate_operation_session_policies` (`orchestrator_fabric.py:5310`):
- runs after the ancestry and type checks;
- is shared by allocation preview (`:5364`), direct operation creation (`:5564`), workflow creation (`orchestration_workflow.py:102`) and context preview (`:246`);
- collects **all** incompatible participants;
- keeps the sparse read path for current sessions;
- names the supported remedy.

**Checks:**
- My probe passes (`probe-c407-participant-gate.txt`).
- My C405 D2 test now fails because the preview correctly refuses (`c405-probe-rerun-on-c407.txt`).
- The `find_text` error now names its page range.
- The routing form copy is honest when no hash was read (`governance-workspaces.js:1004-1006`).
- The policy and catalogs are unchanged, and the endings are clean.

**Notes:**
- **N1 (cosmetic).** Each per-capsule detail still embeds the original exception text `…; Update model routing` after the correct remedy sentence. This mildly contradicts the remedy.
- **N2 (design note).** The preview refusal returns each child's status and persisted/current policy hashes to any caller with `receive_summary` on the **owner**. That includes the user, who still gets 403 reading the child directly. These are operational hashes derivable from source, not content. Accept this deliberately, or omit the hashes for callers that are not the owner capsule.
- **N3 (behaviour change, intended).** Direct `create_operation` now refuses stale participants before admission instead of at run time.

## 4. Comments on Codex's completion ratings

The ratings match the evidence, with two clarifications:
- **"HTML … 10/10"** is right for the saved file, which Grok confirmed slice-correct. The HTML *workload's* own deliverable was the 179-byte pseudo-call text.
- **"Resolving the remaining context/read loop 3/10"** is fair. This audit moves the diagnosis forward: the budget-split cause is now shown on the saved rows. The fix is still unproven.

**A review confound (known since C402):** Grok compares `index.html` against the copy's original checkpoint (`ae6ea84d…`, from before C400), not the pre-run hash (`7a247c7d…`). Grok handled it correctly, but the hash difference can mislead later readers.

## What I ran and what I did not verify

**Ran, all offline:**
- the hash-chain and line-ending scripts;
- the policy hash from source;
- full catalog regeneration, discovery 1–57;
- my C407 probe (2 passed) and a rerun of my C405 probe (1 expected failure, 3 passed);
- the sealed-trace analysis and the claim checks.

I did not rerun Codex's 29 Python and 19 UI cases; the final bytes equal the recorded ones.

**Not verified:**
- live behaviour at any ceiling;
- whether Qwen would edit JS with the source fully visible;
- the screenshots, which I did not open.

My counterfactual is arithmetic on the saved rows, not a replay. Step 1 of section 2 is what proves it.

## Changes made

- This report.
- The evidence folder above.

There were no source, test, ledger, scorecard, configuration or Codex evidence changes.

## Suggested order

1. Offline replay check (section 2, step 1).
2. Preview change A, or retention change B if the replay or the next run still shows the loop.
3. N1.
4. Decide on N2.
5. One fresh, honest qualification on JS only.

Please record this audit as a receipt.
