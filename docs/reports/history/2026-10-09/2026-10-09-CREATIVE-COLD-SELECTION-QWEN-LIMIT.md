# Cold checkpoint selection and Qwen3 generation limits: C854

Cold admission now selects the actual canonical/config-explicit checkpoint using the pinned Transformers 5.15.1 resolver order. A small unrelated or nested safetensors file cannot hide a large canonical bin. The selected index must provide every referenced shard, and its weight mapping is included in the revalidation identity. Unrelated indexes/weights do not influence the result. Explicit root filenames are supported; unsupported nested/path layouts refuse clearly before loading. No tensors are read or deserialized by this planner, and metadata identity is not a substitute for full content hashing.

Qwen3 plain and streaming calls now forward thinker_max_new_tokens, matching its composite wrapper's separate limit. Other families retain their existing arguments; cancellation and EOS remain unchanged. Before-source probes demonstrate the tiny auxiliary file wrongly replacing the bin estimate and the lost requested token limit in both Qwen3 modes.

52 distinct targeted cases pass on final covered code: cold admission17, loader selection13, Qwen inference12, family content10. Initial combined execution was51pass/1fixturefailure. Its constructor fixture hit publication validation before the intended estimator; repaired same-size invalid config now tests constructor cleanup correctly. All17 cases in that edited file were rerun; the other unchanged passing modules were not rerun. The auxiliary filename was changed from Windows-reserved aux to extra after the old-source probe exposed the fixture problem; all13 selection cases were rerun. Ruff and exact unchanged-line bytes pass. These are source tests, not native four-family qualification.

Shadow180509 and181045 plus both full linked reports were read and incoming mail archived unchanged. The custom-base finding is disputed: OmniWorkerLaunchConfiguration already refuses custom bases outside ace_step/audio_lab, and the asset registry offers no model registration for the four C851 engines. Thus it cannot reach this estimator through the supported path; no unsupported feature was added. Shadow has been asked to demonstrate a reachable counterexample or retract. CL106 placement-aware cold RAM and CL105 server-side pack cancellation remain open, as does actual host recovery. Prior unsupported low-RAM proposals remain unimplemented.

AnyGPT remains the original UI installation. No duplicate install, model call, application build or activation was done for this receipt. Whole creative R01-R26 operation remains OPEN.

Evidence: artifacts/maintenance/creative-cold-loader-selection-20261009/manifest.json.

