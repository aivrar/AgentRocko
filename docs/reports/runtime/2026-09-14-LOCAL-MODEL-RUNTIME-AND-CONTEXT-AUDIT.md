# Local model runtime and context audit — September 14, 2026

Scope: continue the existing Media Library candidate task with local Qwen and
Grok, using Codex CLI when those roles fail. Codex repairs the harness directly;
AR authors application candidates. This is not a new creative-library sweep or
a claim that the complete TQ runtime port is finished.

Latest September14 milestone is source389 / native197 / guardian171 /
routing2.31.0. Read the current live scorecard before
using earlier runtime tables as current status. Only Buun and vanilla remain
in scope; the user deferred additional forks including Rotor/Prism.

No new local inference after389. CLI fallback389b reached the exact qualify tool
with Grok but discovered stale source underneath the384 candidate, an existing
integrity guard and overlooked QA preflight. The model was not responsible for
that rejection.390 now uses Grok author/check and Codex review to carry AR's exact
old edits into one current-base candidate, with installed389 held unchanged.
All local instances remain unloaded; no new forks, downloads or context changes.

Trial389 proved the invalid-author-action repair in live Qwen use. The worker
received durable invalid_arguments and continued to a correct author_state read
without a new budget or approval. It still exhausted8 turns:6 catalog lookups,
the wrong author-wrapper read, one exact schema lookup and the corrected candidate
read. The exact qualify search returned that tool; it was available. Broad queries
using all supplied keywords caused empty/unhelpful matches. This remains local
tool-selection efficiency work, not evidence to enlarge context or deadlines.

Eight calls used5,464-10,506 prompt and59-856 output tokens within16K/2048. Five
policy11 rollovers at turns4-8 have verified source/projection artifacts. No
qualification ran and Grok review did not start. Main delivered the blocked result;
observer313.973s,121 events/50 artifacts verified. Exact instance
ar-lms-63ea64a650964fd5ae6b8848dd79eac5 released/all resources0. The next389b trial
uses Grok checking and Codex review without local models, on unchanged source389.

Trial387 actually dispatched Qwen after Codex main created its recovery team/plan.
Qwen used5,212/6,424 prompt tokens and132/613 output tokens across two calls at
7.664/16.499s. Both fitted16K with2048 working output; A384-01 did not recur.
It successfully read status, then selected the author wrapper for action=candidate
(a read), causing approval pending before any candidate read or qualification.
389 fixes that invalid-action handling using the existing recoverable input path;
22 affected checks pass. This is a tool-selection/recovery issue, not context or
VRAM exhaustion. LM387 released/all resources0. Fresh recovery on389 is next.

Source386 added explicit saved-candidate check recovery and output-budget guidance.
Its native load again accepted Qwen27B16K with GPU0/offloadmax/Flash Attention,
GPU1 disabled and strictVRAM. Grok main never dispatched it: a recovery-capsule
guidance mismatch caused workflow validation rejection. No local inference ran.
Exact instance ar-lms-c3533931f88445e2b5318fd06baa7451 is released/resources0.
387 corrects that guidance;37 focused checks pass. Next is Codex-main recovery
with Qwen2048 per-call output and independent Grok review, preserving the candidate.

Trials383/383b each loaded and released Qwen27B16K through native controls, with
all final resource counts0. Neither dispatched its local qualifier: Grok main
timed out; Codex main exposed the shared nested CLI argument defect fixed384.
Native384 is accepted. Its live trial reached the local validator: actual16K
context,3,984 prompt tokens, but only300 output tokens allocated by the main plan.
Qwen consumed300 tokens in8.890s and returned length; no validation tool ran.
This is an output-budget failure, not context exhaustion or a completed coding
quality test. Exact instance ar-lms-5265f9f8c26f45a3be0930b8fe075487 is released,
all resource counts0. Preserve the prepared candidate and address A384-01/02.

Trial381 also loaded Qwen27B16K successfully, but Grok main planning timed out
before workflow creation, so no local inference ran. The exact instance
ar-lms-014ba0f80c934bcb81e026e99052c172 is released; all resource counts0.
Source381 adds context policy11 for smaller optional schema pages on large routes;
8K/16K selections remain unchanged and required schemas retain actual capacity.
See the combined Grok latency review and A379. This adds no new local coding proof.

Earlier trial376 loaded the previously accepted full Qwen27B at16K, but its qualifier
stage was never dispatched because author execution failed first. The exact
instance is released and resources0. This trial adds no new local-model quality
evidence. Source378 fixes CLI response-local call identity and adds cross-task
approval recovery guidance; seedocs/reports/harness/2026-09-14-MAIN-LED-SELF-BUILD-TRIAL.md.

## Verified context behavior

- LM Studio management uses the public SDK; inference uses its HTTP endpoint.
  The adapter binds the loaded instance's actual context length and rechecks its
  identity/configuration before inference. It does not silently reload or enlarge
  a model during an assigned task.
