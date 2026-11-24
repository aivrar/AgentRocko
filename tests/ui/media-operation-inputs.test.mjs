import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {readProducingOperationInputs, OPERATION_INPUT_PAGE_SIZE} from "../../src/agent_rocko/ui/media-operation-inputs.js";
import {artifactTypeLabel,artifactProducerLabel} from "../../src/agent_rocko/ui/ui-presentation.js";

const id = n => `sha256:${String(n).repeat(64)}`;
const manifest = {producer: "comfyui", operation_id: "original-producer", job_id: "comfy:original-producer",
  artifact_id: id(1), sha256: "1".repeat(64), size_bytes: 10, media_type: "image/png", parent_artifact_ids: []};
const input = (n = 1) => ({node_id: String(n), input_name: "image", artifact_id: id(2)});
const operation = () => ({operation_id: "original-producer", final_receipt: {
  artifact_ids: [id(1)], outputs: [{artifact_id: id(1), sha256: "1".repeat(64), size_bytes: 10, media_type: "image/png"}],
  input_artifacts: [input()]
}});

test("reads only the manifest's producing operation, without refresh, even for reused bytes", async () => {
  const calls = [], controller = new AbortController();
  const result = await readProducingOperationInputs(manifest, {status: async (...args) => {
    calls.push(args); return {operation: operation()};
  }}, {signal: controller.signal});
  assert.deepEqual(calls, [["original-producer", {refresh: false, signal: controller.signal}]]);
  assert.deepEqual(result.inputs, [{nodeId: "1", inputName: "image", artifactId: id(2)}]);
  assert.deepEqual(manifest.parent_artifact_ids, []);
});

test("requires exact recorded output membership and refuses mismatched receipt identities", async () => {
  for (const corrupt of [op => {op.operation_id = "later-producer";}, op => {op.final_receipt.artifact_ids = [];},
    op => {op.final_receipt.outputs = [];}, op => {op.final_receipt.outputs[0].sha256 = "2".repeat(64);},
    op => {op.final_receipt.outputs[0].size_bytes++;}, op => {op.final_receipt.outputs[0].media_type = "video/mp4";}]) {
    const op = operation(); corrupt(op);
    await assert.rejects(readProducingOperationInputs(manifest, {status: async () => ({operation: op})}), /does not match/);
  }
});

test("preserves access denial, cancellation and unknown older evidence", async () => {
  const denied = new Error("not accessible");
  await assert.rejects(readProducingOperationInputs(manifest, {status: async () => {throw denied;}}), e => e === denied);
  const aborted = new DOMException("cancelled", "AbortError");
  await assert.rejects(readProducingOperationInputs(manifest, {status: async () => {throw aborted;}}), e => e === aborted);
  const op = operation(); delete op.final_receipt.input_artifacts;
  assert.equal((await readProducingOperationInputs(manifest, {status: async () => ({operation: op})})).status, "unrecorded");
  op.final_receipt.input_artifacts = [];
  assert.deepEqual((await readProducingOperationInputs(manifest, {status: async () => ({operation: op})})).inputs, []);
  assert.equal(await readProducingOperationInputs({...manifest, producer: "different"}, {status: assert.fail}), null);
});

test("rejects malformed, duplicate and oversized input bindings", async () => {
  for (const rows of [[{...input(), artifact_id: "<script>"}], [{...input(), node_id: "/escape"}],
    [{...input(), input_name: "filename"}], [input(), input()], Array.from({length: 4097}, (_, i) => input(i))]) {
    const op = operation(); op.final_receipt.input_artifacts = rows;
    await assert.rejects(readProducingOperationInputs(manifest, {status: async () => ({operation: op})}), /does not match/);
  }
});

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const start = source.indexOf("function renderMediaLineage()");
const end = source.indexOf("function mountApiSnapshot(", start);
assert.ok(start > 0 && end > start);
const settle = () => new Promise(resolve => setImmediate(resolve));

