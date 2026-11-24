# Library installation and UI continuation — 2026-09-05

Status: in progress. Latest user instruction is to finish hands-on UI testing,
check all creative libraries' installation first, then a few creative models.
Chris explicitly repeated that Rocko must work on itself. Creative model tests
are authorized; local agent inference is still excluded.

## Current work and process ownership

**Latest continuation:** read `docs/reports/creative/2026-09-05-F5-AND-WORK-PAGING-CHECKPOINT.md`.
F5 now passes the datasets/PyArrow data path, API/Trainer imports and a small
untrained computation in the disposable candidate. Work inventory paging
reaches the later creative jobs; its installed focus/lifecycle verification
and review findings are recorded there. Older process and blocker statements
below are historical. Live dependency activation remains unfinished.

**Newer checkpoint:** read `docs/reports/creative/2026-09-05-HF-ACCESS-XET-CHECKPOINT.md` first.
The timeline Fit repair passes native checks, F5 now installs in the candidate
but fails at datasets/PyArrow import, and Rocko authored HF token controls,
optional Xet transfer and terminal-mailbox reclamation. Native token tests and
an actual small Xet transfer pass. The sections below retain earlier evidence;
their process IDs and source hashes are historical. The current live dependency
graph still lacks the optional Xet SDKs; no full-library qualification is claimed.

### Continued findings after the initial checkpoint

#### Latest checkpoint: durable owner and saved-analysis UI verified

Current normal launcher PID 6736, wrapper 20568, started
2026-09-05T18:30:35.3192109Z; profile `codex-grok` (actual Codex CLI chat/worker,
Grok reviewer). Logs: `beat-lookup-launch.stdout.log` and `.stderr.log`.
Native ingress10190/CDP9229 is open. This supersedes earlier process/profile
notes. Candidate registration remains stopped and retained.

Rocko authored a durable local UI principal using the existing transactional
DurableJobDocumentStore at `state_root/identity/first-party-ui.sqlite3`.
The local UUID owner is loaded once at loopback startup; browser session IDs,
cookies, CSRF, replay, admission, cancellation and audit remain per session.
Remote ingress behavior and exact job-owner equality remain intact. Malformed,
deleted, modified or corrupt owner state fails without replacement; concurrent
creation reloads the committed winner. Old session-owned jobs were not migrated.

Grok timed out on the combined request, one-file split, and compact-context
retry at the180s CLI deadline. No source came from those failed attempts.
Finch's checkpoint remains a real history projection test, not a proven timeout
fix. Switching AR to Codex CLI produced core code in58.3s and startup wiring in
46.2s. The latter corrected one duplicate import. Exact AR-authored receipts:
`codex-durable-ui-owner-core-bootstrap-receipt.json` and
`codex-durable-ui-owner-wiring-bootstrap-receipt.json`. Normal launcher setup
copied and installed the current source; no separate QA installer is credited.
This remains externally applied bootstrap work, not a sealed/promoted build.

Final source/installed hashes (17 files in 3 roots, 51 hashes verified):
first_party_ui.py `809d1f0149198db4a52e08e53b2e2392820f52cf0874043f5d2ff5f276376a37`;
served_ui.py `a3360c73af972211c662d8baa8f5e8077f39cd9f7bbb2bd0345c9e2714138bee`;
cli.py `2e0745a3201ec90b360b19c0ab874e4e2907cb6258cf8358babd47f8f850171e`.
The existing compact audio and timeline CSS/JS hashes below remain current.

147 relevant tests pass:97 owner/session/served-UI/remote-ingress,30 CLI,20
portable contracts. Ruff passes. QA fixtures were corrected to use the response
envelope and a complete beat plan. Three older CLI failures reproduce with the
three pre-repair modules (`owner-cli-baseline.log`); their fixtures now use the
current resource-counter factory and bundled-core projection. CLI tests also
mock the owner loader to avoid state writes and assert its server argument.

Native controls created completed beat operation
`vme-beat-operation-0524a2df-24d9-4dd0-81e7-ea5abd533dff`:6 beats, about121.2BPM,
2s source. After normal shutdown/restart, the first-party API reopened its exact
completed result. Persisted owner matches before/after at revision1 and mode0600.
Evidence: `durable-owner-native-created.json`, `durable-owner-native-reopened.json`,
`durable-owner-job-identity.json`, `durable-owner-job-identity-after.json` and
`durable-owner-created.png`. That initial reopening used the API through the
actual WebView; the follow-up below also verifies the new native UI control.
Final resource check: broker revision 38, SQLite integrity OK, zero active
leases/processes/activities, cleanup requirements or provider reservations.
The disposable candidate remains stopped. Latest normal launch took 137.845s
to Ready; earlier launches took 132–135s. Startup efficiency remains open.
Disabling irrelevant Recover/Cancel controls on completed jobs remains a UI gap.

AR operation `durable-ui-owner-review-01` completed its Codex worker audit and
independent Grok review with approved verdict, no failed/backpressured/
indeterminate workloads or cleanup errors. Plan artifact
`sha256:86662e38020670a1edc9eb568cdaafad07a49af1690012aeb181f7eae22001bb`.
Worker artifact `sha256:8e8f77507566f3810f19dd654fa5d21161f39806facdb05308a31011e84b423d`;
Grok review `sha256:be5c4a45f9eac796db67771c28f801d6d1764af2578cb0722dcf0d9d97ae5bd9`
binds that exact worker hash. `durable-owner-review-evidence.json` contains both
verified artifacts. The review accepts the supplied backend repair and accurately
does not claim to have executed our tests. Omitted-owner development callers
retain legacy behavior; physical removal of the owner DB/row can mint a new
identity, whereas retained deletion tombstones fail. No migration is claimed.

