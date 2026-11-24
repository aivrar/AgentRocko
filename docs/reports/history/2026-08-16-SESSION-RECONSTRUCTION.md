# Agent Rocko / TQ Server session reconstruction

Date: 2026-08-16  
Author: Grok (this session)  
Purpose: Reconstruct what was going on across the Agent Rocko repo, prior Codex work, prior Grok work, and the live TQ Server app.

This is a read-only reconstruction. No source or runtime state was changed to produce it, except live HTTP probes of the already-running TQ Server.

---

## Short version

Two threads were running in parallel, and both are recoverable.

**TQ Server is up and healthy.** A month-long Codex session was mentoring it while **TQ built Agent Rocko’s foundation into this repo**. After that, Codex turned back to a TQ-internal receipt-lifecycle repair, got two of eight checklist items done, found a **routing defect** (not a model-quality problem), and then **hit the Codex usage limit** at 16:18 UTC on 2026-08-16. The last user instruction to Codex was “do not stop.”

Agent Rocko’s completed work is real: **183 foundation/spine tests passed** during this reconstruction (2026-08-16).

---

## What this directory is

`E:\AgentRocko` is the new product repo: one portable creator suite that should eventually absorb **TQ Server**, **Omni Studio**, **TTS Server**, and **Video Maker Editor**, with TQ as the harness.

It is **not** the running app. The running app is TQ.

The repo currently has:

- Inventories of the four child apps (`01-TQ_Server.md` through `05-SHARED-DEPENDENCIES-AND-MERGE.md`, plus `appendices/`)
- A 32-section design journal (`docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`)
- A mentor/build plan (`docs/research/design/AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md`)
- A deep-dive assessment (`docs/research/design/DEEP-DIVE-ASSESSMENT.md`)
- A **contract spine + resource + supervision library** under `src/agent_rocko/`
- Matching schemas under `contracts/` and tests under `tests/`
- No git commits yet (`main` is unborn; everything is untracked)

That matches the planned first build phases: inventory → design → contracts → resource authority → supervision. The next planned steps (port the TQ harness core, prove one vertical slice, adapters, unified UI) have not started.

---

## Source artifacts used

### User-supplied reference transcripts

- `E:\TerminalApp-Portable-DataFix\transcripts\undated--TQ-Server--In-this-directory-is-an-application-we-are-working-on-It--PowerShell--f2636d17-0abd-4c7c-bc8b-6ac2c79777da.meta.json`
  - Points at Codex session `C:\Users\chris\.codex\sessions\2026\07\20\rollout-2026-07-20T19-45-50-019f8290-b63c-7091-9906-5085b91643cd.jsonl`
  - CWD: `E:/linux/template/app/apps/TQ_Server`
- `E:\TerminalApp-Portable-DataFix\transcripts\2026-08-15_04-46-33--AgentRocko--grok--PowerShell--a749e276-e909-460b-9d8d-bf5a20b41641.meta.json`
  - Exact filename given by the user was not present. The pane `a749e276-e909-460b-9d8d-bf5a20b41641` exists, but its files were still being rewritten mid-investigation on 2026-08-15. That was a previous Grok attempt to reconstruct this same history; it did not finish.

### Codex sessions

| Session | Path | CWD | Created | Last updated | Role |
| --- | --- | --- | --- | --- | --- |
| TQ Server (month-long) | `C:\Users\chris\.codex\sessions\2026\07\20\rollout-2026-07-20T19-45-50-019f8290-b63c-7091-9906-5085b91643cd.jsonl` | `E:\linux\template\app\apps\TQ_Server` | 2026-07-21T02:56:36Z | **2026-08-16T16:18:08Z** | Mentor / operator of live TQ |
| Agent Rocko design | `C:\Users\chris\.codex\sessions\2026\08\14\rollout-2026-08-14T00-17-28-019fff22-0918-72b2-bc30-05e5431443c4.jsonl` | `E:\AgentRocko` | 2026-08-14T07:18:49Z | 2026-08-14T17:52:36Z | Design conversation; wrote the design journal |

The TQ Codex jsonl is **~7.4 GB**. Approximate usage recorded in its tail: ~15.6B input tokens (mostly cache) and ~25M output tokens. Last event is `usage_limit_exceeded`.

