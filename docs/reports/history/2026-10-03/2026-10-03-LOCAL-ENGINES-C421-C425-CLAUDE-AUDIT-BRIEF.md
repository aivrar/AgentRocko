# Claude independent audit brief: all local inference engines, C421–C425

## Request and scope

Please independently audit the **entire local-inference operation**, not only
the latest vLLM follow-up. Check every existing local inference-engine entry:
stock llama.cpp CPU, stock CUDA, Buun, Rotor, Prism and vLLM. Rotor and Prism
remain pending qualification; do not infer runtime support from their presence
in the catalog. Review the new code, existing integration boundaries, UI controls,
locked binaries/wheels, donor adaptations, evidence quality and claimed results.

Check interactions with local-primary routing, pool identity, independent review,
LM Studio and generic API routes where the changed code reaches them. This is
not a request to repeat the whole prior CLI/harness audit or audit unrelated
creative/audio engines. Use side_auditor only for relevant runtime references.

This is a **read-only audit**. Do not fix production code, change the ledger or
sealed evidence, build/package/install/activate anything, download models or
dependencies, start WSL/model servers, use credentials or touch LM Studio. Use
saved logs/screenshots and offline fixtures. Run only targeted tests needed to
reproduce a finding or close a material coverage gap. Preserve line endings;
avoid bytecode/cache writes. No full suite or repeat of passing GPU matrices.

## Read first — full paths

1. E:\AgentRocko\2026-10-03-LOCAL-INFERENCE-READINESS.md
2. E:\AgentRocko\2026-10-03-LOCAL-VLLM-RUNTIME-TESTS.md
3. E:\AgentRocko\docs\reports\audits\2026-09-26-four-donor\work-ledger.json
   — receipts C421, C422, C423, C424 and C425.
4. E:\AgentRocko\artifacts\maintenance\local-inference-readiness-20261003\
   — PLAN.json, final-source-changes.json, final-source-review.diff,
   self-audit.json, manifest.json, saved originals, GPU case JSON, test logs,
   checkpoint-download-verified.json, UI journals/screenshots and shutdown proof.
5. E:\AgentRocko\artifacts\maintenance\local-vllm-enable-20261003\
   — README.md, final-source-changes.json, final-source-review.diff,
   self-audit.json, manifest.json, originals and all registration/runtime evidence.

The first report/PLAN is a sealed earlier checkpoint. Its vLLM live blocker was
partly superseded by the second report. Do not call the older snapshot corrupt
because its status predates the follow-up. C421's inference_model_contracts.py
hash chains into C424's before hash; compare current source to the latest receipt.

## All changed/new source and tests

All paths below are relative to **E:\AgentRocko\**. The two source-change
inventories above contain exact before/after hashes and saved-original paths.
There are 18 unique files across the two packets; the launch-contract file was
edited in both stages.

- src/agent_rocko/inference_model_contracts.py
- src/agent_rocko/inference_model_resolution.py
- src/agent_rocko/inference_model_fleet.py
- src/agent_rocko/model_provider.py
- src/agent_rocko/local_primary.py
- src/agent_rocko/ui/model-workspaces.js
- src/agent_rocko/preinstalled_vllm.py
- packaging/linux/register_preinstalled_vllm.py
- config/product/api-examples-v1.json
- contracts/product/agent-rocko-openapi-v1.json
- contracts/product/agent-rocko-api-manifest-v1.json
- tests/ui/model-workspaces.test.mjs
- tests/foundation/test_vllm_native_cache_controls.py
- tests/foundation/test_inference_snapshot_completeness.py
- tests/foundation/test_native_fleet_model_identity.py
- tests/foundation/test_model_hub_status_example.py
- tests/foundation/test_preinstalled_vllm.py
- tests/foundation/test_vllm_wsl_runner.py

## Existing integration/configuration references

Also inspect the relevant parts of:

- config/product/optional-components.json
- config/product/inference-fleet-presets.json
- config/product/shared-python-graph.json
- config/product/component-locks/inference.llama-cpp.stock-linux-x86_64.json
- config/product/component-locks/inference.llama-cpp.stock-cuda-linux-x86_64.json
- config/product/component-locks/inference.llama-cpp.buun-linux-x86_64.json
- packaging/linux/requirements/qualified-vllm-runtime-cp314.lock
- src/agent_rocko/inference_model_worker.py
- src/agent_rocko/inference_fleet_status.py
- src/agent_rocko/inference_fleet_presets.py
- src/agent_rocko/optional_components.py
- src/agent_rocko/shared_dependency_graph.py
- src/agent_rocko/component_application_services.py
- src/agent_rocko/native_component_installation.py
- src/agent_rocko/native_component_release.py
- src/agent_rocko/rootfs_component_lifecycle.py
- src/agent_rocko/portable_qualification_profile.py
- src/agent_rocko/model_hub.py
- src/agent_rocko/model_hub_application_services.py
- src/agent_rocko/api_contracts.py
- src/agent_rocko/cli.py — component startup reconciliation and composition.

Existing related tests are beside the new tests under tests/foundation/, notably
test_inference_model_contracts.py, test_inference_model_resolution.py,
test_inference_model_fleet.py, test_inference_model_worker.py,
test_shared_dependency_graph.py and test_managed_local_primary.py.

Verified donor locations, read-only reference:

