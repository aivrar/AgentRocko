# Agent Rocko harness completeness audit — September 7

Current judgment: **7/10 for complete harness capability; 5/10 for dependable
unattended operation.** Core orchestration is stronger, at8/10. These are engineering
judgments about demonstrated capability, not percentages of the TQ port, measured
reliability probabilities, or an arithmetic average. All four donor replacements
remain incomplete; this assessment concerns the agent harness.

This audit checked current source, tests and retained live receipts, plus fresh
read-only native Routes/Capacity views and two isolated bug reproductions.
No product code, model configuration or running service was changed. No paid model
calls or downloads occurred. It is not a rerun of the entire regression suite or
a claim of complete donor parity. Independent audit passes covered orchestration,
context/tools and provider/recovery; the primary reviewer reconciled their claims.

| Area | Rating /10 | Current position |
| --- | ---: | --- |
| Main → worker → reviewer → repair → main | 8 | Live selective repair, independent review and correct main completion proven. |
| Dynamic recursive teams | 6 | Creation and shared-limit APIs exist; autonomous nested creation and sizing need representative live proof. |
| CLI/API/LM Studio mixing | 8 | Mixed local/hosted workers and Grok reviewer passed; exact route/instance ownership is enforced. |
| Resource ownership and cleanup | 7.5 | Strong admission and cleanup evidence; LM GPU reservations remain manual estimates. |
| Context and searchable history | 6.5 | Exact retained history/checkpoints work; whole-execution search, mid-turn rollover and automatic recall are incomplete. |
| Profiles, skills and model tools | 7 | Scoped discovery and typed coordination work; many service actions still require JSON inside a string. |
| Failure recovery and retries | 6 | Safe prestart/rate-limit retry exists; HTTP total deadlines and CLI failure diagnosis have important gaps. |
| Speed and throughput qualification | 6 | Concurrent execution works; startup, prompt overhead and representative saturation/soak evidence need work. |
| Persistent setup and operator UI | 6 | Guided LM controls are installed; endpoint configuration and route/occupancy views remain fragmented. |
| General unattended work/self-construction | 5 | The bounded loop is useful; long-running autonomous completion and promotion/recovery are not broadly proven. |

Evidence supporting the current rating:

- Native `workflow-native-mixed-20260907-01` ran a GPT-OSS20B worker at8192 context,
  an OpenRouter GPT-4.1mini worker, and Grok4.6 reviewer. Grok rejected the deliberately
  wrong41 result; only its worker repaired to42; correct hosted work was retained.
  Exact event accounting proves five model executions and0.180178s worker overlap.
- The mixed trial's main reply incorrectly resumed an old SDK topic. That remains
  a recorded failure. After the current-workflow focus repair, fresh native
  `workflow-native-focus-20260907-01` passed: main read the exact workflow and
  operation, then correctly reported42, independent approval and clear resources.
  Its reply and Ready state were visibly inspected in Chat.
- Task lists stayed absent when not requested. Reviewers receive the original plan
  and verified dependency results. Shared continuation budgets and durable journals
  are implemented. Restart/duplicate/effect-replay protections have deterministic
  tests, with some prior normal-restart acceptance.
- The installed milestone has159 latest Linux checks,454 UI checks and6host/51
  contained checks passed;1770 independent installed/copied comparisons match.
  These are scoped regression receipts, not a count of all supported workflows.
- Fresh native read-only audit found Ready, both QA LM instances released, all four
  H2 ownership/cleanup counts0, no page errors and no overflow at1441x901.

Current defects and gaps, in priority order:

1. **P1 — HTTP inference does not enforce its total time budget. Reproduced.**
   `model_provider.py:718` establishes a deadline, but streaming reads at1065 use
   a socket inactivity timeout. An owned loopback fixture sent20 harmless SSE
   heartbeats every30ms: a0.2s request completed successfully after0.624111s.
   A longer continuous stream can keep a request alive beyond the configured
   budget. Cancellation is checked between blocking reads; stalled-read cancellation
   latency is a source concern, not separately measured in this audit. SDK model
   load deadlines are a different, stronger path. Acceptance: one absolute deadline
   across send/headers/body/retries, prompt cancellation, owned connection cleanup,
   and no replay of partial output/effects.

2. **P1 — Selective repair loses an unaffected reviewer's suggested follow-up tasks.
   Reproduced.** `orchestration_workflow.py:282` retains only the latest terminal
   round for suggestion aggregation. In the two-round counterexample, reviewer rb
   approves unaffected wb and suggests B follow-up; wa/ra alone are repaired;
   the final suggestion list becomes empty. Production review parsing and receipt
   matching were used in the method-level reproduction. The existing integration
   assertion at `test_orchestration_workflow.py:277` checks only nonempty suggestions.
   Acceptance: keep the latest still-valid advice from each retained reviewer,
   invalidate advice when its evidence changes, preserve provenance and output bounds.

