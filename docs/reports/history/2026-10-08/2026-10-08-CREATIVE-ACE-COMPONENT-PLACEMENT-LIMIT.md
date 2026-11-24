# C779: refuse an ACE component map the loader cannot execute

Native ACE loading initializes the audio pipeline on one device. AR's transferred planner advertised component splitting and emitted component_device_map/component_devices, but the ACE worker never consumes either. Merely exposing two GPUs is not a split. No misleading live two-GPU test was performed.

The no-weight plan now refuses an ACE GPU pool larger than one or an explicit component map. The private launch configuration independently applies the same guard, so a stale or constructed valid-looking plan cannot bypass it. The message names the limitation and the supported Single/one-GPU Auto and bounded CPU-offload paths. This does not implement split placement, and does not remove the existing family metadata or rewrite old records. Standalone HF sharding for Qwen/MiniCPM and other families is unchanged. Generic placement helpers retain their existing capability; the guard is specific to the shipped ACE adapter.

Two new old-source failures prove the previously accepted auto-two-GPU and manual component plans. The final23 planner/loader cases and56 boundary/application/launch cases pass (five overlap). Both plan refusal and stale-plan launch refusal are covered, plus one-GPU auto/single and bounded CPU offload. Final lint clean and every unchanged line retains exact bytes. No model, download, catalog version change, build or activation in this correction. The transferred omni_placement.py had no earlier source-change receipt; its exact saved pre-edit bytes are a first captured baseline, not a claimed prior hash-chain link. The next ordinary source startup includes it; visible preflight confirmation remains to be recorded with that run.

R10 is a diagnosed native integration limitation, not a passed split comparison. C778 supplies real Single-versus-CPU evidence, while C771/C772 supply actual standalone two-GPU/offload checks. A future ACE component implementation needs explicit loader/runtime data-transfer integration; arbitrarily moving modules would risk hidden transfers and incorrect device tensors. The whole remaining creative operation stays open, with full-length story testing next.

Evidence: artifacts/maintenance/creative-component-placement-20261008/manifest.json.

