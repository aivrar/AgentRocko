> **Current donor-port progress authority — 2026-09-26:** [Four-donor source-of-truth scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It reconciles current donor source, remaining gaps, approved exclusions, and source-versus-installed evidence. Older completion/pending statements below are historical when superseded there. User requirements remain binding. [Reference index](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md).

# Claude audit 2 — active-code gaps, bugs and resource traps (2026-09-26)

**Status: source-only. Nothing here is installed or built.** I made no rebuild, activation, Rocko restart,
WSL stop or installed-runtime change. The frozen candidate `build/portable/AgentRocko-0.1.0-20260926-082339`,
`guardian-state/` and `artifacts/maintenance/port19-final-readiness/` were not touched. Tests ran on the
Windows host Python only.

This round follows `2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md` and deliberately skips everything that
round covered. It also corrects the defects Codex's independent review
(`2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md`) found in that round's fixes (CR1–CR5, §2b).

## 1. Method and what came back clean

The audit covered the code Agent Rocko runs in use (`src/agent_rocko`, its `ui/`, `engines/tts_server/server`,
`engines/omni/server`). The main focus was resource traps over long uptime: disk, memory, threads, processes
and leases. Bug-oriented reads covered the newest ported modules.

Checked and found bounded or correct (no change):

- **Ruff bug rules:** `B`, `PLW`, `SIM115`, `RUF006/012`, `ASYNC`, `S113/S310`. Nothing actionable. The hits
  are immediate-call lambdas in tests, FastAPI `File()` defaults, and handles closed by their owners.
- **Timeouts:** every `subprocess.run/check_output/communicate`, `urlopen`, `requests`/`httpx` call and
  process `wait()` has one. The one exception is a Windows-only `taskkill` call.
- **Long-lived maps:** every instance map/set that only gains entries was traced
  (`_active`, `_controls`, `_route_activity`, `_downloads`, `_owned_processes`, comfy `_entries`,
  `_live_revisions`, …). Each is released on completion. The only exception is the Omni/VME
  "projected operation id" sets, which hold one short string per operation.
- **Engine globals:** Bark history, abort flags, log subscribers, Whisper caches, model-load maps and worker
  log handles are all released or LRU-bounded.
- **HTTP ingress:** thread cap 64, queue 128, 30 s socket timeout, every body read size-checked.
- **UI:** document/window listeners are removed on dispose. The UI creates no blob URLs and no Web Audio
  contexts.
- **Leases:** broker admissions are paired with releases. Browser sessions expire by TTL inside their worker.
- **Operation debug log:** rotates and keeps a fixed number of archives.
- **New modules read in full:**
  - Python: `vme_beat_markers`, `image_artifact_validation`, `browser_layout`, `browser_snapshots`,
    `browser_download`, `browser_capture`, `vme_track_mix`, `typed_artifact_plans`
  - UI: `vme-effect-clipboard.js`, `vme-media-placement.js`, `vme-edit-modes.js`

  No defects found.
- **Pre-existing failures:** a sample of the "known failing" host tests was re-triaged (mailbox size cache,
  workflow journal pause, operation previews, regression package data, workspace experiments, component
  transaction). Each is test drift or host environment, not a product defect. Examples: a monkeypatched
  function the code no longer calls, a host `__pycache__`, a version string with `+agentrocko.1`.

## 2. Findings

| ID | Finding | Verdict | Action |
| --- | --- | --- | --- |
| A1 | Every MiniMax Music 3 song stays in `state/outputs/omni/minimax_music3/<job>/01.wav` after AR copies it into the artifact store, so each song uses its disk space twice (24-bit WAV, up to ~95 MB per 6-minute song), forever. | Holds (resource trap, disk) | **Fixed** |
| A2 | Temporary TTS jobs are only removed when the TTS gateway starts (`cleanup_old_jobs(72 h)` in the lifespan). Every AR-submitted job is a `temp_` job, and AR copies its audio into the artifact store. A gateway that stays up for days keeps every job folder, chunk WAVs included, until its next start. | Holds (resource trap, disk) | **Fixed** |
| A3 | ComfyUI outputs stay in `<comfy state>/<instance>/output/` after AR streams them into the artifact store, so every image/video is stored twice. | Holds (resource trap, disk) | **Not fixed — needs a design decision** (§4) |
| A4 | A saved Video Editor project whose file and all backups fail current validation (for example after a later AR version tightens VME validation) cannot be opened, overwritten or deleted. Save and delete both re-read it and raise; the list shows it as `unavailable`. | Holds (gap) | **Not fixed — needs a design decision** (§4) |
| A5 | The workflow-completion delivery loop exits for good if a scan raises anything other than SQLite-busy (e.g. an `OSError` from the event store) or a delivery thread cannot start. `OrchestrationWorkflowRuntime.start()` returns early while the runtime is `running`, so nothing restarts it: completion notices stop until Rocko restarts. The failure is recorded in `_failures`. | Holds (low likelihood) | Not changed: fail-closed looks intentional; recorded for review |
| A6 | Each TTS worker's stdout log (`worker_<model>_<port>.log`) grows for the worker's whole life. It is truncated only when that worker restarts. | Holds (minor) | Not changed: the engine can't import AR's bounded log helper; a copy would be new engine code |

### A1 — fix

- `runtime_supervisor.py`: new `AgentRockoRuntimeSupervisor.minimax_discard_output(job_id)`.
  - It removes one finished job folder under the managed root.
  - It refuses an invalid id, a folder that escapes the root, a symlink, any entry other than
    `01.wav`, and the job that is still generating.
  - It returns `False` if the folder is already gone.
- `omni_application_services.py`: new `discard_private_output(snapshot)`, called after
  `authority.transition(..., "completed")` on the generate path and on the `recover` path.
  - It runs only when the operation is durably completed, i.e. the artifact and its reference are
    committed. `recover` of a completed operation never reads the private file.
  - It is best-effort: an error leaves the file, exactly as today.
  - Runtimes without the method (test fakes) keep their files.
- The ambiguous path is unchanged. If the private response is lost, the file stays until `recover`
  imports it, then it is discarded.
- The legacy `/api/minimax_music3/generate` route never imports into the store, so its files and
  `output_url` are untouched.

### A2 — fix

- `job_manager.py`: `start_periodic_cleanup(max_age_hours, interval_seconds=6 h)` and
  `stop_periodic_cleanup()`.
  - A daemon thread repeats the existing `cleanup_old_jobs` sweep.
  - Same rules as startup: only `temp_` folders, never a `running` job, the same 72 h age.
  - An error is logged, and the thread keeps going.
- `tts_api_server.py`: the lifespan starts the sweep after the startup sweep and stops it at shutdown.

## 2b. Codex review of audit 1 — CR1–CR5

| ID | Codex finding | Action |
| --- | --- | --- |
| CR1 | Reverb IR cache keyed by rounded room size/damping while the IR is built from exact values, so the same request's audio depended on cache history (neighbour hit, or rebuild after eviction). | **Fixed.** `src/audiogen/synth/effects/time.py`: the key is the exact resolved `(sr, size, damp)` `_build_ir` uses. The 32-entry LRU and its lock are kept. Regression: a neighbour warm-up, then eviction, both give bit-identical output. |
| CR2 | Disconnecting an account with a pending sign-in, then expiring the flow, raised `Connection not found` in the expiry/status pass. | **Fixed.** `connectors/runtime.py`: `disconnect` first marks that account's `waiting`/`exchanging` flows `cancelled` ("Account disconnected"), sets their cancel event and clears their one-time material. Expiry skips the row update when the account row no longer exists; the audit record is still written. A late callback returns `False`; nothing revives the account. |
| CR3 | A thread-start failure escaped `start_best_effort` and left an unstarted thread assigned, so shutdown raised `cannot join thread before it is started`. | **Fixed.** `bounded_subprocess_output.py`: `start()` assigns `_thread` only after `thread.start()` succeeds; strict `start()` still raises. `start_best_effort` also catches `RuntimeError` (thread exhaustion) and `stop_best_effort` records its error; both keep `last_error`. Regression: a failed start, then a clean stop, then a successful restart. |
| CR4 | QEMU fallback: blocking pipe reads run to EOF before the timeout applies. | **Retained as a documented limitation of the unused QEMU fallback** (the live backend is WSL). A correct fix needs a single deadline across both pipes (overlapped I/O or a PeekNamedPipe loop) plus terminate/reap, and qualification with hanging and pipe-filling children. Not attempted without a way to run QEMU. Audit-1 bug F2 stays **open** for this backend. |
| CR5 | The setup/stream log parsers counted the `__TAIL_END__` sentinel as a real line on backends that keep trailing newlines (QEMU). | **Fixed (native).** New `cut_at_sentinel()` in `linux/backend_types.h`. `exec_with_log` (`main.c`) and `stream_poll_work` (`gui/webview_gui.c`) cut the output at the last sentinel before parsing and parse nothing if it is missing, whether or not the backend strips the newline. A partial last line waits for the next poll. |

Also corrected: the audit-1 handoff's log-rotation wording (§2 there). The next launch moves the newest bounded tail
to `.1` and starts an empty live file. Behaviour is unchanged.

## 3. Flags

- **Native code: yes (CR5).** `native/windows_host/src/linux/backend_types.h`, `main.c` and `gui/webview_gui.c`
  changed again, on top of audit 1's native set. Same consequence: native host rebuild, linked CTest and
  native startup acceptance before shipping. Separate diff: `artifacts/maintenance/port19-claude-audit2/native-fixes.diff`.
- **Audio (CR1):** after the fix, a reverb render always uses the IR for its own exact parameters. The
  one-in-a-process renders that previously picked up a neighbour's IR (a different room size or damping
  within 0.005) now sound as their own parameters specify. A render with a single set of reverb parameters
  in a fresh process is unchanged. Stored audio is unaffected.
