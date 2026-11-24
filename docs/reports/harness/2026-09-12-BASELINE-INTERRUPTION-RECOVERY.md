Agent Rocko: baseline interruption recovery, 2026-09-12

This slice addresses BASELINE-RECOVERY-01. Previously, a baseline comparison saved
"running" without the owner, admission or finalization evidence needed to recover
after its process exited. The same baseline call can now finish recoverable records
under the original candidate execution lock. Recovery never dispatches native work.

The journal saves the producer PID/incarnation and exact comparison-directory name
before creating the directory; the immutable resource request before admission;
the admitted receipt before execution; and the native result before verification.
A finalization checkpoint preserves the verified result across directory cleanup.
This uses existing H1 locks, H2 admission and native execution, ordinary atomic
journal writes and an owned directory. There is no new retry loop, model routing,
process-killing heuristic or background recovery framework.

| Interrupted boundary | Recovery behavior |
|---|---|
| Before admission | Records failed/interrupted with unknown outcome; no execution. |
| Admission completed before execution checkpoint | Reads the exact saved request; releases only that unused reservation after ownership proof. |
| Execution may have started | Waits for terminal resource state and exact recorded child exit; closes as unknown, never as passing test evidence. |
| Native result saved before verification | Verifies the saved log and comparison-tree identity, then computes the result. |
| Result verified before comparison-directory cleanup | Finishes cleanup and records the same result. |
| Recovery itself interrupted | Reuses its durable original resource phase and pending finalization. |

Live or unreadable producer/child identities, nonterminal resources, changed requests
or fences, escaped directories, missing verification files, cancelled admission and
failed journal writes remain blocked. Legacy running records without owner evidence
remain inspection cases. A crash in the spawn-before-process-binding interval is
also still blocked when there is no recorded process; terminal lease status alone
does not prove that launch outcome. Active execution resources are not forcibly
reclaimed by this change. These limits prevent unsupported cleanup or repeat effects.

Two scoped broker reads support this: exact request lookup without readmission or
renewal, and process bindings filtered by the specific lease. Recovery compares all
receipt coordinates except the advancing broker revision, which must not decrease.
The request, lease, fence, admission time and reservation remain exact. Model-facing
baseline summaries omit internal execution-owner and directory records. The existing
action, authority, approval requirements and routing policy remain unchanged.

Cleanup failures now clear regression_reproduced, so a failed result cannot claim a
reproduced regression merely because assertions were seen before cleanup failed.
Ordinary terminal failures with incomplete file cleanup still require inspection;
this slice primarily adds hard-interruption recovery for the saved running states.

Qualification: 41 focused checks, including 15 recovery cases, passed in 20.02s
pytest / 20.381s wrapper, with no
remaining test threads. This includes four actual subprocess exits that bypassed
Python cleanup, followed by recovery under newly acquired execution ownership; two
of those cases ran the production Linux baseline sandbox and recovered exactly the
saved native result. Other cases cover cancellation, legacy records, request/fence
mismatch, live children despite terminal broker state, recovery cleanup/write failure,
directory escape, saved-result reuse, ordinary baseline/cancellation behavior and
the existing tool/approval boundary. Providers/models were not used.

The development run caught an overly strict comparison against a terminal broker
receipt whose revision had advanced. That comparison was corrected without relaxing
immutable identity checks. Source158 then passed 40 checks; inspection identified
the recovery-during-recovery phase issue and the unrecorded directory-creation window.
Source159 includes both corrections and passed the final 41 checks. Only source159
was installed; no source158 installation or UI suite rerun was performed.

Source159/native141/guardian112 is installed and accepted. Normal native shutdown
returned HTTP 200; exact native processes exited and the AR distro stopped.
The single installation took 35.914s, with installer and installed verification exit 0.
Manifest: `a3fb2722afba864fc71ea097ead661d10e74af8ed9a6cb281157fd3d8c0ebc7d`.
Launcher6844 started at `2026-09-12T12:50:05.3519995Z`. Native/guardian executable
identities and routing2.13.0/discovery7 are unchanged.

Native acceptance observed Ready at158.722s/full183.621s from observer start,
no page errors and all four tracked resource counts zero. Chat was restored with
an empty draft and its screenshot inspected. These are observer-relative timings,
not a demonstrated startup improvement. No UI production code changed.

One installed-app replay-only call reused main41's already completed baseline,
after verifying its saved completed state and idle resources. Baseline plus review
summary took 5.622s. The returned baseline matched the previous stored result
exactly apart from replayed=true: same original completion times, native log hash,
7 tests/2 assertion failures/0 errors or skips. Qualification and independent approval
were unchanged, and resource counts remained zero. No baseline execution, qualification,
review or model call was repeated. The existing native baseline helper now accepts
--replay-only; no new browser or helper framework was added.

Time: started12:32:07 UTC; native acceptance, screenshot inspection and saved-result
replay were verified by12:54:06 UTC (about22 minutes), before final documentation.
One installation; no new model calls, local loads or OpenRouter spending.

Remaining evidence gap BASELINE-EVENT-WINDOW-01: the existing completion code writes
the authoritative terminal journal before its H1 mirror event. A hard exit between
those writes can leave a saved terminal result without that event. Baseline replay
still prevents a second execution; this mirror-event gap is recorded separately for
the next interruption consistency pass, not represented as fixed here.
BASELINE-CLEANUP-TERMINAL-01 also remains open: an ordinary cleanup exception can
leave a terminal failed baseline with its recorded comparison directory still present.
Unlike a hard-interrupted running record, terminal replay currently does not retry
that directory cleanup. The historical failed outcome must stay failed if cleanup
recovery is added later; it must not be silently promoted to a successful comparison.

The broader interpreter crash, nested/CLI interruption, long-session/context/archive,
large-state, startup/read latency and representative unattended acceptance gates stay
open. This is a narrower recovery improvement, not universal crash recovery or 10/10.
Retained ratings remain about 8/10 harness capability and 7/10 dependable general
unattended operation, expressed as engineering judgments rather than success rates.

Evidence:

- [Final focused qualification](../../../artifacts/qa/harness-readiness-20260907/linux-preflight159.json)
- [Final test results](../../../artifacts/qa/harness-readiness-20260907/linux-preflight159.txt)
- [Frozen source identity](../../../artifacts/qa/harness-readiness-20260907/candidate-source-159.json)
- [Normal native/distro shutdown](../../../artifacts/qa/harness-readiness-20260907/native157-stop-confirmed159.json)
- [Installation verification](../../../artifacts/qa/harness-readiness-20260907/install-preflight159.json)
- [Native acceptance](../../../artifacts/qa/harness-readiness-20260907/native159-acceptance.json)
- [Native app screenshot](../../../artifacts/qa/harness-readiness-20260907/native159-chat.png)
- [Saved baseline replay and review summary](../../../artifacts/qa/harness-readiness-20260907/native159-main41-baseline-replay-result.json)
- [Readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
