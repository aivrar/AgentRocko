# Grok audit review — Claude handoff (2026-09-26)

**Status: source-only. Nothing here is installed or built.** No rebuild, activation, Rocko restart, WSL
stop or installed-runtime change was made. The frozen candidate
`build/portable/AgentRocko-0.1.0-20260926-082339` was only *read* (its `app.json`, to confirm which native
setup path is live). `guardian-state/` and `artifacts/maintenance/port19-final-readiness/` were not touched.
All tests ran on the Windows host Python/Node, not in the distro.

Inputs reviewed: `grok_audit/gaps-and-bugs-audit.md` (27 finding IDs) and `grok_audit/performance-audit.md`
(18 finding IDs). Every finding was re-read against the working tree before any change.

## 1. Verdict summary

| Audit | Findings | Hold up and fixed | Hold up, no change (reason below) | Did not hold up |
| --- | --- | --- | --- | --- |
| Gaps and bugs | 27 | 23 (F1–F8, F11, F13–F21, F23–F27) | 4 (F9, F10, F12, F22) | 0 |
| Performance | 18 | 4 (F1, F4, F11, F14) + F8 partly via bug F1 | 13 | 0 |

The audits are accurate: every cited mechanism is real at the cited lines. Several are low impact
(fallback VM backends AR never selects, the linbox template's builder page, edge sizes); those are still
fixed when the fix is small and local, and flagged as such.

## 2. Flags (read before merging into an update)

- **Native code — needs a native host rebuild.** Eight files under `native/windows_host/src/` changed
  (list in §5). This changes the native source identity, so an update carrying them cannot use the fast
  "native host unchanged" DependencyUpdate path the 082339 candidate used. They are an independent set:
  back them out with `git apply -R artifacts/maintenance/port19-grok-audit/native-fixes.diff` or by
  copying `artifacts/maintenance/port19-grok-audit/originals/native/…` back. Checked only with an MSVC
  compile of each changed file (`cl /Zs`, VS 2022, same defines/includes as CMake): no errors, no new
  warnings. Not linked, not CTest-run, not launched.
- **Dependencies:** none changed (no lockfile, wheel or package change).
- **Catalogs / contracts / config:** no file under `config/`, `contracts/` or `packaging/` changed. Two TTS
  engine files changed (`engines/tts_server/server/audio_assembler.py`, `job_manager.py`); they are
  part of the TTS engine payload, so the TTS component definition may change identity on the next
  catalog transition.
- **Stored-data / behaviour compatibility:**
  - VME music: the same recipe + seed now renders differently in two cases — pieces shorter than a
    template's section count (F16) and forms with two equal same-kind sections (F17: the drum fill before
    the next section is now picked, which also shifts later RNG draws). Existing audio artifacts are
    immutable and unaffected.
  - Connectors: `has_refresh_token` now reflects the stored metadata (was always `true` on full records).
    An OAuth browser flow that expires now moves its connection row from `authorizing` to `error`
    ("Authorization expired"). Rows already stuck in `authorizing` from before are not migrated.
  - Guardian runtime: starting an already-running build from a *different* active root now fails
    (`runtime_build_or_root_mismatch`) instead of passing.
  - Engine logs: TTS `engine.log`, MiniMax `minimax_music3.log`, the Omni worker logs and each ComfyUI
    instance log now rotate at 64 MiB with 4 archives (`.1`–`.4`), like the inference worker logs. An
    existing log larger than 64 MiB is rotated on the next launch: its newest bounded tail goes to `.1`
    (older archives shift down) and the live file starts empty. *(Wording corrected 2026-09-26 after
    Codex review; behaviour unchanged.)*
  - Job documents: `recover(revision=0)` now raises instead of restoring last-known-good.

## 3. Gaps-and-bugs audit — per finding