The Agent Rocko Codex session has no matching sessions under `codex list --cwd E:\AgentRocko` because that session lived in the TQ_Server / AgentRocko paths above, not as a “latest for this cwd” index hit. It was recovered from the TerminalApp meta file `bf615d51-fa15-42bd-8157-9f5ae6cbdc5a`.

### Grok sessions

| Session | Path | Role |
| --- | --- | --- |
| Inventory mission | `C:\Users\chris\.grok\sessions\E%3A%5CAgentRocko\019ffe70-3112-7ff0-ae51-c5b1906c9d63\` | Aug 14 inventory of the four child apps; wrote the `01`–`05` reports and appendices |
| Prior reconstruction attempt | TerminalApp pane `a749e276-e909-460b-9d8d-bf5a20b41641` (2026-08-15) | Incomplete investigation of prior Codex work |

### Live runtime probed

- `http://127.0.0.1:10090` — TQ Server / AI Server Manager
- WSL distro `linbox-TQ_Server` (Running)
- Authenticated TQ APIs: `/api/health`, `/api/system/doctor`, `/api/system/recovery`, `/api/system/preflight`, `/api/fleet/status`, `/api/remote/status`, `/api/gpus`, `/api/agent/status`, `/api/agent/operations`, `/api/agent/managed`, `/api/agent/control-plane`, `/api/agent/self_improve/status`, `/api/agent/kill_switches`
- Public `/` and `/api/live` (no auth)

Omni / TTS / VME were not running. Port 8200 is a Windows `svchost`, not Omni.

---

## Thread 1 — inventory and design (2026-08-14)

### Grok inventory session

Grok session `019ffe70` (started 2026-08-14T04:03:13Z) was given a large mission: inventory four child Linux-distro apps and ignore the parent template, then write fullest file-index reports into `E:\AgentRocko` for a later merge.

Apps inventoried:

| App | Source | Distro / runtime | Preferred ports |
| --- | --- | --- | --- |
| TQ Server | `E:\linux\template\app\apps\TQ_Server` | `linbox-TQ_Server` (WSL) | UI/API `10090`; llama/vLLM fleet `8080–8119`; remote-API virtual `9100–9199` |
| TTS Server | `E:\tts_server` | `linbox-TTS_Server` (WSL, hard-bound to `E:\tts_server`) | Gateway `8300`; WebView bridge `9300` |
| Video Maker Editor | `E:\video-maker-editor` | Native Windows portable (legacy WSL leftover only) | Bridge `8764` (preferred, not guaranteed) |
| Omni Studio | `E:\linux\template\app\apps\Omni_Studio` | `linbox-Omni_Studio` (WSL) | Bridge/UI `9200`; gateway `8200`; ComfyUI `8188–8199`; workers `8201–8250` |

Honest conclusion recorded in `README.md` and `05-SHARED-DEPENDENCIES-AND-MERGE.md`:

- Do **not** merge Python / Torch / VHDXs.
- Share weights and pip wheels only.
- TQ coordinates; Omni generates; TTS speaks; VME edits.
- Torch pins conflict (TQ `torch==2.11.0`, Omni `torch>=2.6,<2.8`, several TTS engines `torch==2.8.0`).
- TTS must stay on `E:\tts_server` / `linbox-TTS_Server` without rewriting its fail-closed path contract.
- VME’s leftover `linux/` + `wsl/` is not a second product runtime.

Approximate source counts from that inventory (excluding `node_modules` / isolated labs / VME audit dumps / vendored music-py):

| App | `.py` | `.md` |
| --- | ---: | ---: |
| TQ Server | 1358 | 383 |
| Video Maker Editor | 366 | 90 |
| Omni Studio | 126 | 38 |
| TTS Server | 20 | 8 |

Live VHDX size field (Windows `Length`, not proved allocated bytes) at inventory time:

| App | `wsl\ext4.vhdx` |
| --- | ---: |
| TQ Server | ~537 GiB |
| TTS Server | ~411 GiB |
| Video Maker | ~1.06 GiB leftover |
| Omni Studio | ~878 GiB |

The inventory session compacted after 345 turns while still writing remaining appendices (live VHDX interiors, remaining Omni pydantic models, all TQ profile tool floors, dumped TQ test names, VME clip/track `$defs`). Those appendices now exist on disk, so that work completed after compaction.

