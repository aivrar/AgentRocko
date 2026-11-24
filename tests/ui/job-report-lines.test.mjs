// Source323a (baby step 5, the bounded pass: fix A5 on the page, and Part B).
// TRIAL23D: the person pressed Cancel, AR's notice said so in one right line, and Rocko's own words to the person
// said something else (an older notice's facts). The right line was only inside a folded card, as raw JSON.
// Now the host shows AR's own lines itself: on the workflow's page, and on the Chat page in an open card under the
// folded result and above Rocko's answer, from the notice of that workflow alone. Rocko's answer is not changed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";
import { jobReportLines, replyModelParts, teamResultStopLines } from "../../src/agent_rocko/ui/saved-chat-activity.js";

const STOP = "The worker job on claude-sdk for step edit stopped: the person pressed Stop. Kept: nothing to keep (it had changed no file).";
const OLDER = "The worker job on grok for step edit stopped: AR restarted while it was running. Kept: its changes so far are kept as a patch (2 files changed).";
const UNAVAILABLE = "AR's job report for this workflow is not available: AR could not save or read it. Whether a job of it was stopped, and what was kept, is in each job's own record, not here.";
const NO_END = "One own-tools job of this workflow had not recorded its end when this was written. What it kept is in that job's own record, not in this list. Step: edit.";
const UNREAD = "AR could not read the job record of step review, so this report is not complete: a stopped job of that step, and what it kept, is not in this list.";
const RESTART = "AR restarted at 2026-11-11 10:29 UTC while step wa (a worker) was running. Its result is unknown, so the workflow stopped here. This is not a failure of the work.";
const GONE = "The worker step wa did not start: its route model-route:worker is gone (not connected now), and no other route is connected that this step may use, so the workflow stopped. Nothing was sent to a model.";
const ROCKO = "Workflow vme-hash-rate-5 did not finish. Claude's edit was stopped because AR restarted while it was running. The host says the changes so far were kept as a patch of 2 files.";
const report = (more = {}) => ({ schema_version: 1, note: "AR's own record of this workflow", stop_count: 1,
  stops: [{ workload_id: "edit", role: "worker", provider: "claude-sdk", code: "cancelled", reason: "the person pressed Stop",
    kept: "nothing to keep (it had changed no file)", line: STOP }], ...more });

test("the lines are AR's own, in the report's order, and a moved limit alone is no stop", () => {
  assert.deepEqual(jobReportLines(report()), [STOP]);
  assert.deepEqual(jobReportLines(report({ restart: { line: RESTART }, no_end: { count: 1, line: NO_END },
    unread: { count: 1, line: UNREAD }, limit: { moves: 1, line: "A running job moved this workflow's time limit 1 time." } })),
    [RESTART, STOP, NO_END, UNREAD]);
  assert.deepEqual(jobReportLines({ schema_version: 1, unavailable: { line: UNAVAILABLE } }), [UNAVAILABLE]);
  // Source330a (decision 4): a step whose route was gone, with no other route connected, is said in its own line.
  assert.deepEqual(jobReportLines({ schema_version: 1, stop_count: 0, stops: [], route_gone: { line: GONE } }), [GONE]);
  assert.deepEqual(jobReportLines(report({ route_gone: { line: GONE }, restart: { line: RESTART } })),
    [RESTART, GONE, STOP]);
  assert.deepEqual(jobReportLines({ schema_version: 1, stop_count: 0, stops: [],
    limit: { moves: 2, line: "A running job moved this workflow's time limit 2 times." } }), []);
  // Stops the report had no room for are counted, never dropped without a word.
  assert.deepEqual(jobReportLines(report({ stop_count: 3 })),
    [STOP, "2 earlier stopped jobs are in AR's record of this workflow and not listed here."]);
  assert.deepEqual(jobReportLines(report({ stop_count: 2 })).at(-1),
    "1 earlier stopped job is in AR's record of this workflow and not listed here.");
});

