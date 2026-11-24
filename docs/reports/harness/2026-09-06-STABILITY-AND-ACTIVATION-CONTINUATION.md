# Stability, recovery feedback, and creative activation continuation

This bounded stability/connection-feedback continuation is installed and verified.
The four-distro campaign remains incomplete.
Evidence: artifacts/qa/stability-activation-20260906/.

Chris reported another power outage and system restart during this pass and
authorized normal process restoration. The outage itself is not investigated.
Interrupted model work is not counted as approved or automatically replayed.

## AR-authored changes

Actual AR Codex CLI capsule harness_builder_20260905 authored the source.
External QA staged, reviewed, tested and applied exact replies as recorded
bootstrap changes. These are not a guardian-promoted portable generation.

- Native guardian now checks backend identity after startup, with one probe
  ten seconds after each preceding probe completes. Three consecutive failures produce one unavailable event;
  successful restoration produces one recovery event. Healthy probes and repeated
  failures do not flood the log. This adds diagnostics, not automatic restarts.
- Health response reads now have an absolute two-second deadline after bounded
  connection/write setup, and reject responses exceeding 64 KiB. Previously a
  trickling response could extend the wait, and a valid-looking prefix could
  make an oversized response pass. Real TCP regressions reproduced both defects.
- A compact inline connection notice explains stale status and keeps drafts in
  place. Check connection reuses the existing bounded, coalesced status read.
  No toast, full reload, workflow replay, or additional poller is introduced.
- External integration audit caught the new JavaScript module missing from the
  explicit served-asset map before installation. AR added the registration and
  three packaged tests checking current literal JavaScript imports against the
  actual bundle. This is not a full JavaScript parser or browser acceptance test.

Authorship receipts:
stability-author-20260906-01 requested missing context rather than inventing
contracts; -02 supplied the implementation; -03 corrected a nonunique
QA-provided CSS anchor, import placement and test location.
stability-assets-author-20260906-01 supplied the asset route and regressions.
Raw replies are under artifacts/qa/harness-reliability-20260905/.

Initial native guardian bootstrap: guardian-bootstrap.json.
Source SHA 209b1f1fece92c86c7532a514b92af114e22390c3154f78d88ad5f36a2b07264;
installed executable SHA
7fbf4a1e1573329e890a9d5e5d1d946e7ba32e9e4147f42f1494f129183e4983.
The original executable is retained beside the receipt. The six-file portable
envelope and installed build identity were not promoted.

## Verification

- Rust: nine tests passed; Clippy all-targets with warnings denied passed.
- Actual TCP probes: before repair two failed and one passed; after repair all
  three passed, including oversized valid-prefix and slow-trickle responses.
- JavaScript: 35 focused connection, polling, conversation and request-timeout
  tests passed.
- Served UI plus new asset tests: 46 passed. The new test first failed on the
  real missing connection-notice route, then passed after its registration.
- Installed fixed behavioral evaluator: six fixed harness tests plus 23
  candidate tests passed in 4.17 seconds, no failures/skips, with the existing
  aggregate 256 MiB memory/memsw, 16-PID and half-CPU bounds. All owned cgroups
  were cleaned, with zero memory/PID failure counters.
  This was an external evaluator invocation against an exact QA source copy,
  not a native candidate promotion.
- Actual installed backend was paused for 45 seconds using SIGSTOP and resumed
  by a finally-protected helper using the verified PID/start identity.
  Notice appeared after 7.264 seconds; successful status was restored at 46.664
  seconds from pause start. Draft, route and selected orchestrator survived;
  there were zero mutating chat requests. Guardian recorded exactly one
  unavailable and one recovered event. Native CSS viewport 1441 x 901, no
  horizontal document overflow or viewport emulation.

The screenshot then exposed a remaining green Chat Ready badge and enabled Send
under the connection notice. AR authored a follow-through that displays
Connection unconfirmed, disables Send and guards Enter-key submission. It keeps
the draft editable and restores the actual conversation phase, including pending
approval, when the connection recovers. Five external checks of the production
closures passed. The final installed test passed as detailed below.
Authorship: stability-chat-author-20260906-01; exact external application:
chat-connection-bootstrap.json. Final app.js SHA-256:
2b4e6bab4ca11b7b45ebc98a79f104a7f966aef1b6bcaa742eb9266c848a53de.

QA issues are recorded separately: a Playwright wait predicate needed an
arrow function under the actual CSP; and testing the unsealed developer tree
hit its Python __pycache__ directory. The native assembler already excludes
caches. The fixed evaluator passed against a clean exact source copy without
weakening its directory rule. The first strict chat check compared mixed-case
text with CSS-uppercased innerText. The actual control uses uppercase styling;
the corrected assertion reads textContent and records both values. Its pause
helper still resumed safely, and its failed receipt is retained separately in
final-chat-qa-uppercase-error.json. None of these are product repairs.

## Review and restart recovery

