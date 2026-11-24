# Four-port continuation: UI, creative installation, and native self-build

This is a bounded continuation, not a completion report for any of the four
donors. Current status is maintained in `FOUR-DISTRO-STATUS.md`. Evidence below
is under `artifacts/qa/port-continuation-20260906/` unless otherwise stated.

## Current completeness evidence

The live component inventory contains 43 offers, including 35 creative offers.
Only the creative SoundFont is installed; 34 creative offers are blocked. All
20 optional TTS offers and all 13 Omni/Comfy offers remain blocked. A qualified
Whisper lock does not activate the shared Python groups it needs. Browser
control and FluidSynth remain blocked as well. `component-availability.json`
and `creative-offer-matrix.csv` separate live readiness, candidate package
presence, runtime evidence and blockers.

The aggregate four-donor index/transfer/TTS parity batch returned 6 failed,
8 passed. The six failures reject a stale production policy/service basis.
This has not been resolved by regenerating hashes; the changed basis needs
review. These failures are not six failed creative model executions.

The UI survey opened 18 Create, Models, Projects and Canvas tabs on the native
1441 x 901 dark surface without horizontal overflow or page errors. All 19
speech adapters' current AR-declared model parameters and required fields were
present, with correct numeric bounds. This does not establish complete donor
parameter parity or synthesis acceptance. Screenshots and measured controls
are in `ui-survey.json` and `speech-control-parity.json`.

Open usability findings include crowded Speech setup/header layers, the video
panel pushing the timeline below the fold, technical Models cards, historical
authoring JSON filling Chat, raw qualification JSON without a clear result
summary, and inconsistent Ready/activity feedback after interruption. Hidden
approval DOM text and a disabled Send button with an empty draft are not bugs.
No toast behavior was added.

The main Rocko capsule completed a fresh conversational request for Whisper,
ACE-Step, FluidSynth and browser availability in 66.3 seconds using four
successful `application.components.read` calls. It used no sub-orchestrators
for this simple inquiry and accurately reported the live blockers. Four
canonical result artifacts were hash-verified: `main-library-events.json`,
`main-library-outputs.json`, and the actual API receipt in the sibling
`harness-reliability-20260905/port-main-library-check-01-api.json`.

## New isolated creative installation

AR authored two packaging-only compatibility edits for ACE-Step's pinned
bundled nano-vllm fork: version `0.2.0+agentrocko.1` and Python metadata allowing
3.14 for testing. Source, dependency requirements, markers and licensing were
preserved. The subtree was verified against the retained ACE source manifest
at commit `6d467e4b5081ccb0abf1ec1bf4fdf9051a2d34b0`.

The 40,931-byte wheel has SHA-256
`297a5fede8f48a3b745a58d30454b880efad98acefc386cc7ee3f7ef7c11e5d6`.
The candidate now has 363 distributions and 12 AR compatibility forks; all 362
existing package versions stayed unchanged and `pip check` passed. Receipt:
`nano-compat/install-receipt.json`. No live creative pip or venv was used.

A standalone import first failed because this fork imports its ACE parent.
With the actual pinned parent source available, public imports, sequence
handling, parameter rejection and actual top-k/top-p CPU sampling passed.
The bounded two-CPU/offline probe finished in 154.3 seconds including cleanup,
about 994 MiB peak child RSS, with no weights or GPU initialization. Both
attempts were reaped. `nano-runtime1.json` and
`nano-runtime2-with-ace-source.json` preserve the distinction. Root ACE install,
GPU attention/cache behavior and weighted execution remain unqualified.

## Rocko-authored self-build transport repairs

The actual tool-enabled Port Repair Builder was asked to propose and prepare
a small mailbox diagnostic repair together with seven meaningful regressions.
It exposed two separate 4,096-character bottlenecks:

1. The generic application tool's JSON string could not carry the patch/test.
2. After repairing that envelope, the actual production proposal rejected
   `changes[1].after_content` at the inner source-content limit.

AR authored all source changes. External QA reviewed and applied their exact
bytes as explicitly recorded bootstrap; this is not guardian promotion.
The first repair changes only the effectful self-build application payload to
32,768 characters, permits explicit schema declarations up to the existing
64 KiB whole-argument ceiling, and updates the public schema accordingly.
Unrelated/read-only application payloads and descriptions remain at 4,096.
UTF-8/JSON escaping, exact approvals, action routing and result limits remain
bounded. The focused original batch passed 150 tests with two platform skips;
the added public-contract test also passed. Those counts overlap later runs.
Actual Codex/Grok xhigh source review approved the Python repair. External QA
caught the public JSON schema mismatch and had AR author its correction.