test("anything that is not a saved report gives no line, and a line is text of a bounded length", () => {
  for (const value of [undefined, null, "report", 7, [], [report()], {}, { schema_version: 2, stops: report().stops },
    { schema_version: 1 }, { schema_version: 1, stops: "x" }, { schema_version: 1, stops: [null, 3, {}, { line: 5 }, { line: "  " }] },
    { schema_version: 1, unavailable: "x", restart: [], no_end: null, unread: 4, route_gone: { line: 9 } }]) {
    assert.deepEqual(jobReportLines(value), [], JSON.stringify(value));
  }
  const long = jobReportLines({ schema_version: 1, stops: [{ line: "  " + "x".repeat(5000) }] });
  assert.equal(long.length, 1);
  assert.equal(long[0].length, 1000);
});

const notice = (workflowId, more = {}) => JSON.stringify({ schema_version: 1, origin: "workflow.completion",
  instruction_authority: false, completion: { workflow_id: workflowId, status: "cancelled", reason: "user_cancelled" }, ...more });

test("the Chat page's lines come from the notice AR wrote for exactly that workflow", () => {
  assert.deepEqual(teamResultStopLines(notice("flow-a", { job_report: report() }), "flow-a"), [STOP]);
  assert.deepEqual(teamResultStopLines(notice("flow-a", { job_report: { schema_version: 1, unavailable: { line: UNAVAILABLE } } }), "flow-a"), [UNAVAILABLE]);
  assert.deepEqual(teamResultStopLines(notice("flow-a", { job_report: { schema_version: 1, route_gone: { line: GONE } } }), "flow-a"), [GONE]);
  // No report, another workflow's notice, another kind of notice, or no notice at all: nothing is shown.
  assert.deepEqual(teamResultStopLines(notice("flow-a"), "flow-a"), []);
  assert.deepEqual(teamResultStopLines(notice("flow-b", { job_report: report() }), "flow-a"), []);
  assert.deepEqual(teamResultStopLines(JSON.stringify({ origin: "model.backup", completion: { workflow_id: "flow-a" }, job_report: report() }), "flow-a"), []);
  for (const content of ["", "not json", "null", "[]", "7", undefined, STOP, JSON.stringify({ job_report: report() })]) {
    assert.deepEqual(teamResultStopLines(content, "flow-a"), [], String(content));
  }
  assert.deepEqual(teamResultStopLines(notice("flow-a", { job_report: report() }), undefined), []);
});

// --- The Chat page itself: the saved conversation, read by the page's own client and drawn by its own function ----------

function transcript(turns) {
  return { schema_version: 1, capsule_id: "rocko", session_id: "chat-one", stream_sequence: turns.length * 5,
    stream_head_sha256: "a".repeat(64), has_older: false, older_before_sequence: null, has_newer: false,
    newer_after_sequence: null, turns };
}
function resultTurn(index, workflowId, content, answer) {
  const first = index * 5 + 1;
  return { request_id: `workflow-completion-${index}`, first_sequence: first, last_sequence: first + 4, submitted_at_ns: first,
    status: "completed", user: null, assistant: { sequence: first + 3, occurred_at_ns: first + 3, content: answer },
    result: { observed_model: "test", finish_reason: "stop", usage: null, latency_ms: 1, time_to_first_token_ms: null,
      response_sha256: "b".repeat(64) }, pause: null, failure: null,
    notification: { sequence: first, occurred_at_ns: first, content, workflow_id: workflowId, status: "cancelled",
      source: { stream_id: "workflow-completion-stream", event_id: `completion-${index}`, event_hash: "c".repeat(64) } } };
}
async function loaded(turns) {
  const client = new ConversationClient({ applicationClient: { invoke: async () => transcript(turns),
    stream: async () => { throw new Error("unexpected model call"); } },
    orchestratorClient: { resolveCapsule: async () => ({ capsuleId: "rocko", sessionId: "chat-one",
      capsuleKind: "master_orchestrator", status: "active", revision: 1, name: "Rocko", projectIds: [] }) } });
  try {
    return (client.state(await client.open("rocko"))).turns;
  } finally {
    client.disposeAll();
  }
}
function drawn(turn) {
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const start = source.indexOf("function conversationTurn(");
  const end = source.indexOf("\nfunction sameConversationTurns(", start);
  assert.ok(start > 0 && end > start);
  const element = (tag, className, textContent) => ({ tag, className, textContent, children: [], dataset: {},
    append(...children) { this.children.push(...children); }, addEventListener() {} });
  const context = vm.createContext({ element, humanizeToken: (value) => value, replyModelParts,
    conversationMessage: (role, content) => element("div", "message-" + role, content),
    requestFailureTitle: () => "", requestFailureExplanation: () => "", renderChatArtifactActions: () => null });
  vm.runInContext(source.slice(start, end), context);
  return context.conversationTurn(turn);
}
const words = (node) => node.children.map((child) => child.textContent);

