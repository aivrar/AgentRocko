# Omni Studio — UI and control comparison

Each row distinguishes a visible control, its request contract, and AR presentation/ownership. See `omni-dynamic-ui-fields.json` for151 dynamic field expressions omitted by the original literal-tag census; these are source expressions, not evaluated defaults. API field constraints and32 Comfy launch descriptors remain in their dedicated exact matrices.

New findings: **D26-C26** MiniMax load is expert JSON instead of guided GPU/offload/budget controls; **D26-C27** the untouched optional boolean form sends `overlapped_decode=false`, changing the engine default. Media transport/rotation/zoom/frame-step/PiP already exist; only specific residuals remain.

<a id="home-setup"></a>

## home-setup

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Task entry/readiness/install/repair/uninstall/cancel | server/static/app.js; tab-setup.js:24-111; tab-models.js:142-217 | ui/app.js component catalog and action plans; ui/model-workspaces.js — Adapted: shared per-component acquire/install/verify/enable/release, download progress/cancel and inline readiness replace duplicate gateway installers. Dependency/model qualification remains separate. | B09-01 |
| HF token password input/save/status | tab-setup.js:106; routers/setup.py HF access validation | ui/model-workspaces.js:1511-1610; model_hub_application_services.py — Save/status/clear with masked durable credential; format acceptance is not a successful gated download/token remote check. | B09-02 |
| HF LoRA search/repo/name/install | tab-setup.js:109-111 | model_hub.read:search/info/download_review and managed acquisition — Generic files can be downloaded; engine registration, provenance, safe custom removal and compatibility are not equivalent. | B05-04 |

<a id="direct-model-chat"></a>

## direct-model-chat

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Model/system prompt/temperature/top-p/max tokens | tab-chat.js:498-538: temperature0..2 step.05; top-p0..1 step.05; tokens32..4096 step32 | ui/creative-workspaces.js generic schema form; omni_generic_generation.py — Standalone diagnostic mode has text/tokens1..32768/temperature0..5/top-p0..1 and expert model_params. Donor system prompt and multi-turn session context are not explicit in this one-shot request; shared AR chat is separate and requires a proven model route. | B03-01 |
| New/select/delete session; send/abort; image/audio/video attachments | tab-chat.js:166-298; modality gating:389ff; in-memory100 messages/24h expiry | orchestrators.chat/read and durable archives; Omni typed CAS media inputs — AR improves durable history; no second ephemeral chat authority. Do not advertise every Omni worker as a conversation route. Qwen audio/video, AnyGPT non-text and MiniCPM video are donor-unwired, not working donor controls. Supported attachments use verified IDs; direct picker/handoff usability remains. | B03-01, B08-03 |

<a id="media-library"></a>

## media-library

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Family/query/pinned/tag/collection and paging | tab-media.js:230-244,319-366,515-536 | ui/app.js media library; product_application_services.py:733-856 — Family/query/pin/tag/collection and cursor paging retained. Source(output/input/temp), prefix/prompt_id/date-since and oldest/name/size sort are not equivalent to current query and provenance. | B08-03 |
| Grid/list; multi-select/range/all/none; bulk pin/tag/collections/export/delete | tab-media.js:361-366,515-536, multi-selection handlers | ui/app.js media curation/export/retention panels — Grid/list and source-bound shared curation/export are present. Protected cleanup preserves referenced content. Donor user autorefresh/autoplay-browse choices are absent; AR preview nodes explicitly disable autoplay. Remaining selection/keyboard behavior belongs to B08-03, not a second storage service. | B08-03, B01-05 |
| Image zoom/reset/fit/rotation/pan | tab-media.js:1107-1132: zoom.1..10 multiplicative1.2; rotation90; pan offsets | ui/app.js:6668-6670,6728-6756: zoom.25..4 step.25; rotation90; fit/reset — Zoom, fit and rotation already exist. Different zoom bounds are explicit; donor drag-pan has no equivalent transform offsets in AR. Do not list the whole viewer as missing. | B08-03 |
| Video/audio transport/rate/loop/mute/volume/scrub/frame-step/PiP/fullscreen | tab-media.js:1194-1213 | ui/app.js:6673-6689,6759-6832 native media controls plus explicit stop/loop/rate/frame/PiP — Present in source, native platform capability gates apply. AR rates .25,.5,.75,1,1.25,1.5,2; frame interval uses metadata fps with30fallback and1..240bound. Exact frame accuracy on variable-frame-rate content is not proven by this review. | B10-04 |
| Metadata/embedded workflow, download, previous/next, audio composition | tab-media.js:950-962; outputs composition API | ui/app.js artifact details/provenance/download; media.finish — Immutable manifest/lineage replace output JSON/path browsing. Explicit long-form segment/crossfade composition is absent, tracked independently. | B08-06, B08-03 |