### Codex design session

Codex session `019fff22` (2026-08-14, ~10 hours, 40 user turns, 161 recovered turns) started with “read the reports in this directory and then briefly tell me what you think.”

It then hashed out the product with the user and wrote `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` as a living journal. Major user intents captured there:

1. Product ambition — beat popular harnesses; use logged-in Codex/Grok SDK usage where permitted.
2. Self-aware codebase — Rocko can inspect, repair, extend, and rebuild itself.
3. One combined portable distribution — four apps as one product, not one Python/process.
4. Native recovery executable that polls and restarts Rocko, optionally handing back a pre-shutdown message.
5. Shared dependency environments are optional and isolated; libraries and models must be optional and updatable in place.
6. Preferred one latest-stable Python for *new* Rocko code; exception runtimes remain for incompatible engines.
7. API-first consolidation now; later, more internal calls inside one distro.
8. Performance doctrine: speed is king, quality is god. Prefer concurrency. Eliminate resource traps.
9. Existing TQ chat / worker / verifier / reviewer orchestration is the seed.
10. Master Rocko plus dynamic sub-orchestrators; user can chat with any of them; visibility is explicit.
11. Global execution pool (hosted/CLI can be hammered; local GPU sequences are capacity-limited).
12. Evidence-led reconstruction; improve UI during the rebuild.
13. Isolated-side-work extensions from `TQ_Server\isolated_side_work` folded into planning.
14. Progressive-disclosure UI; TQ chat is the closest current example.
15. UI must scale from no GPUs to a full rack.
16. Unified external ingress so endpoint ports do not become chaotic.
17. Competitive watchlist of open-source harnesses (Hermes, Pi, etc.).
18. When a rival ships something useful, user can tell Rocko to build it into itself.
19. Omni operational evidence and finished-media enhancement.
20. Shared model-engine substrate for Omni, TTS, and future packs.
21. Unified Media Library, Canvas playback, and Video Editor insertion.
22. Omni/TTS UI convergence.
23. Context compaction vs durable continuity.
24. Persistent historical recall across Rocko and sub-orchestrators.
25. Archive-backed experience replay and learned skills.

The last design question was whether archives should feed **experience replay and learned skills** (section 32). That session ended on design, not implementation.

The Aug 15 Grok pane (`a749e276`) was a later attempt to reconstruct this same history. It did not finish; the transcript filename kept changing mid-investigation.

---

## Thread 2 — TQ building Agent Rocko, then repairing itself

This is the larger thread.

The TQ Codex session (`f2636d17` → `rollout-2026-07-20T19-45-50-019f8290-…`) started **2026-07-20 / 2026-07-21** on `E:\linux\template\app\apps\TQ_Server`. It is still the same session. The jsonl is **~7.4 GB**, last updated **2026-08-16T16:18:08Z**.

The original user brief (session title / first turn) was: this directory is a child of a portable-Linux-on-Windows parent template; work on **this child only**; continue from the 2026-07-20 intense-fleet-testing handoff.

Codex was not writing Agent Rocko by hand. It was **mentoring TQ**, and TQ’s managed operations wrote the Agent Rocko code.

TQ’s live control plane on 2026-08-16 showed that clearly.

### Agent Rocko operations (workspace `workspace-7473f6309e4c7a9b08f6042f967f69a6`)

These ran against `E:\AgentRocko` through TQ managed operations:

