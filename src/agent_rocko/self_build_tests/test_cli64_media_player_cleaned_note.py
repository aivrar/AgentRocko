"""SK3: a native preview that fails after cleanup shows the cleaned-media note, not a decode error.

The harness runs the real renderMediaPlayer source sliced from app.js against a tiny fake DOM.
"""

from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


UI = Path(__file__).resolve().parents[1] / "ui"

SCRIPT = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
import { runInNewContext } from "node:vm";
const { MEDIA_CLEANED_WORDS: WORDS } = await import(pathToFileURL(resolve("artifact-client.js")).href);
const DECODE = "The browser could not decode this artifact. Metadata remains available.";
const CASE = process.argv.at(-1);
const app = readFileSync("app.js", "utf8").replace(/\r\n/g, "\n");
const slice = (name) => {
  const start = app.indexOf(`\nfunction ${name}(`);
  const end = app.indexOf("\nfunction ", start + 1);
  assert.ok(start >= 0 && end > start, name);
  return app.slice(start, end);
};
const source = ["element", "releaseMediaElement", "renderMediaPlayer"].map(slice).join("\n") + "\nrenderMediaPlayer";

class FakeNode {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.parent = null; this.className = "";
    this.dataset = {}; this.attributes = {}; this.style = {}; this.listeners = {}; this.text = "";
    this.classList = { add: (c) => { this.className += ` ${c}`; }, toggle() {} };
  }
  set textContent(value) { this.children = []; this.text = String(value); }
  get textContent() { return this.text + this.children.map((c) => c.textContent).join(""); }
  append(...items) {
    for (let item of items) {
      if (typeof item === "string") { const t = new FakeNode("#text"); t.text = item; item = t; }
      item.parent = this; this.children.push(item);
    }
  }
  replaceChildren(...items) { this.children = []; this.text = ""; this.append(...items); }
  replaceWith(node) {
    const index = this.parent.children.indexOf(this);
    this.parent.children[index] = node; node.parent = this.parent; this.parent = null;
  }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  getAttribute(key) { return this.attributes[key] ?? null; }
  removeAttribute(key) { delete this.attributes[key]; if (key === "src") this.src = ""; }
  addEventListener(name, fn, options) { (this.listeners[name] ??= []).push({ fn, once: options?.once === true }); }
  removeEventListener(name, fn) { this.listeners[name] = (this.listeners[name] || []).filter((l) => l.fn !== fn); }
  dispatch(name) {
    const listeners = this.listeners[name] || [];
    this.listeners[name] = listeners.filter((l) => !l.once);
    for (const l of listeners) l.fn({ type: name, target: this });
  }
  click() { if (!this.disabled) this.dispatch("click"); }
  *walk() { yield this; for (const c of this.children) yield* c.walk(); }
}
class HTMLImageElement extends FakeNode {}
class HTMLMediaElement extends FakeNode { pause() {} load() {} }
class HTMLVideoElement extends HTMLMediaElement {}

const flush = () => new Promise((done) => setImmediate(done));
const deferred = (calls, extra) => {
  let resolveIt, rejectIt;
  const promise = new Promise((a, b) => { resolveIt = a; rejectIt = b; });
  calls.push({ ...extra, resolve: resolveIt, reject: rejectIt });
  return promise;
};
const ids = ["sha256:" + "a".repeat(64), "sha256:" + "b".repeat(64)];
const detail = (id, mediaType) => ({
  manifest: { artifact_id: id, media_type: mediaType, sha256: "c".repeat(64), size_bytes: 10, created_at_ns: 0,
              parent_artifact_ids: [], metadata: {}, producer: {}, provenance: {} },
  curation: { pinned: false, tags: [], collections: [], notes: "" }
});

