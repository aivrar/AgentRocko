// Decorative previews only: one decoder, visible tiles, bounded sources/cache.
// Full playback and explicit previews continue to use the existing Media controls.
const cache = new Map();
let cachedBytes = 0;
const MAX_CACHE_BYTES = 8 * 1024 * 1024;
const MAX_CACHE_ITEMS = 64;
export const THUMBNAIL_LIMITS = Object.freeze({ imageBytes: 16 * 1024 * 1024,
  videoBytes: 64 * 1024 * 1024, pixels: 20_000_000, deadlineMs: 5000 });
function remember(key, value) {
  if (value.length > 128 * 1024) return;
  if (cache.has(key)) { cachedBytes -= cache.get(key).length * 2; cache.delete(key); }
  cache.set(key, value); cachedBytes += value.length * 2;
  while (cache.size > MAX_CACHE_ITEMS || cachedBytes > MAX_CACHE_BYTES) {
    const first = cache.keys().next().value; cachedBytes -= cache.get(first).length * 2; cache.delete(first);
  }
}
export function thumbnailKind(artifact) {
  if (!Number.isSafeInteger(artifact.size_bytes) || artifact.size_bytes <= 0) return null;
  if (/^image\/(png|jpeg|webp|gif|avif)$/.test(artifact.media_type) && artifact.size_bytes <= THUMBNAIL_LIMITS.imageBytes) return "image";
  if (/^video\/(mp4|webm|ogg)$/.test(artifact.media_type) && artifact.size_bytes <= THUMBNAIL_LIMITS.videoBytes) return "video";
  return null;
}
export function decodeThumbnail({ kind, url, signal, documentRef = document }) {
  return new Promise((resolve, reject) => {
    const media = documentRef.createElement(kind === "image" ? "img" : "video");
    let done = false;
    const finish = (error, value) => {
      if (done) return; done = true; clearTimeout(timer); signal.removeEventListener("abort", abort);
      media.onload = media.onerror = media.onloadeddata = media.onseeked = null;
      if (kind === "video") media.pause();
      media.removeAttribute("src"); if (kind === "video") media.load();
      if (error) reject(error); else resolve(value);
    };
    const abort = () => finish(new DOMException("Thumbnail cancelled", "AbortError"));
    const timer = setTimeout(() => finish(new Error("Thumbnail decoder timed out")), THUMBNAIL_LIMITS.deadlineMs);
    const capture = () => {
      try {
        const width = media.naturalWidth || media.videoWidth, height = media.naturalHeight || media.videoHeight;
        if (!width || !height || width * height > THUMBNAIL_LIMITS.pixels) throw new Error("Thumbnail dimensions exceed budget");
        const scale = Math.min(1, 320 / width, 180 / height), canvas = documentRef.createElement("canvas");
        canvas.width = Math.max(1, Math.round(width * scale)); canvas.height = Math.max(1, Math.round(height * scale));
        canvas.getContext("2d").drawImage(media, 0, 0, canvas.width, canvas.height);
        finish(null, canvas.toDataURL("image/jpeg", 0.75)); canvas.width = canvas.height = 0;
      } catch (error) { finish(error); }
    };
    media.onerror = () => finish(new Error("Preview unavailable"));
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) { abort(); return; }
    if (kind === "video") {
      media.preload = "auto"; media.muted = true; media.playsInline = true;
      media.onloadeddata = () => {
        media.onloadeddata = null;
        const time = Number.isFinite(media.duration) ? Math.min(0.5, media.duration / 2) : 0;
        if (time > 0) { media.onseeked = capture; media.currentTime = time; } else capture();
      };
    } else media.onload = capture;
    media.src = url;
  });
}
export function createMediaThumbnails({ contentPath, documentRef = document,
  Observer = globalThis.IntersectionObserver, decode = decodeThumbnail } = {}) {
  const waiting = new Map(), queue = [], attempted = new Set();
  let sourceBytes = 0;
  let current = null, stopped = false, generation = 0;
  const apply = (node, value) => {
    if (!node.isConnected || stopped) return;
    const image = documentRef.createElement("img"); image.alt = ""; image.src = value;
    image.width = 320; image.height = 180; image.decoding = "async"; node.replaceChildren(image);
  };
  async function pump() {
    if (current || stopped || documentRef.hidden) return;
    const item = queue.shift(); if (!item) return;
    if (!item.node.isConnected) { pump(); return; }
    const rect = item.node.getBoundingClientRect?.();
    const viewport = documentRef.documentElement?.clientHeight;
    if (rect && viewport && (rect.bottom < -80 || rect.top > viewport + 80)) {
      waiting.set(item.node, item); observer.observe(item.node); pump(); return;
    }
    const saved = cache.get(item.artifact.artifact_id);
    if (saved) { cache.delete(item.artifact.artifact_id); cache.set(item.artifact.artifact_id, saved); apply(item.node, saved); pump(); return; }
    if (attempted.has(item.artifact.artifact_id) || sourceBytes + item.artifact.size_bytes > 96 * 1024 * 1024) { pump(); return; }
    attempted.add(item.artifact.artifact_id); sourceBytes += item.artifact.size_bytes;
    const controller = new AbortController(), epoch = generation; current = controller;
    try {
      const value = await decode({ kind: item.kind, url: contentPath(item.artifact.artifact_id), signal: controller.signal, documentRef });
      if (!controller.signal.aborted && generation === epoch) {
        remember(item.artifact.artifact_id, value); apply(item.node, value);
      }
    } catch { /* Keep the type icon; decorative preview failures never block Media. */ }
    finally {
      if (controller.signal.aborted || generation !== epoch) {
        attempted.delete(item.artifact.artifact_id);
        sourceBytes = Math.max(0, sourceBytes - item.artifact.size_bytes);
      }
      if (current === controller) current = null;
      pump();
    }
  }
  const observer = Observer ? new Observer(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const item = waiting.get(entry.target); if (!item) continue;
      waiting.delete(entry.target); observer.unobserve(entry.target); queue.push(item);
    }
    pump();
  }, { rootMargin: "80px" }) : null;
  function reset() { generation++; observer?.disconnect(); waiting.clear(); queue.length = 0; current?.abort(); }
  function visibility() { if (documentRef.hidden) reset(); }
  documentRef.addEventListener("visibilitychange", visibility);
  return {
    observe(node, artifact) {
      const kind = thumbnailKind(artifact); if (stopped || !kind) return;
      const value = cache.get(artifact.artifact_id);
      if (value && node.isConnected) { cache.delete(artifact.artifact_id); cache.set(artifact.artifact_id, value); apply(node, value); return; }
      if (!observer || waiting.size + queue.length >= 128) return;
      waiting.set(node, { node, artifact, kind }); observer.observe(node);
    },
    reset,
    dispose() { stopped = true; reset(); documentRef.removeEventListener("visibilitychange", visibility); },
  };
}
