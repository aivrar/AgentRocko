# Harness autonomy: verified gaps and repair evidence

Updated 2026-09-06. This is the current diagnosis for Chris's request to make
Agent Rocko capable of unsupervised work while finishing the creative/UI ports.
It distinguishes existing primitives from a verified complete autonomous loop.

| Why the loop still needs external help | Evidence and practical consequence | Repair direction / current state |
| --- | --- | --- |
| Grok reasoning was implicit. | `GrokCliModelAdapter` omitted an effort argument; the native profiles requested configured defaults. Official Grok 4.6 documentation says high is its default, so these runs cannot honestly be called low-reasoning tests. | Rocko authored explicit validated role settings. The current trial selects Grok 4.6 xhigh, with a bounded 300-second deadline. 82 focused tests pass; actual process arguments independently show the requested model and effort. |
| The model-facing edit contract was smaller than the code it must repair. | Whole-file content is limited to 4,096 characters, while actual UI/harness files are much larger. | AR authored bounded exact edits against verified base bytes. Grok subsequently sealed a real large-file UI candidate; independent static and external visual checks, review and guardian handoff passed. Exact development application was an external bootstrap, not portable promotion. |
| Required MCP startup had an unrealistic fixed deadline. | Actual installed initialization took13.29s against a10s deadline; warm composition4.62s. Valid cold starts could fail before model work. Opaque diagnostic hashes prevented attribution of every earlier failure. | Rocko authored30s bounded startup headroom;55 adapter tests pass. Installed native tool execution and an actual Codex-worker/Grok-xhigh review pass; operation harness-startup-review-01 completed in183.376s. This increases tolerance, not speed, and does not establish the cause of every previous CLI error. |
| Review instructions and a consumer disagreed. | `evidence.review` requested verdict, summary and evidence hashes, but the ordinary repository-analysis runtime accepted only verdict and summary. Simplified fixtures missed this real composition mismatch. | Grok xhigh authored a shared four-field parser and prompt. Source and installed checks pass; actual harness-review-xhigh-02 completed both worker and reviewer in 287.352 seconds. |
| Approval labels are not evidence that defects were resolved. | Actual work-inventory-review-01 returned approved while describing a remaining focus race. Its parser checked shape and citations, not a structured defect state. External review correctly required a repair. | New reviews require explicit blocking findings and consistent verdict invariants, coupled to actual tests. No keyword guessing over prose. A model can still omit a defect; tests and independent checks remain necessary. |
| Retained workers/reviewers lacked policy-upgrade recovery. | Actual harness-review-xhigh-01 completed its Grok worker, then failed before starting its reviewer. Stored hashes confirm the reviewer retained the old policy while the worker was rebound. Routing status/rebind incorrectly called the chat-only capsule lookup. | Grok authored a general retained-capsule lookup for these two guarded policy actions. Public chat still excludes workers/reviewers. Both regressions reproduced before repair; recovery checks and actual operation 02 pass. |
| Static qualification alone could accept broken behavior. | The former production plan ran product-contract and Python-static checks only. | Repaired and installed September6: a mandatory host-owned behavioral check runs fixed harness tests and editable candidate tests inside resource-limited Linux isolation. Empty/skipped/expected-failure tests, cosmetic regression changes and limit hits reject the candidate. Actual native qualification passes all3checks; its behavior process passed6host+4candidate tests in2.7s. Creative/GPU/UI functionality still requires separate evidence. |
| Most recursive creative workers are observers. | The TTS, Omni/Comfy and browser worker profiles explicitly prohibit effects and send them through the master/API approval path. They can inspect blockers, but cannot independently install or render as ordinary workers. | Extend exact authorized task execution through existing application services and resource ownership; do not turn on unrestricted native tools. Still open. |
| Approval is generally per invocation. | The application-service skill requires an exact durable approval for every effectful call. That protects individual effects but interrupts a user-authorized multi-step job. | A bounded task authorization must bind allowed effects, scope, resource/download budgets and expiry, with stop/revocation. Current user authorization allows us to implement and test this; it does not make the feature already exist. Still open. |
| Archive retention did not trigger working-context maintenance. | Earlier real builder turns reached the256KiB cap and needed manual checkpoints. | Repaired for new chat turns September6. Seven real installed Codex turns triggered one automatic checkpoint, retaining121,971 of213,099 source-message bytes. The current request stays exact; prior omitted text is searchable and opens in Context. Completed replay adds no model call/checkpoint. Semantic summarization, ordinary10,000event limits and every recursive-operation context path remain open. |
| A context-preparation failure stranded an accepted chat turn. | _chat_locked recorded awaiting_reply/model.execution.started before context projection outside its model-error handler. The actual capacity failure required explicit cancellation; running/completed activity callback errors reproduced the same missing terminal receipt. | Repaired and installed in the September 6 double-back audit. AR moved post-acceptance preparation inside the durable ordinary-exception boundary. New regressions verify next-request recovery, completed replay and preserved paused uncertainty. 78 changed-area tests and 246 broader tests pass, with three skips; actual Codex-worker/Grok-xhigh review approved. Automatic checkpoints remain separate. |
| Accepted constraints disappeared from ordinary working context. | Checkpoints and archive indexing recognized operation.constraint.accepted, but the ordinary reader and post-checkpoint tail did not; three regressions reproduced omission even with ample space. | Rocko added the recognized user role, exact constraint prefix and pinning. All12 context/checkpoint checks and48 installed hash comparisons pass. The actual Codex-worker/Grok-xhigh context review completed in133.238s and approved with no blocking findings and exact artifact citations. This repairs preservation; it does not add automatic checkpoint triggering. |
| Installation primitives are not complete engine ports. | Candidate installs/imports/computation have passed for several groups, but some current Python/Torch/Transformers conflicts remain. Live optional component locks, engine qualification and immutable activation are separate unfinished steps. | Continue each library through dependency resolution, candidate installation, representative execution, component activation and manual/conversational UI use. Never treat an import as full engine qualification. |
| A satisfied dependency graph can still contain broken libraries. | Unbounded MOSS Gradio resolution backtracked to3.18.0; pip check passed but import failed on removed pkg_resources. A source Gradio repair initially built with stale sdist PKG-INFO metadata. | Rocko authored a current compatibility fork and coherent source/sdist metadata. Independent built-wheel checks and real controls, ASGI/API routes, generated audio and byte-exact file delivery now pass. MOSS now pins this tested Gradio build; managed activation remains open. |
| Startup and read performance need direct measurement. | Recent normal launch took 157.212 seconds to Ready; previous runs were 131–183 seconds. Setup copies source trees and reinstalls the app; attribution of the full delay is not yet measured. Work inventory formerly timed out after five seconds; its new explicit read budget is tolerance, not a speedup. | Measure stages before optimizing. Preserve a responsive renderer, bounded I/O and resource cleanup. Still open. |

