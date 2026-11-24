# C888: Qwen7B GPTQ dependency delivery and visible UI check

The authorized dependency-only delivery is complete. The exact C886 backend is installed in AR's direct shared Python, the existing official GPTQ model files were installed through the visible Models UI, and the normal source-app Omni controls loaded the model, returned `READY`, and stopped it cleanly. There was one native generation in this slice. No full distro/native build, activation, CUDA kernel compilation or new model download was performed.

This is source-development integration, not immutable installed-image acceptance. The startup boundary below is material. The engine catalog's deferred confidence and the result's `weighted_runtime_qualified:false` were not changed to manufacture a broader pass.

## Delivery

Seven packages were added: `gptqmodel==4.2.5+agentrocko.1`, `optimum==2.0.0+agentrocko.1`, `device-smi==0.4.1+agentrocko.1`, `tokenicer==0.0.14+agentrocko.1`, `logbar==0.0.4+agentrocko.1`, `random-word==1.0.13+agentrocko.1`, and the upstream `hf-transfer==0.1.9` wheel. Exact wheel hashes are in `wheel-build.json` and the shared dependency graph. The no-index/no-deps/no-compile install took 12.814 seconds. `pip check` passed; before/after and final distribution metadata prove no preexisting package version changed. Torch 2.13.0, Transformers 5.15.1 and Accelerate 1.14.0 remain unchanged.