3. **P1 — A long tool loop can exhaust context without rolling over.**
   `mediated_model_tools.py:1475,1502,1743` accumulates tool messages; its next-turn
   guard can raise `context_budget_exhausted`. Automatic checkpointing is at new
   chat/notification admission (`context_checkpoint.py:977,1031`), not a durable
   mid-loop rollover. Acceptance: preserve matched calls/results, constraints and
   completed effects across rollover, including restart and small-context models.

4. **P1 — Searchable history does not cover the entire execution record.**
   Default archive bindings at `historical_archive.py:261` include selected text
   events; capsule refresh uses session streams (`orchestrator_fabric.py:5760`).
   Every tool argument/result, operation artifact, mailbox and CLI-internal record
   is not available through one full-history search. Data durable elsewhere is not
   necessarily missing, but discovery is incomplete. Recall-before-repetition is
   model instructed (`orchestrator_fabric.py:714`), not an automatic relevant-recall
   policy. Same-request replay protection does not recognize equivalent new requests.

5. **P1 — CLI continuation failures still need diagnosis and controlled recovery.**
   Actual SDK unload succeeded; its following CLI turn failed with `cli_exit_error`.
   The retained427-byte stderr diagnostic has no recognized summary. Safe retries
   cover prelaunch EAGAIN and pre-stream API429; launched nonzero CLI work is not
   blindly replayed. Improve failure-stage classification and continuation after
   verified effects; preserve the current protection against duplicate effects.

6. **P2 — Persistent endpoint/route setup and full visibility are incomplete.**
   `cli.py:1735,1749,1780` still reads LM endpoint/bridge and API-pool configuration
   from launch environment/files. The qualification launcher uses an artifact pool
   and a machine-specific Python path. Fresh native Routes shows only two fixed
   roles; Capacity shows all four configured routes but API occupancy remains
   Not observed. Team selection does include the API routes. Thus pool routing
   works, while management and instrumentation are only partly integrated.

7. **P2 — Team creation is available; workload-driven team resizing is not proven.**
   A workflow has a fixed assignment graph; selective repair uses that graph.
   A model can create new workflows/capsules through the existing bounded APIs.
   Latest live trial children had child creation disabled, so those tests do not
   prove autonomous nested teams. Test real main-selected teams, sub-orchestrator
   child creation, correct parent returns, successor work, shared budgets and
   interruption during active work. Deterministic tests already cover many pieces.

8. **P2 — Tool and inference controls need more complete typed coverage.**
   `mediated_application_services.py:798` still exposes generic `payload_json`
   for many actions; smaller models must discover nested schemas separately.
   Endpoint-pool fields (`endpoint_model_pool.py:15`) omit reasoning controls that
   CLI adapters support. Broaden tested action-specific controls and qualify real
   smaller models under tool discovery, schema correction and context pressure.

9. **P2 — Resource estimates, speed and portable deployment need broader acceptance.**
   LM memory quantities are explicitly reservation estimates, not enforced/measured
   GPU allocations (`lm_studio_lifecycle.py:42`). Improve device-name mapping and
   calibrated estimates. Latest startup was234.98745s. A simple Grok review took
   52.7s/18,234 prompt tokens, and the fresh final main reply used36,735 prompt
   tokens. These totals do not separate harness overhead from provider/history
   cost; benchmark before promising high throughput. SDK1.5 is already pinned in
   product and packaging locks; a fresh/relocated portable bundle still needs
   endpoint acceptance. Do not describe the dependency wiring as absent.

Clarifications that prevent false gap claims:

- Configured CLI context limits **do reach their runtime adapters**:
  `harness_bootstrap.py:339,365`, tested at `test_harness_bootstrap.py:378`.
  This profile budgets262144 worker and131072 reviewer tokens in AR. The class's
  default `context_tokens=None` is overridden; it is not a deployed-profile defect.
- AR owns application-tool mediation intentionally. CLI internal context handling
  is separate. AR's retained outer history is capped at64KiB serialized content;
  that is not a64K-token capacity or a guarantee of CLI-internal compaction behavior.
- Capacity's initial Loading screenshot is only an early observation. A second
  bounded read reached Ready; no load failure is claimed. Missing API occupancy
  and the two-role Routes view are the actual visibility limits observed.

Priority sequence: fix total deadlines and lost reviewer suggestions; implement
durable context rollover and relevant recall; improve continuation recovery;
finish persistent configuration/instrumentation; then qualify nested teams,
small-model tool use and sustained load. Product fixes were not applied in this
assessment turn. New findings are also recorded in the master readiness scorecard.

Evidence: `artifacts/qa/harness-readiness-20260907/` contains fresh native views,
screenshots and both reproduction receipts. Earlier accepted/failed model runs
remain in `artifacts/qa/endpoint-harness-20260907/` with their exact terminal IDs.
