# Harness C378-C379: saved-work campaign completion and narrower task hints

The continuing guide campaign finished through Rocko's normal owner/worker/reviewer
flow. Qwen corrected the saved guide after one automatic repair; Grok approved the
exact saved result; Astra explicitly finished the campaign and reported completion.
No operator continuation, command, test rerun, application build, installation,
activation or download occurred after the workflow started.

## C378: actual local campaign completion

- Source policy 2.74.0, discovery 56, context policy 17.
- Native Buun dense Qwen3.8-27B, actual 16,384-token context, reasoning off,
  one sequence on the 3090. Existing downloaded model/runtime reused.
- Lead `campaign-finish-lead-20261002`; writer `task-preference-worker-20261002`;
  independent reviewer `campaign-finish-reviewer-20261002` through Grok CLI.
- Workflow `guide-continuation-v1-20261002`; campaign `guide-continuation-20261002`.
- Operator supplied a new ten-minute allowance and three remaining write attempts,
  retaining the existing copy. This was not a silent renewal of the old campaign.
- First pass made no correction: it wasted file-list/discovery turns. Grok rejected
  it correctly. The one automatic repair made the localized `replace_text` change.
- Saved guide SHA-256:
  `0b37b4ef7d97f464f897e6dd88b287c262e2a89a03aa3758e30642c5e7daad9c`.
  The corrected example explains that `"45 m"` loses its trailing `m`, leaving
  `"45 "`, whose remaining space fails ASCII-digit validation.
- `durations.py` and `USAGE.md` stayed byte-for-byte unchanged; no commands or tests
  ran. The old blocked workflow remains blocked and otherwise matches its prior
  record. Its read projection no longer contains stopped supervisors after restart;
  this is a derived view difference, not changed prior work.
- Final state: accepted workflow, completed campaign, delivered owner notification,
  clear resources. The completion rationale cites the approved output fingerprint.
- There were no reviewer suggestions. This proves bounded repair/review/finish,
  **not** nonempty proposal admission, multiple campaign versions or useful learning.

The offline audit checks 169 events across six streams, their hash chains and the
exact provider-result artifacts. Native inference totaled 155.309 seconds; reviewer
inference totaled 205.253 seconds. The passive observer saw completion delivery at
578 seconds, including planning, approvals and owner handling. These are one run's
costs, not a measured general speedup.

AR's headed Playwright checked the actual source Chat and Process pages. Three
meaningful screenshots were inspected, including the honest final report. Source,
headed browser and owned local instance stopped cleanly through their normal
controls; no worker, cgroup or browser survivors remained. The 3090 returned to
zero VRAM use. The user's 3060 workload and other distros were untouched.

Evidence: `artifacts/maintenance/harness-task-preference-live-20261002/`.

## C379: fix the remaining selection cost without another model run

The live policy did save the intended reader preference, but C377 preferred nine
optional schemas. Normal task terms could rerank those almost equally preferred
tools and still push the reader off the 16K page. The worker's repeated file lists
are observed; a preference marker alone was insufficient evidence of improvement.

The hint is now limited to reading, localized replacement and listing. Other
authorized tools remain available through ordinary selection/discovery. No tool,
permission, catalog version, context size, turn limit or deadline was added.
Existing saved preference markers retain their recorded lists.

The new regression uses the observed live request shape through the real isolated
workspace workflow. Before the fix, its 16K case failed because the reader was
absent; the 64K case passed. Afterward, all four short/live-shaped 16K/64K cases pass
on final bytes, including exact authorized editing, independent read-only review,
replay and unchanged parent source. No accepted live guide was rerun. Live behavior
of the final narrowed hint remains for the next useful task.

Only `workspace_task_tools.py` and its preference test changed. The source AST audit
finds only the helper changed; published definitions, the authorizer, saved markers
and `pyproject.toml` are unchanged. Unchanged line bytes/endings are preserved; Ruff
is clean. The initial failed ending guard and its unintended old-code test run are
retained, not counted as final verification.

Evidence: `artifacts/maintenance/harness-task-preference-ranking-20261002/`.

## Operator self-audit and next focused work

Avoidable operator mistakes occurred: a UI queue filename lacked `.pending`, a
UTF-8 document was initially read using Windows' default encoding, and two
inspection assumptions used wrong field/file names. The historical workflow check
also initially compared derived supervisor views too strictly. Each is retained
and corrected; none caused another inference run or a product bypass. Further
work uses known queue/schema shapes, explicit encoding, local endings and separate
dependent edit/test steps. No unchanged successful broad suite was repeated.

Next is a genuine reviewer-driven improvement campaign on useful saved work,
preserving approved edits/tests and splitting review around actual context and
deadlines. The already-authored game is a suitable larger case; do not repeat its
old full timed-out review or unchanged minimum checker. Nonempty proposals, owner
scope decisions, multiple accepted versions, representative held-out learning and
durable managed-local first-primary startup remain qualifications. Installed/native,
fresh-machine, cross-OS and matched competitive comparisons remain separate.
