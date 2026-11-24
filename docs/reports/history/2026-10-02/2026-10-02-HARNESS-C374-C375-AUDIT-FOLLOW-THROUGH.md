# Harness audit follow-through: C374-C375

The Claude spot audit was useful. Its real discovery defect, six stale test
cases, public action mismatches and inaccessible candidate inventory are fixed
in source. Source policy remains 2.74.0 / discovery 56 / context 17.
No app/native build, install, activation, download, credentials or model call.

## What changed

- **D1, discovery:** canonical zero test/write allowances now remove the effect
  tools during registry construction. Schema lookup and catalog paging close
  over that same registry. A hidden schema request receives the existing clear
  LookupError instead of promoting a tool outside the routed catalog and ending
  the worker. The unsafe, now-unused post-construction `excluding()` helper was
  removed. Execution permission checks and finite attempt counters are unchanged.
- **T1, six stale cases:** historical enrollment checks pin their own policy
  versions, the current default check expects 2.74, and context preview expects
  the actual canonical-task field. Older-behavior assertions are retained.
- **L2 and current discovery:** six existing GET examples now conform to the
  public enums. The read capability list and public action enum both cover all
  28 current read actions. A new check validates every GET example's action;
  another compares the public enum to the real capabilities response. Unknown
  actions still fail, and outsiders cannot read workspace grants.
- **R1, skill inventory:** inventory is a separate sibling of the capture panel.
  Selecting no workflow, running work, another owner's work, or work without
  outputs hides capture while leaving the owner's saved proposals reachable.
  Archive and confirmed deletion retain their exact owner/hash checks.
- **R2/R3:** missing-copy classification uses materialization's canonical root,
  only after binding validation; missing unrelated state still reports its
  existing error. Duplicate candidate input validation was removed.
- **L1:** corrected exactly the audited 11 + 2 Python and 35 UI-test line endings.
  Python ASTs are identical for the ending-only changes. Other unchanged lines
  remain byte-exact. The minor model-workspaces tail already matches its file's
  majority and was left intact.

No catalog definitions, saved records, grants or model limits were rewritten.
Policies before discovery 56 do not receive task exclusions. This fixes new
discovery execution; it does not silently rewrite a previously blocked run.

## Verification and limits

- D1: all three new regression cases fail before the fix and pass afterward.
  Tests invoke the actual discovery handlers, including a scripted worker that
  looks up an ungranted test tool, receives the refusal, writes its allowed file
  and gets independent approval without starting a test process.
- **142 distinct Python checks pass**: 137 affected routing/discovery/preview,
  contracts and Canvas checks, plus five existing discovery/promotion checks.
  Formatting/boundary repeats are recorded separately, not added to this count.
- **56 distinct UI checks pass**: 13 candidate-panel and 43 parent workflow-panel
  checks. Archive and confirmed deletion are exercised without selected work.
- AR's governed **headed Edge/Playwright** clicked list, inspect, archive,
  include-archived, confirmation and delete. The inspected screenshot shows the
  source panel styled in its workflow context. This uses temporary stand-in
  responses, not installed-app or real-package qualification. Both owned
  browser checks closed cleanly with zero retained workers/resources.
- Only OpenAPI and its manifest changed when regenerating the contract package.
  Both exact generated-file checks pass. No other generated document changed.
- Ruff's one finding is the unchanged pre-existing E731 memory lambda. No new
  lint defect. pyproject.toml retains its recorded SHA-256.
- Self-audit saved all 21 changed source/test/generated files, exact originals,
  final snapshots, explicit line-ending corrections and hashes.

**R4:** reviewed the named `publish_active` path. It finishes learned-artifact
reads before acquiring the package write transaction; it does not hold the
reverse nested write lock described as a possible risk. No demonstrated lock
cycle or new code fix; concurrent publication/delete remains unqualified.

## Efficiency self-audit

The source/UI checks were short and used no model credits. The main affected
Python batch took 44.10 seconds. Avoidable operator errors still occurred:
the new contract test initially assumed every parameter had a name, guessed the
catalog declaration signature, and assumed concrete example paths were templates;
one byte replacement used the wrong ending inside a mixed-ending test file;
the generated-file checks were run before regeneration. All failed attempts are
retained. Two generated checks alone were rerun after regeneration; green suites
were not repeated. The first browser fixture lacked the real parent style
context; its evidence was retained and the corrected fixture checked once.

Adjustment: inspect actual helper signatures and parameter forms before new
fixtures; require a successful edit exit before dependent commands; regenerate
changed contracts before starting their checks. Make source snapshots after the
last formatting correction. No arbitrary timeout or output-budget increase.

## Next focused work

1. A genuine continuing campaign from saved GUIDE, with a bounded local worker,
   independent review, actual useful reviewer proposals, owner admission/decline,
   reuse of finished work and explicit completion. C370's guide remains blocked
   and still has an inaccurate suffix explanation; do not call it accepted.
2. Measure held-out learned-skill benefit, not merely candidate capture/storage.
3. Qualify durable managed-local first-primary startup/restart separately.

Installed/native delivery, clean-machine sign-in, other operating systems and
fair competitor benchmarks remain separate. Harness ratings are not raised by
these defect fixes alone.

## References for review/resume

- [Claude's original audit](2026-10-02-CLAUDE-HARNESS-C345-C369-AUDIT.md), which
  also covers C371/C373 provisionally and reports its own independent counts.
- [Evidence and source snapshots](artifacts/maintenance/harness-discovery-audit-fixes-20261002/source-self-audit.json)
- [Inspected source UI image](artifacts/maintenance/harness-discovery-audit-fixes-20261002/inventory-visible.png)
- [Authoritative ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json)
- [Active roadmap](docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md)
- [Prior exact live outcomes and cleanup](2026-10-02-HARNESS-C370-C373-RESULTS.md)

The packet contains before/final logs, corrections, browser fixture/actions and
cleanup, originals and final snapshots. One-time edit/record scripts are evidence,
not commands to rerun. Current source can advance; use each sealed snapshot as
the authority for its receipt.
