"use strict";

const count = value => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString() : "Unknown";
const model = value => !value || value === "configured-default" ? "Account default · exact model not reported" : value;

export function sessionContextRows(status) {
  if (!status || status.schema_version !== 1) return [];
  const next = status.next_request || {}, budget = next.context || {};
  const last = status.last_chat_result, projection = status.last_chat_projection;
  const history = projection?.context_budget;
  const budgetLabel = value => typeof value === "number" ? `${count(value)} ${value === 1 ? "token" : "tokens"}` : value;
  const active = status.active_requests || [];
  const cache = last?.cached_prompt_tokens;
  const cacheLabel = Number.isSafeInteger(cache)
    ? `${count(cache)}${typeof last.cache_fraction === "number" ? ` (${(last.cache_fraction * 100).toFixed(1)}%)` : ""}`
    : "Not reported";
  return [
    ["Next message model", model(next.model) + (next.reasoning_effort ? ` · ${next.reasoning_effort} reasoning` : "")],
    ["Running request model", active.length ? active.map(row => model(row.model)).join(", ") : "None"],
    ["Context limit", `${count(budget.effective_tokens)} tokens · ${String(budget.source || "connection setting").replaceAll("_", " ")}`],
    ["Model maximum", budget.model_maximum_tokens == null ? "Not independently confirmed" : `${count(budget.model_maximum_tokens)} tokens`],
    ["Last chat input", last ? `${count(last.prompt_tokens)} tokens · ${model(last.model)}` : "No chat measurement yet"],
    ["Last call cached input", last ? cacheLabel : "No chat measurement yet"],
    ...(budget.chat_history_budget == null ? [] : [["Next history budget", budgetLabel(budget.chat_history_budget)]]),
    ...(history?.chat_history_budget == null ? [] : [["Last history budget", budgetLabel(history.chat_history_budget) + (history.history_minimum_applied ? " · raised to fit required turn input" : "")]]),
    ...(budget.chat_earlier_tool_results == null ? [] : [["Next earlier tool results", budget.chat_earlier_tool_results]]),
    ...(history?.chat_earlier_tool_results == null ? [] : [["Last earlier tool results",
      `${history.chat_earlier_tool_results} · ${count(history.tool_references)} references`]]),
    ...(history?.working_target_bytes == null ? [] : [["Last history target", `${count(history.working_target_bytes)} bytes`]]),
    ...(history?.checkpoint_at_bytes == null ? [] : [["Last byte checkpoint threshold", `${count(history.checkpoint_at_bytes)} bytes`]]),
    ["Last history selection", projection ? `${count(projection.history_bytes)} bytes · ${count(projection.selected_events)} events` : "Not measured yet"],
    ["Last history allowance", projection?.context_budget?.history_ceiling_bytes == null ? "Not measured yet" : `${count(projection.context_budget.history_ceiling_bytes)} bytes · fits the selected model and recent input`],
    ["Last answer reserve", projection ? `${count(projection.output_reserve_tokens)} tokens` : "Not measured yet"],
    ["Earlier context", status.last_checkpoint ? "Checkpoint saved · full archive remains searchable" : "Saved messages remain searchable"],
    ["Provider session", "Fresh call using current AR context"],
  ];
}
