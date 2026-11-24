# Managed tqLLM/Magnitude and object tool inputs

Completed source slice, 2026-10-17 UTC. Final outcomes and cleanup are recorded below. No AR application or distro image was built, installed or activated for this slice.

## What changed

- tqLLM and Magnitude are optional component packs and fleet presets. Both use AR's existing install transactions, reviewed model bindings, resource admission, private endpoints, invocation leases and release paths. The normal UI and the existing application services expose the same setup. No new installer, scheduler or tool language was added.
- Current discovery 72 generic application tools accept a `payload` object. AR serializes it into the existing service request; the model no longer has to encode a JSON document inside a JSON string. Existing narrow typed actions remain typed. Older discovery 1â€“71 definitions are preserved.
- Request size/depth/item limits, action checks, principal scopes, read/effect separation, exact approvals and durable replay remain authoritative. Mixed old/new envelopes are refused. Invalid JSON is not guessed, stripped or silently repaired. This reduces a source of formatting errors; it cannot make every model call valid.
- Fleet/UI reporting distinguishes shared allocated context from the per-request budget. Magnitude's actual allocation is read back and checked against its selected device, reservation and requested budget. tqLLM is not given a fabricated context readback.
- The native tqLLM Chat/SSE server reused `call_0` across successive tool responses. AR correctly refused it. A small pinned downstream patch uses the upstream unique-ID helper in both output paths; AR's duplicate-ID check is unchanged.

## What was proven through the visible UI

The source app used isolated temporary state and real installed dependencies. Its test-only startup composition is saved in `source_ui.py` / `source_ui_ar2.py`; this is not qualification of the installed/native application or a clean machine.

| Engine | Managed path and exact scope |
| --- | --- |
| tqLLM 1.0.0.ar2 | Fresh normal install; reviewed Qwen3.8-27B Q4_K_M with the retained TQ DFlash2 draft and vocabulary; two configured slots in a shared 32,768 context / 16,384 per request; real native tool calls; normal Playground returned READY; normal release. The slots were not benchmarked concurrently. |
| Magnitude 0.2.9.ar1 | Fresh normal install; same retained target GGUF; real runtime allocation reported 262,144 context while AR enforced 16,384 per request; real native tool calls; normal Playground returned READY; normal release. Full allocated-context or general concurrency quality was not tested. |

Both installations were on demand. No model download was needed. The current bundled pack inputs total about 8.3 MiB plus optional remote native dependencies (approximately 910 MiB tqLLM and 334 MiB Magnitude); no weights or unselected large runtime were added to the base image. Exact sizes/hashes are in the locks and `final-source-integrity.json`.

The private SSD/toolchain volume was detached during the final tqLLM install/load/tool/Playground/release qualification. No toolchain path or private build library is required by that portable payload.

The first isolated state safely refused an ar1â†’ar2 catalog-target update. Fresh current-catalog installation then qualified ar2. This does **not** prove in-place optional-pack upgrading; MET-C01 remains an explicit separate limitation. No catalog-transition fence was bypassed.

## Finite tool-calling comparison

The frozen pair fixture uses the real AR turn runner, model adapter and mediated executor with one inert read-only service. Its request contains quotation marks, a newline, Unicode, nested arrays and a boolean. Success requires exact canonical JSON input, one actual dispatch and the correct final numeric answer within 100 seconds, 768 reply tokens and at most 3 provider calls. Boolean/integer equivalence cannot produce a false pass.

Existing engines use retained launchers/models, owned containment and real host/GPU pressure checks. Endpoint comparisons do not test fleet inference admission; the two normal UI Playground proofs cover that path separately. Order is fixed old71 then new72, so no controlled speedup claim is made. These are narrow tool-envelope tests, not autonomous coding/reviewer campaigns or a ranking of different models.

The tqLLM sequential V3 regression independently requires three real responses shaped 1 call, 1 call, 0 calls, distinct IDs, exact sequential requests and final 32. Both ordinary Chat and SSE passed. The SSE path records parsed stream events. A 4,000-ID concurrent helper check adds no model calls and makes no cross-process uniqueness claim.

Earlier failed/partial attempts are retained. The first V1 fixture's boolean comparison and observation call-count issue are corrected explicitly in `first-live-count-and-type-correction.json`; the later V2 canonical check is authoritative. Scripted setup dry runs are not model calls.

## Source checks and self-audit