function setup(mediaType) {
  const calls = [], peaks = [], created = {};
  const env = { calls, peaks, created, draws: 0, mediaType };
  const panel = new FakeNode("main");
  env.uiState = { media: { selectedArtifactId: ids[0], pageArtifactIds: ids } };
  const document = {
    pictureInPictureEnabled: false,
    createElement(tag) {
      created[tag] = (created[tag] || 0) + 1;
      if (tag === "img") return new HTMLImageElement(tag);
      if (tag === "video") return new HTMLVideoElement(tag);
      if (tag === "audio") return new HTMLMediaElement(tag);
      return new FakeNode(tag);
    },
    createElementNS(_ns, tag) { return new FakeNode(tag); }
  };
  const artifactClient = {
    nativeContentPath: (id) => `/api/ui/v1/artifacts/${encodeURIComponent(id)}/content`,
    readDetail: (id, { signal = null } = {}) => deferred(calls, { id, signal }),
    readTextPreview: () => new Promise(() => {})
  };
  const kindOf = (type) => type.startsWith("image/") ? "image" : type.startsWith("audio/") ? "audio"
    : type.startsWith("video/") ? "video" : type.startsWith("text/") ? "text" : "unsupported";
  const renderMediaPlayer = runInNewContext(source, {
    document, AbortController, HTMLImageElement, HTMLMediaElement, HTMLVideoElement, artifactClient,
    uiState: env.uiState, elements: { workspacePanel: panel }, MEDIA_CLEANED_WORDS: WORDS,
    MEDIA_DOWNLOAD_EXTENSIONS: {},
    mediaProcessClient: { readAudioPeaks: (id, { signal }) => deferred(peaks, { id, signal }) },
    artifactBareMediaType: (t) => t.split(";")[0].trim(), artifactMediaFamily: (t) => t.split("/")[0],
    mediaPlayerKind: (m) => kindOf(m.media_type), mediaArtifactTitle: (m) => m.artifact_id,
    mediaTypeMark: () => "MEDIA", mediaNavigationActions: () => new FakeNode("nav"),
    currentWorkspaceFocusKey: () => { env.draws += 1; return null; }, restoreWorkspaceFocus() {},
    installImageNavigation() {}, bindMediaPlaybackControl: () => () => {}, recordFeedback() {},
    reportBrowserError() {}, stateList: () => new FakeNode("dl"), artifactTypeLabel: () => "type",
    formatBytes: () => "10 B", formatNanosecondTime: () => "now", artifactProducerLabel: () => "producer",
    navigate() {}
  });
  env.player = renderMediaPlayer();
  env.find = (pred) => [...panel.walk()].find(pred);
  env.button = (label) => env.find((n) => n.tagName === "BUTTON" && n.textContent === label);
  env.text = () => panel.textContent;
  env.native = () => env.find((n) => ["IMG", "AUDIO", "VIDEO"].includes(n.tagName));
  env.note = () => env.find((n) => n.dataset.mediaCleaned === "true" && n.attributes.role === "note");
  return env;
}

async function failNative(mediaType) {
  const env = setup(mediaType);
  assert.equal(env.calls.length, 1, "detail read on mount");
  env.calls[0].resolve(detail(ids[0], mediaType));
  await flush();
  env.button("Load preview").click();
  const node = env.native();
  assert.ok(node, "native preview element rendered");
  node.dispatch("error");
  assert.ok(!env.text().includes(DECODE), `${mediaType}: decode error flashed while the cleaned check is pending`);
  assert.ok(env.text().includes("Checking media availability…"), mediaType);
  assert.equal(env.native(), undefined, "failed element is torn down");
  assert.equal(env.calls.length, 2, "readDetail asked after the native error");
  const call = env.calls[1];
  assert.equal(call.id, ids[0]);
  assert.ok(call.signal && !call.signal.aborted);
  assert.ok(env.button("Unload media"), "Unload media stays available during the check");
  return { env, call };
}