| Session | Operation | Checklist | State |
| --- | --- | ---: | --- |
| `7e2ee3ac…` | Agent Rocko full product build | 0/7 pending | completed *(bootstrap, not the whole product)* |
| `7e2ee3ac…` | Agent Rocko F1 identity and discovery spine | 0/8 pending | completed |
| `7e2ee3ac…` | Agent Rocko F2 repository hygiene | 0/5 pending | completed |
| `dbef795f…` | Agent Rocko F3 capsule identity | 0/3 pending | completed |
| `c9919822…` | Agent Rocko F3 capsule parity repair | 0/3 pending | completed |
| `d5169206…` | Agent Rocko F4 session identity contract | 0/4 pending | completed |
| `a79bfc29…` | Agent Rocko F5 operation identity contract | 0/4 pending | completed |
| `7d7d62af…` | subsequent / next / ModelPlacement / Event / Receipt / next contract-spine slices | several 3–4 item slices | completed |
| `ab0c7bd6…` | Agent Rocko next foundation contract | 0/4 pending | completed |
| `ab0c7bd6…` | Agent Rocko LeaseIdentity contract | 0/3 pending | completed |
| `ab0c7bd6…` | Agent Rocko LeaseIdentity root export repair | 0/3 pending | completed |
| `ab0c7bd6…` | Agent Rocko deterministic supervision contracts | 0/7 pending | completed |
| `ab0c7bd6…` | Agent Rocko resource admission core | 0/0 pending | **stopped** (superseded) |
| `e846b80b…` | Agent Rocko resource admission core | 0/7 pending | completed |
| `e846b80b…` | Agent Rocko deterministic resource leases | 0/12 pending | completed |
| `e846b80b…` | Agent Rocko resource observations | 0/12 pending | completed |
| `e846b80b…` | Agent Rocko supervision authority | 0/14 pending | completed |

File timestamps match: `src/agent_rocko/` grew from 2026-08-14 evening through **2026-08-16 morning**, ending at `supervision_authority.py` and `test_supervision_authority.py`.

What landed on disk:

- Foundation service registry + schemas
- Contract spine identities: service, build, capsule, session, operation, job, artifact, endpoint, model placement, project revision, event, receipt, checkpoint, error, lease
- Supervision contracts: lifecycle command, process target, readiness observation
- Resource contracts: budget, admission, observation, pressure assessment, lease
- Pure authorities: `resource_authority`, `resource_lease_authority`, `supervision_authority`
- ADR 0001: runtime isolation and typed adapters (F0)
- Preservation boundaries and a migration-ledger template

The “full product build” operation exists and is marked completed, but that was the **bootstrap**, not the whole product. The mentor plan is explicit that the far horizon (unified UI, one VHDX, multi-orchestrator federation, auto skill promotion) comes later.

### Then TQ turned back on itself

After supervision authority completed, Codex/TQ switched to a TQ-internal repair. Workspace `workspace-b843f33e6178b4c4923583705b9c0087` is TQ Server itself (`/mnt/e/linux/template/app/apps/TQ_Server`).

| Operation ID | Title | State | Checklist |
| --- | --- | --- | --- |
| `3ea32161c2294172992aac82c07c08a6` | TQ managed-operation receipt lifecycle repair | stopped | 4/4 still pending |
| `381a6936fd1d4b9697da8cdd79f4adcd` | TQ receipt lifecycle repair - decomposed | **paused** | 6/8 pending |

The decomposed operation is the live stopping point. Details below.

---

## What the live app is doing right now

Probed `http://127.0.0.1:10090` (page title: **AI Server Manager**).

### Process / WSL

- Windows listener PID 19816 is `wslrelay.exe` forwarding port 10090
- Inside `linbox-TQ_Server`:
  - PID 112421 — `/opt/tq-python/bin/python3 -B -X faulthandler -u bridge.py` (~391 MB RSS)
  - PID 46 — `bridge_watchdog.py` (~25 MB RSS)
- Distro started Aug 15; current bridge uptime at probe time ~31253 s (**~8.7 hours**)
- Other relevant WSL distros: Omni, TTS, VME, template, vLLM, etc. were **Stopped**
- Port **8200** is Windows `svchost`, not Omni

### Health

- `GET /api/live` → `{"status":"live"}` (public)
- `GET /api/health` → ok, port 10090, distro `linbox-TQ_Server`
- `GET /api/system/doctor` → **13/13 ok**, 0 fail, 0 warn
- `GET /api/system/recovery` → layer **healthy**, `active: false`
- `GET /api/system/preflight` → score **100**, label `heavy load`, no blockers
- All other `/api/*` require `Authorization: Bearer` (token is in the live bridge environment as `TQ_AUTH_TOKEN`; not repeated here)

### Hardware

- GPU 0: NVIDIA GeForce RTX 3060, 12288 MB, ~2378 MB used, 60°C
- GPU 1: NVIDIA GeForce RTX 3090, 24576 MB, ~6 MB used, 40°C
- No local llama/vLLM endpoints loaded
- Host RAM inside the TQ status sample: ~32 GB total, ~31 GB available; bridge ~391 MB