The native Work inventory shows25 lexicographic entries, has_more=true, and
does not include the new beat job on its loaded page (`durable-owner-work-inventory.json`).
Rocko added a collapsed Open saved analysis lookup to Beat Analysis. The
first draft incorrectly required integer operation.generation, which the exact
beat result does not contain; external review caught it before application.
The correction reuses VMEClient validation and nullable Events generation.
Exact Codex CLI authoring took 38.2s; the applied bootstrap receipt is
`codex-beat-lookup-corrected-bootstrap-receipt.json`. Current
`ui/vme-creator-workspaces.js` SHA256 is
`d9e895c7df8bd96a2dddcdb8dc01bf3c98ac7d3276970e5f626450ec6ce60242`.
Normal launcher setup installed it. JavaScript syntax and all 11 existing
creator-workspace/client tests pass. The independent Grok backend review above
does not cover this UI follow-up.

After another normal restart, actual native controls reopened the same saved
completed analysis and read its Events and Status. Invalid IDs made no request;
a missing ID retained the previous selected job. Source draft and disclosure
state survived successful and failed lookups. At 1500, 700 and 400 pixels, the
lookup controls stayed within their container; screenshots were visually
reviewed, and no page errors occurred. Evidence: `beat-lookup-native.json` and
`beat-lookup-{1500,700,400}.png`. No new analysis was submitted by this test.
The native screen retains the exact QA source draft `QA source draft preserved`;
it is test text, not a user draft. The owner still matches its pre-restart job.

This finishes this bounded repair and verification pass. The campaign remains
open: optional-library dependency resolution and shared activation, full donor
control parity, video editing gaps, Work inventory paging, legacy job recovery,
and startup efficiency still require work. No all-library acceptance, complete
video port, or sealed/promoted portable is claimed.

#### Latest checkpoint: compact audio, F5 resolution and retained candidate

The live launcher is PID10556 (wrapper4008), started
2026-09-05T17:43:02.6228033Z with the Grok chat/worker and Codex reviewer profile.
Launch logs are `timeline-containment-launch.stdout.log` and `.stderr.log`. Candidate
`linbox-Agent_Rocko-build-8592-20260905-045726` is stopped; its disk, wheels and
downloaded creative models are retained. Resource broker revision106 has zero
active leases, activities, processes, cleanup requirements or provider
reservations; SQLite integrity is OK. This supersedes older process notes.

The actual SpeechT5 test WAV was imported manually into the saved project
`QA Speech Playback 20260905`, revision2. Native play/pause and4.512s metadata
pass at1500/700 widths. No subjective listening assessment is claimed.
`native-speech-playback.json` retains the import/playback evidence. Grok then
authored the audio-only preview layout: the player now occupies88px instead of
the tall video surface. `compact-audio-native.json` verifies playback,1500/700
layouts and the existing640x360 video as a negative control; no JavaScript
errors. Source/installed hashes are verified for13 files in3 roots (39 hashes).
Current app.css SHA256:
`59f8e40c9563b6a4e54998a1049ca403fcdd606a83fdf0526d564460420bf5f8`;
project-workspaces.js:
`d15a5f5e7bd9a43f18a2e93c84b0e9554815d35f609ba360442bd43370134a19`.
Receipts: `grok-audio-preview-bootstrap-receipt.json`,
`audio-preview-installed.json`, `installed-campaign-checkpoint.json`.
These are externally applied Rocko-authored bootstrap changes, not promotion.

Screenshot inspection exposed a separate timeline containment defect despite
the document reporting no overflow: the680px timeline viewport forces the
panel's auto grid track beyond the visible width, clipping History, Playhead,
Zoom and Fit at700/600/400. Measurements and screenshots are in
`timeline-containment-before.json`. Rocko's two-rule CSS fix is now installed
and passes1500/1000/700/600/400 widths, individual control containment,
keyboard Playhead/Zoom/Fit and horizontal scrolling. History was clicked and
returned its section. The inner editing rails retain their width; Fit still
resets zoom rather than fitting all rails on a narrow phone. Evidence:
`grok-timeline-containment-bootstrap-receipt.json`,
`timeline-containment-installed.json`, `timeline-containment-native.json` and
screenshots. No project mutation or JavaScript error;39 exact hashes verify.

Durable ownership diagnosis: first-party session identity feeds owner_id in
multiple creative services. AR_DISTRO_INSTANCE_ID is also regenerated per
launch and is unsuitable as a durable owner. Rocko is authoring a bounded
repair using the existing durable document store for a local owner identity,
keeping session admission/security separate. Old jobs are not being rewritten
or blanket-authorized. Independent behavioral tests are prepared; not yet
passing because the authored implementation is pending.

Two exact Rocko-authored F5 wheels built, but neither installed. Version
1.1.17+agentrocko.1 relaxes Pydantic only and fails resolution on Gradio's
aiofiles/tomlkit constraints. Version1.1.17+agentrocko.2 moves standalone Gradio
and its Pydantic pin into an optional ui extra (core has no Pydantic imports),
but resolution still fails on cached_path versus the qualified Hugging Face
Hub1.29.0/Rich15/tqdm4.70 graph. All other F5 dependencies remain required;
existing runtime versions were constrained and unchanged. Neither wheel was
installed or qualified. Evidence: `f5-compat/candidate-install.json` and
`f5-core/candidate-install.json`, their resolve logs, source and wheel files.
Do not continue by blindly loosening transitive pins.

