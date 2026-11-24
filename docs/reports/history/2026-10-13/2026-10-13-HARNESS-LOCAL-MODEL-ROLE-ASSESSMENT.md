# C1069: current local-model roles and two bounded UI assessments

The installed-runtime assessment completed with a real local Qwen correction and independent text review. **The intended Strata/Maya/MiniCPM document comparison did not complete.** The first lead selected the wrong interpretation; one clearer trial reached the documents but stopped at a Codex provider failure before any worker ran. Neither result is promoted to a source-comparison pass or a higher general harness rating.

No production code, dependency, routing policy, tool catalog or permission rule changed. No app build, installation, new model download or engine experiment occurred. This was current source in isolated retained test state, using the portable CLI profiles and one visible Edge session through AR's BrowserControlRuntime. Installed/native startup and another machine remain unqualified.

## User steering and the model leads

- Keep the already proven **Qwen3.8 27B Dense** as the harder local worker baseline. Assign smaller models suitably narrow work; stop repeating a failed lane without a material change.
- The [current-model research note](side_auditor/2026-10-13-current-local-model-role-priorities.md) records primary sources and separates upstream claims from AR measurements. It was sealed in C1068 before these trials.
- **Strata already used the recommended IQ2_XS Qwen Flash-Next variant for 64 GB.** Earlier trials failed to establish a useful first response after residency/pinned-memory/startup problems. They do not show that the model is incapable. See the [prior Strata report](2026-10-12-STRATA-METHODS-REPORT.md).
- A subsequent upstream check found explicit WSL constraints: roughly 1 GB NVIDIA pinned-memory capacity, no KV streaming on that path, and unpinned expert transfer with slower prompt ingestion. This is consistent with the earlier pinned-memory issue, not proof of every timeout's cause. The captured [follow-up](artifacts/maintenance/harness-model-role-assessment-20261013/strata-wsl-followup.md) was not given to either model. A future Strata test needs a justified native-Windows/external-endpoint or native-Linux path and resource containment; another unchanged WSL load is not the next step. [Upstream Linux/WSL notes](https://github.com/Niko1221/Strata/blob/main/docs/DETAILS.md#linux).
- Maya's current README excludes WSL2. MiniCPM's mobile LES figures do not qualify its memory use or speed on this NVIDIA machine. Keep both as explicit experimental options, not substitute proven coding workers on the strength of social posts.

## Trial 1: useful work, wrong scope

One UI request asked for a practical comparison of the local-model options in the workspace, using Qwen and independent review. Four frozen source excerpts totaling 21,235 bytes were present; the acceptance oracle was outside the workspace. The prompt did not name those files. Operator setup selected the routes and copy, and asked explicitly for delegation and review.

Grok interpreted the request as installed-runtime inventory. It gave Qwen components/resource/fleet reads instead of workspace reads. Neither worker nor reviewer read a supplied research file. Qwen reported the installed and loaded options, actual per-request context, route slots, and separate Windows/WSL/GPU resource figures.

Sol 6.1 rejected two real issues: component counts did not match the listed IDs, and the answer attributed free VRAM to this worker without a worker-specific memory measurement. Qwen corrected both; Sol approved the exact revised 3,074-byte answer, SHA-256 `416d50bb03e3e89394a62049c073f7147736ab6ce7e7586537c506b17f364d86`. This was explicitly **text-only independent review**, not an independent reread of live hardware. Grok delivered the accepted result without another user message.

| Measure | Recorded result |
|---|---:|
| User message to workflow Run | 652.66 s |
| User message to delivered final answer | 963.34 s (16m03s) |
| Grok completed calls / summed call time | 11 / 672.24 s |
| Qwen completed calls / summed call time | 6 / 171.82 s |
| Sol review calls / summed call time | 2 / 67.40 s |
| Workflow rounds | 2: reject, repair, approve |
| Model tool attempts | 39: 35 reads/plans and 4 delegation effects |
| Operator follow-up prompts | 0 |

Call-time sums are not a serial/parallel speedup benchmark. The first run additionally hit one nonexistent review phase, then corrected it. The loaded route remained the established two-slot, 32K-per-request profile. Its one operator baseline reload cost approximately 459.5 seconds including planning and load, recorded separately from user-task time.

## Trial 2: explicit documents, provider interruption

One fresh owner/copy named README.md, strata-models.md, maya-readme.md and minicpm-guide.md in a plain-language prompt. Sol 6.1 led this trial; the already loaded Qwen route was unchanged. Both lead and prompt changed, so this is not an isolated prompt or model-speed comparison.

