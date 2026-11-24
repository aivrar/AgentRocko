# Independent review of Claude's Grok audit fixes — 2026-09-26

## Outcome and boundary

Claude's source changes make useful, concrete improvements. I reviewed the 31 changed production files against the saved originals (23 Python/JavaScript files and eight native files), including the supervisor integrations, rather than treating the reported test totals as proof of correctness. The focused checks I ran passed. However, three executable probes expose missed edge cases, and two native fallback defects remain visible in the code. The batch should not yet be described as fully qualified for shipping.

**This review made no production source edits, build, activation, app restart, WSL stop, model load, or download.** It adds review evidence and updates the handoff and scorecard. Claude's fixes remain source-only; the active frozen image does not contain them. Keep the fixes and complete the bounded follow-ups below before the next runtime update. Do not reverse native fixes simply to regain the fast build path.

The original claims of 23/27 bug findings and 4/18 performance findings fixed are Claude's audit accounting, not an independent release-completeness score. In particular, bug F2 is not fully resolved, bug F4 still assumes WSL's output convention, and performance F11 needs a deterministic cache key.

## Confirmed follow-ups

### CR1 — Reverb output depends on cache occupancy (medium; executable reproduction)

Source: `src/audiogen/synth/effects/time.py:206`–217, `ReverbFDN.process`, and `_build_ir` at 150–193.

The key rounds room size and damping to two decimals, while the IR is generated using the unrounded values. Warm the cache with room size `0.1001`, render `0.1049`, evict that entry with 33 other keys, then render `0.1049` again. The same request produces different audio: **1,997 of 2,000 samples differ; maximum absolute difference 0.1684878767** in the isolated impulse probe. The rounded-key collision predates this batch; the new eviction makes the claim that an evicted IR always rebuilds identically false. Concurrent requests with colliding keys have the same underlying ambiguity.

Smallest suitable correction: key the cache by the exact resolved parameters that `_build_ir` uses. If canonicalizing parameters instead, explicitly accept the resulting change in generated audio. Retain the 32-entry bound and lock. Add one regression with neighboring non-rounded parameters and eviction; the existing two-decimal test misses this.

### CR2 — Disconnecting a pending sign-in breaks its expiry pass (medium; executable reproduction)

Source: `src/agent_rocko/connectors/runtime.py:284`–295 and 575–595; `connectors/core.py:255`–274.

Begin a Gmail browser flow, disconnect its provisional account, expire the pending flow, then request its status. The new expiry update raises **`ConnectorError: Connection not found`**, since disconnect deletes the row but leaves the flow. Provider status also calls this expiry sweep. The flow is marked expired before the exception, so this is a failed expiry/status pass, not proof of a permanently broken provider.

Treat an already-disconnected account as an expected terminal condition, and cancel its pending flows during disconnect. Preserve real storage failures rather than broadly swallowing exceptions. Verify that neither status polling nor a later callback revives the disconnected account. The existing expiry test covers only an account whose row still exists.

### CR3 — Best-effort log monitoring still throws on thread exhaustion (medium; executable reproduction)

Source: `src/agent_rocko/bounded_subprocess_output.py:95`–153; new supervisor calls use `start_best_effort`/`stop_best_effort`.

Injecting the real thread-start failure class, **`RuntimeError("can't start new thread")`**, escapes `start_best_effort`. The failed start leaves an unstarted thread assigned; shutdown then throws **`RuntimeError("cannot join thread before it is started")`** through `stop_best_effort`. This contradicts the new methods' best-effort lifecycle guarantee, especially during resource pressure.

Leave no unstarted thread assigned after a failed start, and handle that specific operational failure in the best-effort path. Keep strict lifecycle methods strict and retain the last error for diagnosis. One failure-injection regression should cover failed start, safe cleanup, and a subsequent successful start.

### CR4 — QEMU's deadline still follows blocking reads (lower priority: inactive fallback; static finding)

Source: `native/windows_host/src/linux/qemu_backend.c:418`–456.

Both synchronous pipe-read loops run to EOF before `WaitForSingleObject` applies the timeout. A hung SSH process keeping stdout open never reaches the new timeout handling. Sequential stdout/stderr reads can also stall when the other pipe fills. On output overflow the code continues draining to EOF, so overflow does not guarantee prompt return either.

This is an incomplete fix to an existing fallback defect, not evidence of a new active-WSL regression. If this backend remains supported, one deadline must govern draining both pipes and waiting, followed by termination and reaping on failure. Qualify it with a silent hanging child and an output-filling child. Static review only here; no QEMU process was launched. Do not mark original bug F2 completely closed on the strength of the new wait-result check.

### CR5 — Native log sentinel is counted by backends that retain newlines (lower priority: inactive fallback; static finding)

Source: `native/windows_host/src/main.c:684`–709 and `native/windows_host/src/gui/webview_gui.c:1579`–1619. Compare WSL's newline stripping at `linux/wsl_backend.c:568`–571 with QEMU's raw output return at `linux/qemu_backend.c:452`–456.