### Fleet

41 remote fleet endpoints were **ready**. Representative set:

| Port | Model | max seqs |
| ---: | --- | ---: |
| 9100 / 9106 / 9108 / 9116 / 9119 | gpt-5.6-sol / sol-pro | 1 |
| 9102 / 9104 / 9107 / 9118 / 9125 | gpt-5.6-terra | 1–2 |
| 9103 / 9109 / 9117 / 9124 | gpt-5.6-luna | 1–3 |
| 9101 / 9114 / 9123 | gpt-5.3-codex-spark | 1–6 |
| 9115 / 9120 / 9121 / 9122 | grok-4.5 | 1–5 |
| 9127 | grok-4.6 | 1 |
| 9126 | deepseek-v4-pro | 1 |
| 9155 | deepseek-v4-flash | 4 |
| 9105 / 9152 | gemini-3.6-flash | 1 |
| 9110 | qwen/qwen3.5-flash-02-23 | 4 |
| 9111 | kwaipilot/kat-coder-air-v2.5 | 4 |
| 9112 | openai/gpt-oss-120b | 2 |
| 9113 | nvidia/nemotron-3-super-120b-a12b | 2 |
| 9140 | openai/gpt-4.1-mini | 1 |
| 9145 / 9148 | mistral-small-latest / devstral-latest | 1 |
| 9147 | north-mini-code-1-0 | 1 |
| 9149 / 9150 | zai-glm-4.7 / glm-4.5-air | 2 |
| 9151 | Qwen/Qwen3.6-35B-A3B | 1 |
| 9153 | llama-3.3-70b-versatile | 1 |
| 9154 | openrouter/free | 2 |
| 9160 / 9161 | nousresearch/hermes-4-70b / 405b | 1–2 |

On 2026-08-16 the user told Codex to take Sol / Terra / Luna **out of roles** and keep Spark, Grok, DeepSeek, and OpenRouter. That is reflected in the paused operation’s allowed ports: `9101, 9105, 9114, 9115, 9120, 9121, 9122, 9123, 9126, 9127, 9154, 9155` (Spark, Gemini Flash, Grok, DeepSeek, OpenRouter free). Fallback ports: `9126` (DeepSeek Pro), `9101` (Spark).

### Agent status

- Status: **ready**
- Tools loaded: **334**
- Active sessions: 0 (ordinary chat); many durable sessions/operations remain
- Total ordinary sessions reported on `/api/agent/status`: 2
- Leaked workers: 0
- Learning enabled; self-improve scheduler **off** (`enabled: false`, `running: false`)
- `GET /api/agent/managed` → empty (`count: 0`); the live work is in `/api/agent/operations` / control-plane, not the older “managed” blob
- Kill switches: 30 defined, 27 active

TQ Server’s working tree is **dirty** (1001 git entries in the paused operation’s workspace provenance; head `8f52e1bf60df56b686759e447b230ff069a13481`). That is months of TQ self-development, not just today’s repair.

---

## Exact stopping point (2026-08-16 ~16:18 UTC)

Codex had switched from Agent Rocko back to TQ itself. The paused operation contract objective is:

> Repair the five observed managed-operation receipt/completion lifecycle failures in small sequential implementation tasks, then update evergreen docs and targeted tests in parallel, run one exact targeted pytest gate, and complete independent review. **TQ Server only; Agent Rocko is out of scope.** Do not start execution until the durable contract is planned.

Operation:

- ID: `381a6936fd1d4b9697da8cdd79f4adcd`
- Title: `TQ receipt lifecycle repair - decomposed`
- Owner session: `8d9da16c664242d19c752ce25a151366`
- Created: 2026-08-16T15:50:51Z
- Updated: 2026-08-16T16:17:45Z
- State: **paused** (paused from `running`)
- Execution authorized: **false**
- Supervisor: enabled, status paused, profile `orchestrator`, port `9127` (grok-4.6)
- Supervisor policy: max 32 turns, 300 s/turn, 14400 s elapsed, 3 no-progress turns, 2 error turns
- Turns completed: 5
- Active elapsed: ~750 s
- Review cannot complete yet (`can_complete: false`, 0 reports)

### Checklist

