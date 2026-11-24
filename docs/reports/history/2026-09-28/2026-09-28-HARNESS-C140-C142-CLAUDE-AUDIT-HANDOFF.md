# Harness C140–C142 audit handoff — 2026-09-28

**C146 update:** [Claude audited C140-C145](2026-09-28-CLAUDE-HARNESS-C140-C145-AUDIT.md), including C142: no defects and no changes. [Acceptance receipt](artifacts/maintenance/harness-c140-c145-audit-acceptance-20260928/RESULTS.md). Pending-review statements below describe the original checkpoint and are superseded by this update.

## Authority and scope

The current source of truth is
[2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md),
generated from [work-ledger.json](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
[HARNESS-AUDIT-INTAKE.md](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md)
tracks the harness findings. B09-03 remains open; these receipts are not a whole-app
or 10/10 readiness claim.

Work directly on the harness. AR must not repair its own harness. Preserve user
changes and exact source line endings; use these saved originals and receipt hashes,
not the dirty Git tree as a baseline. No speculative cleanup or unrelated donor/UI
work. No broad/repeated testing of already-passing code. No application build,
packaging, install or activation without permission. Keep the installed guardian
stopped: native rollback fixes are still source-only. Do not touch user LM Studio,
Omni WSL or unrelated processes. No downloads were needed for this slice.

## What changed

**C140:** accepted Claude's clean C137–C139 audit after checking all 14 current and
saved-original identities, line endings and root pyproject. No product code changed
for audit acceptance, and accepted test evidence was not rerun.

**C141:** a fresh read-only workflow independently reviewed the retained Qwen repair
and delivered its approval back to its owner. No second repair or test execution.
The original blocked workflow is unchanged. Sol medium led/inspected; Astra medium
reviewed. The reviewer actually read the current file, original, changed-file
comparison and saved test receipt with its exact command. Its approval and automatic
owner return are supported. Total driver interval 289.934s, 19 model turns.

Important limitation: the inspector reported blocked, not success. Its capsule had
only `workspaces.read`; the owner chose the application-service worker phase, which
cannot see typed repository readers. The generic reader's help told it to query
`contracts.read`, absent from that capsule. It tried discovery then an empty request,
which failed correctly. The reviewer independently obtained the actual evidence
using its repository read tools, and the lead disclosed the inspector's limitation.
The driver's top-level `passed` therefore proves review/delivery, not every stage.

**C142:** fixed that narrow discovery gap by giving the existing generic workspace
read tool four exact read-only payload examples. No capability or role permission
is widened. The separate contract tool is mentioned only when available. New
policy 2.47 / discovery35 preserves older versions and catalog fingerprints. Updated
the policy's machine-readable disposition and current-version test expectations,
including the stale conversation expectation from31. No handlers or effect limits
changed.

## Verification and files to review

- [C140 acceptance](artifacts/maintenance/harness-c137-c139-audit-acceptance-20260928/RESULTS.md)
  and [Claude's report](2026-09-28-CLAUDE-HARNESS-C137-C139-AUDIT.md).
- [C141 results](artifacts/maintenance/harness-saved-verification-20260928/RESULTS.md),
  `verified-evidence.json`, `inspect-saved-repair-output.txt`,
  `review-saved-repair-output.txt`, and `saved141/` event/results files in that folder.
  `continue_saved.py` is the actual live driver; `collect_evidence.py` only exports
  saved results. Do not rerun the driver on the same persistent state.
- [C142 results](artifacts/maintenance/harness-workspace-read-discovery-20260928/RESULTS.md),
  `source-identities.json` (all 11 changed files), `changes.diff`, `originals/`,
  `legacy-workspace-hashes.json`, `new-tests.txt`, `related-tests.txt`,
  `policy-ledger-test.txt`, `lint.txt`. `edit_source.py` is a one-time edit record;
  do not rerun it. The new test file is
  `tests/foundation/test_workspace_read_discovery.py`.
- Previous [C137–C139 combined handoff](2026-09-28-HARNESS-C137-C139-CLAUDE-AUDIT-HANDOFF.md)
  links the original repair, model failures and strict-response correction evidence.

C142 has 116 distinct focused passes: 6 new, 109 initial related, 1 corrected policy-ledger
expectation rerun. Ruff clean. Failed development attempts are explained in RESULTS;
no full suite, Linux pytest installation, UI check or post-fix live models.

Review especially disclosure reachability under the application-service worker role,
unchanged authority, exact old catalogs, and the distinction between C141 reviewer
success and inspector failure. The new tests run the advertised payloads against the
real service rather than merely asserting help strings. Test command execution uses
the existing fixture runner and is not a live model/test qualification.

## Remaining and next useful step

1. A short current-policy live inspection can verify the C142 guidance on a real
   worker when useful. Use existing repair/test evidence; do not rerun Qwen repair,
   tests or the already-accepted independent review just to repeat green evidence.
2. Keep owner polling as an observation. C141 explicitly prompted waiting for the
   notification, so it does not establish spontaneous avoidance of status polling.
3. The recursive legacy-catalog assertion is unresolved. Actual scoped hash is
   `9ad04ef3ff023460520672047684393a0044b6bd9f56e298e84962c20734cdff`
   versus expected `be0e32f393c89ce231614c3d926e64f17f4f8155307deaead9b9542c68c858e3`.
   Its create-tool hash and legacy primary role match. **There is no Canvas tool in
   this test registry**, so the historical Canvas-only delta is insufficient reason
   to repin. Establish the actual historical difference first. No production
   compatibility claim was made from an unexplained hash.
4. Seventeen Linux-specific tests remain unqualified because Windows cannot exercise
   them and the available Linux runtime has no pytest. C138 recovery is covered
   deterministically; no live malformed-answer correction occurred.
5. Broader B09/B10 installed acceptance and unavailable Apple/other-Unix target
   remain. No guardian, startup, provider or all-model readiness claim is added.

After C141 export, runtime reported zero resources, activities and threads; temporary
CLI credentials were removed and only `linbox-Agent_Rocko` was stopped. Omni WSL
remained running. C142 needed no service/model process. Root pyproject SHA remains
`2a7c58710a429ca95a668407bff1a14b0ec5313b316464b6a898bc0220cace8d`.