First native review stability-review-20260906-01: Codex worker accepted;
Grok reviewer failed after approximately 300 seconds and produced no saved
output. Its native model-failure event confirms error_code timeout beneath the
generic ModelProviderError summary. No Grok approval is claimed.
Second review stability-review-20260906-02: Codex worker completed; the reviewer
was interrupted around the reported outage/restart. It was explicitly cancelled.
Its one retained process binding was proven absent through the existing broker
authority, then released with its exact fence/owner/operation identity. No
process was killed and no direct database write was used. This still required
external recovery, which remains an unattended-operation gap. The operation is
cancelled, but its reviewer workload still projects cancel_requested. Resource
release does not establish complete reconciliation of that retained graph.

Third review stability-review-20260906-03 completed but rejected the packet.
External QA had supplied updateServiceState without the productHealthLabel
helper body. Both models inferred that helper ignored connection errors and
could show Ready from a retained healthy snapshot. The actual helper already
checks global status/error first, and the installed screenshot showed Unavailable.
This was an external review-context omission, not a production defect. The
correct helper was preserved; no source was changed to satisfy that inference.

Fourth review stability-review-20260906-04 received the complete helper and
the same final source. Both roles completed in 212.108 seconds; Codex accepted
and Grok 4.6 at xhigh approved with no blocking findings, explicitly withdrawing
the mistaken inference. Both saved output hashes were independently verified.
Worker artifact: e8f924e200c33af53a19eaad858b28459324913098462511edecf59be6c845c3.
Reviewer artifact: 2703fe4c9da3c8b7d6645c1b6d5ab8e6bdb5e222812fc77d7d64d0e72e0b7e8b.
The reviewer cites the exact worker artifact. This is code review of supplied
excerpts, not independent execution, full-source approval or portable promotion.

The first normal codex-grok profile restart was at 14:46:40 UTC, guardian PID14960,
runtime PID12408. Static UI became available at 14:49:21 UTC, about161 seconds.
Installed UI hashes matched workspace bytes; all controls and dark styling
returned. Grok reviewer profile remains grok-4.6 with xhigh reasoning.

## Final installed acceptance

After review and zero-resource verification, the normal Shut down controls
stopped that runtime cleanly. The codex-grok profile restarted at
15:09:40.2607434 UTC, guardian PID6380, runtime PID19196. Static UI was observed
at 15:11:11.093087 UTC, 90.832 seconds after launch. Startup remains a separate
performance concern; no startup optimization or long-term uptime claim is made.

All 18 hashes across six source files match the workspace, copied source and
installed package. Served app.js, app.css and connection-notice.js also match
workspace bytes. See final-source-verification.json and final-installed.json.

The final real backend pause lasted 45.001 seconds with PID177 and its exact
start token verified. The UI detected unavailability after 6.571 seconds:

- Global status showed Unavailable and the inline connection notice was visible.
- Chat showed the amber Connection unconfirmed badge. Send was disabled;
  pressing Enter preserved the unsent draft and sent no mutating chat request.
- Check connection disabled during its status read. After backend resumption,
  confirmed status returned at 46.272 seconds from the pause start, approximately
  1.3 seconds after resumption. The notice disappeared, Ready and Send returned.
- Draft, route and selected orchestrator were preserved, with zero request replay.
- Guardian recorded exactly one unavailable event and one recovered event.

Evidence: installed-final-backend-recovery.json and its unavailable/recovered
screenshots, both visually inspected. The test helper cleared only its own draft
after acceptance. final-verified.json/.png show main Rocko Chat, dark native
1441 x901, no overflow, no open dialogs, empty composer, and zero active leases,
processes, activities or required cleanup. No viewport emulation was used.
The resource read took 516.833 ms; this is one idle read, not a throughput benchmark.

## Creative activation findings

No new creative installation or model execution was performed in this pass.
The source planner with disposable QA state reproduces these exact barriers:

- Whisper and TTS core: the rootfs review rejects built-in tts.core.
- Omni core: the rootfs review rejects built-in omni.core.
- FluidSynth: this rootfs selection first rejects the managed SoundFont
  dependency. Its native qualification/driver gaps remain separate.

The five shared Python groups used by the earlier candidate form an
execution-ready plan, but the current component lifecycle is narrower than
these composed creative selections. This must be implemented and qualified;
changing availability flags or running pip in the live app would not close it.

All 15 earlier FluidSynth candidate WAVs were re-read and their SHA-256 hashes
matched the saved receipt. They were already successful isolated renders;
their managed native component and product binding remain unfinished.
The running-app offer count remains the prior verified 34 of35 creative offers
blocked; that count has not been converted into a port-completion percentage.

Remaining campaign work includes managed creative activation, library/model
coverage, donor control/workflow parity, video preview and large imports,
browser-control activation, clearer work/qualification views, and autonomous
recovery/promotion. The older aggregate parity basis remains stale; no hashes
were silently refreshed to make it pass.