Both parsers append `echo __TAIL_END__` and consume every newline-terminated line without explicitly removing the sentinel. This works with WSL, which strips the final newline. QEMU preserves it, so the sentinel is displayed/counted as a real log line. For example, `first\n__TAIL_END__\n` advances the cursor by two despite containing only one real log line. It can then skip the next real line or completion marker. A partial last line can also be consumed prematurely.

Remove the terminal framing suffix independently of whether a backend trims its trailing newline. Preserve incomplete real lines for the next poll. A small native parser regression should cover trimmed/untrimmed output, blank lines, partial lines, and the completion marker. No native execution or linked-host qualification is claimed by this review.

## Handoff accuracy and remaining validation

- The log-retention description needs correction: on oversized startup, the existing rotator retains the newest bounded tail in `.1`, rotates older archives, and truncates the live file to zero. It does not leave the newest 64 MiB in the live file while archiving the older part. See `bounded_subprocess_output.py:190`–218. This is a wording correction, not another product defect.
- Native files were only syntax-checked by Claude. A linked native build and relevant native tests are still needed before shipping those changes. They do **not** justify an image rebuild during this review. Plan one coherent update after source corrections and relevant checks.
- TTS engine source changes can alter the component payload identity. Reconcile that through the normal catalog/update process; do not silently treat the already-installed TTS payload as updated.
- The music form/section changes deliberately alter new renders in the cases documented by Claude. Existing generated artifacts remain unchanged.
- Four unfixed original bug dispositions and the deferred performance designs remain as documented in Claude's handoff. This review does not authorize expanding into every architectural optimization. Whole-history replay is a credible scaling concern; the already-measured multi-second observability cost is the stronger immediate runtime performance lead.
- Do not treat the reported broad-suite failures/errors as an independent clean suite. I did not reproduce or reclassify all of them. Claude reports 1,924 Python passes with 15 failures/4 errors, plus 862 UI passes; my narrower independent results are below.

## Independent verification

- `python -m pytest tests/foundation/test_grok_audit_fixes.py tests/foundation/test_connector_application_services.py::test_refresh_token_flag_reports_stored_tokens_and_expired_flows_end_their_record -q ...`: **14 passed, 4.39 seconds**.
- `node --test tests/ui/conversation-client.test.mjs tests/ui/vme-layers.test.mjs tests/ui/vme-timeline-edits.test.mjs`: **45 passed, 0.384 seconds**.
- `review_probes.py`: three isolated reproductions for CR1–CR3, using temporary state, synthetic audio, and a mocked thread-start failure. No provider request or live account was used. The first probe attempt encountered Windows SQLite cleanup retention; explicitly collecting the short-lived connections fixed the helper cleanup, and the subsequent run completed. Product findings are recorded in JSON, not inferred from that helper error.
- CR4 and CR5 are code-review findings, not claimed runtime tests. No full Python/UI rerun, source browser session, host link, native CTest, or new installed acceptance was performed.

Evidence: `artifacts/maintenance/port19-grok-audit-codex-review/`

- `normalized-diffs.json`: originals-to-source diffs with line-ending noise removed, all 31 production paths.
- `reviewed-source-hashes.json`: SHA-256 of the source files at completion of this review.
- `review_probes.py`, `probe-results.json`: executable reproductions and measured results.
- `targeted-tests.xml`, `targeted-ui-tests.log`: independent test results.

## Next work and reference map

1. Correct CR1–CR3 in source with focused regressions. Resolve or explicitly retain CR4–CR5 as unsupported-fallback limitations; do not claim universal backend correctness meanwhile.
2. Combine this review with the still-open installed findings: Media cold request/selected-detail timeouts, measured audit/observability latency, and overlapping Music & Audio placement controls. No current source change in this batch demonstrates closure of those observations.
3. When the source scope is ready, perform the necessary linked-native validation and one coordinated runtime update. Do not rebuild the image per finding or repeat the retained-state activation merely to acknowledge this review.

Read in order:

- `2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md` — updated coordination handoff, installed evidence and this review's open items.
- `2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md` — original change accounting, file list, native caveats, deferred findings, tests.
- `grok_audit/gaps-and-bugs-audit.md`, `grok_audit/performance-audit.md` — original audit findings; large coverage appendices need not be reread for these fixes.
- `artifacts/maintenance/port19-grok-audit/originals/` — pre-change source. Claude's edit scripts and patches in the parent directory are historical records; do not blindly rerun/reverse them over newer work.
- `2026-09-26-PORT19-FINAL-DELIVERY.md` — exact frozen build, successful qualification/activation and representative Audio Lab acceptance; unchanged by this review.
- `2026-09-06-OVERALL-READINESS-SCORECARD.md` — ongoing reference, now records CR1–CR5 without marking source fixes installed.
- `2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md` — running donor report and section 6 reference index.
