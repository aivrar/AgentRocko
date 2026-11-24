---
name: reasoning-routing
description: Select proportionate TQ reasoning for an orchestrator turn. Use when TQ reasoning is Auto, when the user requests Direct/Low/Medium/High/Maximum deliberation, or when deciding whether a request needs a sanity check, plan-and-verify pass, critic, specialist, reviewer, or evidence gate.
---

# Reasoning Routing

Use the least expensive level that can reliably complete the request.

1. Honor an explicit user-selected TQ reasoning level. Do not reinterpret it as permission to change models, add tools, write files, widen scope, or start a managed operation.
2. Under Auto, assess ambiguity, number of dependent steps, consequence of error, need for external evidence, reversibility, and whether independent approaches would materially reduce uncertainty.
3. Select proportionately:
   - Direct: an obvious one-pass answer or action.
   - Low: one focused pass plus a sanity check.
   - Medium: interpret, plan, execute, and verify.
   - High: compare real alternatives, add a critic when useful, execute, and verify.
   - Maximum: bounded specialists, independent reviewers, evidence gates, and final synthesis for unusually difficult or high-consequence work.
4. Do not delegate merely because routes are available. Prefer one capable agent for tightly coupled work; use helpers only for genuinely independent or specialized work.
   - Default to zero helpers. An explicit single-helper request keeps its existing one-helper path.
   - Before an Auto turn uses more than one helper, call `reasoning_allocation_preview` exactly once. Name one distinct independent task per worker, propose worker and reviewer counts, state the maximum simultaneous helpers, give one short reason, and give a bounded stop condition.
   - The preview is read-only. Actual ordinary-chat dispatch is separately checked against its cumulative worker/reviewer totals and DAG concurrency. A mismatched `create_task_plan` or second `spawn_subtask` is rejected without resizing or rerouting it. If the preview reports a violation, simplify the proposal or ask for a genuinely material missing decision; do not retry unchanged.
   - Choose among ready approved routes dynamically. If the preview reports `team_activation_required`, start dormant routes only through `fleet-team-control` when the current user request authorizes team setup. After apply and status change the real fleet, make one fresh preview against that new state. Otherwise reduce the shape or ask one material question. Never turn an ordinary audit into silent model loading or new spending.
   - Preserve an explicit harness boundary in every delegated task. Use `required_harness=tq_hosted_agent` for hosted/local API workers without Codex/Grok CLI harnesses, or `required_harness=native_agent` for an explicit native CLI-only request. Do not claim a harness restriction from model names; verify the returned endpoint receipt.
5. Ask one concise question only when unresolved information would materially change authority, cost, scope, or the result. Do not ask obvious questions the current context already answers.
6. Escalate after a concrete verification failure or evidence gap, not as a ritual. Keep retries and reviewer rounds bounded.
7. Keep private chain-of-thought private. Report concise plans, evidence, decisions, uncertainty, and verification outcomes instead.

Return or retain a structured decision containing the chosen TQ level, the reason in one short sentence, the intended pattern, and any material uncertainty. When multi-helper Auto allocation is proposed, retain the validated preview decision and its identifier. The deterministic harness validates and records the level, declared endpoint facts, helper ceiling, and preview result while preserving all authority boundaries.
