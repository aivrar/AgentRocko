import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {OmniClient, OmniClientError} from "../../src/agent_rocko/ui/omni-client.js";

const definition = JSON.parse(readFileSync(new URL("../../config/product/omni-engines.json", import.meta.url))).engines.find(engine => engine.engine_id === "audio_lab");
const record = () => ({definition: structuredClone(definition), component_status: "installed", workers: [],
  runtime_ready: false, generic_worker_supervision_available: true, weighted_runtime_qualified: false,
  variant_content: [{variant_id: "sao-open-1.0", content_present: true, loader_format: "diffusers", validation: "loader_files_present"},
    {variant_id: "sao-open-small", content_present: false, loader_format: "native", validation: "loader_files_present"}]});

test("catalog keeps content presence distinct from a loaded or qualified runtime", async () => {
  const client = new OmniClient({invoke: async () => ({schema_version: 1, engines: [record()]})});
  const result = await client.catalog();
  assert.equal(result.engines[0].variant_content[0].content_present, true);
  assert.equal(result.engines[0].variant_content[1].content_present, false);
  assert.equal(result.engines[0].runtime_ready, false);
  assert.equal(result.engines[0].weighted_runtime_qualified, false);
});

for (const [name, corrupt] of [
  ["unknown variant", item => item.variant_content[0].variant_id = "not-a-variant"],
  ["nonboolean presence", item => item.variant_content[0].content_present = "true"],
  ["invalid format", item => item.variant_content[0].loader_format = "any"],
  ["overstated validation", item => item.variant_content[0].validation = "qualified"],
  ["duplicate variant", item => item.variant_content.push(item.variant_content[0])],
]) {
  test(`client refuses invalid variant content: ${name}`, async () => {
    const item = record(); corrupt(item);
    const client = new OmniClient({invoke: async () => item});
    await assert.rejects(client.engine("audio_lab"), OmniClientError);
  });
}

test("older catalog without content facts remains accepted", async () => {
  const item = record(); delete item.variant_content;
  const client = new OmniClient({invoke: async () => item});
  assert.equal((await client.engine("audio_lab")).definition.engine_id, "audio_lab");
});

const partialRecord = () => {
  const item = record();
  item.variant_content.shift();
  item.variant_content_errors = [{variant_id: "sao-open-1.0", code: "omni.variant_content_unavailable"}];
  return item;
};

test("failed optional content check stays unknown while other facts remain usable", async () => {
  const client = new OmniClient({invoke: async () => ({schema_version: 1, engines: [partialRecord()]})});
  const item = (await client.catalog()).engines[0];
  assert.equal(item.variant_content_errors[0].variant_id, "sao-open-1.0");
  assert.equal(item.variant_content.some(value => value.variant_id === "sao-open-1.0"), false);
  assert.equal(item.variant_content[0].content_present, false);
  assert.equal(item.runtime_ready, false);
  assert.equal(item.weighted_runtime_qualified, false);
});

for (const [name, corrupt] of [
  ["unknown error variant", item => item.variant_content_errors[0].variant_id = "not-a-variant"],
  ["duplicate error", item => item.variant_content_errors.push(item.variant_content_errors[0])],
  ["contradictory presence", item => item.variant_content_errors[0].variant_id = "sao-open-small"],
  ["arbitrary error details", item => item.variant_content_errors[0].code = "/private/model/path"],
  ["non-list errors", item => item.variant_content_errors = null],
]) {
  test(`client refuses invalid optional failure: ${name}`, async () => {
    const item = partialRecord(); corrupt(item);
    const client = new OmniClient({invoke: async () => item});
    await assert.rejects(client.engine("audio_lab"), OmniClientError);
  });
}