- **Dependencies:** none.
- **Catalogs / contracts / config:** none.
- **TTS component identity:** `engines/tts_server/server/job_manager.py` and `tts_api_server.py` changed. The
  TTS engine payload changes identity on the next catalog transition. It already does from audit 1's
  `job_manager.py` / `audio_assembler.py` changes, so there is no new cost.
- **Stored data / behaviour:**
  - **A1:**
    - After an update, newly completed MiniMax songs no longer leave a private WAV.
    - Songs generated before the update keep their private copies; nothing migrates them.
    - They are safe to delete by hand only for operations shown as completed.
  - **A2:**
    - Temp TTS job folders older than 72 h now disappear while the gateway runs, not only at its next start.
    - Named/project jobs are never swept.
    - An AR TTS operation left non-terminal for more than 72 h already lost its job folder at the next
      gateway start; now that can also happen without a restart.

## 4. Decisions needed (not fixed)

- **A3 (Comfy output copies).** Deleting ComfyUI's copy after import is *not* safe today:
  - AR does not give each operation its own `filename_prefix`.
  - ComfyUI's execution cache returns the *same* output filenames when an identical prompt runs again
    in the same process lifetime (e.g. a fixed seed).
  - So a later identical run would point at a deleted file.
  - A safe fix first makes each operation's save nodes unique (per-operation `filename_prefix` in the
    compiled workflow). That changes workflow compilation and cache behaviour. Then outputs can be
    removed after durable completion, like A1, through a `cleanup_outputs` method beside the supervisor's
    existing `cleanup_inputs`.
