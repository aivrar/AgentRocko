# Skill discovery audit follow-up: C430-C431

2026-10-03. Claude's C429 review is accepted and its actionable findings are
fixed in source. This follow-up supersedes the affected claims in the C429 report;
the original report and sealed evidence remain unchanged. No app build, package,
installation, activation, download, model call, credentials, WSL change or browser
launch occurred.

## Findings and disposition

| Finding | Result |
| --- | --- |
| D1: saving the same proposal after relocating state fails | Fixed. Replay decodes through the existing portable record validator, verifies the relocated immutable content, and preserves the original identity, importer and timestamp. A Windows same-OS move followed by the exact import now returns the original record as a replay. |
| D2: a legacy inbox over 128 cannot be opened or cleaned up | Fixed. Keyset pages scan at most 128 records with one lookahead and return at most 16 matches. Empty search pages continue instead of hiding later matches. A real 130-package legacy import is searchable, inspectable, archivable and deletable. New captures still stop at 128 per owner; deletion below that limit enables another capture. |
| D3: a short result page verifies 16 publications anyway | Fixed. The catalog passes its remaining result slots to the existing qualified-publication reader, including mixed-source pages. Publication qualification and content verification are unchanged. |
| D4: the longest valid reference ID cannot be used as a cursor | Fixed. The accepted reference key length is 145 characters; the overall 256-byte cursor limit is unchanged. Paging through a maximum-length reference passes. |
| D5: pending-cleanup count varies with search words | Fixed for proposal/inbox discovery. The count is computed for the owner before keyword filtering, independently of the current page and query. Other owners see their own count. It is not a global count for unrelated source-only catalog pages. |
| D6: a successful library retry leaves a stale error | Fixed. Successful lazy and full loads clear the prior error. The full donor loader reuses an already verified behavior library instead of constructing it again. Existing locking and deferred archive initialization remain. |
| D7: five files have new LF lines within original CRLF text | Fixed. Only line endings introduced in C429 were repaired to the original CRLF convention. The other text and all older tool definitions are unchanged. |

No discovery result activates a skill or grants tools. Metadata listing remains
owner-scoped; exact inspection verifies the content. Candidate deletion still
requires explicit archiving and refuses qualification/publication references.

## Verification

- Before fixes: the new regression module produced **9 failures and 2 passes**.
  These are saved reproductions, not current failures. A stand-in continuation
  in the publication test was then corrected to avoid an unrelated candidate
  branch; the final tests are recorded with their exact source hashes.
- Final Python: **84 passed**: 80 skill/package/learning cases, including all
  11 new cases, plus four existing donor-loader/self-awareness integration cases.
  These disjoint checks took about 96 seconds combined.
- Final UI client/panel checks: **51 passed**. UI behavior and layout did not
  change, so the successful C429 browser exercise was not repeated.
- Lint: all changed Python files and the new regression module pass.
- **8,178 application-tool definitions** across discovery versions **1-58**
  match the saved pre-fix generator, with all 64 application capabilities
  available. Policy **2.78.0**, its fingerprint and authority rules are unchanged.
- OpenAPI and the API manifest regenerate exactly; the manifest covers the
  existing 120 schemas. The first proof-helper attempt omitted the published
  trailing newline; correcting that helper resolved its assertion without
  changing any contract or production file.
- Each final test receipt is checked individually against current source bytes.
  Earlier test identities are never overwritten by merging later receipts.
  The predecessor packet is checked by file hashes without opening its SQLite
  fixtures. The new packet contains originals, a diff, hashes, commands and logs.

## Corrections to C429 and remaining qualifications

Claude's final rerun confirms C429's **187 Python and 51 UI** results. C429's
initial checks and browser exercise used an earlier `skill_catalog.py`; the
follow-up covered its final change, but the claim that every earlier run used
the final bytes was too broad. Claude's rerun closes that gap. Those prior counts
are not added to this follow-up's totals, and the browser check is not relabelled
as having run on later source.

Same-OS state relocation now covers exact proposal re-saving as well as reading,
inspection and cleanup. Windows-to-Linux relocation is not qualified. Narrow
observe-only specialist roles still have their existing action sets; this slice
does not widen them to include catalog discovery. Qualified public metadata
remains readable through the catalog, without exposing instructions or relaxing
activation checks. The old routing-version assertions noted by Claude were
already corrected in C429 and need no further product change.

**B12-04 learned-skill utility remains in progress.** Discoverability and storage
correctness do not prove that a learned procedure improves model performance.
Representative creative-workflow skill use and installed/native acceptance stay
on their existing roadmap; this bounded repair slice is complete.

## References and handoff

- Independent review: [Claude C429 audit](2026-10-03-CLAUDE-SKILL-DISCOVERY-C429-AUDIT.md)
  and [its evidence index](artifacts/maintenance/claude-skill-discovery-c429-review-20261003/README.md).
- Original slice: [C429 result](2026-10-03-SKILL-DISCOVERY-EFFICIENCY.md).
- New exact evidence: [packet index](artifacts/maintenance/skill-discovery-audit-fixes-20261003/README.md),
  `source-changes.json`, `source-review.diff`, `self-audit.json`, `manifest.json`.
- Production behavior: `src/agent_rocko/agent_skill_packages.py`,
  `skill_candidate_inventory.py`, `skill_catalog.py`, `orchestrator_fabric.py`.
- Regression coverage: `tests/foundation/test_skill_discovery_audit_fixes.py`.
- Formatting-only repairs: `harness_routing.py`, `mediated_application_services.py`,
  `mediated_tool_builtin.py`, `mediated_tool_contracts.py`, `ui/governance-client.js`.
- Current progress authority: [four-donor source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md)
  and `docs/reports/audits/2026-09-26-four-donor/work-ledger.json` receipts C430-C431.

One-time preparation/edit/record scripts in the packet are historical records,
not commands to replay. No running test server or model resources remain.
