import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";
import {chatArtifactIds, renderChatArtifactActions} from "../../src/agent_rocko/ui/chat-artifact-actions.js";
import {decorateAvatar} from "../../src/agent_rocko/ui/ui-presentation.js";
import {replyModelParts} from "../../src/agent_rocko/ui/saved-chat-activity.js";

const id = `sha256:${"a".repeat(64)}`;
class Element {
  constructor(tag, className = "", textContent = "") {
    Object.assign(this, {tag, className, textContent, children: [], attributes: {}, listeners: {}});
  }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, value) { this.listeners[key] = value; }
}
const element = (...args) => new Element(...args);

test("only complete bounded artifact IDs produce navigation; arbitrary links remain inert", () => {
  assert.deepEqual(chatArtifactIds(`https://evil.test <script> ${id} ${id}`), [id]);
  for (const text of [null, `x${id}`, `${id}f`, `${id}G`, `${id}_`, "sha256:" + "A".repeat(64), id.slice(0, -1)]) {
    assert.deepEqual(chatArtifactIds(text), []);
  }
  assert.deepEqual(chatArtifactIds(" ".repeat(65_536) + id), []);
  assert.deepEqual(chatArtifactIds(" ".repeat(65_536 - id.length) + id + "f"), [], "scan boundary must not validate a truncated longer ID");
  const many = Array.from({length: 12}, (_, n) => `sha256:${n.toString(16).repeat(64)}`);
  assert.deepEqual(chatArtifactIds(many.join(" ")), many.slice(0, 4));
});

test("rendering never reads or plays media; each click navigates to its exact ID", () => {
  const calls = [];
  const actions = renderChatArtifactActions(element, `<img src=evil> ${id}`, value => calls.push(value));
  assert.deepEqual(calls, []);
  assert.equal(actions.children.length, 1);
  const button = actions.children[0];
  assert.equal(button.type, "button");
  assert.equal(button.attributes["aria-label"], "Open referenced item 1 in Media");
  assert.equal(button.title, id);
  assert.equal(button.children.length, 0);
  button.listeners.click();
  assert.deepEqual(calls, [id]);
  assert.equal(renderChatArtifactActions(element, "No artifacts", assert.fail), null);
});

test("chat offers actions only on a completed assistant response, with normal Media routing", () => {
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const start = source.indexOf("function conversationMessage(");
  assert.ok(start >= 0);
  const code = source.slice(start, source.indexOf("\n}", start) + 2);
  const routes = [];
  const message = vm.runInNewContext(`${code}\nconversationMessage`, {
    element, decorateAvatar, renderChatMarkdown() {}, renderChatArtifactActions,
    navigate: (...args) => routes.push(args)
  });
  const completed = message("assistant", id, "Saved");
  const actions = completed.children[1].children.find(child => child.className.includes("conversation-artifact-actions"));
  assert.ok(actions);
  assert.deepEqual(routes, []);
  actions.children[0].listeners.click();
  assert.equal(routes[0][0], "media");
  assert.equal(routes[0][1], "player");
  assert.equal(routes[0][2].artifactId, id);
  for (const [role, streaming] of [["user", false], ["assistant", true]]) {
    const body = message(role, id, "", streaming).children[1];
    assert.equal(body.children.some(child => child.className.includes("conversation-artifact-actions")), false);
  }
});


test("URL-encoded artifact links offer the same owned Media navigation", () => {
  const encoded = id.replace(":", "%3A");
  const content = `[Play saved video](/api/v1/artifacts/${encoded}/content)`;
  assert.deepEqual(chatArtifactIds(`${content} ${id} ${encoded.replace("%3A", "%3a")}`), [id]);
  const calls = [];
  const actions = renderChatArtifactActions(element, content, value => calls.push(value));
  assert.equal(actions.children.length, 1);
  assert.equal(actions.children[0].title, id);
  actions.children[0].listeners.click();
  assert.deepEqual(calls, [id]);
  for (const invalid of [`x${encoded}`, `${encoded}0`, encoded.slice(0, -1), id.replace(":", "%253A")]) {
    assert.deepEqual(chatArtifactIds(invalid), []);
  }
  assert.deepEqual(chatArtifactIds(" ".repeat(65_536 - encoded.length) + encoded + "f"), []);
});


test("workflow completion references open the exact workflow, while production references retain Media", () => {
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const begin = source.indexOf("function conversationMessage(");
  const end = source.indexOf("function sameConversationTurns(", begin);
  const routes = [], workflows = [];
  const render = vm.runInNewContext(`${source.slice(begin, end)}\nconversationTurn`, {
    element: (...args) => Object.assign(element(...args), {dataset: {}}),
    decorateAvatar, renderChatMarkdown() {}, renderChatArtifactActions, humanizeToken: value => value, replyModelParts,
    navigate: (...args) => routes.push(args)
  });
  const turn = {requestId: "saved-completion", status: "completed", assistant: {content: id},
    result: null, notification: {workflowId: "exact-owned-workflow", status: "accepted", content: id}};
  const buttons = node => [node, ...node.children.flatMap(buttons)].filter(n => n.tag === "button");
  const rendered = render(turn, null, value => workflows.push(value));
  const refs = buttons(rendered).filter(b => b.title === id);
  assert.equal(refs.length, 2);
  for (const button of refs) {
    assert.match(button.textContent, /View workflow result/);
    button.listeners.click();
  }
  assert.deepEqual(workflows, ["exact-owned-workflow", "exact-owned-workflow"]);
  assert.deepEqual(routes, [], "a harness output is not a Media artifact");
  const production = render({...turn, notification: {...turn.notification, workflowId: null, productionId: "story"}}, null, assert.fail);
  buttons(production).find(b => b.title === id).listeners.click();
  assert.equal(routes[0][0], "media");
  assert.equal(routes[0][2].artifactId, id);
});