| ID | Verdict | What was done |
| --- | --- | --- |
| F1 | Holds (live: WSL) | All four backends check `growbuf_append`. WSL: output past 64 MiB now stops the command, restarts the shell and returns `LINUX_ERR_OUT_OF_MEMORY` ("Command output exceeded 67108864 bytes") at once, instead of a 30 s timeout while holding the only exec lock. QEMU/TinyEMU/WHPX report the overflow too. |
| F2 | Holds (fallback backend) | QEMU: a wait that times out terminates ssh and returns `LINUX_ERR_TIMEOUT`; the function returns its real result. |
| F3 | Holds (theoretical with sync pipes) | A short write marks the shell dead and returns `LINUX_ERR_PIPE_FAILED` with the byte counts. `growbuf_init` failure is also handled. |
| F4 | Holds (live: setup log) | `exec_with_log` and `stream_poll_work` append `; echo __TAIL_END__` to the `tail` command, consume only complete lines, and count every line (blank and marker lines too), so the cursor matches `tail -n +N`; an unfinished last line is re-read when complete. The page advances by the new `consumed` count. |
| F5 | Holds | Both launchers check their exec results; the setup runner fails immediately, `streamExec` rejects with a message instead of reporting "started". |
| F6 | Holds (memory safety) | New `growbuf_append_printed()` in `backend_types.h` clamps to what `snprintf` stored. Used at all 11 fixed-buffer sites in `main.c`/`webview_gui.c`. A setup-script line that does not fit now fails setup ("a configured value is too long") instead of running a truncated script. `stream_poll_work` builds JSON directly (no 4 KiB entry buffer). The POSIX `socket_request` is not compiled for Windows and was left unchanged. |
| F7 | Holds | `conversation-client.js`: one `turnMessageCount()` used by count, trim and send; notification-only turns now count as a message everywhere. |
| F8 | Holds | TinyEMU releases `exec_lock` on out-of-memory. |
| F9 | True, not a defect in use | `stub_backend.c` is a placeholder the detector never selects. No change. |
| F10 | True (dead branch), no change | `tests/foundation/test_conversation_authority.py::test_terminal_state_fail_transition_is_rejected` pins `transition_not_allowed` for failing a finished session, so the current reply is the tested contract; the unreachable branch is harmless. |
| F11 | Holds | `CapabilityInvocation` validates its thawed (JSON-native) payload, so arrays pass the TTS dry-run/submit validators. |
| F12 | True inconsistency, no change | The published schema `contracts/spine/capability-discovery.schema.json` requires `replica_count >= 1`, and AR only emits available entries, so "unavailable" is not representable by contract. Changing it is a contract decision. |
| F13 | Holds (user-visible) | `has_refresh_token` comes from metadata; PAT/bot-token accounts no longer report a refresh token. |
| F14 | Holds | Expiring a waiting flow persists `status="error"`, `last_error="Authorization expired"` and audits `authorize_expire` (device flows already did this from their poller). |
| F15 | Holds | Outlook `send_draft` returns the caller's id; only the URL path is encoded. |
| F16 | Holds | `Form.build` keeps only as many leading sections as there are bars; totals always equal the target. |
| F17 | Holds | `_next_section` uses identity, like `current_section_idx`. |
| F18 | Holds | A zero-byte upload runs `: > path` and creates the empty file. |
| F19 | Holds | `HarnessEventStoreIntegrityError` (e.g. >8 events on a correlation) is translated like other verification failures, so the record is deferred instead of rolling back the whole refresh. |
| F20 | Holds | An existing runtime passes only for the same build and the same resolved root. |
| F21 | Holds (no production caller yet) | On conflict, the mailbox is read again after the failed write. |
| F22 | True, not changed | POSIX-only `qemu_backend_posix.c` (not in the Windows host build); a correct fix needs `poll()`+kill with a deadline and cannot be compiled/tested here. |
| F23 | Holds (chunks < 16 ms) | Each fade covers at most half the chunk. |
| F24 | Holds (my earlier code) | Duplicating layer 200 throws the existing "no room" error. |
| F25 | Holds | `keyframeValueAt` collapses points within 1 ms to the later one, exactly like `normalize_keyframe_points`. |
| F26 | Holds | Only `revision=None` falls back to last-known-good. |
| F27 | Holds | `describe` fetches `limit+1` rows; `truncated` means a row was actually omitted. |

