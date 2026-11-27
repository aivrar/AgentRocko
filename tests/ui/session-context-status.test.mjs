import assert from "node:assert/strict";
import test from "node:test";
import { sessionContextRows } from "../../src/agent_rocko/ui/session-context-status.js";

test("context status separates running model, next selection and last measured call", () => {
  const rows = Object.fromEntries(sessionContextRows({schema_version:1,
    next_request:{model:"grok-4.7",reasoning_effort:"high",context:{effective_tokens:131072,source:"cli_setting",chat_history_budget:"auto",chat_earlier_tool_results:"references"}},
    active_requests:[{model:"gpt-6.1-sol"}],
    last_chat_result:{model:"other-model",prompt_tokens:100,cached_prompt_tokens:80,cache_fraction:0.8},
    last_chat_projection:{history_bytes:2048,selected_events:4,output_reserve_tokens:512,
      context_budget:{chat_earlier_tool_results:"references",tool_references:3,chat_history_budget:1,history_minimum_applied:true,history_ceiling_bytes:4096,working_target_bytes:3072,checkpoint_at_bytes:2304}}}));
  assert.match(rows["Next message model"], /grok-4.7.*high reasoning/);
  assert.equal(rows["Running request model"], "gpt-6.1-sol");
  assert.match(rows["Last chat input"], /100 tokens.*other-model/);
  assert.equal(rows["Last call cached input"], "80 (80.0%)");
  assert.equal(rows["Model maximum"], "Not independently confirmed");
  assert.equal(rows["Next history budget"], "auto");
  assert.equal(rows["Next earlier tool results"], "references");
  assert.equal(rows["Last earlier tool results"], "references · 3 references");
  assert.match(rows["Last history budget"], /raised to fit required turn input/);
  assert.equal(rows["Last history target"], "3,072 bytes");
  assert.equal(rows["Last byte checkpoint threshold"], "2,304 bytes");
  assert.match(rows["Last history allowance"], /4,096 bytes/);
});

test("unknown cache facts and default model identities are not invented", () => {
  const rows = Object.fromEntries(sessionContextRows({schema_version:1,
    next_request:{model:"configured-default",context:{}},last_chat_result:{},active_requests:[]}));
  assert.equal(rows["Last call cached input"], "Not reported");
  assert.match(rows["Next message model"], /exact model not reported/);
  assert.equal(rows["Running request model"], "None");
});

test("an older server without session health stays compatible", () => {
  assert.deepEqual(sessionContextRows(undefined), []);
});
