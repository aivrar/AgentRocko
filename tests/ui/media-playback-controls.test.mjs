import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const start = source.indexOf("function bindMediaPlaybackControl(");
assert.ok(start >= 0, "the player must expose a semantic playback control");
const end = source.indexOf("\n}", start) + 2;
const bind = vm.runInNewContext(`${source.slice(start, end)}\nbindMediaPlaybackControl`, { Error });

class Target {
  listeners = new Map();
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn); }
  async emit(type) { await Promise.all([...(this.listeners.get(type) || [])].map(fn => fn())); }
  get count() { return [...this.listeners.values()].reduce((n, set) => n + set.size, 0); }
}

function fixture() {
  const button = new Target(), media = new Target(), errors = [];
  Object.assign(media, { paused: true, ended: false, plays: 0, pauses: 0 });
  media.play = async () => { media.plays++; media.paused = false; media.ended = false; await media.emit("play"); };
  media.pause = () => { media.pauses++; media.paused = true; void media.emit("pause"); };
  const release = bind(button, media, message => errors.push(message));
  return { button, media, errors, release };
}

test("explicit play/pause follows native state, including native end and replay", async () => {
  const h = fixture();
  assert.equal(h.button.textContent, "Play"); assert.equal(h.media.plays, 0);
  await h.button.emit("click");
  assert.equal(h.media.plays, 1); assert.equal(h.button.textContent, "Pause");
  await h.button.emit("click");
  assert.equal(h.media.pauses, 1); assert.equal(h.button.textContent, "Play");
  // Native browser controls can also start and finish playback.
  await h.media.play(); assert.equal(h.button.textContent, "Pause");
  h.media.paused = true; h.media.ended = true; await h.media.emit("ended");
  assert.equal(h.button.textContent, "Play");
  await h.button.emit("click"); assert.equal(h.media.ended, false);
  assert.equal(h.button.textContent, "Pause"); assert.deepEqual(h.errors, []);
});

test("pending playback cannot double-start and failures become retryable feedback", async () => {
  const h = fixture(); let reject;
  h.media.play = () => { h.media.plays++; return new Promise((_, fail) => { reject = fail; }); };
  const first = h.button.emit("click");
  assert.equal(h.button.disabled, true); assert.equal(h.button.textContent, "Starting...");
  await h.button.emit("click"); assert.equal(h.media.plays, 1);
  reject(new Error("codec unavailable")); await first;
  assert.deepEqual(h.errors, ["codec unavailable"]);
  assert.equal(h.button.disabled, false); assert.equal(h.button.textContent, "Play");
});

test("redraw and unload release listeners and ignore stale asynchronous failures", async () => {
  const h = fixture(); let reject;
  h.media.play = () => new Promise((_, fail) => { reject = fail; });
  const pending = h.button.emit("click");
  h.release(); h.release();
  assert.equal(h.button.count, 0); assert.equal(h.media.count, 0);
  reject(new Error("old detached player")); await pending;
  assert.deepEqual(h.errors, []);
  const freshButton = new Target(); h.media.paused = false;
  const releaseFresh = bind(freshButton, h.media, assert.fail);
  assert.equal(freshButton.textContent, "Pause");
  h.media.pause(); assert.equal(freshButton.textContent, "Play");
  releaseFresh(); assert.equal(h.media.count, 0);
});

test("a deliberate stop abort does not show a spurious playback error", async () => {
  const h = fixture();
  h.media.play = async () => { const error = new Error("stopped"); error.name = "AbortError"; throw error; };
  await h.button.emit("click");
  assert.deepEqual(h.errors, []); assert.equal(h.button.disabled, false);
  assert.equal(h.button.textContent, "Play");
});