- **A4 (unreadable VME project).** This needs a way to delete, or overwrite, a named project whose content
  cannot be validated. The current delete contract requires a readable `expected_revision`. Options:
  - a confirmed "remove unreadable project" action keyed by the file fingerprint the inventory already
    records;
  - or moving the unreadable folder aside on the next save under that name.

  Until then the folder can be removed by hand from the VME state root.

## 5. Changed files

Originals are in `artifacts/maintenance/port19-claude-audit2/originals/`. The combined diff is
`artifacts/maintenance/port19-claude-audit2/source-fixes.diff`; `git apply --check -R` passes.

- `src/agent_rocko/runtime_supervisor.py` (A1)
- `src/audiogen/synth/effects/time.py` (CR1), `src/agent_rocko/connectors/runtime.py` (CR2),
  `src/agent_rocko/bounded_subprocess_output.py` (CR3). For these, the saved originals are the post-audit-1 files.
- Native (CR5): `native/windows_host/src/linux/backend_types.h`, `native/windows_host/src/main.c`,
  `native/windows_host/src/gui/webview_gui.c`. Diff: `native-fixes.diff`; `git apply --check -R` passes.
- `src/agent_rocko/omni_application_services.py` (A1)
- `engines/tts_server/server/job_manager.py` (A2). The saved original is the post-audit-1 file.
- `engines/tts_server/server/tts_api_server.py` (A2)
- Tests:
  - new `tests/foundation/test_claude_audit2_fixes.py` (A2 ×2);
  - three A1 tests appended to `tests/foundation/test_omni_application_services.py`;
  - CR1 and CR3 tests in `test_claude_audit2_fixes.py`;
  - CR2 test in `tests/foundation/test_connector_application_services.py`.