- The mediated native path budgets serialized instructions, role/skill content,
  messages, tool schemas, output allowance and overhead together. Optional schemas
  are selected/discovered within that budget. Old tool exchanges are archived and
  can be read back; required instructions are not silently discarded.
- The estimator is conservative (bytes/3 plus output and overhead), not the
  model's exact tokenizer. Hosted endpoint budgets use their configured route
  limit. CLI sessions also have their own provider/runtime context handling;
  AR's mediated task/tool limits do not replace a CLI's internal compaction.
- **A355-01, confirmed defect:** distro llama.cpp received a total `--ctx-size`
  and an explicit `--parallel` count, but AR advertised the total as each request's
  context. With 16,384 total tokens and four slots, the safe budget is 4,096.
  The qualified source355 correction divides the request budget by capacity,
  preserves the saved total allocation and resource reservation, and keeps vLLM's
  per-request `--max-model-len` semantics unchanged. Unusable allocations below
  512 tokens/slot fail before a new launch or route binding. The UI distinguishes
  shared context from per-request context and explains the four-slot example.
  Existing saved records still round-trip. Qualification:27 backend and35 UI
  checks pass,8.547s checks/14.838s total. Installed together with the approved app patch in source356.
  Upstream b10621 implements separate versus unified sequence context in
  [llama-context.cpp](https://github.com/ggml-org/llama.cpp/blob/b10621/src/llama-context.cpp)
  and caps slots to training context in
  [server-context.cpp](https://github.com/ggml-org/llama.cpp/blob/b10621/tools/server/server-context.cpp).
  AR's correction is conservative; actual runtime slot/training-limit readback
  remains a follow-up for general distro models.

## Runtime and control comparison

| Area | TQ donor | AR observed state |
|---|---|---|
| GPU Qwen now | Managed runtimes and endpoint paths | LM Studio Qwen3.8 27B loaded through native AR at16K on the3090; no second model loaded |
| Bundled stock llama.cpp | Local runtime path | Qualified b10621 Linux x86_64 package is CPU-only; listing llama.cpp does not establish a qualified GPU runtime |
| Retained stock CUDA build | GPU runtime option | September4 `artifacts/qa/llama-cpp-cuda/stock-cuda-qualification.json` records a separate local stock-CUDA build and Qwen3.8 27B4K inference on the3090. It explicitly says `portable_catalog_status: not-published`. Reuse that recipe/evidence before starting another build; it does not make the current CPU-only fleet preset a GPU preset |
| Buun / Rotor / Prism | Runtime selection and cache-family routing | Catalog entries exist but remain `pending_ar_qualification`; no qualified build locks for these forks |
| Turbo cache types | Buun turbo families and Rotor planar/iso families; explicit mismatch checks | Not admitted by AR's current llama option contract |
| Multiple GPUs with experimental codecs | Donor explicitly guards several codecs as single-GPU-only following CUDA failures | Cannot claim those combinations work on the3060+3090; retain such limits until qualification establishes otherwise |
| LM Studio load controls | SDK management | Schema-driven controls include context, GPU ratio/main/disabled/split, memory cap, flash attention, KV offload, batch, separate K/V quantization, RoPE, seed, experts and memory mapping |
| LM Studio unsupported options | Depends on public SDK | AR explicitly reports parallel sessions, unified KV and physical batch size unavailable through its installed SDK1.5.0 contract; they are not fake working inputs |
| Distro llama controls | Broader cache/runtime options | AR exposes one shared K/V type, CPU threads, logical batch, tool template, reasoning/budget, GPU layers and tensor split. Separate K/V, physical batch and further supported launch controls remain port gaps |

The native LM Studio controls were exercised, and screenshots retained. The load
readback confirmed contextLength, flashAttention, gpu.disabledGpus, gpu.ratio and
gpuStrictVramCap. `gpu.mainGpu` was **not reported**; AR correctly exposed that
uncertainty. Resource reservations remain scheduler estimates, not measurements.
The advanced form is readable and scrollable, but raw UUID-only reservation
labels would benefit from hardware names. No broad visual redesign was performed.

The final native Load inspection also reports **Catalog Changed** for the distro
presets, including the installed CPU stock runtime. Its current admission status
must be reconciled with the catalog qualification before a distro load is claimed
ready. The receipt/installed-binary facts above do not override that UI blocker.
This observation belongs to A355-02; its cause was not diagnosed in this bounded
LM Studio/app trial. The form's existing labels also include nested helper text in
their accessible names; the QA uses prefix labels. The initial QA script used an
outdated tab name/exact short labels, corrected without an app effect or model call.

## TurboQuant recommendation

Do not replace the working LM Studio path during this app trial. The confirmed
Qwen failure below was output exhaustion, not VRAM or context exhaustion.
Cache compression will not directly repair that failure.

Keep Buun as a candidate **optional qualified runtime**. Its current upstream
describes variable-bit-rate KV compression and explicitly calls the fork highly
experimental. Those are author claims, not AR hardware benchmarks.
[Buun's upstream README](https://github.com/spiritbuun/buun-llama-cpp).
Stock b10621's advertised K/V cache types do not include these Turbo codecs.
[Official b10621 server options](https://github.com/ggml-org/llama.cpp/blob/b10621/tools/server/README.md).

The next runtime step should reconcile the retained September4 stock-CUDA build
with portable catalog/fleet support and exact controls, then compare the same Qwen tool task at a fixed16K baseline
and one larger context. Check output quality, actual peak memory, first-token
latency and cleanup, then test a second sequence only where supported. Do not
enable every experimental fork or promise a speed gain from compressed memory.
The retained CUDA receipt proves a simple one-slot4K response, not current
multi-agent16K tool quality, multiple-GPU reliability or experimental codecs.

## Retained live trial evidence

QA root: `artifacts/qa/harness-readiness-20260907`.

- `lmstudio355-load-issued.json`: one native load; `lmstudio355-ready.json`:
  exact ready16,384-token instance `ar-lms-d51c3d80e33b45219c85760fc98252d9`.
  The earlier similarly named `lmstudio355-load-ready.json` records **loading**,
  not readiness; do not use it as acceptance.
- `native-media-qwen-grok-20260914-355-observed.json`: Qwen author failed,
  dependent validator/reviewer did not run, Grok delivered the saved failure.
  Whole observed trial342.275s, no unowned process/cleanup residue; only the
  deliberately loaded model remained resident.
- `operation-audit-media355-local.json`:14 verified events/3 immutable artifacts.
  One Qwen request,28,605 bytes; actual usage7,336 prompt +4,096 completion tokens.
  Response `finish_reason=length`, empty final content and no tool calls;
  model latency77.859s. No context overflow or candidate was observed. The raw
  response had content beyond the final-answer field, but this receipt does not
  retain a breakdown sufficient to assert an exact internal-reasoning count.
- **A355-03:** Qwen author output-budget exhaustion. A smaller role is being
  tested before changing global budgets or treating this model as a reliable
  general author. No identical automatic replay was made.
- **A355-04:** Grok xhigh result delivery took roughly four minutes after the
  worker stopped. It completed truthfully, but this is poor fit for a simple
  status-summary role. The follow-up uses Codex coordination and retains Grok
  for substantive independent review.
- `native-media-codex-qwen-grok-20260914-356-*`: Codex prepared fresh candidate
  `candidate-plan-cbbbd09ac45f96ea172c2e381ecee1f9`; **Qwen successfully qualified
  it and returned the exact ID**, in two turns with one qualification tool call.
  Qwen model time28.520s, prompt usage6,379/7,675 and completion528/241 tokens.
  This proves a bounded local tool-driven validator role at16K, not general
  authorship or every smaller context limit. Grok then hit the300s review limit;
  the workflow blocked and Codex delivered completion at583.992s. No second
  candidate or qualification replay. `operation-audit-media356-mixed.json`
  verifies113 events/38 immutable artifacts; `media356-model-analysis.json`
  separates the three providers' timings and usage.
- Grok read the summary and all three diffs, then six file pages and another
  schema. Its request grew from57,817 to163,243 bytes; four observed model calls
  consumed246.601s before a fifth call timed out. The repeat reviewer-efficiency
  issue remains A350-04/A355-04; it is not a context overflow or lost candidate.
- `native-media-codex-review-20260914-357-*`: one independent Codex saved-review
  recovery accepted and delivered at152.275s. Neither preparation nor passing qualification was rerun.
  The tester prepared all three teams; they are not evidence of unaided team
  planning or automatic cross-provider fallback.

## Still open

A355-02: GPU fork qualification and exact control parity. A355-03: Qwen author
output/reasoning-budget fit; bounded local validation succeeded. A355-04:
Grok role latency. A355-05: authoritative distro runtime slot/training-context
readback, beyond the conservative launch-derived budget. App review, native
wide/narrow acceptance and installation are now complete for this bounded change. Preserve the
old rejected layout candidate's immutable review.

**A355-06, concrete reviewer-tool gap:** the six file reads above were five
sequential16KB CSS pages and one small helper. The required responsive selectors
are scattered through a large stylesheet. A bounded literal search in the sealed
candidate would let reviewers locate relevant ranges without loading unrelated
CSS. Reuse manifest/hash/path checks and keep independent review permissions;
do not grant arbitrary live repository access. This is a harness opportunity as
well as a model-efficiency issue. Source355 fixes context allocation, not this
additional retrieval feature.

## Installed acceptance

Source356 combines qualified355's direct harness correction and the exact
three-file AR patch. Codex independent recovery357 approved candidate
`candidate-plan-cbbbd09ac45f96ea172c2e381ecee1f9`; the three app/test hashes match
the saved350 layout patch exactly. Qwen's candidate qualification ran91 candidate
and6 host checks, all passing. These were not replayed in recovery or installation.
One adjacent existing helper test passed during final bundle composition.

Native candidate preview completed in13.132s. Query-only, family-only and combined
clear each produce one redraw/no artifact requests, preserve paging/layout/item
and batch selection, and focus search. Organization tag/collection/pin remain
unchanged. The four-item toolbar fits1600px and1000px widths; screenshots retained.
Unloading the exact owned Qwen instance returned released with no active requests.
Combined installation verified1,181 source files and35 native files in29.277s.
Installed UI byte hashes, working clear control, guided shared/per-request context
labels and zero resource counts pass in `native356-installed-controls.json`.
AR remains open on Media Library; no local model is deliberately held resident.

The retained stock CUDA server still exists and its SHA256 matches the September4
qualification (`6561da38ca86edc119f2a4b2a7ad71417494804ab23a59028a80a8f06d9bbbac`).
Only that binary's identity was rechecked; the full historical runtime qualification
was not replayed. Use `operation-audit-media357-reviewed.json` for recovery evidence
(61 events/20 artifacts). The similarly named media357-review receipt queried a
mistyped operation ID and contains zero events; it is not evidence of the review.

## September14 loaded-pool integration and upstream assessment

The user's successful TQ Buun usage is relevant porting evidence. The donor
`E:/linux/template/app/apps/TQ_Server/TQ_SERVER_INSPECTION_REPORT.md` (August23)
records working CUDA builds at `/opt/llama-{stock,buun,rotor,prism}`. Buun's active
binary was commit2331c78d6 while its source checkout was6a49dd50a0996b2ad5de92b82f9066c5cee0a7ac.
Its recipe enabled CUDA, Flash Attention and all quantized Flash Attention kernels.
The source checkout alone is therefore insufficient build identity. No TQ runtime
was started or altered in this follow-up.

Current [Buun documentation](https://github.com/spiritbuun/buun-llama-cpp#vbr--variable-bit-rate-kv-cache)
adds adaptive KV compression with a VRAM budget, codec, entry precision and quality
floor. Automatic VBR normally keeps a Turbo4 floor; explicitly selecting VBR can
allow lower precision unless a floor is supplied. It requires CUDA/ROCm and Flash
Attention. Dynamic mode changes context-shifting and session save/restore support;
parallel use forces unified KV. Thus AR needs version-specific controls, honest
effective-context readback and tested concurrency, not just additional cache names.
These are upstream claims, not an AR qualification or a promise of compression
quality for the user's models. Preserve fixed-cache selection as a user option.

[llama.cpp v0.4.1](https://github.com/ggml-org/llama.cpp/releases/tag/v0.4.1)
includes Qwen parsing/normalization, JSON-schema, checkpoint and child-process
fixes. It removes old memory-loading flags in favor of `--load-mode` and enables
reasoning preservation by default. Its linked b10964 Linux assets include CPU
and Vulkan builds but no CUDA archive; the existing local CUDA build therefore
remains useful integration evidence. No stock or fork binary was silently replaced.

Source357 fixes A355-02's unrelated-catalog blockage without changing installed
state. The current component target and dependency closure remain checked;
native admission still verifies the exact lock and full installed tree. Its18
focused checks pass. `runtime359-installed-admission.json` also verifies the real
installed CPU runtime against current locks while the global catalog warning
remains true, with unchanged state and no model/process launch. The preliminary
startup-reconciliation hypothesis was ruled out, not patched.

Source359 adds A357-01's missing LM Studio rows in Loaded: model name, actual
context, readiness, occupancy and a link to existing load/unload controls.
The new projection reads owned local state only; it adds no SDK request, timer,
alternate route identity or release authority.32 backend checks passed in358;
359 corrected the new UI test's null-versus-undefined expectation and passed2
composed API checks plus36 UI checks. Native acceptance is recorded below.

The remaining A355-02 work is portable CUDA/Buun registration and version-specific
load controls. Existing native-component installation only accepts locked HTTPS
archives; locally built CUDA payloads cannot yet be honestly registered as such.
Do not invent a download URL or mark an unverified source build qualified. Extend
the normal acquisition/installation path for a packaged local build, retaining
exact file hashes, dependencies, resource ownership and portable paths. A355-05
still requires runtime slot/training-context readback for distro servers.


### Source360 installed acceptance

A357-01 is closed. Source357's18 runtime/preset checks,358's31 LM lifecycle checks
and359's2 composed-service checks provide51 distinct backend checks;36 affected
UI checks pass. Unchanged backend evidence was reused after the final card-only
layout correction.360 installation verified1,181 source and35 native files.

Native359 loaded Qwen3.8 27B through LM Studio SDK with16,384 context tokens,
Flash Attention, GPU offload max, strict VRAM and GPU1 disabled. LM Studio reported
those settings; mainGpu remains not_reported rather than falsely confirmed.
AR published the exact route for workers and other supported roles. The one
Playground API request returned {"answer":391}, finish stop, in2,834.247ms;
usage1,291 prompt/67 completion tokens. This is a route/service smoke, not a new
coding-quality test. Reuse source356's real Qwen tool-driven qualification result.

The initial native response selector matched both request-preview and result
panels. The saved successful response was observed with a precise selector;
inference was not repeated. Screenshot inspection caught detail rows extending
past the half-width model card even though the page had no horizontal overflow.
360 uses full-width cards. Its preview checks every descendant against the card
boundary at1,600/1,000px; screenshots were visually inspected. Final installed
UI bytes match that preview and the actual card bounds pass.

Evidence under `artifacts/qa/harness-readiness-20260907`:
`runtime359-installed-admission.json`, `native359-inference-issued.json`,
`native359-inference-response.json`, `native359-pool-smoke.json`,
`native360-pool-preview-wide.png`, `native360-pool-preview-narrow.png`,
`native360-installed-pool.json` and `native360-installed-pool.png`.
The file `lmstudio357-ready.json` captured loading; the confirmed357 receipt is
`lmstudio357-ready-confirmed.json`. Every previous owned load was explicitly
released before installation. The359 unload helper initially received a receipt
with the wrong field name and exited before any effect; the exact saved instance
was then supplied in its expected shape. No uncertain load/unload was replayed.

Current owned instance: `ar-lms-ddbcc984554c427990364dd3256d7ad0`. It is ready at16K and deliberately left
available with a1,200-second idle unload setting. Resource counts are1 active/
1 activity/0 contained process/0 cleanup-required: the retained model is owned
residency, not a leaked worker. No second inference was run after the final
layout-only install. Source360 native startup acceptance is operational evidence,
not a controlled cold-start benchmark.

A355-02 CUDA/Buun installation/control parity and A355-05 distro actual-slot
readback remain open. All new findings stay attached to those IDs or A357-01;
no broader porting or unattended-readiness rating was increased.


### September14 bundled CUDA and effective slot context

Source362 installs the saved September4 stock CUDA build through the existing
native-component transaction authority. Source363 changes only the summary label
from Download to Package size. Both are installed; native363 is accepted with
zero active resource/activity/process/cleanup-required counts. This advances the
stock CUDA portion of A355-02, closes A361-01/A361-02/A362-03, and implements the
effective llama.cpp slot portion of A355-05. Buun and wider runtime parity remain open.

The thirteen CUDA files exactly matched the earlier qualification hashes. A
deterministic tar.gz is479,966,656 bytes, SHA-256
`dd24068d3a2c5667101b8065d66a781f79b8901d9cc1f8eb087a0b9603f7a736`.
Expanded payload is833,908,672 bytes. The former512MiB tree bound prevented this
runtime; the new bound is a finite1GiB with streaming verification. Individual
files and compressed archives retain their512MiB bounds. The cached package and
installed component travel with the portable distro; clean installations without
that exact package fail clearly and do not invent a network source or compile.
This is the existing b10621/c1d0e7a CUDA sm86 build for RTX30-series hardware,
not a claim of support for every NVIDIA architecture or current upstream parity.

The new native lock1.1/review2/acquisition2 variants explicitly identify
`ar-bundled://product`. Existing HTTPS versions and their hashes stay unchanged.
Acquisition requires the exact regular cached file and rechecks size/hash; missing,
corrupt and symlinked packages fail with no network fallback or download lease.
The native UI reviewed and installed that archive through the ordinary component
transaction, including prepared/committed tree checks and governed version probes.
No compiler, runtime download, model download, manual installed-state insertion
or naked executable launch was used for this trial. CPU stock remains available.

llama.cpp's pinned [server contract](https://github.com/ggml-org/llama.cpp/blob/c1d0e7a004015f23bc0233470b747b596f29b264/tools/server/README.md#get-props-get-server-global-properties)
defines the read-only props endpoint used here. At start/adoption, AR reads bounded
JSON, checks total_slots against reserved concurrency, and reads n_ctx for a slot.
The execution budget is min(configured per-slot context, observed n_ctx). The
cached value belongs to one process generation; absent or stale readback prevents
publication. Normal pool/status/binding reads add no props request. The UI displays
configured shared context, effective request budget and runtime slot context.
This does not add tokenizer introspection, training-limit metadata, vLLM readback
or validated support for every future fork response format.

Restart tests exposed a real containment issue: an adopted process has no local
Popen owner to reap it. After the exact group force signal, a zombie remained a
false survivor. The fix preserves leader identity through group escalation and
only then distinguishes ended execution from retained exit status. Sleeping,
stopped and inaccessible processes retain their conservative handling. Real
start/adopt/release tests for both vLLM and llama.cpp pass, along with containment
and identity checks.152 backend and52 UI checks passed for362;363 reused the
unchanged backend and passed the16 component-client checks. No surviving test
threads were reported by the qualification runner.

The actual native load used the shared downloaded Qwen3.8-27B-Q4_K_M.gguf,
revisionf0eec4a4bb4975114a030d048952d83c0a53c034, exact saved SHA-256,
RTX3090 only, all GPU layers,16,384 shared tokens, one slot, Q8 K/V cache,
Flash Attention, tool template, four CPU threads and batch512. Resource reservation:
4 CPU cores,24GiB RAM and20GiB VRAM. The cold load took247.992s. Process observations
showed wait_on_page_bit_common and physical model reads progressing from10.94GB
to16.66GB before completion; the long wait was observed weight I/O, not inference.
The existing readiness timeout covered it. No second load was issued when the
observer's shorter collection window ended.

The runtime reported16,384 tokens and one slot; AR published local.cuda362-qwen
for its selected worker role. One Playground request returned {"answer":391},
finish stop,75 prompt/60 completion tokens. Backend inference was2,227.654ms;
the native UI request took3.016s. This is a service/pool smoke, not a coding or
tool-use capability claim. Reuse356's separate Qwen validator evidence rather
than rerunning providers. Grok/Codex/OpenRouter were not invoked in this slice.

Native screenshots and descendant bounds passed at1600/1000 widths. The first
post-install screenshot caught the existing catalog refresh mid-flight; subsequent
state correctly says Installed. No redundant refresh logic was added. Only the
Download size heading needed correction. The release observer also initially
waited for action release instead of route_release. AR had completed the release;
its visible saved receipt and terminal route were recovered read-only, without
another mutation. The original LM Studio model had already idle-unloaded.
All QA models are now stopped/unloaded, private model processes are gone, and
resource/activity/process/cleanup-required counts are all0.

Evidence in artifacts/qa/harness-readiness-20260907: cuda361-package.json,
linux-preflight362.json/.txt/.xml, linux-preflight363.json/.txt,
native362-cuda-install-issued.json and -response.json,
native362-cuda-load-issued.json, native362-cuda-ready-observation.json,
native362-cuda-pool-smoke.json, native362-cuda-inference-issued.json and
-response.json, native362-cuda-cleanup.json, native362-cuda-pool-wide.png,
native362-cuda-pool-narrow.png, native362-cuda-visible-response.png,
native363-acceptance.json and native363-cuda-final.json/.png.

The then-current runtime follow-up was the TQ Buun/TurboQuant port with its current
VBR controls, exact build qualification and typed UI controls. Rotor/Prism and
stockv0.4.1 load-mode adaptation remain separate unverified runtime work.
The broader scorecard, candidate search and local-author/Grok-reviewer fit gaps
remain active; this slice does not raise the overall rating or claim a full port.


## September14: TQ Buun runtime and shared listener repair

Current installed/accepted baseline: **source367 / native197 / guardian171 /
routing2.30.0 / discovery22**. TQ's actual Buun b10888/2331c78d6 runtime is now a
portable bundled component installed through the normal native transaction.
The 15-file dependency closure uses relative ELF paths; the donor is unchanged.
The archive is518,740,698 bytes and installed payload1,186,513,605 bytes. No
compiler or new model download was needed. Source364 adds typed key/value cache
choices, explicit VBR memory/floor/reclaim/prefix-reset controls and GPU offload
choices. Old launch configuration hashes remain unchanged when new fields are absent.

The cached Qwen3.8 27B passed native VBR and fixed Turbo4 requests, each at16K
on the RTX3090. Both routes reported16,384 actual tokens per slot and returned
{"answer":391}. VBR: 217.267s cold load, 2104.633ms inference,
2.861s through the UI. Fixed Turbo4: 218.953s load,
2066.674ms inference, 2.767s through the UI. These are
service smokes, not coding-quality or cache-precision benchmarks. Both models
were released through the native UI; all four resource/cleanup counts are0.

The additional Turbo4 test uncovered A364-03: per-worker generation allocation
conflicted with H1's shared capability counter, and checkpoint decoding rejected
distinct generations of one capability. Source366 corrects both, preserving
same-generation fencing and live port collision checks. Typed listener conflicts
survive verified compensation.118 backend/37 UI checks pass for364;58 lifecycle/
checkpoint/fleet checks pass for366. Source367 gives cold load review a separate120s limit and verification feedback;37 UI checks pass. Native VBR controls and context panels pass
1600/1000-width bounds with screenshots. No Grok/Codex/OpenRouter model calls.

**Remaining after367, with latest scope applied:** the Buun runtime/control baseline
is usable; A355-02 covers Buun/vanilla controls and upstream load-mode adaptation.
Additional forks, including Rotor/Prism, are deferred by the user. TCQ variants
and VBR degradation under sustained
context pressure are not claimed as tested. Continue bounded local author/tool
work and Grok where capable, with Codex fallback; reuse prior LM Studio/Qwen
validator evidence. A355-05 training-limit metadata/runtime introspection,
A355-06 candidate search, A355-03 local author fit, A350-04/A355-04 Grok reviewer
latency and A350-02 manual patch parity remain open. A364-02 tracks intermittent
startup update-authority reachability; installed working CLIs were retained.
Codex repairs the harness directly. No full TQ/four-distro-port or10/10 claim.

Source identity: actual binary10888/2331c78d6; full ref
2331c78d62d8c64a7ce2c63fd1652793e3b89d66. The donor source checkout HEAD differs,
so qualification binds the binary commit. Standard patchelf0.18.0 changes copied
ELF RUNPATHs to $ORIGIN. Original/packaged hashes are in buun364-package.json.
The archive hash isdaede7a0ae8184f9970b7c8f954e885726c922e79633b293af99b0fa2e91bb0e.
It resides in the portable distro artifact cache; no donor path is needed at runtime.

The VBR request uses1024MiB KV,4.125 minimum aggregate bits/value,8.125 reclaim
threshold and0.25 prefix-reuse threshold. These affect KV cache, not total VRAM.
VBR starts atF16 and degrades as necessary. The short request did not force the
degrade controller. The second smoke explicitly selects Turbo4 for K/V to test
compressed-cache inference. Neither is a precision-quality benchmark.

Native startup364 took89.149s and initially overlapped one transient process.
A later read confirmed zero resources. Both update authorities initially failed;
one subsequent read per endpoint passed in1.094s/0.423s within the same3s bound.
Cause remains unproven; no updater retry/installation was issued to mask it.
The optional attempted reuse QA did not issue a load because the form correctly
required a placement refresh after the unknown receipt.366 was installed through
normal shutdown/startup before continuing; no hot-patch or direct state edits.

Evidence in artifacts/qa/harness-readiness-20260907: buun364-donor-runtime.json,
buun364-donor-transfer.json, buun364-package.json, buun364-cache-source.txt,
linux-preflight364.json, linux-preflight365.json (failed), linux-preflight366.json,
native364-followup-acceptance.json, native364-buun-install-response.json,
native364-buun-pool-smoke.json, native364-buun-cleanup.json,
native364-buun-controls.json and wide/narrow PNGs, native364-turbo-error-log.json,
native366-acceptance.json, native367-acceptance.json, linux-preflight367.json,
native367-turbo-plan-response.json, native367-turbo-verifying.png,
native367-turbo-engine-observation.json, native367-turbo-pool-smoke.json,
native367-turbo-cleanup.json and native367-turbo-response.png.

The corrected367 native review completed in19.3s with visible progress and no
retry. Redundant packaging copies were removed after acceptance, reclaiming
1,881,714,755 bytes; the installed runtime, cached bundle and hash evidence remain.
See buun367-staging-cleanup.json. The original transfer archive named by the
manifest was deliberately removed, not lost; the donor remains unchanged.

## September14: source368 two-GPU trial and source371 input recovery

Installed371 retains the368 GPU placement controls: observed-device checkboxes,
per-device memory reservations, preserved device order and even/reservation-weighted
tensor split helpers. Invalid memory now opens the existing manual field with an
inline correction message.38 focused UI checks and native blank/corrected entry
screenshots pass. The368 wide1600/narrow1000 checks found no form overflow.
The371 first startup check reached Ready at95.327s with one process reservation;
the later native check showed all four counts0. Its cause was not established.
No model work was repeated for the small371 form correction.

Vanilla loaded cached Qwen3.8-27B Q4_K_M across RTX3090 and3060 using F16 K/V,
layer split16384:7168,32,768 shared tokens and2 slots. Actual context readback
was16,384 tokens per slot. Cold load223.835s; two arithmetic requests returned
513 and731 in5.057s together, with3.068s overlapping backend execution. Observed
VRAM including desktop use was12,888/9,090MiB; these are observations, not peak
memory limits. Q4 describes model weights; F16 describes the KV cache here.
This proves this service configuration, not sustained throughput/coding quality.
The qualified Buun TurboQuant/TCQ/VBR path still requires one GPU.

TQ's device selector, GPU layer choices, shared-context/parallel explanation,
threads and batch controls were compared read-only. Raw donor flags such as
--mlock/--no-mmap and a complete independent flash-attention selector are not
claimed as typed AR parity. Separate-model placement and4-slot usefulness still
need acceptance. No additional runtime fork, model or compiler was downloaded.

The local author made8 model turns/12 read-only tool calls, then hit its turn
limit. Maximum prompt usage stayed below8,470 tokens; no context overflow was
observed. Catalog matching obscured the repository read tool behind file_hash
for the query 'file'; A368-04 records that discovery/budget gap. Grok delivered
the blocked result. Grok author recovery made5 completed exchanges totaling
176.029s and25 tool calls before the300s task bound stopped it. It saved
assessment media-search-escape-clear-query but no proposal/candidate. The task
incorrectly required tests/ui/media-search-escape.test.mjs, which is outside the
production candidate's paths. The generator now specifies a direct
src/agent_rocko/self_build_tests/test_*.py with the owned JavaScript runner.
Correct the next task before changing global budgets or grading Grok from this
confounded trial. Preserve the assessment/receipts; neither workflow is replayable.
The dependent validator/reviewer stages did not run. Both terminal results were
delivered; no Codex CLI or OpenRouter model calls were used.

LM Studio inventory identified qwen3.8-flash-next Q8_0 (5,041,433,120 bytes).
Initial AR inventory/options/status reads timed out despite working Windows
loopback inventory. Following normal restart, sequential reads passed; cause
remains unknown. One actual native SDK load at16K, GPU0 enabled/GPU1 disabled,
failed after9.735s with missing tensor output_hc_norm.weight. It was not retried
or redownloaded. Windows API and native recovery confirmed the exact instance
absent and released its reservation. The public SDK1.5.0 does not expose the
requested parallel-session options; AR currently publishes one slot per LM
instance. A368-02/03/05/06 retain the connection, capacity, model/runtime and
definite-rejection cleanup work. Do not label this Flash configuration ready.

The owned dual368-qwen route was released through native controls after both
workflows delivered. All resource/activity/process/cleanup-required counts are0;
the native app is open and Ready. Evidence is indexed under A367-01 and A368
in the master scorecard, including original failures and exact immutable audits.
Next is a corrected bounded app trial and discovery/role-budget work, keeping
the existing Buun/vanilla scope. The full mixed coding workflow stays open.

## Source373: discovery, load failure ownership and corrected trial

Discovery23/routing2.31 uses all query keywords, prioritizes exact IDs and dotted
suffixes, and retains description matches after name matches. All88 old catalogs
and66 old query-page hashes remain identical. The SDK adapter now distinguishes
a structured LMStudioServerError from its payload-free EOF subclass. Only a
server rejection followed by a bounded exact-instance absence check releases the
load reservation; timeouts, EOF, failed confirmation, present instances and
post-load readback failures retain uncertainty. The original error is preserved.
65 targeted checks pass in25.24s. Native373 Ready97.935s, no page errors, resource
counts0; the main session's routing was updated through native Manage.

The5.04GB Flash file is an MTP draft, not a small standalone model. The publisher's
[MTP guide](https://unsloth.ai/docs/models/qwen3.8-next#mtp-guide) requires it alongside
the full model. No repeat load, additional fork or model download was attempted.
The existing full qwen3.8-27b loaded through the native SDK controls in21.876s:
16K context, GPU0 maximum offload, GPU1 disabled, strict VRAM and Flash Attention,
22,000MiB RAM/3090 reservation. Applied mainGpu is not reported by LM Studio;
the other listed settings are confirmed. Capacity remains one SDK-managed slot.

The corrected native-media-grok-lmqwen-20260914-373 app trial uses Grok author,
local LM Qwen validator and a separate Grok reviewer. The permitted regression
is src/agent_rocko/self_build_tests/test_media_search_escape.py. Existing source,
helper and test recipe are supplied with verified hashes; the saved assessment
is preserved. Global eight-turn/300-second bounds are unchanged. Final outcome is below;
this tester-created team is not evidence of autonomous team planning.

## Source374 and final mixed-trial outcome

Corrected Grok4.6 xhigh authoring still reached300s after three exchanges and
nine read-only tool calls; one exchange took203.393s. No candidate was prepared.
Codex fallback373b exited1 before any tools. Both blocked results delivered;
an observer session-open timeout was recovered by a later read without replay.
Qwen never received the dependent validation task. Its exact instance was then
released through native UI; all four resource/cleanup counts returned to0.

The Codex failure exposed a diagnostic defect: stderr exhausted the shared32
attempts, leaving stdout uninspected.374 divides the existing budget between
nonempty streams.81 checks pass in4.50s and native startup accepted. A short
operator request proved both streams are now inspected and identified an
already-used refresh token in the older reviewer login. AR's existing worker
Codex home passed the same harmless request in10.326s through the supported
CLI_ROOT override. No credentials were copied. The portable grok-codex test
profile now selects that working home for Codex recovery. Its native restart
passed at98.943s with all resource counts0; the running host's selected nonsecret
environment confirms the path. The old failed
workflow is not replayable; the next candidate must be fresh and preserve the
saved assessment. General login/renewal UI and OAuth ownership remain A374-02.

## Trial375: accepted mixed coding workflow

After the profile correction, Codex prepared candidate-plan-c7c99eba85ed15c8a484507ba51b712c
against source374. It changed only app.js (six Escape-handler lines) and added
test_media_search_escape.py. Qwen27B16K called qualify once; all three checks
passed, including6 host/92 candidate behavior tests. Qwen's two exchanges used
5,272 and6,573 prompt tokens. Grok4.6 xhigh approved both candidate and workflow.
Workflow accepted at445.772s; the Grok owner delivered at597.639s.148 events and
50 immutable artifacts were verified once. The owner made18 read calls, including
duplicate qualification-log reads, without repeating tests; this remains a
completion-efficiency follow-up. The team was created by the tester.

The initial native redraw measurement was inconclusive because it overlapped
background work and did not await detail readiness. The preserved v2 check waits
for idle/detail readiness and passes on the same bytes: counts1,1,2,2, no page
errors, correct Escape/Enter behavior, and preserved page/family/layout/selection.
The exact LM instance ar-lms-a080179a96844db8ac00098f49d759b9 was released; all four
resource counts are0. AR's exact reviewed files were adopted and installed as375
without rerunning the passed qualification. Final native startup accepted
(Ready100.692s); the actual installed Escape check passes with the exact served
app hash, no page errors and all resources0. Evidence: native375-acceptance.json
and native375-installed-media.json/png. No new model/fork was downloaded and no
global budget was increased.
