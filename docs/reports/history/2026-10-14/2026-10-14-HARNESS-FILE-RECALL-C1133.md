# C1133: recall archived workspace files as exact source text

C1132's automatic report repair spent six local exchanges reading and rereading serialized file evidence before timing out. The archived reader returned a JSON string containing another JSON tool message: source newlines and quotes were repeatedly escaped. Existing read-range hints handled repository reads but not `application_workspaces_file`, the actual tool in that run.

New runs use context version 32. For verified successful workspace-file exchanges, the archive reader's default `auto` view returns exact saved source text with path, file hash, excerpt hash, starting line and the original full-file flag. It reads no current filesystem path. The explicit `exchange` view retains the entire original arguments/result message. Other tools and unrecognized or inconsistent envelopes still return the exchange. Offsets and literal search apply to the selected view, and the tool explains how to switch views. Partial-file views do not claim to contain the whole file.

Workspace-file archive receipts can also show their saved file identity and range when space remains. These hints do not displace current results or required instructions. Complete original evidence and its permission/integrity checks remain authoritative. There are no new effects, permissions, retries, context limits or deadlines.

## Verification and self-audit

- 90 focused cases pass together on final production bytes: plain source paging, two-reader shared context, partial source/search/continuation, original-exchange access, old version 31, malformed envelopes, exact recall integrity, mixed fresh results, completion protocols and edit evidence.
- 15 recovery cases pass separately, including the new reader's exact definition identity. These are distinct from the 90-case cohort.
- No-model replay reproduces all 36 saved C1128/C1132 projection hashes on their old version. All 31 older reader definitions are byte-identical to the captured originals.
- Thirty saved workspace-read exchanges decode to exact source views. For the original 2,768-character timing helper, archived text was 4,199 characters and its encoded text field 4,573 bytes; the source view's encoded text field is 2,849 bytes. These are text-field measurements, not whole-request or speedup claims.
- The first test draft accidentally requested identical parallel fixture reads, which the harness correctly deduplicated; that test could not then request a second archive entry. Distinct file paths corrected the fixture. Its failed log is retained. The before-source run has three plain-view regressions, one unsupported new-view argument and one unsupported-version fixture; do not call all five independent product regressions.

Old runs keep old definitions, projections and reader text. New results stay within the existing encoded context allocation and saved artifact identity. A forged or inconsistent file shape falls back to the original exchange rather than asserting a source view. Full file hashes are distinguished from excerpt hashes. The source is still untrusted evidence, not instructions. No test or model action is repeated by the reader.

Also documented the C170 clarification: unverifiable edit counts are included in omitted counts. That comment changes no operation behavior. C170/FULL240 remains the current matched audit; the later acknowledgment was read and archived without incrementing it.

This fixes a demonstrated evidence-formatting cost. It does not prove that Qwen will stop rereading, that every page gets an optional hint, or that a workflow completes faster. Next is one bounded UI qualification of corrected reporting against the saved implementation, explicitly separate from C1132's failed original task. The broader harness operation remains active; ratings are unchanged.