## 4. Performance audit — per finding

| ID | Verdict | What was done / why not |
| --- | --- | --- |
| F1 | Holds (reachable via AR's `/api/jobs` proxy and `tts.jobs`) | **Fixed.** `JobManager.list_jobs` caches each job's summary by `(path, inode, mtime_ns, size)`; every job write is an atomic replace (new inode), so an unchanged job is never re-parsed and every update is seen. |
| F2 | Holds, small | Not changed: dropping per-job locks needs lock-lifetime rules; one lock + one path per job. |
| F3 | Holds, by design | Not changed: full rewrite + fsync per chunk is the durability choice; batching needs a decision. |
| F4 | Holds (unbounded disk) | **Fixed.** The four engine supervisors use `BoundedSubprocessLogFile` (64 MiB + 4 archives), started at launch and on adoption, stopped at shutdown; new `start_best_effort`/`stop_best_effort` never break a lifecycle path. |
| F5 | Holds | Not changed: broker history needs a retention policy (stored-data change) — recommend a design item. |
| F6 | Holds | Not changed: snapshot `COUNT(*)` per segment; segments are bounded; caching counts touches observability contracts. |
| F7 | Holds, small | Not changed: one process-table walk per 10 s, only on Observe/Respond. |
| F8 | Holds | Partly fixed by bug F1 (clean error instead of a 30 s stall under the exec lock). The base64 transfer design is unchanged. |
| F9 | Holds | Not changed: the growing `tail` prefix is bounded by the log; the cursor bug itself is fixed (bug F4). |
| F10 | Holds | Not changed: Comfy bridge output copies (≤ 32 MiB, rare). |
| F11 | Holds | **Fixed.** Reverb IR cache is a thread-safe LRU of 32; IRs are deterministic, so eviction never changes audio. |
| F12 | Holds, bounded | Not changed: bounded by the 2 GiB admission estimate. |
| F13 | Holds | Not changed: capping `/api/audio/render` duration is a behaviour decision. |
| F14 | Holds | **Fixed.** An active trace sizes its capture tree at most once a second (the 60 s limit still checked every tick). |
| F15 | Holds — **largest remaining item** | Not changed: each chat turn replays and re-hashes the whole session stream; the fix is checkpoint-based context projection (architectural). Recommend it as the next performance work item. |
| F16 | Holds, bounded | Not changed (≈2 copies of PCM, ≤ 500 chunks). |
| F17 | Holds | Not changed: self-build qualification scope is a policy decision. |
| F18 | Holds, bounded | Not changed. |

## 5. Changed files

Python/JS source (originals in `artifacts/maintenance/port19-grok-audit/originals/`, diff in `source-fixes.diff`):
- `src/agent_rocko/ui/conversation-client.js` (F7), `src/agent_rocko/ui/vme-layers.js` (F24),
  `src/agent_rocko/ui/vme-timeline-edits.js` (F25)
- `src/agent_rocko/contract_spine/capability_invocation.py` (F11)
- `src/agent_rocko/connectors/core.py` (F13), `src/agent_rocko/connectors/runtime.py` (F14),
  `src/agent_rocko/connectors/providers.py` (F15)
- `src/audiogen/form.py` (F16), `src/audiogen/compose.py` (F17), `src/audiogen/synth/effects/time.py` (perf F11)
- `src/agent_rocko/execution_archive_sources.py` (F19), `src/agent_rocko/guardian_runtime.py` (F20),
  `src/agent_rocko/durable_agent_graph.py` (F21), `src/agent_rocko/job_document_store.py` (F26),
  `src/agent_rocko/implementation_graph.py` (F27)
- `engines/tts_server/server/audio_assembler.py` (F23), `engines/tts_server/server/job_manager.py` (perf F1)
- `src/agent_rocko/bounded_subprocess_output.py`, `src/agent_rocko/runtime_supervisor.py`,
  `src/agent_rocko/omni_runtime_supervisor.py`, `src/agent_rocko/omni_private_worker.py`,
  `src/agent_rocko/comfy_private_supervisor.py` (perf F4)
- `src/agent_rocko/browser_control.py` (perf F14)

Native (diff in `native-fixes.diff`): `native/windows_host/src/linux/backend_types.h`, `linux/wsl_backend.c`,
`linux/qemu_backend.c`, `linux/tinyemu_backend.c`, `linux/whpx_backend.c`, `main.c`, `gui/webview_gui.c`,
`bridge/fs_bridge.c`.

Tests: new `tests/foundation/test_grok_audit_fixes.py`; additions to `tests/foundation/test_guardian_runtime.py`,
`test_connector_application_services.py`, `test_execution_archive_deferred.py`, `test_durable_agent_graph.py`,
`test_job_document_store.py`, `test_implementation_graph.py`, `test_comfy_private_supervisor.py`,
`test_runtime_supervisor_lifecycle.py`; `tests/ui/conversation-client.test.mjs`, `vme-layers.test.mjs`,
`vme-timeline-edits.test.mjs`.

Scripts (single-use records; they assert their anchors, do not re-run): `artifacts/maintenance/port19-grok-audit/`
`fix_python_js.py`, `fix_native.py`, `fix_performance.py`, `fix_tts_job_list.py`, `add_tests.py`,
`add_ui_tests.py`, `add_performance_tests.py`.

## 6. Test results

- Every new regression test was run against the saved original of its module and **failed**, then passed
  on the fix (18 checks: 12 Python bug fixes, 3 UI fixes, 3 performance fixes — reverb cache, trace
  sizing, TTS job list). The supervisor log assertions use the new `_engine_log` attribute, which the
  originals do not have.
- UI: `node --test tests/ui/*.test.mjs` → **862/862 passed**.
- Focused Python (changed modules + their direct suites): all pass (`test_grok_audit_fixes.py` 13,
  guardian/connectors/archive/graph/job-document/implementation-graph suites, supervisor suites 60, TTS 53).
- Wider Python regression over every test file that imports a changed module (132 files, 4 shards):
  **1,924 passed, 15 failed, 4 errors, 15 skipped.** 13 of the failures and all 4 errors are on the
  known pre-existing list (`artifacts/maintenance/port19-claude-review/full-foundation-2026-09-25-failing.txt`:
  orchestrator-fabric ×5, mediated-tool-execution ×4 incl. the Windows "native Linux CLI route" cases,
  mailbox size cache, workflow journal, TTS lazy gateway, agent-graph streaming errors). The other 2 were
  load flakes from running 4 shards at once and pass alone: `test_comfy_private_supervisor.py::
  test_gpu_process_listener_and_h2_lease_release_as_one_exact_lifecycle` ("lease_not_active" renewal
  timing; passed 3/3 alone) and `test_openai_compatibility.py::test_live_duplicate_compatibility_identity_headers_fail_closed`
  (WinError 10053 loopback abort; passed alone). No new failure is attributable to these changes.
- Ruff on all changed Python files: clean except a pre-existing `F601` duplicate `"PYTHONDONTWRITEBYTECODE"`
  key in `comfy_private_supervisor.py` (same value twice; present in the original, not touched).
- Native: MSVC compile check only (see §2).

## 7. Unresolved / for Codex

1. Native set needs a native host build + CTest + native startup acceptance before it can ship; or back it out
   (§2) to keep the next update on the fast path.
2. The webview page JS change (`linesSeen += p.consumed`) lives inside a C string; not browser-exercised.
3. No change for bugs F9, F10, F12, F22 (reasons in §3).
4. Performance items left by decision (§4); the one worth scheduling is F15 (chat turns replay the whole
   session stream).
5. None of this is installed; review together with the next update as planned.
