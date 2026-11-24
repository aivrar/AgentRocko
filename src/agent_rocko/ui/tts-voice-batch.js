"use strict";

import { nativeArtifactContentPath } from "./artifact-client.js";
import { TTS_CLIENT_LIMITS } from "./tts-client.js";

export const MAX_VOICE_BATCH = 32;
const TYPES = { wav: "audio/wav", mp3: "audio/mpeg", flac: "audio/flac", ogg: "audio/ogg", m4a: "audio/mp4" };
const ARTIFACT = /^sha256:[a-f0-9]{64}$/;

export function voiceFiles(files) {
  if (!Array.isArray(files) || !files.length || files.length > MAX_VOICE_BATCH) throw new TypeError("Select 1 to 32 audio files.");
  let total = 0;
  return files.map(file => {
    const mediaType = TYPES[String(file.name).split(".").pop().toLowerCase()];
    if (!mediaType || !Number.isSafeInteger(file.size) || file.size < 1 || file.size > TTS_CLIENT_LIMITS.maximumReferenceArtifactBytes) {
      throw new TypeError("Use WAV, MP3, FLAC, OGG or M4A files up to 50 MiB each.");
    }
    total += file.size;
    if (total > TTS_CLIENT_LIMITS.maximumReferenceArtifactTotalBytes) throw new TypeError("Voice batches are limited to 200 MiB total.");
    return { file, mediaType };
  });
}

/** Use the existing owned chunk upload/CAS authority without a project mutation. */
export async function uploadVoiceFile(application, { file, mediaType }, { signal, onProgress = () => {} } = {}) {
  const uploadId = "vme-upload-" + crypto.randomUUID().replaceAll("-", "");
  const invoke = (body, activeSignal = signal) => application.invoke("/vme/media-upload", {
    method: "POST", body, signal: activeSignal, timeoutMs: 120000
  });
  const limits = await invoke({ action: "capabilities" });
  if (limits.schema_version !== 1 || !Number.isSafeInteger(limits.maximum_chunk_bytes) ||
      limits.maximum_chunk_bytes < 1 || limits.maximum_chunk_bytes > 4 * 1024 * 1024 ||
      !limits.allowed_media_types?.includes(mediaType) || file.size > limits.maximum_file_bytes) throw new Error("This audio type or size is unavailable for managed upload.");
  const check = (value, offset) => {
    if (value.upload_id !== uploadId || value.size_bytes !== file.size || value.bytes_received !== offset ||
        !["active", "complete"].includes(value.state)) throw new Error("Voice upload identity or offset changed.");
    return value;
  };
  const active = () => { if (signal?.aborted) throw new DOMException("Voice upload stopped", "AbortError"); };
  let complete = false;
  try {
    active();
    check(await invoke({ action: "begin", upload_id: uploadId, media_type: mediaType, size_bytes: file.size }), 0);
    for (let offset = 0; offset < file.size;) {
      active();
      const bytes = new Uint8Array(await file.slice(offset, offset + limits.maximum_chunk_bytes).arrayBuffer());
      active();
      const sha256 = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(n => n.toString(16).padStart(2, "0")).join("");
      let binary = "";
      for (let index = 0; index < bytes.length; index += 32768) binary += String.fromCharCode(...bytes.subarray(index, index + 32768));
      const state = await invoke({ action: "chunk", upload_id: uploadId, offset, sha256, content: btoa(binary) });
      offset += bytes.length; check(state, offset); onProgress(offset, file.size);
    }
    active();
    const result = check(await invoke({ action: "finish", upload_id: uploadId }), file.size);
    if (result.state !== "complete" || !ARTIFACT.test(result.artifact_id)) throw new Error("Voice upload did not produce a verified artifact.");
    complete = true;
    return result.artifact_id;
  } finally {
    if (!complete) {
      // Abort only this owned staging session; a completed CAS artifact is retained.
      await invoke({ action: "abort", upload_id: uploadId }, AbortSignal.timeout(5000)).catch(() => {});
    }
  }
}

/** Stop on an unconfirmed item; retain each operation identity for inspection. */
export async function runVoiceBatch(items, perform, { signal, shouldStop = () => false, onProgress = () => {} } = {}) {
  if (!Array.isArray(items) || !items.length || items.length > MAX_VOICE_BATCH) throw new TypeError("Voice batches contain 1 to 32 items.");
  const results = [];
  for (const item of items) {
    if (signal?.aborted || shouldStop()) break;
    const record = { label: item.label, operation_id: item.operationId, status: "running" };
    results.push(record); onProgress(results);
    try { await perform(item, signal); record.status = "completed"; }
    catch (error) { record.status = "not confirmed"; record.message = String(error?.message || error); onProgress(results); break; }
    onProgress(results);
  }
  return { requested: items.length, completed: results.filter(row => row.status === "completed").length, results };
}

export function createVoiceAudition({ client, makeIdentity, audio = new Audio(), onChange = () => {} }) {
  let generation = 0, controller = null, disposed = false;
  audio.controls = true; audio.preload = "none";
  function stop() {
    generation++; controller?.abort(); controller = null;
    audio.pause(); audio.removeAttribute("src"); audio.load();
  }
  return {
    audio,
    stop,
    async play(filename) {
      if (disposed) return;
      stop(); const selected = generation; controller = new AbortController();
      onChange("Preparing preview...");
      try {
        const value = await client.importVoiceAudio({ filename, operationId: makeIdentity("tts-voice-preview"), signal: controller.signal });
        if (disposed || selected !== generation) return;
        audio.src = nativeArtifactContentPath(value.artifact.artifact_id);
        onChange(`Preview: ${filename}`);
        await audio.play();
      } catch (error) {
        if (!disposed && selected === generation) onChange(`Preview: ${error?.message || error}`);
      }
    },
    dispose() { disposed = true; stop(); }
  };
}
