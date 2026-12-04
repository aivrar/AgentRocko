"""Downloaded multi-file Hub repositories fold into one Library card (LP3 / CLI53)."""

from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


UI = Path(__file__).resolve().parents[1] / "ui"

GROUPING_SCRIPT = r"""
import assert from "node:assert/strict";
const mod = await import("./model-workspaces.js");
assert.equal(typeof mod.groupDownloadedLocalModels, "function", "groupDownloadedLocalModels must be exported");
const group = mod.groupDownloadedLocalModels;
assert.deepEqual(group([]), []);
assert.deepEqual(group(null), []);
assert.deepEqual(group(undefined), []);
const R1 = "a".repeat(40), R2 = "b".repeat(40);
const f = (filename, repository_id, revision, size_bytes) => ({ filename, repository_id, revision, size_bytes, source_origin: "https://huggingface.co" });
const ggufA = f("q4.GGUF", "org/mixed", R1, 10);
const ggufB = f("q8.gguf", "org/mixed", R1, 20);
const ninferA = f("one.ninfer", "org/mixed", R1, 30);
const ninferB = f("two.ninfer", "org/mixed", R1, 40);
const lone = f("config.json", "org/lone", R1, 5);
const loose = { filename: "loose.bin", repository_id: null, revision: null, size_bytes: 7, source_origin: "https://example.com" };
const blank = f("blank.bin", "   ", R1, 8);
const readme = f("README.md", "ACE-Step/ACE-Step-v1-3.5B", R1, 100);
const config = f("config.json", "ACE-Step/ACE-Step-v1-3.5B", R1, 200);
const weights = f("model.safetensors", "ACE-Step/ACE-Step-v1-3.5B", R1, 3000);
const bad = f("odd.bin", "ACE-Step/ACE-Step-v1-3.5B", R1, -5);
const newer = f("README.md", "ACE-Step/ACE-Step-v1-3.5B", R2, 1);
const newerCfg = f("config.json", "ACE-Step/ACE-Step-v1-3.5B", R2, 2);
const input = [ggufA, readme, ggufB, ninferA, lone, config, newer, loose, ninferB, weights, blank, bad, newerCfg];
const out = group(input);
assert.deepEqual(out.map(x => x.kind), ["file", "repository", "file", "file", "file", "repository", "file", "file", "file"]);
assert.deepEqual(out.filter(x => x.kind === "file").map(x => x.model),
  [ggufA, ggufB, ninferA, lone, loose, ninferB, blank]);
const ace = out[1];
assert.equal(ace.repository_id, "ACE-Step/ACE-Step-v1-3.5B");
assert.equal(ace.revision, R1);
assert.equal(ace.source_origin, "https://huggingface.co");
assert.deepEqual(ace.files, [readme, config, weights, bad]);
assert.equal(ace.total_size_bytes, 3300);
const aceNew = out[5];
assert.equal(aceNew.revision, R2);
assert.deepEqual(aceNew.files, [newer, newerCfg]);
assert.equal(aceNew.total_size_bytes, 3);
// Collision-free key: a repository id with JSON-ish characters does not merge with another tuple.
const tricky = group([f("a.json", "x", "y", 1), f("b.json", "x", "y", 1), f("c.json", "x\",\"y", "", 1)]);
assert.deepEqual(tricky.map(x => x.kind), ["repository", "file"]);
console.log("grouping ok");
"""

