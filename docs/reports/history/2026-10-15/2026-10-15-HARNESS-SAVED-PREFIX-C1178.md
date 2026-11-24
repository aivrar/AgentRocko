# C1178: exact saved local prompt diagnosis

No production changes, model calls, app launches or tests. This is an offline replay of C1174's 19 captured local requests, not a new speed benchmark.

The current selector reproduces all 19 selected tool definitions exactly from the complete union of the saved canonical definitions and projected messages. All request hashes match the sealed C1174 packet. Transient host status already appears last, as a user-status message, in all 19 requests. The original user assignment and its selection terms remain unchanged within each of the three worker attempts. There is no justification for another status-placement or task-keyword fix.

Across 16 adjacent calls, the seven unchanged tool-definition lists all have positive measured `cache_n`; the nine changed lists all have zero. Thirteen message histories otherwise append exactly. This association does not establish tokenizer-prefix equality, causation or an achievable wall-time saving.

The replay identifies a concrete source of avoidable expansion: when the first relevant optional schema exceeds the ordinary 6,881-byte target, the selector raises the entire optional page to the full available ceiling. In one saved turn that becomes 22,970 bytes, adding five other schemas. As evidence fills the context, those schemas leave again. Required, used and explicitly discovered tools have separate protections; these must stay intact.

An in-memory one-expression experiment, allowing only enough extra room for the first complete optional schema, reduces summed schema bytes from 168,590 to 149,610 (11.3%) over these same 19 inputs. Identical adjacent lists rise only from seven to eight. This is modest: it does not solve overall efficiency. Some tools used by the historical model would need discovery under the smaller page, so this is not a replay of its behavior or proof of a faster completed task. No prompt text, reply ceiling or true context limit was changed.

Next: apply this narrow allowance only to newly started mediated workspace-edit worker runs, preserving chat planning's existing multi-schema allowance and saved policies. Test complete leading schemas, required tools, discoverability, actual envelope limits and saved replay. Then use a distinct useful UI task to assess behavior; do not repeat C1174 merely for a better score.

Shadow C202 joined report and message were whole-read and archived exactly. Report: 18,356 bytes, SHA-256 `d8fa65971556f75b0b5fba44fbd71aba930bf34adf26814b8c61e9c6dc7bd3a8`. Message: 6,192 bytes, SHA-256 `9e180255a82165c5984ee61deba302ec27da319020296fd716d4fe98062e371a`. C1176 remains assisted completion, and C1177 remains diagnostic-only. Ratings remain unchanged.

Evidence: `artifacts/maintenance/harness-saved-prefix-diagnosis-20261015/`. The first replay helper correctly refused differences caused by the optional schema-ID enum's description; the reconstruction was corrected to restore both the enum and its original description, then matched 19/19. No production code was changed to accommodate that helper.