- `final-source-integrity.json` records 31 source/test/config files: 21 existing changes and 10 new files, including both new locks and all four new test modules. It also records the 10 current bundled assets. New locks' intermediate saved copies are not misrepresented as pre-task originals.
- Functional test cohorts: 210 Python passes/ 1 skip for backend integration; 44 focused passes; 14 probe diagnostic passes; 31 API example passes; 93 model-UI passes; 29 component-UI passes. Later UI readback changes have 4 focused passing cases. These overlap and must not be summed as one unique suite.
- The final functional source was checked before the mechanical restoration of 57 unchanged line endings across 6 files. `unchanged-line-ending-restoration.json` proves logical-line equality; the final inventory confirms zero unchanged-line ending differences. No redundant full suite was rerun for that mechanical restoration.
- Focused Ruff checks pass. The earlier lint failure and its resolution remain in separate logs.
- The shadow auditor independently compared 142 registered historical fixtures containing 20,298 tool records, with no change for discovery 1â€“71; the fixture includes 63 projected published capabilities and both coordination modes. This is an explicit fixture proof, not a claim about every installed saved run.
- New discovery 72 projects 106 generic definitions and preserves 52 narrow definitions per coordination mode. API example/contract checks passed. Native CLI adapters and provider transport code were not changed.
- Final source review checked archive traversal/link/duplicate/bounds, exact locked members, resource/readback checks, ownership/cleanup and request normalization through existing validators. No speculative JSON repair, new permission, background updater or global resource-policy change was introduced.

## Resource and startup limitations

Some first attempts never launched because Windows headroom was insufficient. The stock CUDA fixture also initially reserved 16 GiB for a 17.77 GB GGUF; its corrected follow-up restores the retained 24 GiB reservation. These setup/resource outcomes are not model tool-format failures.

Fresh follow-ups are limited to original rows that never started a model case. Passed profiles and the completed CPU case are excluded. The fixture observer serializes its monitor and admission samples through a bounded slot, always takes a fresh sample and fails closed on counter errors. No production guard is weakened, no healthy sample is recycled, and no global cache drop or WSL shutdown is used.

The original vLLM throughput run reached its 480 second startup observation bound without a model request. Its complete 31,605 byte log is retained as `vllm-throughput-first-startup.log` (SHA256 1a5e1f72cbddc3d153a1bf66dcfecb8e78ef6dccd8405a78db413fc088fd0f3b). Core initialization completed; cancellation occurred in multimodal renderer/tokenizer setup. That location does not prove a deadlock. The single fresh text-only follow-up uses already-supported image/video 0 limits, the same model and startup bound; no timeout escalation or developer-toolchain change is inferred from this log.

Rotor, llamAmpere, BeeLlama and HyperQwen are absent on this machine; the expert-cache entry is a proposal. Their options remain explicit but they have no live pass in this slice. XeStrata is outside this matrix. CPU and unavailable/failed combinations must not be presented as successful merely because the new interface is implemented.

## Reproduction and reference

- Task acceptance: `2026-10-17-MANAGED-ENGINES-AND-TYPED-TOOLS-PLAN.md` at the workspace root.
- Source/asset identity: `final-source-integrity.json`, `final-source/`, `originals/`.
- New managed proof: `magnitude-managed-qualification.json`, `magnitude-managed-tool-matrix.json`, `magnitude-ui-inference-recovery.json`, `tq-ar2-qualification-summary.json`, `tqllm-fixed-managed-tool-matrix.json`, `tqllm-fixed-sequential-tool-matrix.json`, normal release receipts and `visible-browser-2/`.
- Native patch/provenance: `tqllm-chat-tool-id.patch`, `tq-id-build-inputs.json`, `tq-id-build-result.json`, `tq-id-helper-qualification.json`, `tq-id-portable-payload.json`, the pinned component locks and their notices/SBOMs.
- Existing engine origins/configuration: `engine-matrix-preflight.json`, `matrix-execution-freeze-v2.json`, `recovery-execution-freeze.json`, per-row configuration/result/tool-matrix files.
- Independent review: `shadow_auditor/2026-10-17_managed_engines_typed_tools_watch/MAIN_CODER_AUDIT_STATUS.md` and its linked reports; read incoming mail is archived under the task's dated mailbox archive.

## Closure

The two source objectives and the finite comparison are complete. They do not establish universal model quality or an installed-image qualification.

