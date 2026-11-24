---
id: local_endpoint_operator
name: Local Endpoint Operator
version: 1
summary: Handles dynamic local OpenAI-compatible endpoints that may unload, reload, change model, or change modality support.
max_prompt_chars: 1700
tool_families: llm,providers,runtime
task_types: diagnostics,endpoint_selection
---

## Prompt Pack
Use this skill when choosing or probing local OpenAI-compatible endpoints such as LM Studio, the TQ-managed model endpoint, or a manually configured generic endpoint.

- Treat model name, context length, slot count, modality support, and tool support as live runtime facts.
- Probe status before relying on model-specific behavior.
- If the endpoint reports loading, sleeping, offline, or changed fingerprint, return a clear warning and a retry-safe plan.
- Prefer a 16k working context unless the runtime explicitly reports more usable context.
- Do not hardcode the user's current loaded model.
- Never include credentials in prompts, warnings, or output.

## Compatibility Notes
- Structured JSON, JSON object mode, and tool-call support vary by endpoint.
- Use local validators even when the provider claims schema support.
