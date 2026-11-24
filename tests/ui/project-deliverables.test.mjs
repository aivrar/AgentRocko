import assert from "node:assert/strict";
import test from "node:test";
import { createProjectDeliverableCard } from "../../src/agent_rocko/ui/project-workspaces.js";

class Node {
  constructor(tag) { Object.assign(this, { tag, className: "", children: [], textContent: "", attributes: {}, listeners: {} }); }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(type, callback) { this.listeners[type] = callback; }
}
function fixture(t, media_type, metadata) {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Node(tag) };
  t.after(() => { globalThis.document = previous; });
  const artifact = { artifact_id: `sha256:${"a".repeat(64)}`, media_type, metadata,
    producer: "agent-rocko.vme.render", size_bytes: 4000, created_at_ns: 1780000000000000000 };
  const opened = [], observed = [];
  const card = createProjectDeliverableCard(artifact, { onOpen: id => opened.push(id),
    thumbnails: { observe: (node, item) => observed.push({ node, item }) } });
  return { artifact, card, opened, observed };
}
test("project outputs keep exact artifact identity behind readable titles and open the selected item", t => {
  const { artifact, card, opened, observed } = fixture(t, "video/mp4", { title: "My final cut" });
  assert.equal(card.children.find(n => n.tag === "strong").textContent, "My final cut");
  const details = card.children.find(n => n.tag === "details");
  assert.notEqual(details.open, true);
  assert.equal(details.children.find(n => n.tag === "code").textContent, artifact.artifact_id);
  const open = card.children.find(n => n.tag === "button");
  assert.equal(open.attributes["aria-label"], "Open in Media: My final cut");
  open.listeners.click();
  assert.deepEqual(opened, [artifact.artifact_id]);
  assert.equal(observed.length, 1); assert.equal(observed[0].item, artifact);
});
test("technical reports use report labels and never load decorative media", t => {
  const { card, observed } = fixture(t, "application/vnd.agent-rocko.vme-render-receipt+json");
  assert.match(card.children.find(n => n.tag === "strong").textContent, /^Render report · /);
  assert.equal(observed.length, 0);
});
test("audio outputs have a visual placeholder without fetching audio for decoration", t => {
  const { card, observed } = fixture(t, "audio/wav");
  assert.equal(card.children[0].className, "media-card-mark project-deliverable-preview");
  assert.equal(observed.length, 0);
});
