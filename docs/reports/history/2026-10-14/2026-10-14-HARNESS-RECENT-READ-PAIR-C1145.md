# C1145: retain a fitting recent file pair through intervening receipts

The constrained local worker can now retain its two most recent exact workspace-read targets when an older one-off read makes the all-target window too large. This is a new saved API reply-budget policy5; existing saved policies1-4 retain their behavior. It does not raise context, reply, turn, tool or permission limits.

## Change and evidence

The allocator first tries its existing all-target window, then the recent pair, then existing exchange/partial-result fallbacks. Each candidate retains a contiguous original suffix with intervening calls and receipts. It never stitches files, merges different copies/ranges/arguments or executes anything. Policy5 also reserves the exact earlier-read observation metadata that the runtime adds before full results; omitting this metadata initially displaced a fitting file in the new regression.

Final production and test bytes passed **40 focused cases in one run**, qualified-tests.txt/json. The three new cases exercise the real16K runner: two exact file bodies plus intervening receipts, bounded requests/replies, old policy4 behavior, and crash/restart without repeating any model/read/receipt call. The workspace-file schema is required, as in the real worker. Existing related tests cover fallback, recent result allocation, final-answer envelopes and optional discovery. No broad suite or live model rerun.

Final-source replay reproduces **59 saved projection hashes exactly** across five prior packets, including all12 C1141 projections. Pure candidate sizing shrinks C1141's closing all-target window from70,410 bytes to38,701 bytes including earlier-read metadata. These sizes are not a reconstruction of the original full wire request or proof that this particular closing pair fits its original reply-floor envelope. Actual16K request bounds are separately established by the runner regression. No causal speed or local completion improvement is claimed.

## Self-audit and test corrections

The first before-run omitted receipt schemas and failed for the wrong reason. After fixing the fixture, two new cases failed on old production and the legacy case passed. A guarded LF/CRLF edit then aborted before writing any source; the following shell test ran unchanged old code. This is kept as final-tests, not counted as final qualification.

After the real edit, verified-tests exposed missing earlier-read metadata and one stale existing test that assumed host feedback lived in the first system message. Metadata reservation was fixed; the assertion now follows the existing Host execution limits message without changing production wording. Complete-tests retained both files but showed one receipt in the existing exact archived-result representation; the fixture then required the workspace-file schema as real workers do. Qualified-tests is the only final40-case run and all hash identities are checked after it. Prior logs are retained, not added to the pass total.

Source self-review confirms the saved-policy gates, exact suffix/receipt identity, unchanged effect checks, unchanged projection implementation and no native CLI policy change. Source chain and unchanged line endings are verified by sealing. No tool catalog, routing policy, endpoint, app packaging or installed app was changed.

## Additive correction and shadow review

C1143's actual saved Full auto lead limit was24 turns. It used seven calls before Run and chose a queued answer on its eighth; it was not approaching a seven-working-turn cap. C1143/C1144 thin-margin wording is withdrawn here without rewriting sealed reports. The measured118.430-second planning stage and five schema lookups remain real, so C1144's discovery-cost target remains justified. The exact saved check is c1143-turn-limit-correction.json.

C179's complete report/mail and the C178 correction addendum were wholly read and acknowledged by size/SHA, then incoming mail archived. C179 found no material C1144 integration or saved reconstruction defect. It confirms44 distinct final-source cases, not48, and does not establish live speedup or all six hints visible.

## Next

Continue the focused operation. Inspect full saved request-envelope evidence before choosing one materially changed UI/local task. Keep the proven file correction intact; no unchanged blind retry, new grant for a failed old request or rating increase from source tests. Architecture9, simple8.5, task loop8, coordination9, review9, context8, resources8.5, efficiency6.5 and useful learning6 remain engineering judgments with open live gates.
