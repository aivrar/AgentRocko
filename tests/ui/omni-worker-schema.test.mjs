import assert from "node:assert/strict";
import test from "node:test";
import { OmniClient } from "../../src/agent_rocko/ui/omni-client.js";

test("worker-specific schema includes exact identity and preserves cancellation", async () => {
  const signal = new AbortController().signal;
  const calls = [];
  const client = new OmniClient({ invoke: async (path, options) => {
    calls.push({path, options});
    return {schema_version:1,engine_id:"audio_lab",mode:"generate",streaming_supported:false,
      type:"object",additionalProperties:false,required:["prompt"],
      properties:{prompt:{type:"string"},sampler:{type:"string",enum:["euler","rk4"]}},
      private_paths_accepted:false,private_base64_accepted:false};
  }});
  const result = await client.schema("audio_lab", "generate", {workerId:"omni.audio_lab.a",signal});
  assert.deepEqual(result.properties.sampler.enum, ["euler","rk4"]);
  assert.deepEqual(calls[0].options.body, {action:"schema",engine_id:"audio_lab",mode:"generate",worker_id:"omni.audio_lab.a"});
  assert.equal(calls[0].options.signal, signal);
  await assert.rejects(client.schema("ace_step", "generate", {workerId:"omni.audio_lab.a"}), TypeError);
  assert.equal(calls.length, 1);
});
