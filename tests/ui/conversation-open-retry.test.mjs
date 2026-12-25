// Source320a: the Chat page asks again by itself when opening a conversation times out.
// TRIAL21C: after a restart the conversation's first read took 36 s against the page's 30 s limit. The page drew
// "Conversation unavailable" and stayed there, with a finished answer behind it, until Retry was pressed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(source);
  assert.ok(match);
  return source.slice(match.index, source.indexOf("\n}", match.index) + 2);
}
const waitsLine = /^const CONVERSATION_OPEN_WAITS_MS = .*$/m.exec(source)?.[0];
assert.ok(waitsLine);

function page(timers = []) {
  // The page's own function and its waits, with a timer the test can see.
  const context = { setTimeout: (run, ms) => { timers.push(ms); run(); } };
  return vm.runInNewContext(
    `${waitsLine}\n${declaration("openConversationPatiently")}\n` +
    "({ open: openConversationPatiently, waits: CONVERSATION_OPEN_WAITS_MS })", context);
}
function timedOut() {
  return Object.assign(new Error("The request timed out. Review saved activity before retrying."),
    { code: "ui.request_timeout" });
}
function opener(answers) {
  const calls = [];
  const open = async () => {
    calls.push(calls.length + 1);
    const answer = answers[Math.min(calls.length, answers.length) - 1];
    if (answer instanceof Error) throw answer;
    return answer;
  };
  return { open, calls };
}

test("a slow first answer after a restart: the page asks again and opens the conversation", async () => {
  const timers = [];
  const { open } = page(timers);
  const handle = { phase: "idle" };
  const slow = opener([timedOut(), timedOut(), handle]);
  assert.equal(await open(slow.open), handle);
  assert.deepEqual(slow.calls, [1, 2, 3]);
  assert.deepEqual(timers, [2000, 5000], "it waited before each new try, longer the second time");
});

test("a few tries with a growing wait, then the timeout is thrown as before", async () => {
  const timers = [];
  const { open, waits } = page(timers);
  assert.equal(waits.length, 3);
  assert.ok(waits.every((ms, index) => ms > 0 && (index === 0 || ms > waits[index - 1])), "each wait is longer");
  const last = timedOut();
  const never = opener([timedOut(), timedOut(), timedOut(), last]);
  await assert.rejects(open(never.open), (error) => error === last);
  assert.deepEqual(never.calls, [1, 2, 3, 4]);
  assert.deepEqual(timers, [...waits]);
});

test("transient cold-boot 502/503/504 and transport failures retry and recover", async () => {
  for (const failure of [
    Object.assign(new Error("Service warming up"), { status: 503, code: "ui.request_failed" }),
    Object.assign(new Error("Bad gateway"), { status: 502, code: "ui.request_failed" }),
    Object.assign(new Error("Gateway timeout"), { status: 504, code: "ui.request_failed" }),
    Object.assign(new Error("Connection reset"), { code: "ui.transport_error" }),
    Object.assign(new Error("Network error"), { code: "ui.network_error" })
  ]) {
    const timers = [];
    const { open } = page(timers);
    const handle = { phase: "idle" };
    const flaky = opener([failure, handle]);
    assert.equal(await open(flaky.open), handle);
    assert.deepEqual(flaky.calls, [1, 2]);
    assert.deepEqual(timers, [2000]);
  }
});

test("any other failure is thrown at once, without a wait or a second try", async () => {
  for (const failure of [Object.assign(new Error("Several chats are starting"), { code: "conversation.capacity_exceeded" }),
    new TypeError("bad transcript"), Object.assign(new Error("stopped"), { name: "AbortError" })]) {
    const timers = [];
    const { open } = page(timers);
    const once = opener([failure, { phase: "idle" }]);
    await assert.rejects(open(once.open), (error) => error === failure);
    assert.deepEqual(once.calls, [1]);
    assert.deepEqual(timers, []);
  }
});

test("a person who left the page is not waited for and no further open is sent", async () => {
  const { open } = page();
  const controller = new AbortController();
  const first = timedOut();
  const left = opener([first, { phase: "idle" }]);
  controller.abort();
  await assert.rejects(open(left.open, { signal: controller.signal }), (error) => error === first);
  assert.deepEqual(left.calls, [1]);
  // Leaving during the wait: the wait ends, and nothing more is asked.
  const during = new AbortController();
  const waited = [];
  const again = opener([first, { phase: "idle" }]);
  await assert.rejects(open(again.open, { signal: during.signal,
    wait: async (ms) => { waited.push(ms); during.abort(); } }), (error) => error === first);
  assert.deepEqual([again.calls, waited], [[1], [2000]]);
});

test("the Chat page opens a conversation through it and still ends on Conversation unavailable with Retry", () => {
  const body = declaration("renderConversationFoundation");
  assert.match(body, /openConversationPatiently\(\(\) => conversationClient\.open\(capsuleId, \{ signal: controller\.signal \}\),\s+\{ signal: controller\.signal \}\)/);
  assert.equal(body.split("conversationClient.open(").length, 2, "the conversation is opened in one place");
  assert.ok(body.includes('"Opening conversation…"') && body.includes('"CONVERSATION UNAVAILABLE"')
    && body.includes('"Retry conversation"'));
  assert.ok(body.includes("conversation-unavailable"), "unavailable panel suppresses the infinite loading spinner");
  assert.ok(body.includes("autoRecoverPending"), "transient open failure auto-retries when product state recovers");
});
