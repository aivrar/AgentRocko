# Review evidence efficiency — September 12, 2026

Harness-only direct Codex work; application repairs remain deferred. Source198 is
superseded by installed source199/native197/guardian171.44 focused checks passed
in7.642s, no surviving threads. Installation took52.305s; runtime verification0,
manifest14ed6d7581284037017f5f265f11d8ce258939040c08800b7d0ea3cdc0d5c7c6.
Automatic native acceptance failed at240.020s on Settings timeout. One explicit
Retry Settings succeeded in1.360s; detailed self-model/resource checks and actual
saved-candidate summary then passed, with the missing4096-byte diagnostic excerpt.
This is assisted startup recovery, not automatic acceptance. No model latency gain
has yet been demonstrated.

New issue REVIEW-SUMMARY-DIAGNOSTICS-60: task60's baseline completed with an invalid
test outcome (six test errors), but execution_summary emitted failure_log_tail only
when the outer execution outcome was failed. The saved summary omitted its useful
diagnostics. Grok then read the larger baseline log, including overlapping pages.
The qualification summary already included the candidate's failing test traceback.
Descriptions also instructed reviewers to read review_state despite review_summary
already including the same identities, contributing an unnecessary second read.

Candidate199 supplies the existing bounded diagnostic excerpt for completed invalid
baselines and reproduced regressions, and refreshes baseline summaries from their
exact verified logs during review. This supports old saved candidates without
reexecuting checks or rewriting journals. The existing 128KiB summary input limit,
4KiB UTF-8 excerpt bound, log size/hash/path verification and review authority remain.
Missing or oversized summaries retain the existing explicit fallback to paged logs.

Review instructions accept review_summary as the state source, reuse its excerpts,
and distinguish rejection on a verified blocker from the full review required for
approval. The independent reviewer still records its own verdict and actionable
findings. No automatic verdict, hidden approval, retry loop, deadline increase,
new scheduler, persistent cache or external dependency is introduced.

Qualification covers real contained baseline behavior, bounded/Unicode excerpts,
old-summary refresh, unchanged journals, altered-log rejection, typed tool authority
and candidate qualification/review gates. A single saved-candidate review trial may
test the installed harness; it must not create or repair an application candidate.
Task60's failed trial is retained. Improvements to model latency remain unproven.

QA-SAVED-EVIDENCE-KIND-61: the tester explicitly requested a plain worker capsule
with operation.repository-self-build.worker, whose authoring capabilities require
a sub_orchestrator. The host correctly rejected create_workflow. Main subsequently
made one schema and four contract reads, then reported that it could not queue the
requested workflow.194.480s elapsed; resources0. Two capsules were created, but no
workflow, child execution or independent review occurred. This is a test-setup
failure, not a Grok failure or grounds to relax the author capsule requirement.
Trial62 corrects only that capsule kind with fresh identities and the same saved
candidate. No code authoring or validation is requested; this is harness testing.

COLD-SETTINGS-199 diagnosis: a bounded read of the existing diagnostic log places
5.865s in the Settings start-audit path, followed immediately by
capability.deadline_exceeded. Its observability append spent3.505s waiting for the
writer lock,1.224s committing,0.635s inserting and0.496s checking duplicates.
Other startup audit deliveries took up to17.959s, including12.028s in the operation
log sink. The service checks remaining lifetime after start-audit delivery, before
calling the handler. This identifies synchronous audit persistence as a concrete
contributor, not a Settings handler defect or evidence for raising its timeout.
Evidence:native199-startup-window.json. No canonical database reads were used while
model work was active. A bounded durable logging fix remains open; no audit records,
integrity checks or request deadline guards have been removed.

Trial62 settled blocked at the independent-review task deadline, delivered470.127s,
resources0. Exact audit117events/38artifacts, none missing, canonical writes0,
indexed snapshot1.642ms. Grok used review_summary once, two diffs and one file read:
four review tools versus ten in60, with no duplicate state/log reads or schema lookup.
Three completed Grok model calls took33.474s,11.577s and83.786s; its fourth call
exhausted the remaining task budget. No candidate review was recorded. This proves
reduced evidence reads, not reliable Grok independent review or faster completion.
CLI usage reports completion tokens separately from the parsed visible content;
the4727 reported on the third call is not4727 characters of visible review text.

The first QA effect classifier incorrectly treated main's generic self_build.manage
action=candidate read as a write. Corrected analysis-v2 parses the exact read action;
no candidate build/test/promotion effects occurred. The first receipt is retained.

Trial63 tests a different role assignment on the SAME saved candidate: Grok4.6xhigh
performs the bounded evidence read, Codex independently reviews. This is explicit
assisted recovery/role qualification, not automatic fallback or another Grok-review
retry. Existing deadlines and no-build scope remain.

Trial63 PASSED the review-only objective in 286.767s through delivered completion
and all four tracked resource counts returning to zero. Grok made one saved
candidate read and produced the requested evidence. Codex read review_summary,
both changed diffs and recorded native-review63-independent-rejection against
qualification-292c3c11279a38fd74aa008a8ce92ad9. The host applied the independent
rejection; the candidate remains rejected. The strict workflow review approved
completion of the evidence-only assignment, explicitly preserving the candidate's
failed qualification and invalid baseline. No candidate code, tests or promotion
were run. The audit verified 121 events / 40 artifacts, no missing operations,
canonical audit writes 0, snapshot 1.930ms. Grok's two model calls took 26.279s and
48.137s. This single successful role pairing does not qualify automatic role
fallback or general unattended code repair.

The first terminal screenshot caught the last UI update in flight. A later native
inspection, without refresh, showed Ready and the final findings; the composer
was empty. Evidence: native63-settled-chat.png/.json and native63-review-analysis.json.

DELIVERY-FEEDBACK-63: the delivered response retains model-written text saying
completion is currently delivering. Its snapshot was true during composition but
is misleading afterward. The same response reports incomplete assignment-history
coverage; saved worker/reviewer results were accessible. Verify exact assignment
access rather than treating this wording alone as proven archive data loss. Both
findings remain open in the scorecard; the actual live status does settle correctly.