The five adapted source patches are exactly those qualified in C886: three Transformers initialization imports in GPTQModel, its Torch layer buffer-shape handling, and Optimum constructor keyword arguments. Upstream source archives and licenses are retained. Build/development-only metadata was explicitly omitted from runtime wheels (`wheel`, `maturin`; random-word's `pytest`, `autopep8`), rather than allowing a fresh dependency resolver to alter AR. No optional CUDA/GPTQ kernel extensions were built. The production worker selects eager `TorchQuantLinear`, disables Torch compilation and async weight loading for this exact variant, retains the Thinker-only path, and uses SDPA. A backend log saying compilation was triggered is not proof of native compilation; the eager-disable setting remains in effect.

The new dependency group and exact lock participate in the existing shared-Python/immutable-image delivery mechanism. The graph validator now accepts the exact upstream hf-transfer ABI3 manylinux wheel tag; other platform checks remain. Installation rollback instructions for the seven newly added packages are in `installation.json`. Do not execute them while a dependent worker is active.

The Qwen7B default pack now identifies the official `Qwen/Qwen2.5-Omni-7B-GPTQ-Int4` revision `6d33b6bb5114a84de7efd38310779242520e7d4e`. The 20 files downloaded through AR UI in C886 were reused, plus the bundled SBOM. The ordinary component installer performed its review, license/approval, verification and installation; no component-installed flag was fabricated. FP16 and AWQ variants remain available as definitions and correctly report missing files. No old model files were deleted.

The model pack installation took over 12 minutes, dominated by staging/copying and repeated content verification of roughly 12.7 GB. This is distinct from the 13-second dependency install and from model loading. The existing verification barriers were retained: the earlier C770 timestamp-cache optimization failed a real mutation test and is not a safe shortcut to reintroduce.

## Resource correction found in the UI

The first worker started, but its load was refused before model execution: the generic quantized cold estimator required 42,039 MiB while Windows reported about 26 GiB available. It retained a full second CPU tensor copy even for the C886-qualified direct-CUDA loader. That worker was stopped cleanly; the app was shut down before restarting on the correction.

The change is limited to the exact tested Qwen7B GPTQ selection, FP16, known GPTQ4/group128/symmetric/desc_act configuration, safetensors, exact GPTQModel/Optimum/Torch/Transformers/Accelerate versions, and single CUDA placement without CPU offload or remote model code. Other versions, formats, precisions and placements keep the conservative full host-copy estimate. No admission margin, explicit RAM floor or live host-pressure check was reduced.

On the actual installed pack metadata, the correction changes 42,039 to 17,802 MiB by removing only the redundant host tensor copy. Checkpoint pages (12,706,975,512 bytes), conversion/runtime workspace (5,959,576,302 bytes) and inventory identity are identical. This is a planning estimate, not a hard physical-memory cap or a guarantee for arbitrary concurrency. `cold-metadata-comparison.json` records the no-model comparison.

The shadow auditor also identified a public-schema omission for existing `model_residency` bindings. The schema now accepts that binding and requires the matching owner pair; real dataclass/schema roundtrip and missing-owner rejection checks pass. The C887 cleanup safeguards remain intact.

## Visible source-app result

One visible Edge window was controlled through AR's `BrowserControlRuntime`. All pack-install, worker-start/load, chat and stop effects used the UI. Settings were operator-selected: GPTQ INT4, FP16, the RTX3090 by stable UUID, single placement, 6,144 MiB GPU headroom, no CPU offload, no remote code. This is an operator integration check, not an autonomous orchestration claim.

The final worker `omni.qwen_omni_7b.c888-qwen7b-final` loaded successfully. The UI request was `Reply with exactly READY and no other text.`, temperature 0 and 16 maximum tokens. Its saved response is exactly `READY`, job `aromni_ee517c4131496c384300481a8e42c946`. `final-chat-result.png` shows the completed response and placement controls. No second inference, image benchmark or broad quality run was needed; C886's independent native text/image evidence remains unchanged.

The typed Stop action returned `clean:true`, `resource_released:true`, and no survivor PIDs. UI shutdown reported that Agent Rocko stopped. The browser helper exited 0. Fresh OS and broker observations show no owned process/listener, no active/cleanup-required workload/process/activity, and no model-load hold. The 3090 returned to 6 MiB and 0% utilization. The 3060 desktop and unrelated WSL distributions were untouched. No global WSL shutdown was used.

UI command timestamps are observations, not token-level timing instrumentation. No TTFT, steady token/s, whole-machine peak or universal cancellation claim is made.

## Source startup boundary and retained failures

Normal startup first refused the new source catalog against the older immutable startup projection. That refusal is retained in `source-server.txt`; no installed/rootfs metadata was rewritten to bypass it.

The isolated source launcher then used an explicit test-only startup composition: verify the actual direct-Python dependency groups and the exact source-state catalog, record `installed_image_qualified:false` and `immutable_startup_projection_exercised:false`, and run the ordinary UI/backend/component/model/permission/resource services. The seam changes neither production startup code nor model admission. The source state is `/var/tmp/ar-creative-narration-20261003` in `linbox-Agent_Rocko`. `source-development-boundary.json` records the final startup. Cgroup-v2 hard containment is disabled in this source test; it is not a physical-memory-limit qualification.

An early UI action preceded completion of the long pack install. The first browser helper later hit a Windows command-file sharing race and cleaned up; its replacement used atomic command-file publication and bounded claim retry. These operator-helper failures did not run an extra model or bypass the installer. Both logs remain. The initial cold-memory refusal and all test-fixture mistakes also remain, rather than being overwritten by passing results.

## Targeted verification

Counts below overlap and must not be summed into a single suite total. There was no full-suite rerun.

| Evidence | Result and scope |
| --- | --- |
| `source-tests.txt` | 57 pass, 3 fail on the initially unsupported hf-transfer filename. Passing worker/load/prerequisite cases retained. |
| `graph-final.txt` | After the graph fix: 28 pass, one new test fixture used `.get` instead of the catalog's `.require`. The existing 23 graph/wheel cases passed. |
| `catalog-final.txt` | Corrected final delivery test plus component-pack/optional-catalog checks: 33 pass. |
| `schema-final.txt` | Four focused launch/residency-schema cases pass; 10 deselected. The earlier fixture incorrectly attempted POSIX binding on Windows and is retained. |
| `cold-before.txt` | New qualified-path check fails on the previous production code. |
| `cold-before-fixture-correction.txt` | Final production correction: 57 pass, one new offload fixture used an invalid placement combination. Of the passing cases, 48 are existing cold/worker/placement/prerequisite checks. |
| `cold-new-final.txt` | Final new test file, corrected offload fixture plus binary-format negative case: all 11 pass. Production bytes are unchanged from the preceding run. |
| `ruff-*-final.txt` and `ruff-final.txt` | Changed source/tests pass lint. Earlier new-test style mistakes are retained separately. |

Every unchanged source line preserves its bytes; `line-endings.json` records the final check. `pyproject.toml` is unchanged. The C886 and C887 sealed packets are verified without modification. No old tool catalog, routing policy, permissions or API tool version changed.

## Remaining boundaries and handoff

The 39 engine/mode-pair census now has 32 selected weighted checks, one MiniCPM speech check with its strict spelling failure retained, five active optional mode gates, and one user-deferred Moshi mode. The five gates are Qwen3 Omni chat/caption, Nemotron Omni, and ACE Lyric2Vocal/Text2Samples. Existing report labels calling the Qwen3 gate purely physical VRAM are historical shorthand; CPU/offload and separate host pressure also matter. No universal engine or variant pass is claimed.

Also still separate: immutable installed/native delivery, other operating systems, independent listening/prosody/quality, arbitrary concurrency, and the unchanged negative skill-benefit experiment. This slice completes the requested exact dependency delivery and selected normal source-UI inference path.

Shadow mail 030312 and 033436 and their full linked reports were read and archived unchanged. Their exact identities are in `shadow-read.json` and `shadow-read-followup.json`. The second review's preexisting `SA-C887-NATIVE-RECOVERY-GROUP-01` remains a separate conservative recovery follow-up: a generic native child's binding omits its POSIX process-group ID, so crash recovery may refuse to release it without stronger proof. Normal confirmed Stop is unaffected. Do not weaken unknown-child resource holds or infer process absence. The earlier C884 cleanup rejected by automatic approval review was not retried through another route.

Primary references:

- Current checklist: `2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md`.
- This packet: `artifacts/maintenance/creative-qwen-gptq-delivery-20261010/manifest.json`, `verification.json`, `receipt.json`, `engine-mode-dispositions.json`.
- Exact dependency/pack evidence: `wheel-build.json`, `candidate-patches.json`, `installation.json`, `shared-final.json`, `pack-install-transaction-final.json`, `installed-pack-manifest.json`.
- UI and cleanup: `ui-outcome.json`, `operator-ui-qwen-gptq-c888-retry/`, `cleanup-observed.json`, both worker logs and `parent-observations.json`.
- Source changes, originals and final hashes: receipt C888 in `docs/reports/audits/2026-09-26-four-donor/work-ledger.json` and this packet's `originals/` / `final/`.
- Prior boundaries: `2026-10-10-CREATIVE-QWEN7B-FULL-QUALIFICATION.md` and `2026-10-10-CREATIVE-NATIVE-LAUNCH-CLEANUP.md`.

The build/install, state-transition and record scripts are one-time execution records. Do not rerun them blindly or regenerate sealed history.
