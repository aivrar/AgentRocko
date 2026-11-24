# Strata Linux SSD trial — C1221, 2026-10-16

Strata now produces real answers inside AR's existing Linux/WSL distro. AR's visible source UI connected through its normal local-endpoint form and returned the correct answer. This is a bounded working endpoint, not complete managed-engine or autonomous-agent qualification.

Packet: [strata-ssd-trial-20261016](artifacts/maintenance/strata-ssd-trial-20261016/). The [earlier re-entry plan](2026-10-16-STRATA-LINUX-REENTRY-REVIEW-AND-PLAN.md) remains historical context.

## What worked

| Check | Actual result |
|---|---|
| SSD ext4 storage in existing AR distro | Created one private 80 GiB maximum dynamic VHD on the selected SSD; no new distro and no model streamed through a Windows-mounted directory. |
| Reuse existing models | Copied 69,574,071,264 bytes once in 1,703.259 seconds. Source checksums checked during copying, destination synced and sizes checked. Main E: originals retained. This was not an independent second full destination hash. |
| Current native engine | Strata v0.1.44.1, commit `296b59d2f73c8f04a805df29c2fa97655adace78`, built with a private CUDA13/Python environment. Only inference targets built; no AR distro rebuild. |
| Hybrid WSL memory probe | Before-fix native regression rejected unified-root membership; the small rebased Linux correction passes, including the real host probe. Other platform branches retained. |
| Actual resident mode | 17.08 GiB GPU expert cache plus 15.94 GiB pageable RAM complement. Logs confirm the requested resident mode, not a silent mapped-only fallback. |
| Short native answer | Correct `42`, 1.072 seconds on the final profile. |
| Native tool exchange | One structured `read_file` call for the frozen `billing.py`, then the correct calculation `11 + 5*7 = 46`. Tool-request call 4.512 seconds; final call 2.210 seconds. |
| Strict response format | **Failed:** it added an explanation before `46` despite “only the integer.” The original strict result remains false; the separate source-answer review records semantic correctness. |
| AR UI connection and answer | Saved local route through the visible form, restarted the isolated source app, sent a normal chat message, and saw `42` from `strata-qwen38-iq2xs-ssd`. 33.2 seconds end to end. Screenshot inspected. |
| AR's actual tool dispatcher | Three real reads completed: `application.components.setup_list`, `application.models.fleet`, `context.read_tool_result`. No approval clicks or configuration changes. |
| Wider GPU-discovery task | **Failed:** model step4 requested a tool outside the exact offered catalog. AR refused with `unauthorized_tool_call`; no final GPU answer was accepted. About171 seconds. This is not a passed autonomous task. |

The final profile reached READY in **146.081 seconds**. For the UI arithmetic call the server measured 6,894 prompt tokens, 31.967 seconds prefill (**215.7 tokens/s**), and three generated tokens at 28.8 tokens/s. Three output tokens are too few for a useful general decode benchmark. Earlier short native calls reported roughly31–60 tokens/s, with different expert-skipping settings; those are not directly comparable performance arms.

## What changed and why

1. **SSD-backed ext4 working storage.** The large model stays on a Linux filesystem. C: is this machine's selected SSD location for a private trial, not a new hard-coded product requirement. The portable collection remains `E:\AgentRocko\storage\models.vhdx`.
2. **Current pinned build and focused memory correction.** The upstream Linux memory probe still mishandled this hybrid/root cgroup layout. Only that Linux branch was rebased from the earlier reviewed correction. The saved original, private source, diff, before/after native results and binary fingerprint are in the packet.
3. **Explicit pageable experts:** `STRATA_RESIDENT_PIN=0`. Raising the owned child's memlock ceiling did not remove WSL's CUDA-pinning limitations; the successful mode used zero pinned complement bytes.
4. **Upstream unbuffered expert reader:** `STRATA_UNBUFFERED_LOAD=1`, plus direct PLE I/O on SSD. The first mapped-reader load duplicated too much data in Linux's file cache while building its RAM copy, bringing Windows below the existing safety floor. The existing upstream direct reader fixed that startup pressure without another native source patch.
5. **Quality profile:** `STRATA_ROUTE_TAIL_SKIP=0` disables approximate low-ranked expert skipping. No claim that this alone caused the improved tool answer; the final tool probe also allowed a bounded three model turns rather than failing immediately at a repeated read.
6. **Validated reasoning setting:** string `"none"`, not boolean `false`. The final tests are reasoning-disabled baseline tests; they do not establish the model's ability at other reasoning settings.

One sequence, 16,384 context, INT8 KV, speculation2, prefill512, prompt cache1, four pool workers, expert-profile cache, 2,048 MiB VRAM reserve. The AR governor admitted six **logical** CPUs0–5, 32 GiB RAM and 22 GiB GPU memory. Strata selected pool CPUs2,4, host0 and auxiliary1. This is not six physical cores, and is not an optimized CPU-topology benchmark. Existing niceness, admission, containment and pressure guards remained.

## Failed attempts retained

| Trial | First cause / disposition |
|---|---|
| 1 | Mapped-reader startup hit Windows'10% RAM margin at about92 seconds. GPU fill44.9s/409MB/s, partial RAM copy, no READY or model calls. Owned process/GPU/leases cleaned. |
| 2 | Refused before engine spawn: Windows had not yet reclaimed enough of the retired WSL cache for the unchanged32GiB claim. No model call or load. |
| 3 | Direct reader successfully filled GPU cache in86.7s/212MB/s and copied15.94GiB RAM in44s. The Python wrapper then rejected my invalid boolean reasoning configuration. Operator setup error, not a model failure. |
| 4 | Correct configuration; READY138.078s, correct native arithmetic, valid file read, then an unnecessary repeated read. Original strict controller stopped the healthy endpoint; that controller design was corrected for trial5. |
| 5 | Healthy endpoint retained for UI. Native source answer correct with extra wording; AR arithmetic passed; broader AR GPU-discovery task failed safely. No resource-pressure stop. |

The two pre-load quoting/inspection errors and one over-specific preflight assertion also cost operator time; none started a model. Config validation and template rendering were completed before the final load. CMake fetched its pinned llama.cpp Git dependency during the initial build; do not describe that build as avoiding every full dependency clone.

## Resource and cleanup evidence

Final profile: 109 pressure samples, minimum Windows/combined headroom **17.39 GiB above the safety margin**, no sustained-pressure stop. One sampled CPU peak was91.7%; the configured sustained90% stop did not trigger. This is not a claim that system CPU never briefly exceeded90%.

The owned native engine, isolated AR app, visible browser and Windows sampler are stopped. Native leases0, tracked processes0, 3090 back to6MiB. Browser reports clean with no remaining workers/resources. Desktop3060 was not used for inference or evicted; the browser can change normal desktop GPU usage. No global WSL shutdown or unrelated-process cleanup.

Both the main model VHD and private SSD VHD detached successfully, and exclusive Windows opens passed for both. See [closure.json](artifacts/maintenance/strata-ssd-trial-20261016/closure.json). The private SSD VHD and verified source copies/build are retained, not deleted. No installed source activation, normal account change or app-image build occurred.

## Qualification limits and next sensible work

- **Working now:** Linux Strata endpoint, one real source/tool exchange, and a visible AR source-UI chat answer.
- **Still open:** completion of the wider AR tool task, strict formatting reliability, a bounded real coding worker, repeat/long-duration reliability, longer context, concurrency, vision, multi-GPU and durable managed installation/update/start/stop.
- The UI used the recorded source-development dependency-check fixture with isolated state. This does not qualify the frozen installed/native bootstrap or a fresh user's installation. Existing real accounts were not copied.
- The saved endpoint profile connects to the separately governed private engine; the second working VHD is not yet a general managed-product feature. Do not replay a sealed one-shot trial ID or point normal users at a bare ungoverned server command.
- XeStrata was not run. No additional model download or second giant model copy is needed to continue from these assets.
- Before judging this model's broader agent ability, test an appropriate bounded reasoning setting on the already proven engine. Keep that distinct from the successful reasoning-disabled transport/tool baseline; do not weaken the exact-catalog boundary to accept an invented call.
- Upstream `/v1/status` machine summary selected the desktop3060. Inference selection was independently verified by3090 UUID, native log, allocation and cleanup. Do not use that summary's first-GPU field as proof of the inference device.

## Fast references

- [Saved working configuration](artifacts/maintenance/strata-ssd-trial-20261016/fifth-trial-config.json) and [governed run plan](artifacts/maintenance/strata-ssd-trial-20261016/fifth-trial-plan.json).
- [Native source-answer review](artifacts/maintenance/strata-ssd-trial-20261016/source-answer-review.json), [UI answer screenshot](artifacts/maintenance/strata-ssd-trial-20261016/visible-browser/strata-ar-answer.png), [actual UI failure details](artifacts/maintenance/strata-ssd-trial-20261016/visible-browser/commands/036.result.json).
- [Final asset index](artifacts/maintenance/strata-ssd-trial-20261016/final-assets.json), [self-audit](artifacts/maintenance/strata-ssd-trial-20261016/self-audit.json), [manifest](artifacts/maintenance/strata-ssd-trial-20261016/manifest.json).
- [Pinned upstream details](https://github.com/Niko1221/Strata/blob/296b59d2f73c8f04a805df29c2fa97655adace78/docs/DETAILS.md). Actual local outcomes above come from retained evidence, not upstream performance claims.
