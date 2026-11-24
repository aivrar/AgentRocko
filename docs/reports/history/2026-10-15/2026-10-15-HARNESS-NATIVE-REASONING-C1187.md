# C1187: native effort is distinct from a thinking-token budget

The installed qualified stock-next runtime supports a native reasoning-effort setting that AR does not yet expose. The exact bound Qwen3.8-27B GGUF template accepts low, medium and xhigh; its template default is xhigh. C1184 explicitly tested reasoning on and a1024-token hard budget, not an explicit native effort level. Do not call those the same control or infer a causal speed/quality improvement from that task.

## Direct evidence

- The already installed binary was called once with --help and CUDA_VISIBLE_DEVICES empty, with a30-second timeout. It finished in1.096seconds; no model or GPU workload was loaded. runtime-help.json records its exact path/hash and complete help.
- Help offers --reasoning-effort independently from --reasoning and --reasoning-budget. The pinned d81235049 argument parser places the effort string in default template kwargs; default removes it. It does not translate effort to a numeric budget.
- A bounded GGUF metadata reader read the10,943,670-byte prefix only, not model tensors. It extracted the8,952-byte actual template from the exact C1184 binding path. SHA-256 c3cf9e34abf4f9e36c2d72165aa9c132d3e2a725b6c2586aaa3a8af9d7a81041. The template checks low/medium/xhigh and rejects other effort names while thinking is enabled. Xhigh/low introduce different template instructions; medium is also explicitly supported. This is model-native behavior, not a prompt invented by AR.
- AR's LlamaCppEngineOptions, launch compiler and UI currently expose mode/budget only. No explicit local native effort was configured in C1184's saved profile or wires. Its filtered process evidence did not capture all inherited engine environment settings, so this report does not retrofit an observed effective effort onto that run.

Primary references: https://huggingface.co/Qwen/Qwen3.8-27B and the pinned upstream common/arg.cpp, common/chat.cpp, tools/server/server-context.cpp URLs in primary-sources.json. The official card warns that lower effort can increase retries and total agent latency. Community speed anecdotes were not used as evidence.

## Smallest justified follow-through

Add an optional explicit reasoning_effort to the verified stock-next launch contract and its UI. Omit it by default to preserve saved configuration identities and engine behavior; keep mode, budget and effort separate. Refuse unsupported runtimes and contradictory disabled-thinking settings rather than guessing an equivalent knob. Do not silently apply Qwen-specific defaults to other models. Model templates have their own accepted levels, so show that limitation and qualify the intended medium choice with the actual runtime before a fresh task. Do not increase context/reply limits or introduce a blanket lower-effort rule.

This is a capability/exposure finding, not proof that hidden effort caused all earlier failures. The successful C1184 utility stays accepted; earlier failures remain failures. No production edit, app build, model load, UI launch or test suite occurred in this audit. Only bounded metadata, public upstream source and one help process were read.