Under candidate load, three native VME reads hit the existing5s deadline and
one capability read took25.608s. Retry succeeded after candidate shutdown.
`native-read-timings.json` records the observation; causation and a performance
repair are not established. Startup/resource interference remains open.
Broader library activation, donor-control parity, full video editing, durable
job ownership and automatic context management remain unfinished.

Edge TTS7.2.8 now has actual cloud runtime evidence, beyond installation/import:
322 voices returned, en-US-AriaNeural synthesized the public test sentence in
0.959s. Output31,968-byte MP3 is5.328s,24kHz mono; FFmpeg decoded85,248 samples
at16kHz with peak0.5783. SHA256
`743f1e75f48ad263882abd67905012996b53888e24dc1deddee744b55a1b1912`.
Overall probe10.175s, clean child exit/reap, no new package or model download.
Candidate was reopened only for this bounded two-core probe, then stopped
after confirming no worker remained. `edge-cloud/runtime.json` and MP3 preserve
the result. This does not establish live AR Edge activation or subjective audio
quality. The test follows the library's public Communicate/list_voices API:
https://github.com/rany2/edge-tts .

Grok's combined ownership request and initial one-file split each timed out at
180s without an applied result. Finch context checkpoint
`finch-creative-owner-20260905-a` reduced projected history202,068→7,044 bytes,
retaining5 messages/omitting65 from the working projection while preserving
canonical history. Artifact
`sha256:2a7ec21b82a0d6b2fe2bcc20fb62532f1270502e560096807fed7489b6818e40`.
The compact-context core attempt is pending. Do not describe the timeout as
proven context overflow or the checkpoint as a proven latency repair.

#### Previous checkpoint: Coqui compatibility, Codex review, and native recovery pass

This section supersedes older process and pending-work notes below. Current
normal launcher PID21220, wrapper20364, started2026-09-05T17:01:04.9671658Z;
profile `grok-codex` (actual Grok chat/worker, Codex reviewer). Launch logs are
`log-polish-installed-launch.stdout.log` and `.stderr.log` in the campaign QA
directory. Native ingress10190/CDP9229 remains open. The disposable candidate
registration is stopped; its disk, source, wheels and model cache are retained.

Grok's compact diagnostic log passes1500/600 layouts, all disclosure fields,
filter/clear behavior and four partial-log consumers. Closed events measure
99px at1500 and138px at600. Screenshot review also exposed chronological rows
under a newest-first label; Grok now reverses a copy for display and fixes the
obsolete Refresh index instruction. The malformed canonical line rotated into
`operations.20260905T163226579990Z.b17d3949.jsonl.gz`. Current bounded pages are
complete; a no-match filter scanning archives still reports1 unreadable entry.
No canonical bytes were edited. The final native scan/filter/layout/newest-first
checks pass; archive-wide empty filter4.254s. Evidence: `log-density-native.json`,
`log-polish-native.json` and corresponding screenshots.

Grok also distinguishes a client-owned timeout from cancellation/disposal and
shows “The request timed out. Try again.” No retries or larger timeouts were
introduced.34 focused client tests pass, including headers/body timeout,
cancellation races, slot/timer cleanup and no request replay.20 portable-contract
tests pass. Welcome now shows Settings unavailable and reuses the existing
Retry Settings control. Actual native timeout/retry recovery and disabled-then-
enabled preference controls pass at1500/600 with no JavaScript errors. The QA
interception did not match any request: this evidence is an observed natural
post-reload timeout, not a successfully injected fault. See
`welcome-recovery-native.json` and screenshots. Startup timeouts are recoverable
but their underlying cold-start latency remains open.

Source receipts: `grok-log-density-bootstrap-receipt.json`,
`grok-log-polish-format-bootstrap-receipt.json`,
`grok-welcome-recovery-bootstrap-receipt.json`. Normal launcher setup had already
refreshed the final two assets before the exact-copy verifier ran; it verified
four current targets and wrote no files (`log-polish-installed.json`). Do not
attribute those copies to that script. `installed-campaign-checkpoint.json`
verifies12 current files across workspace, installed source and package (36
hashes). This remains externally applied Rocko-authored bootstrap work, not a
sealed or promoted self-build. Current app.js SHA256
`9d93f0790511d672147e84e39f229dc0ef5e5699555bc4550cf0e851e18b937a`;
application-client.js
`dfb96036ea5ec32ce27b860214c8b4e64d16a1d3669d0176cbfbce7cbd52f75b`;
app.css
`b73b81aa094e0753b9840546d5743325b663f0d956488d404e98e5f97b82e6fe`.

Codex reviewer operation01 failed because its isolated AR home lacked login:
managed Codex0.153.2 emitted401; Windows Codex0.153.4 is a different executable.
All adapter flags are supported. Only the existing AR worker auth cache was
explicitly copied into the AR reviewer home with mode0600; no secret contents
were logged. `managed-codex-diagnostic.json` and
`codex-reviewer-login-import.json` preserve sanitized evidence. Operation
`diagnostic-log-recovery-review-02` then completed its Grok worker and Codex
reviewer, with approved verdict, no failed workloads, no cleanup errors and no
indeterminate execution. Review artifact
`sha256:274de4d754421b07accb2b6b415f97064baebec85ba68569a9eed378cfa05278`
binds worker artifact
`sha256:6fb64ada930e100d28495ac2a08dac1117d1959c50d57d78e0fe91903c16b93f`.
The review covers the log read repair only. Automatic shared CLI login setup,
login controls and useful classified CLI failure feedback remain product gaps.