MOUNT_SCRIPT = r"""
import assert from "node:assert/strict";
class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.className = "";
    this.dataset = {}; this.listeners = {}; this.text = ""; this.parent = null; this.hidden = false;
    this.classList = { add: (...c) => { this.className = [this.className, ...c].filter(Boolean).join(" "); },
      remove: () => {}, toggle: () => {}, contains: (c) => this.className.split(/\s+/).includes(c) };
  }
  set textContent(value) { this.children = []; this.text = String(value); }
  get textContent() { return this.text + this.children.map(x => x.textContent).join(""); }
  get firstElementChild() { return this.children.find(x => x.tagName !== "#TEXT") ?? null; }
  get lastElementChild() { return this.children.filter(x => x.tagName !== "#TEXT").at(-1) ?? null; }
  append(...items) { for (const item of items) { if (typeof item === "string") { const t = new Node("#text"); t.text = item; item = t; } item.parent = this; this.children.push(item); } }
  appendChild(item) { this.append(item); return item; }
  prepend(...items) { const old = this.children; this.children = []; this.append(...items); this.children.push(...old); }
  replaceChildren(...items) { this.text = ""; this.children = []; this.append(...items); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(x => x !== this); this.parent = null; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  getAttribute(key) { return this.attributes[key] ?? null; }
  removeAttribute(key) { delete this.attributes[key]; }
  hasAttribute(key) { return key in this.attributes; }
  toggleAttribute(key, force) { if (force ?? !(key in this.attributes)) this.attributes[key] = ""; else delete this.attributes[key]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener() {}
  dispatch(type) { for (const fn of this.listeners[type] || []) fn({ type, target: this, preventDefault() {} }); }
  focus() {} scrollIntoView() {} closest() { return null; }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n === ROOT; }
  get style() { throw Error("inline style forbidden"); }
  set innerHTML(value) { throw Error("HTML interpretation forbidden"); }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  matches(sel) {
    if (sel.startsWith(".")) return this.className.split(/\s+/).includes(sel.slice(1));
    const attr = /^\[([a-z-]+)\]$/.exec(sel);
    if (attr) {
      const name = attr[1];
      if (name.startsWith("data-")) {
        const key = name.slice(5).replace(/-([a-z])/g, (_m, c) => c.toUpperCase());
        return key in this.dataset || name in this.attributes;
      }
      return name in this.attributes;
    }
    return this.tagName === sel.toUpperCase();
  }
  querySelectorAll(sel) { return this.all().filter(n => n.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
}
const ROOT = new Node("main");
const documentRef = { createElement: (tag) => new Node(tag), createTextNode: (t) => { const n = new Node("#text"); n.text = t; return n; } };
globalThis.document = documentRef;
const { createModelWorkspaceRenderers } = await import("./model-workspaces.js");
const R = "c".repeat(40), S = (d) => d.repeat(64);
const hub = (filename, size, digit) => ({
  source_kind: "huggingface", repository_id: "ACE-Step/ACE-Step-v1-3.5B", revision: R, source_origin: "https://huggingface.co",
  filename, size_bytes: size, sha256: S(digit), single_copy_shared_cache: true,
  binding: { kind: "huggingface_file", repository_id: "ACE-Step/ACE-Step-v1-3.5B", revision: R, filename, sha256: S(digit) }
});
const gguf = { ...hub("qwen-q4.gguf", 4096, "1"), repository_id: "org/qwen-gguf",
  binding: { kind: "huggingface_file", repository_id: "org/qwen-gguf", revision: R, filename: "qwen-q4.gguf", sha256: S("1") } };
const standalone = { source_kind: "direct_url", repository_id: null, revision: null, source_origin: "https://example.com",
  filename: "voice.onnx", size_bytes: 2048, sha256: S("5"), single_copy_shared_cache: true,
  binding: { kind: "product_artifact", artifact_id: "sha256:" + S("5") } };
const models = [gguf, hub("README.md", 100, "2"), hub("config.json", 200, "3"), hub("model.safetensors", 3000, "4"), standalone];
const calls = [];
const replies = {
  "/models/catalog": () => ({ schema_version: 1, models: [] }),
  "presets": () => ({ schema_version: "1.0.0", presets: [], preset_count: 0, executes_commands: false, mutates_state: false, starts_models: false }),
  "downloads": () => ({ schema_version: 1, single_copy_shared_cache: true, downloads: [], returned: 0, active: 0, queue_depth: 0, queue_max: 4, worker_count: 1 }),
  "inventory": () => ({ schema_version: 1, single_copy_shared_cache: true, models, returned: models.length, has_more: false }),
};
const applicationClient = { async invoke(path, options = {}) {
  const action = options.body?.action;
  calls.push({ path, action, body: options.body });
  if (action === "remove_review") throw new Error("review unavailable in test");
  const reply = replies[path] ?? replies[action];
  if (!reply) throw new Error("unexpected request " + path + " " + action);
  return reply();
} };
const apiClient = { async discover() { return { capabilities: [{ capability_id: "models.catalog", authorized: true,
  status: { availability: "available", lifecycle_state: "ready", accepts_requests: true, reason: null } }] }; } };
const renderers = createModelWorkspaceRenderers({
  panel: () => ROOT, applicationClient, apiClient, componentsClient: { firstRun() {} }, navigate() {},
  makeIdentity: (prefix) => prefix + "-1", reportError(context, error) { throw error; }, documentRef
});
const settle = async () => { for (let i = 0; i < 50; i += 1) await new Promise(r => setImmediate(r)); };
const mounted = renderers.library();
try {
  await settle();
  const local = ROOT.querySelectorAll("details").find(d => d.children[0]?.textContent.startsWith("Downloaded local models"));
  assert.ok(local, "Downloaded local models panel is rendered");
  assert.equal(local.children[0].textContent, "Downloaded local models (5)");
  const grid = local.children.find(c => c.className === "models-route-grid");
  const cards = grid.children.filter(c => c.className.split(/\s+/).includes("models-route-card"));
  assert.equal(cards.length, 3, "gguf + one repository card + standalone");
  const titles = cards.map(c => c.children.find(x => x.tagName === "H3").textContent);
  assert.deepEqual(titles, ["qwen-q4.gguf", "ACE-Step/ACE-Step-v1-3.5B", "voice.onnx"]);
  assert.ok(!titles.includes("README.md"), "README.md is not a top-level model card");
  const buttons = (node) => node.querySelectorAll("button").map(b => b.textContent);
  assert.ok(buttons(cards[0]).includes("Use in Load local"));
  assert.ok(buttons(cards[0]).includes("Remove"));
  assert.deepEqual(buttons(cards[2]), ["Remove"]);
  const repo = cards[1];
  const rows = repo.querySelectorAll("dt").map(dt => [dt.textContent, dt.parent.children[1].textContent]);
  assert.deepEqual(rows, [["Source", "ACE-Step/ACE-Step-v1-3.5B"], ["Commit", R], ["Files", "3 files"],
    ["Total size", "3.22 KiB"], ["Storage", "Shared single copy"]]);
  const files = repo.querySelector("details");
  assert.ok(files, "repository files are in a details section");
  assert.equal(files.className, "creator-advanced");
  assert.ok(!files.open && !("open" in files.attributes), "files list starts closed");
  assert.equal(files.children[0].textContent, "Files (3)");
  assert.ok(files.textContent.includes("README.md") && files.textContent.includes("model.safetensors"));
  const removes = files.querySelectorAll("button").filter(b => b.textContent === "Remove");
  assert.equal(removes.length, 3);
  assert.ok(removes.every(b => b.disabled === false));
  assert.deepEqual(buttons(repo).filter(t => t === "Use in Load local"), []);
  for (const [index, button] of removes.entries()) {
    button.dispatch("click");
    await settle();
    const review = calls.filter(c => c.action === "remove_review");
    assert.equal(review.length, index + 1);
    assert.equal(review[index].body.binding.filename, ["README.md", "config.json", "model.safetensors"][index]);
  }
  for (const node of ROOT.all()) assert.ok(!("style" in node.attributes), "no inline style attributes");
  console.log("mount ok");
} finally {
  mounted.dispose();
}
"""


class DownloadedModelsRepositoryGroupingTests(unittest.TestCase):
    def run_node(self, args, script=None):
        result = subprocess.run(javascript_test_command() + args, cwd=UI, input=script,
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
        return result.stdout

    def test_node_check_model_workspaces(self):
        self.run_node(["--check", "model-workspaces.js"])

    def test_group_downloaded_local_models(self):
        self.assertIn("grouping ok", self.run_node(["--input-type=module"], GROUPING_SCRIPT))

    def test_library_renders_one_card_per_repository(self):
        self.assertIn("mount ok", self.run_node(["--input-type=module"], MOUNT_SCRIPT))


def test_cli53_downloaded_models_repo_grouping():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DownloadedModelsRepositoryGroupingTests)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors
