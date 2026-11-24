"use strict";

export function commitMediaSearchQuery(mediaState, value) {
  if (!mediaState || typeof mediaState !== "object" || Array.isArray(mediaState)) {
    throw new TypeError("mediaState must be an object");
  }
  if (typeof mediaState.query !== "string" || typeof value !== "string") {
    throw new TypeError("Media search queries must be strings");
  }
  if (mediaState.query === value) return false;
  mediaState.query = value;
  return true;
}

export function clearMediaPageFilters(mediaState) {
  if (!mediaState || typeof mediaState !== "object" || Array.isArray(mediaState)) {
    throw new TypeError("mediaState must be an object");
  }
  if (typeof mediaState.query !== "string" || typeof mediaState.family !== "string") {
    throw new TypeError("Media page filters must be strings");
  }
  if (mediaState.query === "" && mediaState.family === "all") return false;
  mediaState.query = "";
  mediaState.family = "all";
  return true;
}

// At most four metadata reads, matching the application client's read budget.
// One deadline and abort signal cover both metadata and the final atomic preview.
export async function previewMediaCurationBatch(client, artifactIds, desired, {
  signal = null, onProgress = () => {}, timeoutMs = 30000
} = {}) {
  if (!Array.isArray(artifactIds) || artifactIds.length < 1 || artifactIds.length > 64 ||
      new Set(artifactIds).size !== artifactIds.length) throw new RangeError("Select 1–64 distinct artifacts.");
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 30000) {
    throw new RangeError("Batch review deadline must be within 1–30000 ms.");
  }
  const controller = new AbortController();
  const abort = () => controller.abort(signal.reason);
  if (signal?.aborted) abort();
  else signal?.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(() => controller.abort(new DOMException(
    "Batch review timed out. Try a smaller selection or retry.", "TimeoutError"
  )), timeoutMs);
  const items = new Array(artifactIds.length);
  let next = 0;
  let completed = 0;
  const worker = async () => {
    while (next < artifactIds.length) {
      controller.signal.throwIfAborted();
      const index = next++;
      const artifactId = artifactIds[index];
      const detail = await client.readDetail(artifactId, { signal: controller.signal });
      controller.signal.throwIfAborted();
      items[index] = { artifactId, expectedRevision: detail.curation.revision,
        expectedChangeToken: detail.curation.change_token, desired };
      onProgress(++completed, artifactIds.length);
    }
  };
  const workers = Array.from({ length: Math.min(4, artifactIds.length) }, worker);
  try {
    await Promise.all(workers);
    controller.signal.throwIfAborted();
    return await client.previewCuration({ items, signal: controller.signal });
  } catch (error) {
    const reason = controller.signal.aborted ? controller.signal.reason : error;
    controller.abort(reason);
    await Promise.allSettled(workers);
    throw reason;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}