Coqui0.27.5 installed successfully but four engine imports failed on removed
Transformers `isin_mps_friendly`. Grok authored a small local wrapper around
positional `torch.isin`, preserving existing keyword call sites, and the explicit
version `0.27.5+agentrocko.1`. Source and modified-file identities are retained.
The rebuilt862,930-byte wheel SHA256 is
`34a6c7d9bfdc3bf6a1060509f7e00171f9c2c86a9cad37a820148ef77edcfd67`.
It installed only in the disposable candidate; no existing dependency version
changed except Coqui. Five build dependencies were added under the installed
version constraint snapshot. Pip check passes. Actual TTS API/XTTS/Bark/VITS
imports, keyword scalar/vector/empty membership behavior, an untrained residual
block forward pass and empty TTS API initialization all pass. Process126.083s,
clean exit/reap, two CPU cores, offline, no pretrained model loaded. Actual
runtime is Torch2.13.0+cu130 and Transformers5.15.1. Cold Torch import38.88s and
TTS import72.713s still dominate startup. Receipts and wheel:
`omni-resolution/coqui-compat-build.json`, `coqui-compat-runtime.json`.
This resolves the measured import failure, not all pretrained-generation paths,
shared activation or a release qualification.

Latest resource broker revision88: SQLite integrity OK; zero active leases,
activities, processes, cleanup requirements or provider reservations. No local
agent models were used. Remaining library conflicts include F5, Chatterbox,
Parler, Moshi, Stable Audio and ACE-Step; live optional engine installation still
requires qualified shared-runtime activation. Full video donor UI parity,
stable job ownership across UI sessions, automatic context management and the
broader donor-control audit remain unfinished. Next work resumes remaining
library compatibility analysis and native playback of the selected speech WAV.

#### Latest: log recovery installed, library startup diagnosis closed

Grok authored and corrected the diagnostic log recovery. One malformed UTF/JSON
line (3768,1196bytes,619 NUL bytes) among40,150 current log lines made the whole
UI log index unavailable. Original bytes remain untouched; strict tail readers
still fail. Only the UI observability read opts into counting/skipping malformed
JSON and returns explicit partial state. Size, shape, correlation and I/O checks
remain strict. The client rejects inconsistent partial/count states and unsafe
integers. Four consuming screens show retained incomplete-count warnings.

Exact receipts are `grok-log-recovery-bootstrap-receipt.json`,
`grok-log-ui-bootstrap-receipt.json`, `log-warning-copy-bootstrap-receipt.json`
and `log-repair-installed.json`. Six source files were copied with exact before/
after verification to installed package and installed source while the supervisor
was stopped and its lock held. This is externally applied Grok-authored bootstrap
work, not a sealed/promoted build.35 focused Python tests pass, one Windows
symlink case skipped;23 UI/client tests and20 portable-contract tests pass.
Native50-row read, valid/invalid/empty filters, clear view,1500/600 widths,
Evaluate/Respond/Chat Evidence warnings pass without JavaScript errors.
`log-recovery-native.json` and corresponding screenshots preserve the evidence.
Direct live log scan0.531s, native API1.004s; empty filter scanning archives3.462s.
Initial post-restart reads timed out, then recovered. Startup read recovery remains
a separate observed concern; no log-throughput optimization is claimed.

Current launcher PID16092 (wrapper14988), started2026-09-05T15:53:57.1398460Z,
grok-codex profile. Logs: `log-repair-launch.stdout.log`/`.stderr.log`.
Screenshot review found oversized read metadata and event cards plus an unstyled
filter. Grok is authoring a focused disclosure/density follow-up. Native operation
`diagnostic-log-recovery-review-01` was created and is being run with Grok worker
and Codex CLI reviewer; review covers only the installed read-path repair.
Do not claim its outcome until the actual review result is inspected.

Torch controlled comparison: default first import42.478s (CPU2.326s), autoload
disabled warm1.526s, default warm1.541s. This supports cold-read overhead rather
than a useful warm-start plugin-disabling repair. No Torch behavior was changed.
The isolated PEFT tiny untrained forward test now passes, exit0 and clean reap,
109.706s total; traces show time in Torch/Transformers/package imports. Prior90s
timeout is not an observed forward-computation failure. See
`omni-resolution/torch-startup-comparison.json` and `lora-followup.json`.
The candidate registration was terminated after confirming only init and the
inspection process remained. Its disk/source/model cache remains owned and
retained for continued qualification; no candidate runtime is left running.
Coqui compatibility remains unresolved; PyPI source metadata and
the maintained upstream fix reference have been identified, but no dependency
backport or installed-library mutation was attempted.

#### Current checkpoint: real model round trip and Grok installation guidance

This section supersedes the older process and pending-test notes below.
The live normal launcher is PID15584 (wrapper15116), started
2026-09-05T15:09:04.8195693Z with `tests/browser/launch_native_ui_profile.ps1
-Profile grok-codex`. Actual chat/worker uses Grok CLI; reviewer is Codex CLI.
Logs are `guidance-installed-launch.stdout.log` and `.stderr.log` in the campaign
QA directory. Native ingress10190/CDP9229 remains open. Selecting Finch under
the previous OpenRouter profile did not itself change its inherited provider.

