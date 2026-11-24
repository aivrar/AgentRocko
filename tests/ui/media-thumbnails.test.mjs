import assert from "node:assert/strict";
import test from "node:test";
import { createMediaThumbnails, thumbnailKind, THUMBNAIL_LIMITS, decodeThumbnail } from "../../src/agent_rocko/ui/media-thumbnails.js";
const tick = () => new Promise(resolve => setImmediate(resolve));
const artifact = (id, type = "image/png", bytes = 1024) => ({ artifact_id: id, media_type: type, size_bytes: bytes });
function fixture(decode) {
  let observer;
  class Observer {
    constructor(callback) { this.callback = callback; this.targets = new Set(); observer = this; }
    observe(node) { this.targets.add(node); }
    unobserve(node) { this.targets.delete(node); }
    disconnect() { this.targets.clear(); }
    visible() { this.callback([...this.targets].map(target => ({ target, isIntersecting: true }))); }
  }
  const documentRef = { hidden: false, addEventListener() {}, removeEventListener() {}, createElement: () => ({}) };
  const loader = createMediaThumbnails({ contentPath: id => `/approved/${id}`, Observer, decode, documentRef });
  const node = () => ({ isConnected: true, children: [], replaceChildren(...values) { this.children = values; } });
  return { loader, node, visible: () => observer.visible() };
}
test("automatic thumbnails exclude audio, huge sources and unsafe size metadata", () => {
  assert.equal(thumbnailKind(artifact("a")), "image");
  assert.equal(thumbnailKind(artifact("a", "video/mp4")), "video");
  for (const a of [artifact("a", "audio/wav"), artifact("a", "image/svg+xml"), artifact("a", "image/png", THUMBNAIL_LIMITS.imageBytes + 1), artifact("a", "video/mp4", THUMBNAIL_LIMITS.videoBytes + 1), artifact("a", "image/png", -1)]) assert.equal(thumbnailKind(a), null);
});
test("only visible tiles decode, strictly one at a time; cached redraws reuse the result", async () => {
  let active = 0, peak = 0, calls = 0; const releases = [];
  const t = fixture(async () => { calls++; active++; peak = Math.max(peak, active); await new Promise(r => releases.push(r)); active--; return "data:image/jpeg;base64,bounded"; });
  const a = t.node(), b = t.node(); t.loader.observe(a, artifact("serial-a")); t.loader.observe(b, artifact("serial-b"));
  assert.equal(calls, 0); t.visible(); assert.equal(calls, 1);
  releases.shift()(); await tick(); assert.equal(calls, 2); assert.equal(a.children.length, 1);
  releases.shift()(); await tick(); assert.equal(peak, 1);
  t.loader.reset(); const redraw = t.node(); redraw.isConnected = false;
  t.loader.observe(redraw, artifact("serial-a")); redraw.isConnected = true; t.visible(); await tick();
  assert.equal(calls, 2); assert.equal(redraw.children.length, 1); t.loader.dispose();
});
test("leaving Media aborts the active decoder, drops queued work and prevents late writes", async () => {
  let calls = 0, captured, release;
  const t = fixture(async ({ signal }) => { calls++; captured = signal; await new Promise(r => release = r); return "data:late"; });
  const a = t.node(), b = t.node(); t.loader.observe(a, artifact("cancel-a")); t.loader.observe(b, artifact("cancel-b")); t.visible();
  t.loader.dispose(); assert.equal(captured.aborted, true); release(); await tick();
  assert.equal(calls, 1); assert.equal(a.children.length, 0); assert.equal(b.children.length, 0);
});
test("a failed or oversized preview keeps its icon and does not stall the next tile", async () => {
  let calls = 0; const t = fixture(async () => { if (++calls === 1) throw new Error("unsupported codec"); return "data:ok"; });
  const a = t.node(), b = t.node(); t.loader.observe(a, artifact("failure-a")); t.loader.observe(b, artifact("failure-b")); t.visible(); await tick();
  assert.equal(a.children.length, 0); assert.equal(b.children.length, 1); assert.equal(calls, 2); t.loader.dispose();
});
test("native video decoder seeks without playing and releases its source on cancellation", async () => {
  const nodes = [], controller = new AbortController(); let paused = 0, loaded = 0;
  const documentRef = { createElement(tag) { const node = { tag, removeAttribute(name) { delete this[name]; }, pause() { paused++; }, load() { loaded++; } }; nodes.push(node); return node; } };
  const task = decodeThumbnail({ kind: "video", url: "/approved/video", signal: controller.signal, documentRef });
  assert.equal(nodes[0].muted, true); assert.equal(nodes[0].src, "/approved/video"); assert.equal(nodes[0].autoplay, undefined);
  controller.abort(); await assert.rejects(task, { name: "AbortError" }); assert.equal(paused, 1); assert.equal(loaded, 1); assert.equal(nodes[0].src, undefined);
});