The second repair changes self-build content and patch-piece character bounds
to 32,768, and explicitly checks 32 KiB UTF-8 source bytes before content-hash
validation. Paths stay at 4,096, eight-change/eight-edit limits remain, and
aggregate content stays at 32 KiB. AR's six packaged regressions and the
focused self-build/production suites pass: 48 passed, two platform skips,
10 subtests. The two new production tests reproduce the original rejection,
then verify a larger executable regression through proposal and prepare
validation and preserve aggregate rejection. Two older test fixtures were
updated to test the new configured limit plus one. Ruff passes changed files.

Authorship/byte records: `transport-bootstrap-receipt.json`,
`schema-bootstrap-receipt.json`, `inner-transport-bootstrap.json`.
The initial inner-repair review was rejected because external QA concatenated
method excerpts without class/decorator context. No methods had moved in the
real source. A corrected full-file review was started, then interrupted by
the second backend stoppage. That interrupted review is not an approval.

## Interruptions and remaining native proof

The backend disappeared twice while the Windows window remained open. The
service logs stop during ordinary work at approximately 12:10:38 and 12:39:03
UTC. No cause is established. Available service output and kernel checks did
not show a conclusive application exception or OOM event. These observations
do not prove their absence from unavailable logs.

The first normal relaunch restored ingress after about 130 seconds, preserved
the exact pending approval and resumed it. The model accurately reported the
inner content rejection; it invented no candidate or success receipt. The
second interruption occurred during corrected full-file review. Runtime
stability, outage indication and automatic recovery remain open priorities.
The interrupted review was cancelled through the application. External recovery
used the existing broker authority to confirm its exact process incarnation was
absent and release only that fenced lease. No process was killed and no database
was edited directly (`review-lease-recovery.json`). The complete-file Codex
worker result survived; the interrupted Grok verdict is not an approval.

The mailbox patch itself is independently approved by Codex/Grok xhigh. It
preserves the original deterministic enqueue diagnostic without four blind
retries, retaining revision retries and bounded terminal-prefix reclamation.
The final native model-tool request was
`chat-2c0f9bde-a636-42d5-a731-6c7cb483c243`. It proposed and prepared
`candidate-plan-63300d48f3ef3f1895257da74b1400e9` through two externally reviewed
exact approvals. The 8,014-character proposal and 8,819-character prepare payload
passed both repaired layers. The preparation response faithfully reported success
and stopped at the requested boundary. Its displayed 6m36s includes approval
time; it is not pure model or tool latency. Copying the full proposal through
the model again remains a speed and reliability concern.

Candidate tree SHA-256:
`21d95caaef71993e7a040754970ad69cd59c1904df05d25d131447c30a272632`.
The exact patch/test bytes were verified against the requested changes and
workspace/installed source remained unchanged during preparation
(`mailbox-candidate-verified.json`). All three visible native qualification
checks passed in 9.1 seconds. The hash-verified behavioral log records six fixed
host tests and 20 candidate tests, zero failures/errors/skips, and complete
cleanup under 256 MiB aggregate memory, 16 PIDs and half a CPU
(`native-qualified.json`, `native-behavior-verified.json`). The broker returned
to zero active leases/processes/activities/cleanup.

Independent mailbox review cites the actual qualification evidence and Grok's
approved artifact. The source candidate is qualified, but the complete portable
envelope has not been built or promoted (`native-reviewed.json`,
`native-promotion-readiness.json`). Exact qualified candidate bytes were applied
as a recorded external bootstrap (`mailbox-bootstrap.json`), followed by normal
restart for installed verification. This is not unattended installed promotion.
No full port or all-library installation is claimed.

## Final installed/UI observation

Normal launch installed the mailbox repair: all six hashes across workspace,
copied source and installed package match (`installed-mailbox.json`). The actual
native composer rejected 48,000 ASCII bytes with the original 32,768-byte
envelope diagnostic and artifact-reference guidance. It no longer hides that
failure behind repeated-conflict text. The UI intentionally remained unresolved
and required Refresh before sending again. The original QA helper assumed an
immediate second send and timed out on the disabled button; the continuation
used the visible recovery instruction. Refresh took 0.42 seconds and preserved
the short QA draft. The next actual Codex chat returned `MAILBOX_RECOVERY_OK`
in 40.4 seconds (`native-mailbox-error-recovery.json`). Automatic confirmation
after deterministic rejection and one-line chat latency remain improvement areas.

The app is left open on main Rocko Chat, full dark 1441 x 901, no horizontal
overflow, empty composer and no open dialogs. Zero active leases, processes,
activities or cleanup remain. Final resource read took 0.82 seconds and DOM
observation 17 ms (`native-final.json/.png`). Literal Markdown syntax is still
visible in assistant messages and belongs in the remaining UI review. This final
healthy observation does not resolve or qualify away the two earlier outages.

Next campaign priorities: explain and recover backend stoppages with truthful
UI status; simplify visible workflow/results and reduce repeated model payloads;
activate qualified creative dependencies through the managed build path; finish
donor control/behavior parity, FluidSynth/ACE and representative creative outputs.
The stale aggregate evidence basis requires review before its gate can be green.
