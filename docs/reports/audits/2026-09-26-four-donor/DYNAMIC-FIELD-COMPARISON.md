# Final dynamic-field source comparison

[Scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) · [Findings](COMPARISON-FINDINGS.md)

This resolves FIELD-TQ, FIELD-OMNI and FIELD-VME from the first comparison checkpoint. A control identified as absent is an implementation gap, not an unexamined comparison. No installed UI or live model acceptance is claimed.

## TQ profiles, settings and memory

[Individual records](tq-dynamic-field-comparison.json) retain all 36 profile input IDs, bounds/options and exact populated-value expressions. There is no equivalent AR profile editor. Current AR profile routing and preserved configuration do not close the missing user editor (B03-01). Max concurrency/total budget are visible only for orchestrator profiles; name becomes read-only for existing profiles. The advanced JSON editor covers validated extra configuration rather than an unknowable separate set of widgets.

Research learning/critic controls remain deferred. Donor bypassPermissions and mutable quality environment switches are replaced by AR's scoped mediated policy, not copied. The five browser-local preferences, server-defined switch template, four actual AR general Settings keys, and knowledge category/confidence/date controls are recorded separately. Scoped memory is retained; unsupported knowledge metadata editing remains a named gap.

## Omni chat, Testing and runtime controls

[Individual records](omni-dynamic-field-comparison.json) trace three numeric fields plus twelve model/session/media/lifecycle controls. Effective temperature/top-p/max tokens remain **0.7/0.9/512**, even though AR leaves the inputs blank: the worker's InferRequest supplies them before dispatch. An AnyGPT helper's isolated256 fallback is not the effective API default. AR's broader numeric bounds and schema-widget granularity remain explicit.

Model/variant/device choices come from the owned inventory; precision is auto/fp16/bf16/fp32. Chat media availability follows the donor's actual capability map; unsupported video is not a working feature to port. Direct chat/Testing have no additional nested model-specific form beyond these controls. MOSS's nested speech/SFX parameters and ACE/AudioLab schemas remain in their existing exact matrices. Shared sessions and system policy do not make the one-shot creator a full multi-turn model chat.

## Video animation and provider controls

[35 beat target records and 50 keyframe target records](vme-dynamic-target-comparison.json) enumerate the donor's actual filtered effect list plus 13 transform, five text and two background properties. This excludes accidental promotion of all beat targets to effect-keyframe controls. Bounds/defaults, AR initial/final curve values, separate inspector groups and missing free-form editors are recorded per property. 34 beat default/bound records match; RGB jitter differs as D26-C32.

Standalone clip opacity and the 13 motion/five text free-form editors are missing (D26-C31). Four other donor UI aliases have no continuous effect-keyframe renderer consumer: bridge_tools.py uses type.strength and the explicit rate/offset/angle/zoom/glow-intensity curves. Their beat-reactor paths work separately. Do not add new animation code merely to copy those inactive keyframe labels. AR's background/effect point editors retain 1–64 points, linear/hold/ease_in/ease_out/ease_in_out choices, per-effect identity, clip-length bounds and explicit active-color-key incompatibility feedback. Static transforms and effect parameters were already compared and are not reopened.

[Provider field records](vme-provider-field-comparison.json) cover all18 non-schema default-profile fields plus four project/global policy groups. Donor identifier/URL/model limits, timeout5–900 seconds, concurrency1–16 and provider choices are preserved as comparison evidence. AR uses shared endpoint credentials, local-address grants, portable CLI runtimes and capsule/workflow authority. Useful absent session/structured-output/parameter controls remain B03-01/B03-09; arbitrary paths, binaries, headers and bypass permissions are not blindly copied. Project-bound creative production remains B03-06.

## Completion boundary

The source comparison now has a disposition for each previously named unresolved group. Confirmed implementation gaps remain open under their existing owners. User decisions, runtime/model qualification and delivery are separate; source comparison completion does not certify a working installed app, every provider response, or absence of future bugs.
