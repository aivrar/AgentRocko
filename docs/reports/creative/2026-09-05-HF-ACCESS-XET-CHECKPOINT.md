# Hugging Face access, Xet and continued library/UI checks

Date: 2026-09-05. The creative-library and four-donor UI campaign remains in
progress. This is a bounded continuation, not full library qualification or a
promoted portable. Chris requested a saved HF token and "het"; Xet remains the
working interpretation of that spelling. No real user HF token was supplied.

## Product changes and authorship

Agent Rocko authored every product change in this pass through actual AR chat
using Codex CLI. External Codex diagnosed, reviewed, applied exact replacement
replies, wrote QA tests, and verified the running app. These are externally
applied bootstrap changes, not sealed/promoted H4 candidates. The existing
whole-file H4 limits still prevent representing most of these source files as
ordinary H4 edits. Donors were not modified.

The Model Library now has collapsed **Hugging Face access** controls. Saving
uses the existing encrypted credential authority, with only Saved/Not set
metadata returned. The password is never returned to the UI. Save/remove are
restricted to the authenticated local UI; an orchestrator can use the saved
credential for approved model discovery/downloads without reading the secret.
The renderer keeps only an ephemeral password draft, clears detached inputs
and clears the draft on successful save/remove, suspension and disposal.
It preserves the draft through unrelated redraws and ignores stale completions.
Status loads on opening the disclosure, without another background poll.
Failure/retry feedback stays inline. Saving does not establish access approval
to a gated model. No toasts were added.

Metadata and raw HTTPS downloads rebuild authorization for each redirect and
send the HF token only to the exact HTTPS huggingface.co origin. The parent
passes it to the isolated file worker through bounded stdin JSON, never argv
or environment variables. The parent redacts its exact value from worker
output. Tests cover corrupt vaults, denied remote/internal writes, invalid
tokens, stale UI requests, redirect origins, private-pipe errors and cleanup.

The file worker also supports optional Xet through the already installed
candidate SDKs, huggingface-hub1.29.0 and hf-xet1.6.0. It validates the exact
reviewed commit, size and digest before transfer, writes directly to the
existing .part file, checks actual size/SHA-256, and publishes atomically.
It emits transport and reconstruction progress events. Missing optional SDKs
and non-Xet files select the existing HTTPS path; an Xet transfer/auth/integrity
failure does not silently fall back. Worker CPU affinity is at most two CPUs,
nice10, four concurrent Xet ranges, high-performance mode off, chunk cache off.
The SDK controls and small-file evidence do not prove large-model throughput,
hard memory limits, or complete cancellation qualification for Xet.

**Live dependency boundary:** the ordinary live app does not yet contain
huggingface-hub/hf-xet. The product code can use Xet when that shared dependency
graph is installed; live downloads currently use HTTPS. No live pip install,
dependency promotion, qualified optional-engine activation or all-library
success is claimed. Token access works independently of these SDKs.

The mailbox that powers Smoke Finch reached approximately252KB with48 finished
messages. New16KB self-build prompts failed before creating a chat turn.
Rocko's repair reclaims a journaled terminal prefix only on explicit byte/count
pressure, retaining active messages and all canonical events/history. Archived
successful requests are checked against exact journal identity and replayed by
the normal runtime; changed prompts and failed requests are refused. A native
16.6KB follow-up reclaimed16 terminal messages and completed normally.

One QA authoring request accidentally exceeded the separate32KiB mailbox
message bound, while the chat API accepts48KiB. It failed, preserved its draft,
and was reduced before retry. That size-limit mismatch and the generic
"Result unconfirmed" feedback remain open; see hf-polish-oversized-request.json.

## Validation and evidence

Artifacts are under `artifacts/qa/creative-campaign-20260905/`, with raw AR chat
replies under `artifacts/qa/chat-canvas-20260904/`.

- Backend regression:151 tests passed in198.72s across orchestrator fabric,
  durable graph, retained mailboxes, Model Hub, HF access and CLI. The final Xet
  addition then passed41 HF/Hub tests plus7 Xet boundary tests. Model Library
  tests:18 passed after the final style correction. Ruff passed.
- Native UI: synthetic save/remove, page-reload persistence, password clearing,
  no browser storage, refresh preservation and400/700/1000/1500px layouts pass.
  `native-hf-access.py`, `hf-access-native.json`, `hf-access-*.png`.
  The first screenshots exposed browser-default password styling; Rocko's
  correction reuses creator-input/field/actions/disclosure classes. The final
  normal restart and repeat native checks pass with that correction installed;
  both400px and full-window screenshots were visually reviewed. The app is
  left on the expanded access panel with no token saved and an empty password
  field. `hf-access-ready.png` records that final state; viewport emulation
  was cleared.