function screen({readInputs, readDetail = async () => ({manifest})}) {
  let root;
  class Node {
    constructor(tag, css = "", text = "") {this.tag = tag; this.className = css; this.textContent = text; this.children = []; this.dataset = {}; this.events = {};}
    append(...children) {this.children.push(...children);}
    replaceWith(value) {root = value;}
    setAttribute() {}
    addEventListener(name, fn) {this.events[name] = fn;}
  }
  const state = {media: {selectedArtifactId: id(1)}};
  const dependencies = {element: (...args) => new Node(...args), elements: {workspacePanel: {replaceChildren: value => {root = value;}}},
    uiState: state, currentWorkspaceFocusKey: () => null, restoreWorkspaceFocus() {}, mediaNavigationActions: () => new Node("nav"),
    mediaArtifactTitle: () => "Saved image", artifactTypeLabel,artifactProducerLabel,stateList: () => new Node("dl"), formatBytes: String, formatNanosecondTime: String,
    artifactClient: {readDetail}, comfyClient: {}, readProducingOperationInputs: readInputs, OPERATION_INPUT_PAGE_SIZE, AbortController};
  const mount = vm.runInNewContext(`${source.slice(start, end)}; renderMediaLineage`, dependencies);
  const lifecycle = mount();
  const nodes = () => {const result = []; const walk = node => {if (!node) return; result.push(node); (node.children || []).forEach(walk);}; walk(root); return result;};
  return {lifecycle, nodes, state, text: () => nodes().map(n => n.textContent).join("\n")};
}

test("Lineage pages bindings and navigates inputs without inventing manifest parents", async () => {
  const seen = [];
  const ui = screen({readDetail: async selected => {seen.push(selected); return {manifest: selected === id(1) ? manifest : {...manifest, artifact_id: selected, producer: "other"}};},
    readInputs: async selected => selected.producer === "other" ? null : ({status: "recorded", inputs: Array.from({length: 21}, (_, i) => ({nodeId: String(i), inputName: "image", artifactId: id(2)}))})});
  await settle();
  assert.match(ui.text(), /No direct parents are recorded/);
  assert.match(ui.text(), /Bindings 1-20 of 21/);
  assert.equal(ui.nodes().filter(n => n.dataset.focusKey?.startsWith("media.lineage.input.")).length, 20);
  ui.nodes().find(n => n.textContent === "Next input bindings").events.click();
  assert.match(ui.text(), /Bindings 21-21 of 21/);
  ui.nodes().find(n => n.dataset.focusKey === "media.lineage.input.20").events.click();
  await settle();
  assert.deepEqual(seen, [id(1), id(2)]);
  ui.nodes().find(n => n.textContent === "Back").events.click();
  await settle();
  assert.equal(seen.at(-1), id(1));
  assert.match(ui.text(), /Bindings 1-20 of 21/);
  ui.lifecycle.dispose();
});

test("unavailable operation does not hide the accessible manifest or parents", async () => {
  const ui = screen({readInputs: async () => {throw new Error("denied");}});
  await settle();
  assert.match(ui.text(), /Operation inputs are unavailable/);
  assert.match(ui.text(), /Direct recorded parents/);
  assert.doesNotMatch(ui.text(), /Lineage is unavailable for this artifact/);
  ui.lifecycle.dispose();
});

test("late operation reads cannot replace a suspended or disposed view", async () => {
  let resolve, signal;
  const ui = screen({readInputs: async (_manifest, _client, options) => {
    signal = options.signal; return new Promise(done => {resolve = done;});
  }});
  await settle();
  ui.lifecycle.suspend();
  assert.equal(signal.aborted, true);
  resolve({status: "recorded", inputs: [input()]});
  await settle();
  assert.doesNotMatch(ui.text(), /Inputs of producing operation/);
  ui.lifecycle.dispose();
});


test("supported audio and video selectors retain exact producing-operation evidence", async () => {
  for (const inputName of ["audio", "file"]) {
    const op = operation(); op.final_receipt.input_artifacts = [{...input(), input_name: inputName}];
    const calls = [];
    const result = await readProducingOperationInputs(manifest, {status: async (...args) => {calls.push(args); return {operation: op};}});
    assert.deepEqual(result.inputs, [{nodeId: "1", inputName, artifactId: id(2)}]);
    assert.deepEqual(calls, [["original-producer", {refresh: false, signal: null}]]);
    op.final_receipt.input_artifacts.push({...input(), input_name: inputName});
    await assert.rejects(readProducingOperationInputs(manifest, {status: async () => ({operation: op})}), /does not match/);
  }
});