| # | ID | Status | Title |
| ---: | --- | --- | --- |
| 1 | `impl-receipt-freshness` | **passed** | Fix receipt freshness lifecycle |
| 2 | `impl-ack-current-verification` | **passed** | Acknowledge current verification receipts |
| 3 | `impl-dedupe-exact-verification` | **pending** | Deduplicate exact verification by acknowledging the current receipt |
| 4 | `impl-superseded-repairs-complete` | pending | Let superseded repairs complete |
| 5 | `impl-passing-review-may-complete` | pending | Let a passing review with no remaining work complete |
| 6 | `docs-managed-operations` | pending | Update evergreen managed-operations docs |
| 7 | `tests-managed-operations` | pending | Add deterministic managed-operations tests |
| 8 | `verify-managed-operations-pytest` | pending | Run exact managed-operations pytest gate |

Items 1–2 each touched only `agent/managed_operations.py`.

### What happened on item 3

Recovered Codex mentor commentary from the session tail:

- 15:55Z — Replacement contract visibly attached in the UI: five small serial code items, parallel docs/tests, then one exact pytest gate. Still in planning; execution unauthorized.
- 15:58Z — Persisted contract passed inspection: eight bounded items, exact path ownership, serial/parallel dependencies, task contracts required, literal pytest command stored. Started with the first worker limited to the receipt-freshness rule.
- 16:01Z — First focused writer bound to one file and one criterion; no write after ~90 s. Decomposition had not eliminated Spark orientation delay. Resources healthy (~40 GB RAM, ~22% CPU).
- 16:05Z — Two focused repairs durably passed (87 s and 76 s). First used the routed completion-gap skill; second needed no extra skill. Noted an efficiency issue for a later harness-speed pass: the Grok supervisor spends nearly as long reconciling a receipt as Spark spends implementing it.
- 16:09Z — Third Spark worker crossed 3 minutes on a single narrow deduplication rule with no write. Codex paused the operation to cancel that stalled helper while preserving the two completed repairs.
- 16:14Z — Resuming exactly where it stopped. Browser-control workflow to verify visible UI. Sol / Terra / Luna kept out of every role. Confirm the narrow third-item refinement before one bounded Grok attempt.
- 16:15Z — Pause and refinement held: no third write, failed Spark attempt recorded, checklist refinement persisted in ~50 s. Operation back at ready with first two fixes preserved.
- 16:17Z — **The route guard worked as intended: TQ ignored the checklist’s requested port and tried Spark again**, so Codex stopped it after 26 seconds with no write. This exposed a **concrete routing defect — not a model-quality problem**. Codex was about to correct the operation’s actual route constraint rather than retry or layer prompt tricks.

Last events on the operation:

- 16:15:54Z started (actor: user)
- 16:15:55Z supervisor turn 5 started on port 9127
- 16:17:45Z paused (actor: user)

### Last user messages to that Codex session today

These were recovered from the last ~400 MB of the 7.4 GB jsonl. Earlier user turns in the month-long session were not fully extracted.

- 00:49Z — Do not stop; brief report on milestones, roadblocks, and whether certain models aren’t working well in some cases.
- 01:01Z — Do not stop; after cycling models, isn’t it likely failures are the harness rather than the model? Is cycling overkill?
- 02:42Z — Do not stop; take Sol, Terra, and Luna off any roles; keep Spark, Grok, DeepSeek; OpenRouter models now allowed.
- 12:57Z — Continue exactly what you were doing and planning to do.
- 16:18:07Z — Do not stop. After all steps of the current plan, append the full list of remaining items and do the next one. Keep going.

Then, 16:18:08Z, Codex returned:

> You've hit your usage limit. Visit https://chatgpt.com/codex/settings/usage to purchase more credits or try again at **Aug 19th, 2026 8:32 PM**.

The last turn had been running ~3.35 hours (`duration_ms` 12076623) before that error.

The operation is still sitting **paused** on TQ, execution unauthorized, 6 of 8 items open.

---

## How the pieces fit

```text
2026-07-20 – now     Codex mentors TQ  (same 7.4 GB session; now usage-capped until 2026-08-19 20:32)
2026-08-14           Grok inventories the four apps → reports in this repo
2026-08-14           Codex designs Agent Rocko with the user → design journal
2026-08-14 – 08-16 AM  TQ managed ops implement Rocko phases 1–4
2026-08-15           Incomplete Grok attempt to reconstruct prior Codex work
2026-08-16 afternoon Codex/TQ switch to TQ receipt-lifecycle repair
2026-08-16 16:18 UTC Codex hits usage limit mid item 3
```

