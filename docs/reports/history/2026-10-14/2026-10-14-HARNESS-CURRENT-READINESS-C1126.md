# Current focused harness result — C1126, 2026-10-14

The bounded practical pass is complete, with limitations retained. The source
issues confirmed in this pass are corrected. AR demonstrated another one-request
local-worker coding/test-repair/review/delivery loop, then an explicitly assisted
report-only continuation that preserved the passing work. **This does not make
the harness universally 10/10.** More identical trials or more prompt wording are
not justified by these results.

## What is now verified

- **C1123:** Qwen27B at 16K implemented a CSV expense tool, repaired one failing
  case, passed eight frozen tests and received independent Grok approval. The
  normal final answer arrived without a second user prompt. Only the permitted
  file changed; two of six writes and two of three tests were used. Numerical
  examples are correct. The failure explanation is inaccurate.
- **C1119 live follow-through:** the permission label automatically settled from
  pending to active and reflected consumed writes/tests during work.
- **C1124:** a reproduced rapid-render race that left chat at an old progress
  message was corrected. Eleven UI cases passed; exact restarted UI bytes were
  checked visually. C1125 subsequently displayed a normal final delivery in view.
- **C1125:** one explicitly assisted report-only request used Sol 6.1 and Grok,
  corrected the comma-row description and preserved all source, tests, permission
  counters and old accepted history. It still overstates absence of historical
  source. It is neither unassisted correction nor perfect semantic review.
- All owned app/browser/model resources and source broker reservations were
  released. No distro build, global WSL stop, unrelated cleanup or learned-skill
  activation occurred.

## C1126: reader movement wins over pending automatic scroll

The shadow auditor traced a remaining edge in C1124: after a new answer queues a
follow-to-bottom, a reader can move upward before another update/frame. The
pending flag then overrides their new position. Two focused cases reproduce it:
movement between delivery and activity settlement, and movement after the final
render but before its callback. Both fail before this correction; the prior four
scroll controls still pass.

The fix tracks the position resulting from AR's own layout/scroll work and a
generation for subsequent external movement. A changed reader position invalidates
pending intent and queued callbacks. Each callback checks again immediately before
scrolling. AR's own applied position is recorded so a normal later callback is not
mistaken for user movement. No new timers, polling, listeners, network calls,
authority or model behavior are introduced.

All **13 targeted UI cases pass on final bytes**, including the two new regressions,
the original follow race, existing reader/earlier-history/unmount controls, mounted
approval and background-activity cases. Line endings are preserved. This source
change was made after the live task stopped. It does not claim a new native/browser
race run or coverage of every possible scrolling interleaving.

## Ratings and what still limits them

These remain engineering judgments, not percentages or measured population success
rates. The new evidence is useful but does not warrant raising all nine scores.

| Area | Rating | Remaining limit |
|---|---:|---|
| Native architecture | 9/10 | Installed and wider platform/fault qualification |
| Simple requests | 8.5/10 | Broader economical handling and consistently exact prose |
| Task-list completion | 8/10 | Reliable general completion across varied tasks |
| Coordination | 9/10 | Planning and tool-discovery cost; economical team selection |
| Independent review/correction | 9/10 | Unsupported explanations can still cross review |
| Context/model adaptation | 8/10 | General small-context/model sizing and progress behavior |
| Resources and cleanup | 8.5/10 | Wider hardware/load/fault matrix |
| Efficiency | 6.5/10 | Coding took 541.897 s; report correction 353.712 s, much of it planning |
| Useful learning | 6/10 | No earned improvement on distinct held-out tasks |

Correct code/tests, accurate examples, accurate explanations, acceptance and timing
are separate gates. The expense task passes the first two; explanation and speed
still fall short. The report-only continuation narrows one error but adds an
overbroad absence claim. Further progress here needs better evidence use and
cheaper coordination, not larger permissions or claims that the current models
are infallible. No GitHub popularity or competitor superiority is established.

The practical next phase is use on real bounded tasks with these supported-role
limits, retaining failures. Do not replay the calendar/expense implementations or
promote an unearned skill merely to change a rating. A genuinely different remedy
or material source defect should precede another targeted qualification campaign.

## Reference and audit custody

- `2026-10-14-HARNESS-EXPENSE-REPORT-C1123.md`
- `2026-10-14-HARNESS-TRANSCRIPT-FOLLOW-C1124.md`
- `2026-10-14-HARNESS-REPORT-CORRECTION-C1125.md`
- `artifacts/maintenance/harness-transcript-reader-intent-20261014/manifest.json`
- Canonical ledger and `HARNESS-ACTIVE-ROADMAP.md` under
  `docs/reports/audits/2026-09-26-four-donor/`.

C167 is recorded and FULL237 confirmed. The later progress mail and its reader-
scroll source trace were wholly read and archived/referenced; they do not add a
new main audit count. The requested joined C1123/C1124 audit remains separate
from these source tests and self-audit. Original seals and failed outcomes remain
unchanged.
