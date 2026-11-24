import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { pathToFileURL } from "node:url";
const { activityHistory } = await import(process.env.AR_BACKGROUND_ACTIVITY_MODULE
  ? pathToFileURL(process.env.AR_BACKGROUND_ACTIVITY_MODULE).href
  : new URL("../../src/agent_rocko/ui/saved-chat-activity.js", import.meta.url).href);

const source = readFileSync(process.env.AR_BACKGROUND_APP_SOURCE
  || new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const renderer = source.slice(source.indexOf("function conversationActivity(isMounted) {"),
  source.indexOf("function mountConversationHandle("));

class Node {
  constructor(tag, className = "", text = "") {
    this.tag = tag; this.className = className; this.textContent = text;
    this.children = []; this.listeners = {}; this.dataset = {}; this.open = false;
    this.classList = { add() {} };
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute() {}
  addEventListener(name, fn) { this.listeners[name] = fn; }
  removeEventListener() {}
}

function fixture() {
  const nodes = [], timers = new Map(), selected = [], counted = { value: null, asked: [] };
  const element = (...args) => { const node = new Node(...args); nodes.push(node); return node; };
  const context = {
    element, activityHistory, applicationClient: {}, humanizeToken: value => value,
    debugReportButton: () => element("button", "button secondary", "Download debug report"),
    document: { hidden: false, addEventListener() {}, removeEventListener() {} },
    window: { setInterval(fn) { timers.set(1, fn); return 1; }, clearInterval(id) { timers.delete(id); } },
    createSavedActivityPanel: () => ({ element: element("details"), select(_capsule, id) { selected.push(id); },
      setVisible() {}, setIssuesOnly() {}, dispose() {} }),
    conversationInspector: () => ({ dialog: element("dialog"), body: element("div"), open() {}, close() {} }),
    // Source314a: the saved records' tool count, as the page's counter hands it over (null until read).
    createSavedToolCounter: (_client, onChange) => { counted.changed = onChange; return {
      count(_capsule, id, ended) { counted.asked.push([id, ended]); return counted.value; }, dispose() {} }; },
  };
  const panel = vm.runInNewContext(renderer + "\nconversationActivity(() => true)", context);
  return { panel, timers, selected, counted, node: className => nodes.find(n => n.className === className) };
}

const turn = (id, start, status = "completed") => ({
  requestId: id, submittedAtNs: start * 1e6, lastSequence: start, status,
  ...(id.startsWith("stage") ? { notification: { productionId: "production-one" } } : {}),
});
const snapshot = (turns, remoteRequests = [], phase = "ready") => ({
  capsule: {}, turns, activityTurns: [], remoteRequests, phase, activeTurn: null,
});

test("automatic production activity replaces the previous completed strip and stops after delivery", () => {
  const f = fixture();
  f.panel.render(snapshot([turn("user", 100)]));
  f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200, "unresolved")],
    [{ request_id: "stage-review", status: "working" }], "working"));
  assert.equal(f.selected.at(-1), "stage-review");
  assert.equal(f.node("activity-current").textContent, "Continuing production");
  assert.equal(f.panel.panel.dataset.status, "running");
  assert.equal(f.timers.size, 1);
  // Source314a: this page only observes the turn, so it has no entries of its own. No count is shown until the
  // saved records were read (it said "0 tools" here before, through a turn that made 8 tool calls).
  assert.doesNotMatch(f.node("activity-timing").textContent, /tool/);
  assert.doesNotMatch(f.node("activity-timing").textContent, /Saved turn/);
  assert.deepEqual(f.counted.asked.at(-1), ["stage-review", false]);
  f.counted.value = { tools: 8, lastAtMs: 250 };
  f.counted.changed();
  assert.match(f.node("activity-timing").textContent, / · 8 tools$/);
  f.panel.render(snapshot([turn("user", 100), { ...turn("stage-review", 200), assistant: { occurredAtNs: 911200 * 1e6 } }]));
  assert.equal(f.node("activity-current").textContent, "Turn complete");
  assert.equal(f.timers.size, 0);
  // After it has ended: its time (from the saved answer) and the same count.
  assert.equal(f.node("activity-timing").textContent, "Saved turn · 15m 11s · 8 tools");
  assert.deepEqual(f.counted.asked.at(-1), ["stage-review", true]);
  f.counted.value = { tools: 1, lastAtMs: 4200 };
  f.panel.render(snapshot([turn("user", 100), turn("stage-failed", 200, "failed")]));
  assert.equal(f.node("activity-timing").textContent, "Saved turn · 4.0 s · 1 tool");  // No answer: the last record's time.
  f.counted.value = null;
  f.panel.render(snapshot([turn("user", 100), turn("stage-unread", 300, "failed")]));
  assert.equal(f.node("activity-timing").textContent, "Saved turn");
  f.panel.dispose();
});

test("a turn that is accepted, then running, then done is read as ended only when it is done", () => {
  // Source314a (review): a job-result turn first drawn before the page's remote list names it is "accepted" and not
  // running. Reading it as ended there would close its count at the first read, before it made a single tool call.
  const f = fixture();
  f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200, "accepted")]));
  assert.deepEqual(f.counted.asked.at(-1), ["stage-review", false]);
  f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200, "unresolved")],
    [{ request_id: "stage-review", status: "working" }], "working"));
  assert.deepEqual(f.counted.asked.at(-1), ["stage-review", false]);
  for (const waiting of ["unresolved", "waiting_approval"]) {
    f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200, waiting)]));
    assert.deepEqual(f.counted.asked.at(-1), ["stage-review", false]);
  }
  for (const done of ["completed", "failed", "cancelled"]) {
    f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200, done)]));
    assert.deepEqual(f.counted.asked.at(-1), ["stage-review", true]);
  }
  f.panel.dispose();
});

test("explicit older-history inspection stays selected while a new checkpoint arrives", () => {
  const f = fixture();
  f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200)]));
  const history = f.node("activity-history");
  history.value = "user"; history.listeners.change();
  f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200), turn("stage-complete", 300)]));
  assert.equal(f.selected.at(-1), "user");
  history.value = "stage-complete"; history.listeners.change();
  f.panel.render(snapshot([turn("user", 100), turn("stage-review", 200), turn("stage-complete", 300), turn("stage-next", 400)]));
  assert.equal(f.selected.at(-1), "stage-next");
  f.panel.dispose();
});

test("only matching current remote evidence marks an unresolved saved request as running", () => {
  const saved = turn("stage-review", 200, "unresolved");
  const remote = [{ request_id: saved.requestId, status: "stopping" }];
  const running = activityHistory(snapshot([saved], remote, "stopping"))[0];
  assert.equal(running.current.label, "Stopping background work");
  assert.equal(running.finishedAtMs, null);
  for (const state of [snapshot([saved], [], "working"), snapshot([saved], remote, "checking_activity"),
    { ...snapshot([saved], remote, "working"), activityError: { code: "unavailable" } },
    snapshot([turn("stage-review", 200)], remote, "working")]) {
    const value = activityHistory(state)[0];
    assert.notEqual(value.status, "running");
    assert.equal(value.saved, true);
  }
  assert.equal(saved.status, "unresolved");
});