The harness is not wholly broken: durable operations, resource ownership,
worker/reviewer execution, history and recovery primitives already have
production-path evidence. The failures above occur where those primitives
do not yet make a complete self-construction and creative execution cycle.

Current priority report: `docs/reports/harness/2026-09-06-HARNESS-PRIORITY-REPAIRS.md` and
`artifacts/qa/harness-priorities-20260906/`. Earlier repair evidence remains in
`artifacts/qa/harness-reliability-20260905/`.

The native pressure test also exposed an existing individual-message mismatch:
HTTP accepts prompts larger than the32,768byte encoded mailbox envelope, and
the rejection becomes a misleading generic conflict. That validation/error
feedback gap remains open; automatic checkpoints address total working context.
The builder capacity recovery is independently checked in
`builder-pressure-checkpoint-verified.json`: the immutable71,441-byte checkpoint
matches the API's exact SHA, retained/omitted counts and summary. Subsequent
actual Codex authoring completed in59.79s and31.863s after external cancellation.
This is useful manual recovery evidence, not a repair to automatic triggering.
The failure transition was subsequently repaired and installed in the September 6
double-back audit, without rewriting the original failed attempt or cancellation.
See `docs/reports/audits/2026-09-06-ROCKO-DOUBLE-BACK-AUDIT.md` and its QA evidence for the exact
AR-authored fixes, source-reader and reviewer-JSON regressions, independent
review and 52 installed/source hash checks. The latest startup also reproduced
a Settings read timeout; its existing Retry control recovered in 0.317 seconds.
That recovery is verified, while startup/read performance remains open.