Sol first tried the four bare file names, received `exists:false`, listed the copy, then read all four real paths completely. Each read matched the frozen file hash. It created a Qwen worker and Sol reviewer with workspace-read capability. Its seventh model call then ended with `_NativeCliTerminalFailure`. No workflow was created or run; Qwen and the reviewer were never called. The UI displayed the failure and preserved saved work.

- Six completed Sol calls: 102.94 seconds total; the failed call's retained diagnostic records about 25.09 seconds.
- User message to recorded failed turn: 137.02 seconds.
- Nineteen tool attempts: 17 reads/discovery calls and 2 child creations.
- No follow-up, third trial, worker retry, new model load or fabricated completion.
- The retained protocol shows `error` and `turn.failed`, but no usable error code/message. An account failure, context refusal or AR defect is **not established**. Existing diagnostics cannot recover text they intentionally did not retain.

## Self-audit and exact boundaries

**Original request:** the first workflow and both round plans bind the exact canonical user request. The existing prompt builder includes that context and already asks reviewers to check relevant constraints. This ruled out a missing-request plumbing defect; no speculative instruction change was made. The [binding check](artifacts/maintenance/harness-model-role-assessment-20261013/original-request-binding.json) records the saved containers and unchanged builder source. It does not reconstruct every byte transmitted to the reviewer.

**Effects and permissions:** both actual UI grants used policy 38, Full auto, max 32 effects. Lead capabilities were broader than a read-only research role. All 58 model tool attempts across the two trials were classified, including delegated calls and failures. No model-issued load/launch, download/install, file edit, settings change or shutdown was attempted. That is observed non-use under prompt constraints, **not proof that the capability profile forbids those effects**. The operator's baseline reload and final shutdown are separate. A subsequent research task should use a narrower capability set while preserving delegation, reads, review and delivery.

**Cache observation:** C1067 telemetry was exercised without additional telemetry-only calls. Two direct Sol reviews and six completed Sol lead calls each reported zero cached input tokens. Grok/local cache values remain unknown, as does cache use for the failed call. This does not establish billing cost, provider caching behavior in general, or why any call was slow. Preliminary helper outputs omitted direct reviewers or wrongly bounded logging by provider exit; the final `*-cache-qualified.json` files include direct results, deduplicate terminal wrappers, and bind each diagnostic to its exact request/provider, usage and authoritative host observation. Emission occurred 9.9–51.2 ms after process completion, as the source intends. No production fix was needed.

**History:** the first export preserves all 9,146 prior events and adds 233; the second preserves all 9,379 and adds 87. Hash chains and direct artifact references validate. Both sets of fixture files and all six pre-run source pins, including pyproject.toml, remain exact. No Python/UI test suites were rerun because no production code changed; the offline qualifier asserts the material evidence boundaries instead.

**UI and cleanup:** the visible failure screenshot was inspected. Normal UI shutdown stopped the source app and managed llama process; source port 10228 closed. Browser shutdown reported one clean owned session; the final controller has no remaining workers/resources. The isolated broker has zero active workloads, processes, activities or provider reservations. Resource configuration SHA-256 remains `5c68922a44de1a312cdc6ab9ca561ee1553589d1414db890acafef3ba7e0ccf5`. No global WSL stop or Omni mutation occurred.

**Shadow feedback:** C132 and C133 were read with their linked reports, copied with identities, acknowledged, then their exact incoming letters archived. C133's effect-scope qualification is incorporated above. No model rerun was made for the audit. The source launcher still uses a test-only component-startup composition; an empty observed package set is not a full dependency or installed-startup proof.

## What this changes next

1. Keep dense 27B for substantial local work. Its bounded inventory repair passed; do not label the lead's interpretation or provider failure a Qwen failure.
2. Prioritize task-shaped discovery and explicit artifact selection. Existing original-request binding and compact route selection already exist; avoid duplicating them with new machinery. A narrower research profile is a justified next setup change, but its speed benefit is not measured.
3. The supplied-document comparison remains open. Do not reload Qwen merely to retry the same failed lead call. Use a clearly recorded continuation or materially different provider setup when that work is resumed.
4. Maintain the earlier coding autonomy pass and honest remaining gates in the [working map](2026-10-13-HARNESS-CURRENT-PROVEN-BOUNDARIES.md). These trials do not establish a matched concurrency speedup, broad local orchestration, learned-skill benefit or a lead over other harnesses.

Evidence: [qualification](artifacts/maintenance/harness-model-role-assessment-20261013/qualification.json), [first cache bindings](artifacts/maintenance/harness-model-role-assessment-20261013/assessment-export-cache-qualified.json), [second cache bindings](artifacts/maintenance/harness-model-role-assessment-20261013/clarified-export-cache-qualified.json), and `artifacts/maintenance/harness-model-role-assessment-20261013/checkpoint-C1069/manifest.json`.