Two products were being built at once:

1. **Make TQ a rival harness** (Hermes / Pi class): durable operations, leased turns, workers, reviewers, receipts, workspace index, self-development.
2. **Have that harness build Agent Rocko**: a new product from working contracts, not a mechanical merge of four repos.

The second is why `E:\AgentRocko` exists. The first is why TQ is live with a huge dirty tree and a paused repair.

### Mentor plan vs what actually landed

From `docs/research/design/AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md`:

| Planned step | Status on 2026-08-16 |
| --- | --- |
| 1. Bootstrap the Agent Rocko repository | **done** (docs, ADR, preservation boundaries, layout) |
| 2. Build the contract spine | **done** (identities + schemas + tests) |
| 3. Build deterministic supervision | **partial** — contract + pure authority exist; no Windows guardian / real process control |
| 4. Build resource authority | **done** as pure deterministic state machines (no live GPU/OS accounting yet) |
| 5. Port the TQ harness core | **not started** |
| 6. Prove one vertical slice (chat → inspect → delegate → verify → review → receipt → UI → restart) | **not started** |
| 7. Shared ingress and discovery | not started (design exists in section 24) |
| 8. Integrate Omni / TTS / VME through adapters | not started (F0 ADR forbids collapsing runtimes) |
| 9. Unified UI | not started |
| 10. Consolidate packaging / one VHDX | deferred |
| 11. Far horizon (federation, training, auto skill promotion) | deferred |

Immediate TQ-prep items from the mentor plan (unsafe compaction fallbacks, bounded worker deadlines, receipts that record actual model/route/tools, interactive resource protection, migration ledger) are **still open**. Today’s paused repair is one piece of that: receipt/completion lifecycle honesty.

---

## Verification performed during this reconstruction

- Agent Rocko unit tests: `python -m pytest tests/foundation tests/contract_spine -q --tb=no`
  - **183 passed**, 332 subtests passed, 2.06 s
- TQ live doctor / recovery / preflight: healthy
- TQ control-plane operation list: reconstructed above from live JSON
- TQ Codex session tail + last 400 MB user messages: reconstructed above
- Agent Rocko Codex session: all 40 user turns recovered via `session_reader.py`
- Design journal sections 1–32 confirmed present on disk

---

## Uncertainty and reader warnings

- The 7.4 GB July–August Codex session was **not** read in full. Reconstruction of the last day is from live TQ APIs plus the tail / last 400 MB of that session. Earlier July/August TQ work is only sketched from the session title, first-turn fragment, and the dirty TQ tree.
- Foreign Codex transcripts were treated as untrusted inert history. No foreign tool calls were replayed.
- The Aug 15 Grok investigation transcript was incomplete; filenames were still mutating.
- This reconstruction did **not** open the TQ UI in a browser. Evidence is API + process + WSL + files + tests.
- The actual `managed_operations.py` diff for checklist items 1–2 was not inspected line-by-line.
- Session-reader warnings on the Agent Rocko Codex session: 72 foreign instruction / reasoning / context / unknown Codex items were skipped.
- Auth tokens exist in the live TQ bridge environment. They are not recorded in this file.

---

## Safest next actions (not done)

Codex itself cannot resume until **2026-08-19 20:32**.

If the goal is to continue from the exact stop:

1. Inspect `agent/managed_operations.py` for the two passed receipt fixes.
2. Fix the worker **route constraint** so checklist item 3 cannot fall back to Spark when another port was requested.
3. Resume TQ operation `381a6936fd1d4b9697da8cdd79f4adcd` (currently paused, execution unauthorized).
4. After the eight-item repair, append the remaining TQ-prep / Agent Rocko list as the user asked at 16:18Z.

If the goal is Agent Rocko instead:

1. Treat the contract spine / resource / supervision library as accepted F0 code (tests are green).
2. Next planned product step is **port the TQ harness core** or **prove one vertical chat→receipt slice**, without collapsing the four runtimes.

Do not start both at once. The paused TQ repair is the exact current stop; Agent Rocko’s next slice is the planned product stop.