Grok authored an installation-guidance repair after Rocko incorrectly suggested
installing shared Python groups through package controls. The tool description
now distinguishes a missing component lock from missing runtime activation.
The UI shows one concise Runtime update required notice only for inactive shared
Python dependencies, preserves every actual blocker, and keeps installation
disabled. SoundFont is a negative control and shows no false runtime notice.
Exact external bootstrap receipt: `grok-installation-guidance-bootstrap-receipt.json`.
Source/installed hashes:
`mediated_component_tools.py` =
`5de36a0e6be53a19cb23fc52236ab5f5cddf2af919465bc55a5d8b415304abe7`;
`ui/app.js` =
`63d03644771dd2fc3cc7026cc98e546935ea5bfed8e12b6db74fc3c9945b9ed9`.
Native1500/600 layouts pass without overflow or JavaScript errors; JS syntax,
Ruff,20 portable-contract tests and4 typed package-tool tests pass. This is
Rocko-authored and externally applied, not a sealed/promoted self-build.

All12 selected-model files downloaded with pinned revisions and verified file
identities (approximately803MB total). SpeechT5 generated a4.512-second mono
16kHz WAV, and Whisper Base transcribed the full test sentence correctly apart
from Rocko/Rocco spelling. Generation6.804s, transcription2.589s, two CPU cores,
peak RSS1702.1MiB, process exit0 and clean reap. Exact receipts are
`selected-models/download-receipt.json`, `model-smoke-receipt.json` and
`model-smoke-process.json`. Audio is `selected-models/speecht5-library-test.wav`,
SHA256 `d9fddfb6f2656f06f5161582de8f65ede5b2c546403058af2bbf06748996b5fb`.
This is candidate library/model proof, not generation through the still-blocked
live AR installer. The163-second total included a slow Torch import before model
loading. A read-only metadata trace completed44.526s; a controlled comparison is
in progress. Do not claim a performance repair from this timing alone.

ComfyUI also completed an actual model-free EmptyImage to SaveImage workflow:
64x48 PNG with verified RGB(51,102,153), execution0.449s after29.41s startup,
493 core nodes, process reaped and private port19388 closed. Receipt:
`omni-resolution/comfy-runtime-receipt.json`. Manager/custom-node execution and
pretrained Comfy generation remain untested.

AnyGPT codec and Qwen preprocessing imports now pass after installing their
missing declared/undeclared dependencies in the candidate. PEFT's isolated tiny
untrained forward test timed out90s and requires a startup follow-up. Coqui0.27.5
with all extras resolved and installed64 additional packages without changing
existing versions; pip check passes. Actual API/XTTS/Bark/VITS imports all fail
on removed `transformers.pytorch_utils.isin_mps_friendly`. Installation success
does not establish runtime compatibility. Final per-library results:
`omni-resolution/final-library-imports.json`.

The disposable registration `linbox-Agent_Rocko-build-8592-20260905-045726` remains
owned by this active campaign. Its source predates the latest live repairs and
its initial build failed before cleanup/export. Added libraries, FluidSynth,
source and model files are qualification-only. No dependency-lock qualification,
candidate export, activation or portable promotion is claimed. Last live broker
check reports integrity OK and zero active leases, activities, process bindings,
cleanup requirements or provider reservations. Reap or explicitly hand off the
retained candidate when qualification work ends.

#### Latest continuation: installed Speech grouping and Comfy runtime proof

Operation `creative-speech-browse-review-05` completed both its OpenRouter worker
and Grok CLI reviewer. The exact review authority accepted `approved`, with no
review error, failed workload or cleanup failure. Review artifact:
`sha256:b97d8a20c94fb18594a6f31b4fcff82cfc464ff19d437ea1eabbcf3f5dd7fb09`.
The broker integrity check then reported zero active leases, activities,
process bindings, cleanup requirements and provider reservations. This supersedes
the earlier operation04 format rejection below.

Rocko authored another Speech repair: preserve exact unsent text when changing
engines, expose relevant per-engine parameters separately from common audio,
output and reference controls, and omit other engines' irrelevant knobs.
The first draft incorrectly treated the keyed model catalog as an array; external
review rejected it before application, and Rocko corrected it. Exact bootstrap
receipt: `speech-settings-bootstrap-receipt.json`. Installed JS SHA:
`c2659e1774f4a39573649ab08b819532bf8b7865ccc973d5f8f34a8878169236`.
All19 native engine checks pass: expected settings and required fields, all common
fields preserved, drafts retained, engine values reset, numeric steps and disabled
runtime guard, no JavaScript errors. The1600/1000/600 native layout checks pass.
These are offline form checks, not proof of generation. The focused JS test file
passes14 tests. Exact installed source hashes match. Rocko's no-toast packaging
test maintenance is applied; all20 portable-contract tests and focused Ruff pass.

The latest normal launcher is PID9236, started2026-09-05T14:14:01.7133786Z;
wrapper PID12812. Logs: `speech-settings-launch.stdout.log`/`stderr.log`.
Native app remains on ingress10190/CDP9229. No promoted portable is claimed.

The main conversation again overflowed before provider dispatch. Supported
checkpoint `creative-library-self-repair-20260905-b` reduced the projection from
156359 to7760 message bytes, retained11 messages, and omitted141 from projection
while preserving canonical history. Artifact:
`sha256:db15d755d6b2b2502707601d84b33271a685a44964c72de998c7be003ef5371f`.
Automatic context management is still incomplete.

The17 Omni loader import checks finished:9 import sets pass,7 fail on missing
libraries,1 dynamic loader cannot establish readiness through static imports.
Further actual resolver checks: PEFT, AnyGPT codecs and Qwen preprocessing resolve;
Moshi conflicts with NumPy2.4.6; Stable Audio native hits a legacy pandas build
failure; MOSS donor stacks conflict with shared Torch. Pinned ACE-Step1.5 metadata
requires Python>=3.11,<3.13 and older Torch/Transformers; its source metadata is
saved with URL/hash in `omni-resolution/source-manifests.json`.