<a id="comfy-workflows"></a>

## comfy-workflows

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Import JSON/overwrite/sample/analyze/save/run; selected instance | tab-workflows.js:192-242 | ui/creative-workspaces.js Comfy catalog/raw graph analyze/compile/save/materialize/submit — Retained via canonical graph catalog and exact instance. Typed bindings replace heuristic node-title overrides; overwrite obeys ownership/revision, not silent host-file replacement. |  |
| Template query; install missing models/custom nodes; show requirements | tab-workflows.js:229-239,306-401 | Comfy catalog search/analyze and node/model discovery — Discovery is present; managed installation of template requirements and extension lifecycle remains partial. | B06-03, B06-04 |
| Placement mode/primary GPU/eligible devices/reserve/require-all/overrides | tab-workflows.js:270-290; routers/workflows.py WorkflowPlacementPolicy | Existing OmniRoute nodes and global resource reservations — D26-C18: per-workflow persisted placement planning/admission is not exposed. Do not confuse process placement, replicas or single-model sharding with staged component execution. | B06-07 |
| Image upload/mask/live preview and final outputs | tab-workflows.js workflow input/preview paths; Comfy APIs | Comfy runtime inputArtifacts path and CAS output import — D26-C09: backend PNG input staging is present. UI submit omits binding; masks and sampling previews remain missing. Final outputs/history are present. | B06-05, B06-06 |

<a id="comfy-engine-queue"></a>

## comfy-engine-queue

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Start/stop/all, device/pool, VRAM/precision/preview/pinned memory | tab-comfy.js:279-436 | ui/creative-workspaces.js Comfy lifecycle; comfy_private_supervisor.py — Basic owned instance/lifecycle and selected load controls present. Pool semantics must describe visible devices separately from workflow placement. No donor arbitrary listen/path/proxy exposure. |  |
| 32 advanced launch options | tab-comfy.js generated option descriptors; loader-parameter-comparison.json | AR_comfy_configuration and exact_review rows in loader-parameter-comparison.json — All32 source choices/bounds retained in prior exact matrix: six memory/cache controls and26 execution/precision/policy fields. Unsupported useful controls stay open; server security options require explicit policy disposition rather than blind porting. | B06-01, B06-02 |
| Queue/history/cancel active or batch/clear pending/free VRAM/forget history | tab-comfy.js:475-500; Comfy queue API | comfy.manage queue/history/status/events/wait/cancel/cancel_batch/clear_pending/free_memory/forget_history — Typed source actions exist; API review maps request ownership. Forgetting history does not authorize deleting referenced CAS artifacts or cached worker outputs. | B01-05 |

<a id="audio-lab"></a>

## audio-lab

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Generate/ranked/A2A/inpaint/unconditional/VAE/CLAP mode fields | tab-audio-lab.js; 26 App.field source expressions; parameter-detail-review.json audio_lab rows | 34-mode ar-omni-operation-fields.json; creative-workspaces.js:690-749,3193-3221 — Every public schema field is rendered; required/optional labels and media type IDs retained. Donor specialized sliders/upload widgets become numeric/schema or expert JSON controls; this is not identical ergonomics. Exact bounds/defaults and missing fields remain individually recorded. | B05-03 |
| Prompt/negative/duration/steps/CFG/sigma/sampler/seed/candidates/score prompt | tab-audio-lab.js:1252-1286: steps10..500 step5 default100; CFG0..20 step.1 default7; sigma_min0..10 default.3; sigma_max50..1000 default500; N1..16 default4; seedblank=random | omni_generic_generation.py schemas; numeric optional fields start blank and omit unset values; ranked N default4 — Donor UI bounds are often narrower than public/private API. AR omits unset numbers to engine defaults; explicit0seed must remain0. D26-C07 records actual validation discrepancies; do not equate blank defaults with proven identical inference. | B05-03 |
| SA/CLAP/VAE stack selectors; install custom repo/name/kind; job filter/cancel/recover | tab-audio-lab.js:243-259,1005-1050 and jobs | Omni worker model_params load plus engine catalog/operation records — Expert stack requests and durable outputs are present; guided installed-asset selection, registry ownership and custom lifecycle need B05-04. Generic output recovery has a commit-window gap beyond ranked salvage. | B05-04, B01-07 |

<a id="ace-step"></a>