test("TRIAL23D on the page: the card shows AR's own line open, above Rocko's answer, and leaves that answer as it is", async () => {
  // The same chat holds the older restart trial's notice; this turn's notice is the Cancel's.
  const turns = [resultTurn(0, "vme-code-blocks-restart", notice("vme-code-blocks-restart", { job_report: report({ stops: [{ line: OLDER }] }) }), "An older answer."),
    resultTurn(1, "vme-hash-rate-5", notice("vme-hash-rate-5", { job_report: report() }), ROCKO)];
  const [older, newest] = await loaded(turns);
  assert.deepEqual([...older.notification.stopLines], [OLDER]);
  assert.deepEqual([...newest.notification.stopLines], [STOP]);
  assert.ok(Object.isFrozen(newest.notification.stopLines));
  const page = drawn(newest);
  const [folded, said, answer] = page.children;
  assert.equal(folded.tag, "details", "the result notice itself stays folded, as before");
  assert.equal(folded.children[0].textContent, "Team result: cancelled");
  assert.equal(said.tag, "section", "AR's own lines are outside the fold");
  assert.equal(said.dataset.jobStops, "vme-hash-rate-5");
  assert.deepEqual(words(said), ["From AR's own record of this workflow", STOP]);
  assert.equal(answer.className, "message-assistant");
  assert.equal(answer.textContent, ROCKO, "Rocko's answer is shown as Rocko gave it");
  assert.equal(page.children.length, 3);
  // After a reload the page reads the saved conversation again and shows the same.
  const [, again] = await loaded(turns);
  assert.deepEqual(words(drawn(again).children[1]), ["From AR's own record of this workflow", STOP]);
});

test("the line that the job report is not available shows in the same place, and a result with no stop gets no card", async () => {
  const [missing, plain, moved] = await loaded([
    resultTurn(0, "flow-a", notice("flow-a", { job_report: { schema_version: 1, unavailable: { line: UNAVAILABLE } } }), "Answer a."),
    resultTurn(1, "flow-b", notice("flow-b"), "Answer b."),
    resultTurn(2, "flow-c", notice("flow-c", { job_report: { schema_version: 1, stop_count: 0, stops: [],
      limit: { moves: 1, line: "A running job moved this workflow's time limit 1 time." } } }), "Answer c.")]);
  assert.deepEqual(words(drawn(missing).children[1]), ["From AR's own record of this workflow", UNAVAILABLE]);
  for (const turn of [plain, moved]) {
    assert.deepEqual([...turn.notification.stopLines], []);
    const page = drawn(turn);
    assert.deepEqual(page.children.map((child) => child.tag), ["details", "div"], "the folded result and the answer, as before");
  }
});

test("a turn object made before this build (no lines on it) is drawn as before", () => {
  const page = drawn({ requestId: "old", status: "completed", assistant: { content: "Answer." }, result: null,
    notification: { workflowId: "first", status: "accepted", content: "{}" } });
  assert.deepEqual(page.children.map((child) => child.tag), ["details", "div"]);
});
