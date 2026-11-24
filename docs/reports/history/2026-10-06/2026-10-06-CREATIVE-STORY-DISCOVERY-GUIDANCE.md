# Creative story discovery guidance (C548)

Two existing examples now disclose capabilities the app already has. The media-page example shows
query music/family audio and explains text filtering before paging, so newer speech recordings
do not have to fill every result page. It does not classify audio quality or guarantee a match.
The production preview example uses its real plan shape, separates schema IDs from capabilities,
distinguishes a discarded preview from a saved production, and explains placing repeated existing
music clips within source bounds. A saved or running production must still be recovered under its
original ID; this does not authorize duplicate generation.

No service code, new filter, permission, API action, catalog, routing policy or budgets changed.
All 238 other examples are identical; total remains 240. Only OpenAPI and manifest regenerate.
All 17 final API-contract tests pass, including an actual registry/store integration: one saved
music result is found before the page cap even with twenty newer speech recordings. The unfiltered
page still returns the newer speech, proving the test covers the observed discovery problem.
Unchanged source/document line endings are preserved.

## Self-audit and corrections

My first edit appended too much help and exceeded the existing 1024-byte notes limit. Validation
and the initial suite failed; I shortened the notes, kept the cap, regenerated, and ran the final
17 tests. The live server stayed on its valid previous snapshot throughout; no model saw invalid notes.
No successful unchanged suite was repeated.

The shadow auditor caught copied labels in C547's frozen acceptance: its base source_checkpoint
still named C543/C544 and a base constraint said no follow-up, while its explicit assistance and
source_fix correctly recorded the one natural continuation and C546. The additive
`c547-acceptance-clarification.json` binds the exact original hash and correct interpretation.
Quality targets and outcome are unchanged. C547 is assisted/retained-context and failed; its
sealed packet is not edited or resealed. C545/C546 independent diagnostic checks are credited
without adding their separate test counts to the coder's app totals.

Next: clean source-only restart and one declared fresh robot-story request. Select from existing
saved assets rather than recover a nonexistent draft, and retain all failures/assistance. No
installed-app, sterile-context, independent perception or learned-skill pass is claimed here.
