# C1044: dependent-worker context and resource observation

The current source corrects excess research evidence in dependent workers and makes unknown resource refusals diagnosable. R14 remains blocked; this is not a new live research success.

## Changes and verification

- New workflow context11 gives a dependent worker its predecessor's output without automatically attaching all of that predecessor's web pages. A research worker repairing its own result still gets exact saved sources, and independent reviewers still get the direct research source bundle. Saved contexts9/10 retain their behavior. Six prompt cases cover initial work, repair, old versions and direct review; the large source fixture stays out of the new synthesis prompt. This establishes prompt scope, not actual small-model quality or fit.
- Resource refusals now distinguish fixed causes such as Windows counter timeout, command failure, malformed response, stale sample and GPU counter failure. The browser exposes only an allowlisted code, never exception text, private paths or counter payloads. Unknown observations still refuse admission. No thresholds, probe timeouts, healthy-cache policy, reservations or grant accounting changed.
- Campaign regression cases now include a completely exhausted grant: foreign saved evidence never creates a remaining-fetch exemption. Owner mismatch and total evidence-size refusals are also tested. The accepted repair/reviewer-fallback cases preserve exact earlier evidence and do not perform another HTTP call.

110 distinct targeted cases pass on final relevant bytes: 60 unchanged passing cases from `test-final-a.log`, the six corrected diagnostic cases in `test-diagnostics-final.log`, and 44 workflow cases in `test-final-b.log`. Four diagnostic cases initially collided with the previous case's intentionally cached refusal; an isolated fixture fixes the test, without changing production refusal caching. The six-case file was rerun, not the successful unrelated suites. Before-fix runs reproduce the missing dependency boundary and diagnostic behavior. All intermediate logs remain available.

56 sampled old workflow prompts/citations match the exact preimages, including contexts9/10. This is a sampled prompt comparison, not a whole tool-catalog audit. F lint passes; unchanged lines retain exact bytes/endings in all 11 changed/new source and test files; `pyproject.toml` is unchanged. Self-review checked context-version consumers, own-output versus dependency citation handling, foreign-owner/cap checks, diagnostic privacy, refusal caching and GPU-thread cleanup.

Three read-only Windows/WSL observations before this edit all succeeded in 1.42-1.63 seconds. They did not reproduce R14's unknown-resource refusal. Its historical underlying cause is still unknown; the new codes will distinguish the next occurrence. No performance improvement or stale-counter acceptance is claimed.

## Audit and next step

Shadow C116's entire letter and linked report were read; their hashes, sizes and exact archived letter location are in `audit-C116-ack.json`. The dependency expansion and exhausted foreign-source cases above address the material scope concerns. Its observations about archive navigation and unmeasured prompt-cache cost remain useful next directions.

No model, app, browser, build, installation or activation was started for this slice. Earlier live records and sealed packets remain unchanged. Continue with compact saved-page navigation: first inspect what a local worker actually sees after rollover, then change it only if a minimal receipt can avoid needless refetching without substituting cached content for a fresh request. General unknown-source success, controlled concurrency speedup, useful learned-skill improvement and installed/other-hardware qualification remain open.

Evidence: `artifacts/maintenance/harness-research-admission-20261013/` and `checkpoint-C1044/manifest.json`. Canonical progress: `docs/reports/audits/2026-09-26-four-donor/work-ledger.json` and `HARNESS-ACTIVE-ROADMAP.md` alongside it.