| Available profile | Old string envelope | New object envelope | Measured outcome |
| --- | --- | --- | --- |
| tqLLM ar2 / Qwen3.8-27B | Failed exact request | Passed | Both separate sequential Chat and SSE checks also passed after the native ID fix. |
| Magnitude / Qwen3.8-27B | Passed | Passed | Normal managed UI installation, inference and release proven. |
| Stock llama.cpp CPU / Qwen2.5-3B | Failed | Partial | New request dispatched exactly; final answer reached the fixed 100-second deadline. |
| Stock llama.cpp CUDA / Qwen3.8-27B | Passed | Passed | Corrected retained 24 GiB reservation; prior fixture sizing error retained. |
| Stock-next / Qwen3.8-27B | Passed | Passed | No tool-format regression observed. |
| Buun / Qwen3.8-27B | Passed | Passed | No tool-format regression observed. |
| Prism / Ternary Bonsai 27B | Passed | Passed | No tool-format regression observed. |
| IK / Qwen3-30B-A3B | Not run | Not run | Real Windows headroom below the retained 24 GiB reservation; tool behavior unqualified. |
| NInfer / Qwen3.8-27B | Passed | Passed | Fresh guarded startup 310.151 seconds; clean release. |
| ExLlamaV3 / Qwen3.8-27B | Failed reply budget | Passed | Exact request and final answer passed with the simpler envelope. |
| Isolated vLLM / Ornith 9B AWQ | Passed | Passed | Fresh guarded startup 418.105 seconds; clean release. |
| Base vLLM throughput / Ornith 9B AWQ | Not run | Not run | Initial startup timeout retained; text-only follow-up RAM-refused before launch. |
| SGLang / Ornith 9B AWQ | Not run | Not run | Follow-up RAM-refused before launch; tool behavior unqualified. |
| Strata / Qwen3.8 Flash-Next IQ2_XS | Passed | Passed | Fresh startup 174.081 seconds. Earlier resource refusal was not a Strata/tool failure. |

All 19 configured presets are accounted for: the 14 available profiles above, plus five absent/proposed entries already identified. Eleven unique available profiles reached real tool comparisons; ten completed the new-object task, while the CPU profile dispatched correctly but did not finish its final answer in time. These one-case observations are not a statistical quality score or a general speed comparison.

`final-engine-matrix.json` reconciles 58 fixture provider attempts / 57 returned records over 27 retained cases: original 42/41 plus fresh follow-ups 16/16. The missing returned record is the timed-out CPU call. The two successful managed UI Playground requests are separate. Magnitude's saved UI recovery was a replay, not another model request. No global native HTTP-call total is inferred.

All 19 fixture controllers finished with all four broker counts zero and no tracked processes. Both managed generations were normally released, the source UI normally shut down, both governed browser sessions closed, and all owned endpoint/UI ports were closed. Final GPU observation: 3090 at 6 MiB / 0% busy; the 3060 desktop remained untouched.

Small source-state receipts and 11 native logs were retained. About 11.1 GiB (11,917,729,864 logical bytes) of exact task-owned, inactive UI payload/cache copies were retired after metadata snapshots and mount/process checks. Immutable artifact stores remain in place; user models, accounts and normal installations were not removed. This is not a claim that the VHD file shrank. Nine unreferenced task-created packaging drafts were retained in `retired-pack-assets/`, outside current product assets.

Both task-attached model volumes were normally detached. AR's model-root helper unbound its roots; exclusive Windows opens of both VHD files succeeded. There was no global WSL shutdown, foreign process termination, global cache drop or app/distro image build.

Remaining limits: MET-C01 in-place catalog adoption, the three resource/startup-unqualified profiles, CPU final-answer completion at this fixture budget, the five absent/proposed options, and installed/native/other-hardware/full-agent-campaign qualification. None was relabelled as passing. There are no further model retries pending in this slice.

Final proof files: `final-engine-matrix.json`, `final-source-integrity.json`, `final-asset-snapshots.json`, `final-source-stability-check.json`, `final-owned-cleanup.json`, `owned-ui-payload-retirement.json`, `volume-detach-final.json`, and `evidence-manifest.json`. Receipt: C1223.

Ledger reconciliation: C1222 records the already-sealed earlier managed Strata integration, which had not yet received its own receipt. C1223 records this slice. The 21 existing-file baselines now trace through 9 direct prior identities and 12 Strata-stage identities, without rewriting older receipts or rerunning their tests. See `baseline-ledger-reconciliation.json`.