- A bounded plaintext scan of8212 files in credentials/logs/harness found zero
  copies of the synthetic native token; `hf-native-redaction.json`. Files over
  128MiB and other directories were outside that scan. The test token was removed.
- Actual Xet download: microsoft/speecht5_tts at
  30fcde30f19b87502b8435427b5f5068e401d5f6, spm_char.model,238473bytes,
  SHA2567fcc48f3e225f627b1641db410ceb0c8649bd2b0c982e150b03f8be3728ab560.
  Transfer15.541s including worker/SDK startup; peak RSS71404KiB,11 threads;
  verified reuse0.784s,23512KiB/one thread, no second transfer. Both processes
  reaped, .part removed. `xet-candidate-result.json`, `xet-candidate-*.log`.
- Mailbox pressure, retained active prefix, immutable transcript and archived
  duplicate replay are covered by focused tests. `chat-mailbox-probe.json`
  records native recovery metadata without message payloads. After the final
  restart, all three previously captured full transcript turns still match
  exactly; `mailbox-history-native.json` records33 retained queue entries,
  revision148 and the completed follow-up. Canonical history was not pruned.
- AR's independent Codex-worker/Grok-reviewer operation
  `hf-access-xet-review-01` completed with an approved verdict, no failed,
  indeterminate or backpressured workloads and no cleanup errors. The review
  is an inspection of supplied core excerpts and reported evidence, not
  independent execution of tests or SDK-internal qualification.
  `hf-access-review-evidence.json` verifies worker artifact
  6a4f385d94e1ccbd145c4a315e8951e77e80095d7a6f385579fe8761bb86fd73
  and Grok artifact
  1faf0d6158fcf9cfbeed7bd742aeb3056615bf31487bc45c1081f9882c6e9636.

All source receipts use `codex-hf-*-bootstrap-receipt.json` and
`codex-mailbox-capacity-bootstrap-receipt.json`. `verify-campaign-checkpoint.py`
checks24 files across workspace, installed source and installed package.

## Installed checkpoint and process ownership

Normal launcher PID13824, wrapper4700, started2026-09-05T20:58:22.6085471Z,
profile `codex-grok`; ingress10190, WebView2 CDP9229. Logs:
`hf-polish-launch.stdout.log` and `.stderr.log` (empty stderr). Normal launcher
setup installed the final source, including the visual correction. All72
expected source/installed hashes match. Ready took141.204s; the prior HF
restart took142.663s, and an earlier candidate-overlapped launch took186.108s.
Startup efficiency is not repaired.

The resource broker reports SQLite integrity OK, revision106, zero active
leases/processes/activities, zero cleanup backlog and no provider reservations.
The disposable registration
`linbox-Agent_Rocko-build-8592-20260905-045726` is stopped and retained. All Xet
test processes were reaped before stopping it. The live app remains open.

References for the optional SDK integration:
[HF environment controls](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables),
[HF download API](https://huggingface.co/docs/huggingface_hub/package_reference/file_download).
The pinned SDK source actually inspected is retained in
`xet_get-installed.txt`, `get_hf_file_metadata-installed.txt` and
`xet-utils-installed.txt`; newer documentation is not evidence of pinned behavior.

## Other continuation results

The video timeline Fit control now fits all rails within the actual pane;
zoom8 still permits horizontal scrolling and rail-relative75% seek is correct.
Native400/700/1000/1500px checks preserve the exact project at revision4.
`timeline-fit-native.json`, `timeline-fit-*.png`,
`codex-timeline-fit-bootstrap-receipt.json`;5 existing UI tests pass.
This does not establish a complete Linux video donor port.

The F5 dependency candidate advanced beyond the previous resolution failure.
Rocko authored cached_path1.8.10+agentrocko.1 with the existing Rich15.0.0 and
Grok's F5core1.1.17+agentrocko.2 wheel. Both installed with39 new packages and
zero changes to pre-existing package versions; pip check passed. Real
cached_path local/HTTP downloads, cache reuse and Rich progress work.
F5 import then fails because datasets1.1.1 references removed
pyarrow.PyExtensionType. Latest datasets5.0.1 accepts PyArrow25 but caps
fsspec at2026.6.0, below this candidate's2026.7.0. No additional compatibility
fork, F5 generation or live activation has been completed.
Evidence: `cached-path-compat/candidate-install.json`, `runtime.json`,
`runtime.log`, `datasets-latest.json`. Candidate remains retained and stopped.

Continue the wider checklist in
`docs/reports/creative/2026-09-05-LIBRARY-INSTALL-AND-UI-CONTINUATION.md`: remaining incompatible
creative engines, optional activation, video interaction/control parity,
browser/Canvas qualification, history checkpoint management, older job owners,
inventory pagination, startup latency and the remaining overly technical UI copy.
