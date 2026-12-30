import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { setImmediate } from "node:timers/promises";
import test from "node:test";

const ui = new URL("../../src/agent_rocko/ui/", import.meta.url);
const moduleUrl = (source) => "data:text/javascript;base64," + Buffer.from(source).toString("base64");

async function load(name, missing = {}) {
  const file = new URL(name, ui);
  try {
    return await import(file);
  } catch (error) {
    if (error.code !== "ERR_MODULE_NOT_FOUND" || !Object.keys(missing).some(
      (dependency) => new URL(dependency, ui).href === error.url
    )) throw error;
  }
  // Keep the production module body intact when loading this partial snapshot.
  const source = await readFile(file, "utf8");
  const resolved = source.replace(/from (["'])(\.\/[^"']+)\1/g, (_, quote, dependency) =>
    "from " + JSON.stringify(Object.hasOwn(missing, dependency)
      ? moduleUrl(missing[dependency]) : new URL(dependency, ui).href)
  );
  return import(moduleUrl(resolved + "\n//# sourceURL=" + file.href));
}

class Element extends EventTarget {
  children = [];
  attributes = new Map();
  dataset = {};

  constructor(tag) {
    super();
    this.tag = tag;
    this.textContent = "";
  }

  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(key, value) { this.attributes.set(key, value); }
  remove() {}
}

function dom(t, createElement = (tag) => new Element(tag)) {
  const previous = globalThis.document;
  globalThis.document = { createElement };
  t.after(() => { globalThis.document = previous; });
}

function find(element, predicate) {
  if (predicate(element)) return element;
  for (const child of element.children) {
    const found = find(child, predicate);
    if (found) return found;
  }
  return null;
}

function fire(element, type) {
  assert.ok(element, `Missing element for ${type}`);
  element.dispatchEvent(new Event(type, { cancelable: true }));
}

function deferred() {
  let resolve;
  const promise = new Promise((accept) => { resolve = accept; });
  return { promise, resolve };
}

test("async workflow refresh failure cannot escape an acknowledged mutation", async (t) => {
  const { FirstPartyApplicationClient, subscribeWorkflowChanges } = await load("application-client.js");
  const workflowIds = [];
  t.after(subscribeWorkflowChanges(async () => { throw new Error("refresh failed"); }));
  t.after(subscribeWorkflowChanges((id) => workflowIds.push(id)));
  const client = new FirstPartyApplicationClient({
    fetchImpl: async (path) => {
      const body = JSON.stringify(path === "/api/ui/session" ? {
        schema_version: 1, session_id: "ui-" + "1".repeat(32), csrf_token: "a".repeat(43),
        api_prefix: "/api/ui/v1", expires_at_ms: 1000, idle_timeout_seconds: 60,
      } : { ok: true, result: { status: "accepted" } });
      return new Response(body, { headers: { "Content-Length": Buffer.byteLength(body) } });
    },
  });
  t.after(() => client.dispose());

  assert.deepEqual(await client.invoke("/orchestrators/actions", {
    method: "POST", body: { workflow_id: "workflow-one" },
  }), { status: "accepted" });
  await setImmediate();
  assert.deepEqual(workflowIds, ["workflow-one"]);
});

test("app bridge drops old state and refreshes after a notification failure", async (t) => {
  const { mountCanvasAppHost } = await load("apps-panel.js", {
    "./ui-states.js": "export const emptyState = null, errorState = null, loadingState = null;",
  });
  const posts = [];
  const frame = { postMessage: (message) => posts.push(message) };
  dom(t, (tag) => Object.assign(new Element(tag), tag === "iframe" ? { contentWindow: frame } : {}));
  const window = new EventTarget();
  const previous = globalThis.window;
  globalThis.window = window;

  const reads = [];
  const stage = mountCanvasAppHost({
    app: "test-app",
    client: {
      invoke(path) {
        if (path.startsWith("/apps?")) {
          const reply = deferred();
          reads.push(reply);
          return reply.promise;
        }
        return Promise.reject(Object.assign(new Error("conflict"), { code: "apps.revision_conflict" }));
      },
    },
    notify: async () => { throw new Error("notice failed"); },
  });
  t.after(() => {
    stage.dispose();
    globalThis.window = previous;
  });

  function message(type, extra = {}) {
    const event = new Event("message");
    Object.assign(event, { source: frame, origin: "null", data: {
      protocol: "rocko-app-bridge", version: 1, app_id: "test-app", type, ...extra,
    } });
    window.dispatchEvent(event);
  }

  message("app.ready");
  message("app.ready");
  reads[1].resolve({ state_revision: 3, state: { value: "current" } });
  await setImmediate();
  reads[0].resolve({ state_revision: 2, state: { value: "old" } });
  await setImmediate();
  const initRevisions = posts.map((post) => post.state_revision);

  message("app.invoke", { session_nonce: posts[0].session_nonce, request_id: "one", tool: "update" });
  await setImmediate();
  reads[2].resolve({ state_revision: 4, state: { value: "newer" } });
  await setImmediate();
  stage.setAppearance({ theme: "light" });
  assert.deepEqual(initRevisions, [3]);
  assert.deepEqual(posts.slice(-2).map((post) => [post.type, post.state_revision]), [
    ["host.state.changed", 4], ["host.init", 4],
  ]);
  assert.deepEqual(posts.at(-1).initial_state, { value: "newer" });
});

test("held-approval wake and an in-flight stream poll share one timer", async () => {
  const { ConversationClient } = await load("conversation-client.js", {
    "./saved-chat-activity.js": "export const teamResultStopLines = null;",
    "./workspace-task-permissions.js":
      "export const copyWorkspaceTaskDraft = null, workspaceTaskFromDraft = null, validateWorkspaceTaskStatus = null;",
    "./orchestrator-client.js": "export const OrchestratorClient = null, validateExternalIdentifier = null;",
  });
  const timers = new Map();
  let nextTimer = 0;
  const activity = deferred();
  const client = new ConversationClient({
    applicationClient: { invoke: () => activity.promise, stream() {} },
    orchestratorClient: { resolveCapsule() {} },
    setTimeoutImpl(callback, delay) { timers.set(++nextTimer, { callback, delay }); return nextTimer; },
    clearTimeoutImpl(id) { timers.delete(id); },
  });
  const controller = new AbortController();
  const handle = {
    key: "test", capsule: { capsuleId: "rocko" }, turns: [],
    controller, activeTurn: { requestId: "one" }, recentlyAnsweredHeld: new Set(),
  };
  client._handles.set(handle.key, handle);
  const watcher = client._watchOpenStream(handle, "one", controller);
  const timer = timers.get(1);
  timers.delete(1);
  const inFlight = timer.callback();
  watcher.wake();
  activity.resolve(null); // The watcher catches an invalid activity response and retries.
  await inFlight;

  assert.equal(timers.size, 1);
  assert.ok([...timers.values()][0].delay < timer.delay);
  watcher.stop();
  assert.equal(timers.size, 0);
});

test("a failed memory search preserves the displayed page's filters and cursor", async (t) => {
  const { createCapsuleMemoryPanel } = await load("capsule-memory-panel.js");
  dom(t);
  const requests = [];
  const panel = createCapsuleMemoryPanel({
    capsuleId: "rocko",
    applicationClient: {
      async invoke(path) {
        const query = new URL(path, "http://local.test").searchParams;
        requests.push(query);
        if (query.has("attention")) throw new Error("Search failed");
        return {
          schema_version: 1, capsule_id: "rocko", instruction_authority: false,
          hits: [{ capsule_id: "rocko", memory_id: "one", revision: 1, title: "Note", excerpt: "Example" }],
          next_after_id: "one",
        };
      },
    },
  });
  t.after(() => panel.dispose());
  const button = (label) => find(panel.element, (el) => el.tag === "button" && el.textContent === label);
  fire(button("Search notes"), "click");
  await setImmediate();

  const review = find(panel.element, (el) => el.attributes.get("aria-label") === "Review filter");
  review.value = "expired";
  fire(review, "change");
  fire(button("Search notes"), "click");
  await setImmediate();

  const archiveAfterFailure = button("Archive");
  fire(button("Next notes"), "click");
  await setImmediate();
  assert.equal(archiveAfterFailure, null);
  assert.equal(requests[2].get("after_id"), "one");
  assert.equal(requests[2].has("attention"), false);
});