The explicit-effort repair was authored through actual AR Codex CLI chat,
externally applied as a bootstrap, and installed by a normal restart. It is
not an H4-sealed or guardian-promoted release. The xhigh audit runs through AR
with Grok as worker and Codex as reviewer; no local agent model is used.

Observed xhigh timings so far: review-contract audit 94 seconds; initial repair
143 seconds; focused correction 28.7 seconds; retained-capsule repair 43.1 seconds.
The first actual recursive trial took 231.435 seconds, mostly its Grok worker;
the reviewer failed before model execution because of the policy-upgrade gap.
This is not evidence that xhigh is faster or uniformly better. The first parser
draft still mishandled a list-valued verdict and exceeded the requested size.
The corrected module remains 4,308 characters, so its application is explicitly
an external bootstrap rather than a successful 4,096-character H4 tool edit.

After the retained-capsule repair, the installed module hashes passed all 18
workspace/source/site-package checks. Actual operation `harness-review-xhigh-02`
completed both workloads in 287.352 seconds with no failed, indeterminate,
backpressured or cleanup-error workloads. The Grok worker took about 252 seconds;
Codex then supplied the four-field review, cited the exact worker artifact
`28c7525e250c242196c44907fccd77632f3166f37b953f5b9a9e6549de185d9d`, and returned
`approved` with an empty blocking-findings list. Old operation 01 remains failed;
its history was not rewritten. New plan-patch regressions also exposed that
direct plan validation did not enforce the whole-file character limit; this is
included in the next Rocko-authored repair request.

Further live findings and ongoing work:

- The old `smoke_finch` request carried 284,883 bytes: 37 model messages,
  including many old user tasks while older assistant results were omitted.
  `harness_context._PINNED_EVENTS` pins every `chat.user.message`. Without a
  new checkpoint, that tail grows until it excludes useful answers or refuses
  dispatch. This is a confirmed context-selection problem; it is not proof
  that context size alone caused Grok's latency.
- Manual canonical checkpoint `finch-harness-creative-20260905` passed through
  the real API: 525,797 source message bytes, 62,399 retained message bytes,
  ten retained and 112 omitted messages with immutable evidence. The summary
  is explicitly non-authoritative and the full searchable archive remains.
  Automatic triggering and constraint preservation still need qualification.
- A fresh `harness_builder_20260905` capsule uses a 16,742-byte prompt for its
  first task. Creation requires a separate user visibility grant before chat;
  the UI exposed that intermediate state as an unreadable conversation. The
  bounded user grant was applied through the normal API, not bypassed.
- Plain chat without application tools stayed labelled "Preparing your request"
  during model work. Rocko has repaired model progress and retained provider/model
  feedback, plus the Activity Details icon. Narrow headers and concise agent
  labels pass installed native interaction; full donor UI parity remains open.
- Grok xhigh authored the bounded source reader in about 268 seconds. External
  QA extracted its exact JSON after a prose prefix, preserving the raw reply.
  Windows regular/stale/size checks and Linux file/directory-link checks pass.
  The combined patch request and smaller patch-logic request both hit the
  300-second deadline. No outputs from those failed requests were applied.
  The next trial uses Codex CLI authoring with Grok xhigh independent review.
- Chatterbox `0.1.7+agentrocko.1`, authored by Rocko through Grok xhigh, builds,
  resolves, installs and passes pip check in the retained creative candidate.
  Existing versions are unchanged. All four public TTS/VC API modules import;
  SnakeBeta and FeedForward pass finite forward/gradient checks. The cold probe
  took 131.439 seconds. No pretrained voice or live engine activation is claimed.
  `LoRACompatibleLinear` remains available in Diffusers 0.40, so no speculative
  algorithm replacement was made.