## ace-step

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Generation and mode-specific fields | tab-ace-step.js92 App.field expressions;14 DTO modes in parameter-detail-review.json | omni_generic_generation.py; creative-workspaces.js schema renderer and advanced panels — 15 base generation fields and multiple modes present. Missing advanced base fields, inherited mode fields, request aliases and differing constraints are explicit in the existing per-field matrix; no wholesale completeness claim. | B05-01, B05-02, B05-03 |
| Simple mode vs create-sample; ranked score worker/candidate count | ace_step.py simple mode merge and UI; ranked generation | create_sample and generate independent public modes; ranked scoring worker selector — Ranked generation is present; automatic Simple Mode sample→merge user overrides→generate is missing (D26-C20). | B05-02 |
| LoRA name/adapter/multiplier attach/detach; model stack load | tab-ace-step.js:301-342; stack choices | creative-workspaces.js:2805-2878; exact installed name/safetensors/multiplier[-2,2], confirmations — Attachment exists and is ownership-bound. Installing/registering/removing custom LoRA or using spawn-time LoRA remains distinct. | B05-04 |
| Optional boolean defaults | ACE overlapped_decode defaults true in public and private donor DTO; AR worker DTO also true | creative-workspaces.js:527-532 initializes no-default booleans false;2411-2423 sends false; omni_generic_generation.py:253 has no default — D26-C27 confirmed source mismatch: untouched UI sends overlapped_decode=false instead of leaving engine true. ACE bf16 is explicitly omitted because load-owned. Audit all optional booleans/tri-state semantics; do not blindly set every boolean true. | B05-03 |

<a id="minimax-music3"></a>

## minimax-music3

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Prompt/lyrics/duration/seed/generate/status/cancel | tab-minimax-music3.js:68-75: duration1..360 default60 seed0; cancel-and-unload | Shared MiniMax schema and durable operation actions — Generation is exposed; singleton owned runtime is an intentional capacity difference from donor selected workers. Cancel/recover must use exact operation and known outcome, not replay generation. | B01-07, B09-01 |
| GPU/offload checkbox/CPU estimate/load/unload/install | tab-minimax-music3.js:57-65: offload=true,CPU16000MB step256 | creative-workspaces.js:2585-2626 only load-request JSON; application_services request device/bf16/cpu_offload/cpu_memory_mb/reserve_mb — D26-C26 guided controls missing although API supports them. AR defaults bf16=true,offload=true,CPU16384MiB (0..1048576),reserve256MiB (0..65536). Units/default difference is explicit, not a silent memory ceiling. | B05-06 |

<a id="models-runtime-api"></a>

## models-runtime-api

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Engine/variant/device/precision/LoRA spawn; exact worker stop/unload/status | tab-server.js:483-520,649-667; models catalog | creative-workspaces.js:2630-2970; omni.manage worker lifecycle — Guided variant/device placement/auto-fp16-bf16-fp32 and exact lifecycle present. Donor spawn LoRA lacks equivalent generic public field; ACE post-load attachment is different. | B05-04 |
| HF variant/custom/LoRA assets and Comfy template/direct model acquisition | tab-models.js:388-426,474-513; tab-setup.js | Model Hub and components acquisition, Comfy model_assets/bind/unbind — Shared cache and binding are present; custom registry/payload identity and template requirement installation are not supplied by generic download. Direct URL/path acquisition narrowed intentionally. | B05-04, B06-04, B02-05 |
| Separate API credentials/server options/maintenance | Omni shared API and maintenance routes | AR unified authenticated typed ingress/settings/logs — No duplicate gateway keys/listeners. Writeable global maintenance policy and private-output retention need explicit owner-safe replacement; not an app-wide permissive proxy. | B04-06, B01-07 |

<a id="testing-logs"></a>

## testing-logs

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| One-shot worker/model/variant/device/precision/text/temp/top-p/tokens/media/send | tab-testing.js213-375; dynamic field expressions | Shared Omni schema form and exact selected worker — Source controls exist through unified creator diagnostics. Nested model_params uses expert JSON. Unwired video/audio modalities are disabled/not promised; no second diagnostic authority required. | B03-01, B05-04 |
| Worker logs, Comfy logs, gateway levels/autoscroll/clear | tab-server.js worker/comfy Logs; tab-log.js | logs.read/stream exposes sanitized operation records — Child engine stdout/tails and gateway log text are not the same as operation events; expose bounded logs or record disposition. | B03-07, B01-04 |

<a id="tts-roadmap-placeholder"></a>

## tts-roadmap-placeholder

| Controls | Donor | AR / conclusion | Work |
|---|---|---|---|
| Open MOSS/Open Audio Lab; future speech cards | tab-tts.js:24-40 | Shared Speech workspace — Donor placeholder is replaced by full TTS Server scope. Future25-engine marketing text is not evidence of25 implemented Omni speech engines. |  |
