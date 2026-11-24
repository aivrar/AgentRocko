import assert from "node:assert/strict";
import test from "node:test";
import { voiceFiles, uploadVoiceFile, runVoiceBatch, createVoiceAudition } from "../../src/agent_rocko/ui/tts-voice-batch.js";

test("voice batch stops after an unconfirmed effect and retains each identity", async () => {
  const calls = [], progress = [];
  const items = [1, 2, 3].map(n => ({ label: `${n}.wav`, operationId: `voice-${n}` }));
  const result = await runVoiceBatch(items, async item => {
    calls.push(item.operationId);
    if (item.operationId === "voice-2") throw Error("Lost response after effect");
  }, { onProgress: rows => progress.push(structuredClone(rows)) });
  assert.deepEqual(calls, ["voice-1", "voice-2"]);
  assert.equal(result.completed, 1);
  assert.equal(result.results[1].status, "not confirmed");
  assert.equal(result.results[1].operation_id, "voice-2");
  assert.equal(progress.at(-1).length, 2);
  let stop = false;
  const stopped = await runVoiceBatch(items, async () => { stop = true; }, { shouldStop: () => stop });
  assert.equal(stopped.completed, 1);
});

test("voice files validate the entire batch before upload", () => {
  assert.equal(voiceFiles([{ name: "First.WAV", size: 100 }])[0].mediaType, "audio/wav");
  assert.throws(() => voiceFiles([{ name: "image.png", size: 100 }]));
  assert.throws(() => voiceFiles(Array.from({ length: 33 }, () => ({ name: "small.wav", size: 1 }))));
  assert.throws(() => voiceFiles([{ name: "large.wav", size: 51 * 1024 * 1024 }]));
  assert.throws(() => voiceFiles(Array.from({ length: 5 }, () => ({ name: "large.wav", size: 50 * 1024 * 1024 }))));
});

test("voice upload checks chunk identity and aborts only its own staging on failure", async () => {
  const file = new File([new Uint8Array([1, 2, 3, 4, 5])], "voice.wav", { type: "audio/wav" });
  const calls = [];
  let received = 0, mismatch = false;
  const app = { invoke: async (path, { body }) => {
    assert.equal(path, "/vme/media-upload"); calls.push(body);
    if (body.action === "capabilities") return { schema_version: 1, maximum_chunk_bytes: 3, maximum_file_bytes: 100, allowed_media_types: ["audio/wav"] };
    if (body.action === "begin") received = 0;
    if (body.action === "chunk") { assert.equal(body.offset, received); received += atob(body.content).length; }
    if (body.action === "abort") return {};
    return { upload_id: mismatch && body.action === "chunk" ? "other-upload" : body.upload_id,
      size_bytes: 5, bytes_received: received, state: body.action === "finish" ? "complete" : "active", artifact_id: "sha256:" + "a".repeat(64) };
  } };
  assert.equal(await uploadVoiceFile(app, { file, mediaType: "audio/wav" }), "sha256:" + "a".repeat(64));
  assert.deepEqual(calls.map(row => row.action), ["capabilities", "begin", "chunk", "chunk", "finish"]);
  assert.equal(calls[2].sha256.length, 64);
  mismatch = true;
  await assert.rejects(uploadVoiceFile(app, { file, mediaType: "audio/wav" }), /identity/);
  assert.equal(calls.at(-1).action, "abort");
  assert.equal(calls.at(-1).upload_id, calls.at(-2).upload_id);
});

test("stopping an audition prevents a late response from playing; dispose releases audio", async () => {
  let resolve;
  const played = [];
  const audio = { pause() {}, load() {}, removeAttribute() { this.src = ""; }, play: async function() { played.push(this.src); } };
  const client = { importVoiceAudio: () => new Promise(done => { resolve = done; }) };
  const audition = createVoiceAudition({ client, audio, makeIdentity: () => "preview" });
  const first = audition.play("old.wav");
  audition.stop(); resolve({ artifact: { artifact_id: "sha256:" + "a".repeat(64) } }); await first;
  assert.deepEqual(played, []);
  const next = audition.play("new.wav");
  resolve({ artifact: { artifact_id: "sha256:" + "b".repeat(64) } }); await next;
  assert.equal(played.length, 1);
  assert.match(played[0], /^\/api\/ui\/v1\/artifacts\/sha256%3A/);
  audition.dispose(); assert.equal(audio.src, "");
});
