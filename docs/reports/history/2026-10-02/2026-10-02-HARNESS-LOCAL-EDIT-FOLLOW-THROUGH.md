# Core harness: C361-C364 local editing follow-through

This report continues the focused `side_auditor` roadmap. Source fixes and live
qualification are distinguished; no app/native build, install or activation occurred.

## Current evidence

- C361, policy2.72/discovery54: dense native Buun Qwen27B at actual16K and reasoning
  off used real tools but failed three LF-only exact searches against CRLF and one
  absent-file write with the empty-file hash. Creation was hidden initially, but
  discoverable through schema lookup. Eight turns were exhausted without an edit,
  test or reviewer. The normal Run and completion notice were saved; status blocked.
- C362: error feedback now explains zero/ambiguous matches and literal CRLF, and
  distinguishes absent creation from an empty-file hash. Four meaningful negative
  cases failed before the change; six final cases passed in7.60seconds. Matching,
  CAS, permissions and attempt limits are unchanged. No automatic normalization.
- C363, fresh2.72 owner: Qwen used that creation feedback to look up `create_file`
  and successfully create `USAGE.md`. Its `clamp_percent` passed six functional
  checks plus the usage check. The eighth, original-byte preservation, failed:
  whole-file writing changed CRLF to LF. One verifier run, no rerun and no reviewer;
  the eight-turn ceiling left the workflow blocked and its notice was delivered.
  The user wording explicitly required appending, aligned with the frozen prefix
  check. This is qualification, not an identical-request causal comparison.
- C364, source2.73/discovery55: a standard `append_text` operation preserves every
  original UTF-8 byte by construction and requires its current SHA. It uses the same
  owned copy, file allowlist, delegated editing role, atomic writer and shared finite
  attempt counter. New lead/worker guidance prefers append for additions at the end,
  replacement for localized edits, and creation for absent files. Older catalogs
  remain exact:54 versions,7,516 real definitions.82 of83 focused cases passed in
  94.18seconds; the remaining check found a stale policy-disposition record. Updating
  only its current version made that single check pass in0.71seconds. Ruff is clean.

C363's56 events/two streams and all eight provider artifacts verify offline.
The original functions' ASTs and the frozen verifier are unchanged. The failed
eight-case test log and its hash are preserved; seven passes are not full approval.
C361's58 events/two streams are likewise verified. Source snapshots and hashes
trace C362 to C364, with unchanged line endings and `pyproject.toml` preserved.

## Speed and resources

Actual C361/C363 worker calls totaled105.0/103.8seconds. Native model loads took
about211/203.5seconds; lead planning also took roughly162/170seconds. The verifier
itself completed in0.001seconds. Source tests took7.60seconds for six cases and
94.18seconds for83 checks crossing real permission, workflow and service boundaries.
There is no evidence here for a test-runner redesign. Do not repeat green suites;
group related live tasks under one load when source changes do not require restart.

Operator mistakes are separate: an initial setup preceded route readiness; a UI
command used the wrong queue suffix; the old browser later expired. Those are not
AR task failures or justification for more product code. C361 has an inspected
active screenshot and a terminal screenshot. C363's terminal capture failed after
browser expiry; it is not claimed as checked. A fresh visible governed browser was
opened for the next source run. C361/C363 owned model/source cleanup is clean;
the3060 workload, Omni, credentials and global WSL were left untouched.

## Next qualification and remaining roadmap

A new normal user request is being prepared in
`artifacts/maintenance/harness-append-text-live-20261002/`, using the same frozen
eight-case fixture, current2.73 source, a fresh owner/copy and Qwen16K. Its result
must be recorded separately. Do not infer autonomous approval from the source tests.

Still required within the focused roadmap: representative local completion and
bounded repair, a longer campaign with nonempty reviewer proposals and lead
decisions, genuinely useful learned guidance with unambiguous held-out pairs and
review/replay/canary, and a durable reviewed first-primary local-load recipe.
Installed/native acceptance, clean-machine sign-in, other operating systems and
fair competitor benchmarks remain separate qualifications. No10/10 or GitHub
leadership claim is made.

## Reference packets

- `artifacts/maintenance/harness-local-edit-live-20261002/`: C361 task, exact grants,
  tool visibility, provider results, verified events, UI observations and cleanup.
