# LM Studio public SDK controls plan

Use official @lmstudio/sdk 2.1.0 public APIs for model management, retaining Python SDK1.5.0 public prompt formatting/token counting and HTTP inference. Python1.5 is latest stable; beta1.6 lacks the fields. No private channels or custom SDK fork.

1. Bundle a small locked, licensed JavaScript SDK payload and its exact dependency inventory; use the already packaged pinned Node runtime. Management children have bounded input/output/heap/deadlines, parent-EOF shutdown and explicit owned cleanup. No runtime npm/install or shell execution.
2. Expose public model-load settings through shared validated UI/model boundary. Confirm requested context and parallel capacity from actual readback; legacy records stay one-slot. Allow concurrency only up to confirmed/requested bounded capacity; preserve per-request context. Exercise validation, rejected/uncertain loads, per-instance permits, resource admission, UI fields and older behavior.
3. Visible AR source UI: load existing Qwen27B with two sequences, physical/evaluation batch and unified KV setting; confirm SDK/native per-slot context; run two real AR tool tasks through the owned executor; unload only test ownership and save evidence/self-audit. No app build/model download. Do not expand into every other LM Studio feature such as plugins or repository management.

Primary files: lm_studio.py, new LM Studio public SDK helper/driver and pinned SDK bundle, lm_studio_lifecycle.py, cli.py, UI lm-studio-workspace.js/model-workspaces.js, relevant targeted tests and packaging package-data.