- Native CR5 evidence: `artifacts/maintenance/port19-claude-audit2/native_sentinel_check.c`. It is standalone
  and not added to CMake.
- Scripts (single-use records; each asserts its anchors, so do not re-run them):
  - `artifacts/maintenance/port19-claude-audit2/_patch.py`
  - `fix_a1_minimax_output.py`
  - `fix_a2_tts_periodic_gc.py`
  - `add_tests_a1.py`
  - `fix_cr1_cr3.py`, `add_tests_cr1_cr3.py`
  - `fix_cr5_native_sentinel.py`: its first run wrote a NUL byte into the header through a string-escape
    mistake. The header was restored from the saved original, and the script was rewritten with raw
    strings and re-run. The header is verified plain ASCII.

## 6. Test results

- **Regression tests against the pre-fix code.** Saved originals were swapped in and back out in one command,
  and the fixed files were verified restored.
  - **A1:** 3 tests fail on the original: the private file was never discarded, and the supervisor method
    was missing.
  - **A2:** the tests need `start_periodic_cleanup`, which the original lacks.
  - **CR1–CR3:** 3 tests fail on the audit-1 versions: different reverb samples; `RuntimeError: can't start
    new thread`; `Connection not found`.
  - With the fixes, all of them pass.
- **Focused suites (host):**
  - All `test_omni_*`, `test_tts_*` and `test_shared_ingress_tts*` suites, plus runtime-supervisor
    lifecycle, OuteTTS controls, creative CPU convergence, and both audit-fix suites: **625 passed,
    1 skipped**. This includes `test_tts_lazy_gateway.py`, whose one test was on the pre-existing failure
    list and passes now.
  - Comfy supervisor, connector application services, VME temporal effects, runtime/Omni supervisors,
    Omni private worker, and both audit-fix suites, after CR1–CR3: **99 passed**.
  - VME audio generation, FluidSynth, creative idempotency: **33 passed**.
- **Native (CR5):** MSVC `cl /Zs` (VS 2022, the CMake Windows defines, webview include) on `main.c`,
  `gui/webview_gui.c`, `linux/wsl_backend.c` and `linux/qemu_backend.c`. No errors; only the pre-existing
  `strdup` and `run_cli_repl` warnings.
  - `native_sentinel_check.c` was compiled and run with the same compiler: **10/10 passed**. It covers WSL
    (trimmed) and QEMU (untrimmed) output, blank lines, partial lines with and without the newline, no new
    output, the `__DONE:` marker, a missing sentinel, null output, and sentinel text inside a log line.
  - Not linked into the host, not run under CTest, not launched.
- **Ruff:** clean on every changed Python file, `tts_api_server.py` included.
- **Not run:** the UI suite (no JavaScript changed this round); the full foundation suite.

## 7. Unresolved

1. A3 and A4 need decisions (§4).
2. A5 and A6 are recorded, not changed.
3. CR4 (QEMU fallback deadline) is retained as a limitation; audit-1 bug F2 remains open for that backend.
4. Native set (audit 1 + CR5): the linked host build, CTest and native startup acceptance are still needed
   before it ships.
5. The installed-runtime observations in `2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md` were not
   worked in this round: Media Library cold-request and selected-detail timeouts, multi-second
   observability audit latency, and the overlapping Music & Audio placement controls.
6. None of this is installed. Review it with audit 1's source fixes for the next coordinated update.