PEFT0.20.0, Encodec0.1.1, SpeechTokenizer1.0.1, lion-pytorch0.2.5,
qwen-omni-utils0.0.9 and av18.1.0 installed in the disposable candidate with
resolution/download hashes checked and pip check passing. Runtime imports exposed
undeclared SpeechTokenizer dependencies (beartype and tensorboard), then a missing
Qwen audioread dependency. The former dependencies have installed; audioread
resolution and remaining runtime checks are in progress. Do not equate pip check
with engine readiness.

The exact donor-pinned ComfyUI and Manager requirements resolve and were actually
installed with the extra SpeechTokenizer dependencies:55 resolved package entries,
no pre-existing versions changed, pip check passes. Exact ComfyUI commit
`1ac60da2c9c8f83654204b2a1db13908cf7614f7` was fetched and tested on CPU in the
disposable candidate: ready in26.06seconds,493 core node definitions, empty queue,
clean process reap and closed private port19388. Custom/API nodes were disabled;
Manager/custom-node execution and model generation remain untested. Receipt:
`omni-resolution/comfy-runtime-receipt.json`. No new shared graph, component pack,
exported candidate or live activation is claimed.

The actual native Whisper installer remains blocked by three inactive shared
Python groups and tts.core even though the139MiB Base weight pack is qualified.
`whisper-install-initial.txt/png` records this. Rocko has been asked to inspect
that same readiness through its own tools; its reply is pending. No pretrained
creative model has been executed yet. The retained candidate registration below
is still owned by this active qualification campaign and must be reaped or
explicitly handed off at its end.


#### Latest continuation checkpoint (before CLI/header restart verification)

The next native operation03 passed resource admission but exposed a second
collision in saved harness command IDs. Rocko authored three command-name changes
using the operation-scoped model request ID. The maintained regression is now
`tests/foundation/test_recursive_operation_request_identity.py`: two operations
with reused workload names execute and replay without duplicate model calls or
leases; slash boundaries, long identifiers and attempts are covered. It passes2
tests; the QA precursor passes3. Five recursive fabric cases pass after this
second repair (the earlier broader82 cases passed after the first repair).
Installed/current `model_harness_runtime.py` SHA is
`dbcb04f932c5888bb526d9c27474d61e8ff9734d706a6d9e82c6de90d7af3c56`.

Actual operation04 successfully executed worker and Grok reviewer with no broker
or command collision/cleanup failure. Grok's inner review approved the limited
Speech offline browsing change, but returned it inside a type/content assistant
wrapper; the exact verdict authority correctly rejected those outer fields.
Do not claim an accepted independent review. Output artifact is
`sha256:9a53e509de9a9ae5957c4f116d9a10dd00584969cd5d635e9c5607b425cac7b0`;
`speech-review-04-output.json` is in the chat-canvas QA folder. The no-tool CLI
prompt unnecessarily described the tool wrapper. Rocko authored conditional
tool instructions plus explicit raw JSON/text guidance, keeping parser/validator
strict. All49 native CLI tests and four old/new prompt-contract comparisons pass.
Source `native_cli_provider.py` SHA
`59541fbdbf6fd83f60f43bad6ec2598a18496d6e3bab83646b7a125ff881ec55`.
It needs installed/live Grok proof after the current normal restart.

Native Speech1600/1000/600 viewport checks passed: no page overflow, unsent text
survived resize, Manage engines navigated to the real installer, no JS errors.
`speech-layout.json/png` records this (before the latest header refinement).
Rocko then replaced three technical Speech badges with one real service-status
badge and shorter description; readiness notice/link now flex-wrap side by side.
Latest source JS SHA `49daef17bc58413875c1a017ea75b483721e2f6da36ef69c53edebfb42dbaead`;
CSS SHA `e403127dbc3c18d88fe1f8f74366ed091d045980f3ac8c6965e167ade3e5bd0f`.
All24 focused Node tests pass. Latest normal launch logs are
`cli-header-launch.stdout.log`/`stderr.log`; inspect for launcher PID/readiness.
Previous launch was PID20020 at2026-09-05T13:19:13Z and was shut down normally.

The candidate Speech gateway now passes with its existing supported
`AR_DISTRO_NAME` set to the actual disposable registration (no identity spoof).
All API/health/model/schema checks passed and owned process survivors were empty:
`candidate-tts-gateway.json`. Its isolated ports19390/19391 are closed afterward.

All20 TTS loader import sets were checked; qwen/csm/whisper initially passed,
17 failed on missing engine libraries. A QA-only duplicate empty nested Dia
condition was removed from the normalized report with original evidence retained
in `engine-library-imports.unfiltered.json`. The actual Dia loader failed.
Arrow25.0.1 was then installed, enabling SpeechT5 imports and a Parquet round trip.
The15 donor installation substrate plans were actually passed to pip's resolver
against AR's shared lock with max2 concurrent probes.14 conflicted, mostly older
Torch/Transformers pins; Kokoro also has NumPy/Python/Misaki incompatibilities.
Only Edge resolved unchanged. These are resolution checks, not completed installs:
`library-resolution/plans.json`, logs and `results.json`.