Sources for the provider controls:
[Grok CLI reference](https://docs.x.ai/build/cli/reference) and
[Grok reasoning](https://docs.x.ai/developers/model-capabilities/text/reasoning).

## September 6 UTC native-package findings

The actual Grok xhigh trial also exposed opaque request contracts. Its proposal
succeeded, but it guessed a prepare shorthand containing only request_sha256.
The API requires the full unchanged proposal, expected_request_sha256 and
approval_id. A narrow self-build capsule cannot use the generic description's
suggested contracts.read tool because it is not among its disclosed capabilities.
External QA stopped the malformed request before approval and supplied the
correct fields. The next Grok turn sealed candidate-plan-52ea498f306e0597d0cc57e2870886cd;
visible static qualification passed in 11.734 seconds. This proves candidate
execution, with an explicit external intervention. Rocko is authoring the
contract guidance repair; typed action inputs remain a broader improvement.

Latest actual continuation: the corrected native tool handoff completed status
and assessment. Proposal then failed because nested immutable request mappings
were only shallowly converted before JSON transport. Rocko authored recursive
conversion using the existing helper. A large-file nested-edit test through the
real application-service registry reproduces HTTP 500 before the repair; the
repaired suite passes 111 checks with two Windows skips. Rocko also separated
read-only self-build actions from effects, retaining approval on changes while
removing it from progress/status reads. Grok then prepared a real sealed UI
candidate after one external correction of its prepare payload. Independent
qualification/review and guardian handoff passed; installed portable promotion
has not run. Rocko subsequently clarified the complete action payload hints.

Stable Audio Tools now joins Moshi and Chatterbox in passing candidate base API
imports and small CPU computation after Rocko-authored compatibility repairs.
Their pretrained-model, GPU, training-extra and live activation qualification
remain separate. Parler, MOSS and ACE compatibility remains open.

The first actual large-file UI candidate attempt completed with a truthful blocker:
Codex tool discovery could not spawn `codex-code-mode-host` (os error 2). It
created no assessment, proposal, approval or candidate. The live component held
only `bin/codex`. The locked legacy archive and version-only probe had missed
the runtime needed for tool calls; stronger reasoning cannot repair a missing
executable through a tool it cannot start.

Official release 0.153.2 also provides a complete package. Its published archive
hash, six regular payloads and isolated CLI/helper launches are verified. Rocko
authored the complete lock and a narrow exact-member extractor change accepting
only canonical structural parent directories. Link, special, unrelated,
traversal, duplicate, missing and extra-file cases fail closed. The version stays
0.153.2. Ninety-one focused checks pass, with three new regressions reproduced
before applying the fixes. Native model/tool qualification is still pending.

Two additional coupling gaps emerged: the installer plans by version/ref and
does not offer repair when package bytes change at the same version; the catalog
duplicates download size and rejects installation if it differs from the lock.
The old package was released through the normal managed API while idle. The
first new install rejected the stale catalog size before acquisition. External
QA corrected that one catalog integer under Chris's standing emergency-fix
authorization; this exception is recorded separately from AR-authored repairs.
The next install exposed another mismatch: the managed tree limit was 256 MiB,
below the complete package's 334,862,613 payload bytes. AR raised the shared bound
to 512 MiB and added aggregate lock rejection before acquisition. Isolated full
product qualification passed, followed by a real visible UI installation in
35.039 seconds. No component tree was replaced by hand.

The subsequent native attempt exposed the deeper handoff bug: both native CLI
adapters declared `native_tool_owner=True`, which made the mediated runner
advertise zero application tools and ignore the configured context limit. Native
MCP exposed only headless controls, not AR's application-service execution tools.
The model's missing-self-build report was accurate. AR authored the corrected
mediated-tool ownership, explicit protocol guidance, and native context-budget
wiring. New regressions reproduce the hidden tools in both adapters and the
ignored budget. All 147 adapter, bootstrap and mediated-tool checks now pass,
including approval pause/resume, receipt delivery and no repeated effects.
Installed actual candidate testing is continuing after a normal restart.

Grok's previous native attempt had a separate failure: its diagnostic reports
the resident session actor exited unexpectedly (DeadFailed). The harness
incorrectly mapped a provider-returned cancelled status to explicit caller
cancellation. Grok xhigh authored `provider_cancelled` classification and an
actual-caller-stop race check; 94 adapter/runtime tests pass. This fixes truthful
reporting and Stop precedence, not the vendor session crash itself.

The completed ordinary-chat model activity now retains provider/model details
instead of discarding them when replacing the running row. Its regression
reproduced the loss before repair. This source repair is AR-authored and installed;
the next actual plain-chat UI check will verify the retained disclosure.

Package source: [OpenAI's versioned package layout](https://github.com/openai/codex/blob/rust-v0.153.2/scripts/codex_package/README.md).
