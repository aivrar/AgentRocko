# C1199: exact saved repair-context diagnosis

Read-only follow-through on C1198. No source patch, model run, test rerun, grant change or hidden repair.

Packet: `artifacts/maintenance/harness-mtp-repair-context-20261015`.

The failed find request used the correct current file hash but a span that never existed. Its actual model request no longer contained the relevant source body. That body remained available through exact archived-result recall; the worker guessed instead of recalling or rereading it. Both context pressure and that model choice contributed. This is not evidence that MTP corrupts output or that Qwen is generally incapable.

Pure current projection-sizing functions were run against the exact sealed canonical message rows at repair turn 4:

| Quantity | Bytes |
|---|---:|
| Canonical messages, including the three-file read and subsequent edits | 33185 |
| Saved message budget at the lead's 6000 reply ceiling | 20917 |
| Same required envelope at the existing 2048 reply floor | 32773 |
| Complete read window shortfall even at that floor | 412 |
| Existing two-recent-exchange candidate, with edit receipts but no source body | 19816 |
| Actual saved projection | 20655 |

Both the all-read window and recent-two-target window need 33185 bytes: all three reads were batched in the same exchange, so limiting target count does not split the exchange. The fallback can fit the two recent edit exchanges and gives reply room back to the original ceiling. The actual request then lacks the source branch. This explains the observed fallback without a provider call. The floor arithmetic keeps the required envelope fixed; it does not qualify a different optional tool page or prove future model success.

The three read bodies were 3686 bytes of implementation, 2072 bytes of README and 4902 bytes of tests. The worker already received repair guidance not to repeat completed steps merely because the original assignment listed them. A fresh read or exact recall was available. The old source is historical after successful edits and cannot be relabelled as current for a whole-file replacement.

The original five-write/two-test grant and previous own report of one write/one run remain visible. Two succeeding repair receipts also remain visible. The used count was inferable, but no explicit live used/remaining workspace-attempt field was present; the generic tool-call allowance is a different limit. No automatic refund or renewal is proposed.

The shadow auditor independently reconstructed all literal edits to the exact final hash. Its progress report confirms the failed span matched zero times; the final strict-JSON edit refused at the cap would have matched once. Avoiding the wasted attempt therefore leaves space for that edit, but does not prove subsequent verification or approval. Its complete progress mail/report were read, retained and archived exactly; this is progress feedback, not a new full audit acknowledgment.

Next: assess a bounded way to keep or expose the affected source with its historical identity and intervening edits, using this exact saved case. Check existing capabilities before adding another mechanism. Do not raise the model context, lower the reply floor, widen the grant, add another global prompt paragraph or rerun the unchanged task merely to obtain a passing result. A native exact-token-count capability is also only a candidate at this point; the current generic native adapter explicitly does not provide one. Separate any such backend work from this diagnosed projection boundary.

Ratings and C1198's blocked result remain unchanged. The independent review correctly found the implementation problems; the remaining target is efficient completion of the repair.
