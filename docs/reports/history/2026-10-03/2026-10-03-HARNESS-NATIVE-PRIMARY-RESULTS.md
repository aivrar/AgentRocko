# Harness native-primary results and next focused work

2026-10-03. C389-C392 continue the active harness roadmap. Claude's spot audit
was already handled in C374/C375; it did not pause this operation. No app/native
build, installation, activation, download or credential access occurred here.

## Delivered in source

Models > Connect can retain an exact existing saved native load setup as the
primary chat route. The selection survives restart without loading weights or
reserving a GPU. Models > Load still requires explicit review. Dispatch uses the
existing fleet, its measured context and pinned configuration/generation, with
caller-specific replay. Completed replies do not require the model to stay loaded.
API/CLI primary choices remain exclusive; unrelated reviewer settings survive.

A new explicit implementation self-model `view=harness` reports configured
defaults in 492 bytes in the live run. The default full view remains available.
Its scope explicitly excludes current-call/observed model identity. New policy
2.75 / primary role 1.12 prefers this small read for setup; discovery remains56.
Old saved sessions were not silently upgraded. This test explicitly rebound its
inactive root conversation through the normal API.

The live restart exposed a new status-type defect: the native primary alias
reported a private-worker generation as a fixed non-worker route. The Load page
then failed validation. It now reports the existing managed-private-worker kind;
the validator, generation and publication checks are unchanged. Loaded and stopped
generations pass the actual status reducer in a regression test.

## Actual UI / model results

Fresh private settings began at revision zero with no CLI or endpoint. The headed
AR Playwright UI saved the existing Qwen/Buun setup at revision one. Restart kept
the choice but did not load it. The model used the 3090 only,16K measured context
and capacity1; the unrelated3060 workload was preserved.

First setup turn: eight native provider calls,82seconds, no useful answer. The
model paged through the20KB full self-model and returned XML-like tool text on its
last tool-free turn. That text was not executed. This qualified dispatch, not
ordinary setup-answer quality, autonomous coding or independent review.

After the compact-view repair: three provider calls and three real reads,
43.60seconds overall /41.11seconds aggregate model latency. Qwen described the
requested route separately from defaults, inspected actual saved setup/hardware,
and asked useful setup questions. The headed answer screenshot was inspected.
No workers, reviewers, edits, tests or campaign were run by this chat.

One advice defect remains: it offered same-model review even though the user asked
for independent review. The harness still enforces independence; this was advice,
not a reviewer assignment or permission bypass. Fix its guidance in the next
coherent source batch and verify with the next relevant run, rather than reload
the model for a single sentence. Missing fixed-reviewer configuration is also
not evidence that no CLI/pool reviewer can be configured.

The second successful load took206.72seconds as observed after submission. The
earlier successful load observation was169.71seconds. These are startup/load
times, not app builds or inference times; they are not enough to establish a
throughput regression. The model was released through the normal UI. The immediate
status was stopping; the later whole-product shutdown confirmed complete release.
The repaired Load page accepted the generation-bearing unpublished status.

## Verification and self-review

- Initial native-primary source:69 final runtime,55 UI and17 relevant boundary
  cases pass. Earlier116 existing settings/bootstrap cases passed; corrected new
  fixture cases are covered in the final native tests.
- Compact/status source:118 distinct targeted cases covered by final runs:
  28 compact/routing,45 chat/API,2 fabric and43 native/status/bootstrap cases.
  No full suite or app build was needed. Draft failures remain separate evidence.
- The old self-model test pinned policy2.14 and obsolete counts; it now checks
  projection of the actual supplied policy. The phase-disposition reference is
  synchronized to2.75. Published API documents regenerate with the explicit view.
- No new Ruff findings. The existing E731 in memory help is also present in the
  saved original; it was not changed. Changed status/tests lint cleanly.
- Twelve initial files /18,058 unchanged lines and thirteen follow-up files /
  17,831 unchanged lines preserve exact bytes, including endings. pyproject stays
  `2a7c58710a429ca95a668407bff1a14b0ec5313b316464b6a898bc0220cace8d`.
- First export:61 verified events /2streams /18public artifacts. Final export:
  91verified events /3streams, including the first run. Only6artifacts and3provider
  calls belong to the new turn; totals are not added together.
- Final source shutdown is clean: no survivors, resource leases/process/activity
  bindings or cleanup-required records. Both headed browser stops are clean.
  3090 returned to0MiB;3060 work and unrelated Omni were untouched.

## Operator mistakes and limits

The first source seed lacked runtime metadata. A reused test broker then correctly
refused a load. The corrected private state/database uses actual installed
qualification metadata. Earlier selector, shell-quoting, stale-waiter and guarded
edit mistakes remain recorded. One rebind used the wrong POST path and returned404
before effects; the correct `/orchestrators/actions` succeeded. No failure is
counted as model work or a pass, and no submitted effect was silently repeated.

This is source qualification using existing installed runtime/model files, not
fresh-machine installation, native/installed acceptance, cross-OS coverage, a
general local-orchestrator benchmark or a claim of superiority/popularity.

## Next focused work

1. Clarify independent review versus same-model self-check, while preserving exact
   model-identity checks and saved-policy behavior. Group with the next real task.
2. Admit genuine reviewer suggestions into a second version of the same bounded
   campaign, with owner decisions, reuse, independent review and explicit finish.
   Prior game suggestions exist; their admission is still unproved.
3. Qualify a useful learned procedure on the existing20held-out paired gate only
   after identifying a representative recurring unfixed family. Do not fabricate
   an easy trial or call an inert candidate learned/active.

## Evidence / resume

- [Initial selection, replay and failed-quality packet](artifacts/maintenance/harness-managed-local-primary-20261003/README.md).
- [Compact read, lifecycle fix and actual UI result](artifacts/maintenance/harness-compact-self-inspection-20261003/README.md).
- [Active harness roadmap](docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md).

Both packets retain originals, final snapshots, hashes, failed drafts, exact test
logs, UI commands and saved transcripts. Do not rerun one-time edits or successful
checks. No broad completion rating or unrelated donor item is closed by this slice.