- `artifacts/maintenance/harness-edit-feedback-20261002/`: C362 before/final checks,
  two source/test snapshots and the precise error-only change.
- `artifacts/maintenance/harness-edit-feedback-live-20261002/`: C363 frozen criteria,
  normal request, failed verifier, saved files/events/results and cleanup.
- `artifacts/maintenance/harness-append-text-20261002/`: C364 originals/final source,
  meaningful append tests,54-catalog comparison, policy record correction and audit.
- `docs/reports/audits/2026-09-26-four-donor/work-ledger.json`: sole item/receipt ledger.
- `docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md` and
  `side_auditor/START_HERE.md`: execution order and research references.

Edit/setup scripts are one-time evidence. Do not rerun completed assignments or
mutation scripts. Review each slice against its saved final snapshot because the
working source advances in later slices. Independent audits need no app build,
model calls or credential access; test only a concrete uncovered behavior.

## Latest follow-through: C365-C369

C365 exact append passed all eight frozen cases once, preserving original bytes.
Its final recall calls were refused at the existing eight-turn boundary, so the
workflow stayed blocked and no review ran. C366 context17 now discloses no tools
on the already answer-only final turn and retains bounded exact completion facts.
Historical paired tool messages stay readable without advertising new tools;
fresh unoffered calls and malformed histories still fail.101 final cases passed
in25.75s; no extra turns, time, authority or attempt refunds were added.

C367 then demonstrated real bounded local repair: Grok rejected the first attempt
for missing code/usage/tests. Qwen corrected it under the original grant, appended
clamp_percent, created usage and ran all eight frozen checks once. Grok independently
read source, baseline, changes and saved test evidence and approved. Completion
was delivered without operator repair.174 events/six streams and exact file/test
hashes verify. The operator600-second allowance is explicit, not model-owned sizing.

C368 reused that load for a documentation campaign. Qwen saved a guide but then
requested its own ungranted test command. Execution was refused before any process;
no test or review ran, and the campaign remains incomplete.44 events/two streams
verify. C369 addresses the actual mismatch: zero-allowance tests/edits no longer
appear in a new-policy task's registry. Canonical grants drive disclosure, schema
lookup and actual execution/preflight composition; execution checks remain intact.
Policy2.74/discovery56 preserves55 old catalogs with7,667 real definitions.

Final C369 checks:147 Windows cases passed; two native-containment cases passed
on Linux in7.09s after correcting a stale Grok response fixture. That fixture had
omitted its required fixed content/calls fields; the production parser was correct.
Temporary existing pytest files were removed; no install, download or real CLI call.
Twelve source/test/config paths, unchanged line bytes and pyproject.toml verify.

C370 is a fresh normal campaign carrying forward the saved guide on the new policy.
Its outcome is pending. It must prove useful reviewer proposals/lead decisions or
report their absence honestly. Do not repeat the completed coding test or old green
suites. Useful held-out learned utility and durable managed-local first-primary
remain open; installed/native and clean-machine qualifications stay separate.

### Speed self-check

Test time is not the dominant delay:101 cases took25.75s,147 cases126.08s, and
the exact two Linux cases7.09s. Native model loading takes about204s; lead planning
about158-172s; C367 native/reviewer calls totaled146.12/112.30s. C367/C368 shared
one load. Guessed operator paths, premature route requests and helper-shape errors
are recorded separately and corrected; they are not reasons for speculative
product code. Checks stay targeted and use final bytes, without repeating passes.

C365 cleanup is clean. C367/C368 shared model/source/browser cleanup is clean;
C370 has its own resources.3060, Omni, guardian and credentials remain untouched.

Additional packets: harness-append-text-live-20261002(C365),
harness-final-answer-boundary-20261002(C366), harness-final-answer-live-20261002(C367),
harness-reviewer-campaign-live-20261002(C368), harness-task-tool-scope-20261002(C369),
and harness-scoped-campaign-live-20261002(C370 pending), under artifacts/maintenance.

## C370-C373 now closed

See [current outcomes and next focused step](2026-10-02-HARNESS-C370-C373-RESULTS.md).
C370 pending notes above are historical. False terminal cleanup latch source-fixed;
Grok lead discovery failed before any worker. Owned model/source/browser are clean.
No campaign/learning completion claim. Final36+4affected checks pass.