- E:\linux\template\app\apps\TQ_Server\vllm_services\services.py
- E:\linux\template\app\apps\TQ_Server\vllm_services\setup_vllm.sh
- E:\linux\template\app\apps\TQ_Server\shared\fleet_controller.py
- E:\linux\template\app\apps\TQ_Server\setup.sh

Do not execute donor patch/install scripts or copy donor credentials/state.
The first report links official upstream sources. Compare capabilities against
the actual locked AR builds; latest upstream features are not proof of those
older builds' support.

## Priority audit questions

1. Are backend flags/cache choices really supported by each exact runtime?
   Check prefix caching off, conventional KV, native TurboQuant, Buun VBR,
   per-slot versus total context, sequence capacity and multi-GPU restrictions.
   Ensure optional/pending forks are not advertised as qualified or installed.
2. Are UI selections correctly serialized, validated, planned and compiled?
   Are unsupported combinations refused before GPU/process/resource admission?
   Check hybrid/recurrent model detection for both missed cases and overreach.
3. Are HF snapshots complete and pinned, including every indexed weight shard?
   Do activity/inventory examples accurately distinguish transient activity,
   durable receipts, file-size checks and actual loading-time content validation?
4. Does model-content identity survive aliases, ports, reloads and cold-primary
   dispatch without admitting self-review or breaking unrelated API/CLI routes?
5. Critically review the preinstalled-vLLM registration helper. Does exact
   wheel/RECORD verification, entrypoint checking, path/link/race handling,
   bounds, direct-Python/group verification, review confirmation and CAS prevent
   false installed state? Could missing/modified files or concurrent state changes
   pass? Is its relationship to immutable activation honest and safe?
6. Are the WSL V1-runner setting and no-nvcc native-sampler selection narrowly
   scoped and supported by this vLLM build? Check parent versus child PATH,
   toolkit detection, portability, hidden performance effects and other hosts.
7. Verify cleanup, leases, child process fencing, logs/semaphores and resource
   observations. Investigate material cold-start causes without another live run.
8. Check the update claims: qualified catalog targets versus latest upstream,
   native bundles/source-build paths, CLI-only upstream checks and the missing
   general inference-engine update path. Recommend a small safe direction.
9. Verify source/receipt hash chains, unchanged-line endings, generated API
   contracts, final executable behavior covered by tests and test fairness.
   Check that reports distinguish operator help, transport capability, model
   quality, configured context and installed delivery.

## Claimed strengths and candid limitations

- Five stock/Buun Qwen 27B configurations passed real tool/marker checks, including
  four 16K slots on the 3090 and a four-32K configuration split across both GPUs.
  These used bounded fixtures; four nearly-full 32K prompts are not qualified.
- Rocko acquired a complete nine-file small safetensors checkpoint via its UI
  search/review/download tools. Setup had staged prompts/approvals and timeout
  failures; this is assisted acquisition, not seamless autonomous first start.
- vLLM's existing exact packages were verified: 11 roots at locked versions and
  4,834 wheel payload files matched. Only its component state was registered,
  using the public transaction; dependency groups and frozen receipts were not
  modified. registration-applied.json retains the prior state.
- Two real startup failures were fixed in AR source: unavailable UVA in the V2
  runner, then the FlashInfer sampler requiring an absent CUDA compiler.
- Ordinary-cache vLLM: four 16K-configured workers passed exact tools/markers in
  2.61 s after 149.2 s startup. Peak 3090 use was 7,573 MiB.
- TurboQuant vLLM: startup succeeded in 150.7 s, peak 7,635 MiB. Three workers
  passed, one generated `/home/user/workers/worker.py` instead of `worker.py`.
  The case failed. Do not infer a parser/kernel defect or full TQ qualification.
- The failed probe assertion lost the outer in-memory calls list; all seven
  durable replies were recovered read-only, without rerunning models. Check
  *.invocations.json and *.model-routes.sqlite3. vllm_probe.executed.py preserves
  the actual live script; vllm_probe.py fixes future per-worker failure capture
  and was not rerun merely for evidence formatting.
- Both healthy vLLM starts were slow (~150 s). Fixed GPU utilization prevents
  treating these peak totals as a direct compression-memory comparison.
- No app build, pip install, new model download or activation occurred in the
  vLLM follow-up. Source-only fixes are not installed/native acceptance.
- Most importantly: the installed immutable build includes vLLM dependency groups
  but excludes the vLLM component. Normal startup clears the explicit maintenance
  registration. Durable activation remains open; do not assume it was solved.
- Final follow-up: 12 registration tests and 73 launch/cache tests passed. Earlier
  overlapping runs must not be added. Registration-helper docstrings changed
  after tests solely to disclose the startup limitation; behavior did not change.
- Cleanup evidence shows zero own test processes/leases/named semaphores, idle
  3090 and an untouched outside workload on the 3060. No global WSL shutdown.

## Deliverable

Save findings to:
E:\AgentRocko\2026-10-03-CLAUDE-LOCAL-ENGINES-C421-C425-AUDIT.md

Save any new audit evidence separately under:
E:\AgentRocko\artifacts\maintenance\claude-local-engines-c421-c425-review-20261003\

Give a prioritized list of reproduced defects, actionable risks, qualification
gaps and smallest recommended fixes, with exact files/lines and focused test
evidence. Distinguish new regressions, existing design constraints, test/helper
mistakes and model-quality failures. State what you did not verify. Include a
short engine-by-engine verdict: what is supported, what is proven, what remains
pending, and whether more forks are actually needed. Do not edit Codex's ledger.