Orpheus's donor einops0.8.1 pin was unnecessary for its SNAC package: SNAC1.2.1
resolves with shared einops0.8.2. Edge7.2.8 and SNAC1.2.1 plus exact solver-selected
dependencies were actually installed in the disposable candidate. Download hashes
were checked against the resolution reports, pip check passes, SpeechT5/Orpheus
imports pass, Edge request construction works without sending cloud speech.
`compatible-speech-libraries.json` has exact versions/hashes. VoxCPM2 without the
old einops pin still fails: its datasets3.x requires dill<0.3.9 versus shared0.4.1.
No no-deps/alternate environment workaround was used. These additions have not
been incorporated into a qualified activated rootfs/component pack.

Omni loader import checks are currently running in the disposable candidate via
`probe-omni-imports.py`, shell session2131 at this checkpoint; results are
`omni-library-imports.json`. No pretrained model or GPU inference has run.
The candidate remains retained and must be cleaned up after qualification; there
is still no exported/promoted portable or all-library installation success.

Rocko updated the two stale packaging assertions, preserving opt-in for non-built-in
components and allowing the actual bounded UI elapsed-time timer. The next run
revealed one additional stale assertion requiring old toast layout, contrary to
Chris's explicit no-toast directive. Current batch23pass/1fail at line431 of
`tests/packaging/test_portable_contract.py`. Remaining lines of that test were read;
replace the old toast requirement with absence of toast markup/style. The test
maintenance was Rocko-authored; evidence is `packaging-test-maintenance-plan.json`.

The first build process (8592) finished with a real packaging failure after
successfully installing every selected Python group and passing pip check:
`initialize_state.py` could not import mandatory `cryptography`. Rocko authored
the dependency repair: declare `cryptography==50.0.1` in pyproject and constrain
it, `cffi==2.1.1`, and `pycparser==3.0` in the lean core lock. External application
and exact receipts are in `packaging-bootstrap-{plan,receipt}.json`. The retained
disposable candidate was repaired; pip check, startup initialization/imports,
and AESGCM round trip pass (`candidate-core-repair.json`). No rootfs was exported
or promoted. The candidate registration below remains retained for qualification.

Actual candidate library probes pass audio processing (all21 effect capabilities,
WAV editing/resampling/normalization, Whisper mel construction, JIT), idle Omni
worker authenticated health and cleanup, image/tensor operations, and MIDI round
trip. Initial FluidSynth import failed because the native library was absent.
In the disposable candidate only, exact Ubuntu FluidSynth/libfluidsynth3
2.3.4-1build3 installed (7.1MB including dependencies). All15 transferred MIDI
recipes then produced2s,44.1kHz,stereo16bit non-silent WAVs without clipping using
the already verified managed SoundFont. See `candidate-library-probes.json` and
`candidate-fluidsynth-recipes.json`. These are library qualification outputs;
the product FluidSynth binding and qualified native component remain unfinished.

Speech gateway qualification was attempted in that candidate with isolated state,
ports19390/19391. It stopped at the TTS distro-identity guard before startup,
which expects `linbox-Agent_Rocko` rather than the disposable build name. The
existing qualifier's supported identity configuration is being checked; no
identity spoof or blanket relaxation was applied. See candidate engine log
`/var/log/agent-rocko-qa-tts/engines/tts/engine.log`.

Native Speech verification now passes all19 engine forms, every catalog-accepted
field, decimal0.5 validity, four disabled runtime actions, and an adversarial
Generate dispatch with no request/JS error and a retained inline explanation.
The guard was initially outside try/catch; both native QA and Grok's independent
review caught it. Rocko authored its correction. The first Grok verdict is
rejected, also noting a truncated worker audit; do not relabel it approved.
`native-speech-controls.json/png` records the corrected installed test.

The corrected independent review operation02 then exposed a separate broker
identity bug before execution: recursive model IDs omitted operation identity,
so reused worker names collided across operations. Rocko authored a repair to
pass operation_id through both helper callers and derive a bounded stable ID
from SHA256 of the JSON [operation_id, workload_id, attempt] tuple. A first
slash-concatenation draft was rejected for ambiguous segments and length limits.
The regression reproduces two failures before and passes afterward, including
two real broker admissions, slash boundaries, long names, and attempt changes.
All82 model harness/orchestrator tests pass; Ruff passes. Source SHA:
`d0faf2b036b7ab9fbb18415d84ce92b32cb13b292e10765bfdd46f58da446563`.
Native operation verification is pending restart; do not retry old operation02
against changed immutable requests. Create a new operation for installed proof.

Rocko also shortened four Speech helper messages and added a native navigation
link, Manage engines, to `#/models/install`. All parameter/action labels remain.
Latest creative JS SHA is
`7155e658b79973e4e2243db2af0f2457c9eb9c24f369eceedb49882a6ede0820`.
The normal app was shut down and a new launch requested via
`recursive-identity-launch.stdout.log`; check it for current launcher ownership.
New Speech copy/navigation and orchestration identity require installed proof.

The packaging test batch has22 passes and two unrelated stale assertions:
all components must be default-uninstalled (bundled omni.core/tts.core exist),
and no setInterval anywhere (the bounded visible activity elapsed-time display
uses a cleaned-up timer). These were not silently weakened. Further test updates
must preserve actual opt-in component and no-background-polling requirements.

All authored product repairs remain externally applied Rocko-authored bootstrap
edits, not a sealed self-build candidate. No creative pretrained model has run
yet. Broad library/UI completion is still in progress.

Rocko authored the candidate build invocation in
`artifacts/qa/creative-campaign-20260905/rocko-build-libraries.ps1`.
The external assistant started that exact reviewed invocation, using the existing
portable builder, in a hidden PowerShell process PID 8592. Its candidate is
`build/portable/AgentRocko-0.1.0-20260905-045726`; the disposable WSL registration
is `linbox-Agent_Rocko-build-8592-20260905-045726`.