const cases = {
  async a() {
    for (const type of ["image/png", "audio/wav", "video/mp4"]) {
      const { env, call } = await failNative(type);
      call.reject({ code: "artifacts.cleaned" });
      await flush();
      const note = env.note();
      assert.ok(note, `${type}: cleaned note rendered`);
      assert.equal(note.tagName, "SPAN");
      assert.equal(note.className, "media-cleaned");
      assert.equal(note.textContent, WORDS);
      assert.ok(!env.text().includes(DECODE), type);
      assert.equal(env.button("Try again"), undefined, type);
      assert.equal(env.native(), undefined, type);
    }
  },
  async b() {
    const outcomes = {
      resolved: (call) => call.resolve(detail(ids[0], "image/png")),
      notFound: (call) => call.reject({ code: "artifacts.not_found" }),
      timeout: (call) => call.reject(new Error("request timed out"))
    };
    for (const [label, settle] of Object.entries(outcomes)) {
      const { env, call } = await failNative("image/png");
      settle(call);
      await flush();
      assert.ok(env.text().includes(DECODE), label);
      assert.ok(env.button("Try again"), label);
      assert.equal(env.note(), undefined, label);
    }
  },
  async c() {
    const actions = {
      unload: async (env) => { env.button("Unload media").click(); },
      next: async (env) => {
        env.button("Next").click();
        assert.equal(env.uiState.media.selectedArtifactId, ids[1]);
        assert.equal(env.calls.at(-1).id, ids[1]);
      },
      suspend: async (env) => { env.player.suspend(); },
      dispose: async (env) => { env.player.dispose(); }
    };
    for (const [label, act] of Object.entries(actions)) {
      const { env, call } = await failNative("video/mp4");
      await act(env);
      assert.ok(call.signal.aborted, `${label}: in-flight lookup aborted`);
      const draws = env.draws;
      const before = env.text();
      call.reject({ code: "artifacts.cleaned" });
      await flush();
      assert.equal(env.draws, draws, `${label}: stale completion redrew`);
      assert.equal(env.text(), before, label);
      assert.equal(env.note(), undefined, label);
      if (label === "next") {
        env.calls.at(-1).resolve(detail(ids[1], "video/mp4"));
        await flush();
        assert.ok(env.button("Load preview"), label);
        assert.equal(env.note(), undefined, label);
      }
      if (label === "suspend") {
        env.player.resume();
        assert.ok(env.button("Load preview"), label);
        assert.equal(env.note(), undefined, label);
      }
      if (label === "unload") assert.ok(env.button("Load preview"), label);
    }
  },
  async d() {
    const env = setup("audio/wav");
    env.calls[0].resolve(detail(ids[0], "audio/wav"));
    await flush();
    env.button("Load preview").click();
    env.button("Load waveform").click();
    assert.equal(env.peaks.length, 1);
    env.native().dispatch("error");
    assert.ok(env.text().includes("Checking media availability…"), "pending check shown");
    const draws = env.draws;
    env.peaks[0].resolve({ waveform: { duration_sec: 1, sample_rate: 8000, buckets: 1, peaks: [[-1, 1]] } });
    await flush();
    assert.ok(env.draws > draws, "a concurrent draw happened while the lookup was pending");
    assert.equal(env.created.audio, 1, "broken native element recreated");
    assert.equal(env.native(), undefined);
    assert.ok(!env.calls[1].signal.aborted);
    env.calls[1].reject({ code: "artifacts.cleaned" });
    await flush();
    assert.ok(env.note(), "cleaned note after concurrent draw");
    assert.equal(env.created.audio, 1);
    assert.equal(env.calls.length, 2, "no repeated lookup loop");
  }
};
await cases[CASE]();
"""


class MediaPlayerCleanedNoteTests(unittest.TestCase):
    def _node(self):
        try:
            return javascript_test_command()
        except (OSError, ValueError) as error:
            self.skipTest(f"no JavaScript runtime: {error}")

    def _run_case(self, case):
        result = subprocess.run(self._node() + ["--input-type=module", "-", case], cwd=UI,
                                input=SCRIPT, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])

    def test_node_check_app_js(self):
        result = subprocess.run(self._node() + ["--check", "app.js"], cwd=UI,
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_cleaned_after_native_error_shows_note(self):
        self._run_case("a")

    def test_b_other_outcomes_fall_back_to_decode_error(self):
        self._run_case("b")

    def test_c_unload_switch_suspend_dispose_abort_stale_lookup(self):
        self._run_case("c")

    def test_d_draw_during_lookup_does_not_recreate_element(self):
        self._run_case("d")


def test_cli64_media_player_cleaned_note():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MediaPlayerCleanedNoteTests)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors
