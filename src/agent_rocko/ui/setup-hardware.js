"use strict";

import { validateHostResources } from "./operations-view-model.js";

// Shared by Welcome and the connection form. Unknown is never interpreted as absent.
export function readSetupHardware(result) {
  if (result?.schema_version !== 1) throw new Error("invalid hardware schema");
  const host = validateHostResources(result.host), gpu = result.gpu;
  if (!gpu || !["available", "unavailable"].includes(gpu.state) || gpu.source !== "nvidia-smi" || gpu.scope !== "visible_nvidia_devices" || !Array.isArray(gpu.devices) || gpu.devices.length > 64 ||
      (gpu.state === "unavailable" && (gpu.devices.length || gpu.observed_at_ns !== null || typeof gpu.reason !== "string" || gpu.reason.length > 64)) ||
      (gpu.state === "available" && (gpu.reason !== null || !Number.isFinite(gpu.observed_at_ns) || gpu.observed_at_ns <= 0)) ||
      gpu.devices.some(row => typeof row.id !== "string" || !row.id || row.id.length > 96 || typeof row.name !== "string" || !row.name || row.name.length > 256 || /[\u0000-\u001f\u007f]/.test(row.id + row.name) || !Number.isSafeInteger(row.vram_total_bytes) || row.vram_total_bytes <= 0 || !Number.isSafeInteger(row.vram_free_bytes) || row.vram_free_bytes < 0 || row.vram_free_bytes > row.vram_total_bytes) ||
      new Set(gpu.devices.map(row => row.id)).size !== gpu.devices.length) throw new Error("invalid GPU capacity");
  return { host, gpu };
}