Selected groups: `python.media-core`, `python.service-core`,
`python.speech-transcription`, `python.accelerated-inference`, `python.vme-midi`.
The existing builder caps setup affinity at half the host logical CPUs, at most
eight. No live Python mutation, model execution, or promotion is performed.
`-KeepBuildDistro` retains the candidate for actual import/library probes; finish
qualification and explicitly reap that registration afterward. Do not touch
donor registrations. Logs are `library-build.stdout.log` and
`library-build.stderr.log` in the campaign QA folder. The first redirected
PowerShell attempt stopped on Cargo's successful stderr message before staging;
the recorded running attempt uses process-level stream redirection correctly.

The normal native app was restarted again at `2026-09-05T12:18:36.0928771Z`,
launcher PID 16380, using the existing OpenRouter worker/chat + Grok reviewer
profile. CDP 9229; product ingress 10190. Startup takes a few minutes. This is
separate from the candidate build. No UI editing script should run concurrently
with another UI navigation script.

## Rocko-authored repairs

All repairs here are externally applied AR-authored bootstrap changes, not a
sealed self-build candidate or promoted portable. Large-file self-build limits
remain unchanged.

- `mediated_model_tools.py`: required tool schemas are sorted before optional
  schemas. The regression reproduces the old failure when a relevant optional
  schema consumes room needed by a previously called tool. An actually oversized
  required set still fails. All 75 focused mediated-tool tests pass; Ruff passes.
  SHA `b77481477d1e4fc1a1510d02bbd9ff2c58b31309d08429a5ab66b38e609d8c72`.
- Speech UI: disabled runtime still reads the local, validated 19-engine
  parameter catalog; synthesis fields become inspectable/editable. Runtime
  reads and generation remain disabled, including an explicit Generate handler
  guard. Other unavailable tabs retain a short setup notice.
- Creator headers: less padding, smaller heading/description, redundant
  `UNIFIED CREATOR` kicker removed. Status chips and all controls remain.
- Numeric speech controls use integer step 1 or decimal step `any`.
- Rocko authored the updated disabled-runtime test. All 24 focused creator,
  TTS client and VME creator Node tests pass; native checks are pending.

Latest source hashes:

| File | SHA-256 |
|---|---|
| `ui/creative-workspaces.js` | `6a8abba0a1bbb77aced9ceb4de38f74d08806d5433549bf25f49e3f5e72afbb6` |
| `ui/app.css` | `049f1b241257f2610c119da5cf6d3404afa697879fe6c81a07bc8f8c406c07fc` |
| `tests/ui/creative-workspaces.test.mjs` | `472b9091223cb1acc7f1ff578463452bb830053055fe216934ce88c3a0b38b93` |

Bootstrap previews, original byte backups, receipts and prompts are in the QA
folder. Do not rerun the apply scripts: they intentionally reject overwriting
their original backups.

## Actual findings and limits

The running direct CPython has the shared CPU audio/media packages, but lacks
FastAPI/HTTPX/Pydantic/Uvicorn, Whisper, Torch/Transformers, and MIDI packages.
`library-runtime.json` records exact versions and missing packages. Native
FluidSynth is absent. Most optional engines still lack qualified content/source
locks; building shared libraries alone does not make every engine installable.
The current rootfs component review only accepts Python-package components and
Python dependency groups; the native UI does not compose the whole replacement
lifecycle. Actual install activation remains unfinished.

The native survey clicked 52 top-level tabs and saved viewport screenshots plus
control inventories under `ui-survey/`. No page horizontal overflow or JavaScript
page error was recorded, but some snapshots still show loading and are not
complete feature verification. The first survey ran during startup and is not
acceptance evidence; the retained second survey waits for Ready and route state.
The error selector did not include every inline error class. Speech genuinely
showed zero controls before the repair; a separate native typed-client catalog
read succeeded with all 19 engines. Settings initially stayed unavailable after
startup; clicking Retry Settings restored durable revision 91. Root cause of
that initial read failure is not yet proven.

The tool-order repair does not solve accumulated chat history overflow. Rocko's
next larger request exhausted the 32k context before provider invocation. The
existing product checkpoint action successfully reduced its working projection
from 88,118 to 15,146 bytes: 10 retained messages, 109 omitted from working
context, canonical history preserved. Checkpoint
`creative-library-self-repair-20260905-a`, artifact
`sha256:1d54bac1c35d321c51aa95f997020234e3058a50b302584aa63c411963afe011`.
The retried repair then ran. Automatic context management remains unfinished.
One verbose repair response hit the output limit and was rejected; two shorter
responses supplied the accepted changes. Earlier undefined-variable drafts were
also rejected before application.

## Immediate continuation

1. Finish native Speech control probe (`native-speech-controls.py`), inspect
   screenshots at wide/narrow sizes, verify all accepted engine fields and
   decimal input; verify installed hashes and no runtime transport/effects.
2. `create-speech-review.json` and `run-speech-review.json` are prepared for an
   actual OpenRouter worker/Grok independent review operation. They have not yet
   been submitted. Use real dependency evidence, no fabricated verdict.
3. Finish the running candidate build. Inspect dependency solver failures if any;
   run actual no-model library imports/functional probes in its direct CPython.
   Continue optional-library installation and selected creative model work through
   supported candidate/pack paths. Do not count blocked offers as installed.
4. Keep prior video/job-ownership/port gaps from the main campaign in scope.
   Checkpoint process/resource cleanup and durable evidence before ending work.
