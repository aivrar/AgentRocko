// One tab-owned download. Persist identities only; navigation grants no permission.
const KEY = "ar.pending-pack-acquisition.v1";
const id = value => typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/.test(value);
function restore(storage) {
  try {
    const raw = storage?.getItem(KEY);
    if (!raw || raw.length > 2048) return null;
    const value = JSON.parse(raw);
    if (!value || Object.keys(value).sort().join(",") !== "operationId,request,reviewSha256" ||
        !id(value.operationId) || !/^[a-f0-9]{64}$/.test(value.reviewSha256) ||
        (value.request !== null && (!id(value.request?.requestId) || !id(value.request?.sessionId) ||
          Object.keys(value.request).sort().join(",") !== "requestId,sessionId"))) return null;
    return value;
  } catch { return null; }
}

export class PackAcquisitionController {
  constructor(client, { storage = globalThis.sessionStorage } = {}) {
    this.client = client; this.storage = storage; this.listeners = new Set();
    this.pending = restore(storage); this.controller = null; this.control = null; this.read = null;
    this.phase = this.pending ? "unconfirmed" : "idle"; this.error = null; this.receipt = null;
  }
  snapshot() {
    return { pending: this.pending, phase: this.phase, error: this.error,
      receipt: this.receipt, cancelling: this.control !== null, checking: this.read !== null };
  }
  subscribe(listener) { this.listeners.add(listener); return () => this.listeners.delete(listener); }
  changed() {
    try {
      if (this.pending) this.storage?.setItem(KEY, JSON.stringify(this.pending));
      else this.storage?.removeItem(KEY);
    } catch { /* The exact in-memory handle remains usable in this tab. */ }
    for (const listener of this.listeners) {
      try { listener(this.snapshot()); } catch { /* View errors cannot cancel acquisition cleanup. */ }
    }
  }
  async start(options) {
    if (this.pending || this.controller) throw new Error("Check the previous download before starting another.");
    const handle = { operationId: options.operationId, reviewSha256: options.review.review_sha256, request: null };
    const controller = new AbortController();
    this.pending = handle; this.controller = controller; this.phase = "queued";
    this.error = null; this.receipt = null; this.changed();
    try {
      const receipt = await this.client.acquirePack({ ...options, signal: controller.signal,
        onRequest: request => {
          handle.request = { requestId: request.requestId, sessionId: request.sessionId };
          this.phase = "running"; this.changed();
        } });
      this.receipt = receipt; this.phase = "completed"; this.pending = null;
      return receipt;
    } catch (error) {
      if (this.pending !== handle) throw error; // A terminal read already reconciled this request.
      this.error = error;
      // These outcomes prove no outstanding acquisition. All other lost/error
      // responses retain the exact handle until terminal cleanup is observed.
      if (!handle.request || ["components.cancelled", "components.busy"].includes(error?.code)) {
        this.pending = null; this.phase = controller.signal.aborted || error?.code === "components.cancelled" ? "cancelled" : "failed";
        if (!handle.request && controller.signal.aborted) {
          this.error = new Error("Download cancellation completed before dispatch.");
          throw this.error;
        }
      } else this.phase = "unconfirmed";
      throw error;
    } finally {
      if (this.controller === controller) this.controller = null;
      this.changed();
    }
  }
  async cancel() {
    if (!this.pending || this.control) return;
    if (!this.pending.request && this.controller) {
      this.phase = "cancelling"; this.controller.abort(); this.changed(); return;
    }
    if (!this.pending.request) {
      this.error = new Error("The original request identity is unavailable. Check download status; no replacement was started.");
      this.changed(); return;
    }
    const handle = this.pending;
    this.control = Promise.resolve().then(() => this.client.cancelPackRequest(handle.request));
    this.changed();
    try {
      const result = await this.control;
      if (this.pending === handle) {
        this.phase = result.state === "signalled" ? "cancelling" : "unconfirmed";
        this.error = result.state === "not_active"
          ? new Error("The original request is not active. Check its outcome before retrying.") : null;
      }
    } catch (error) { if (this.pending === handle) this.error = error; }
    finally { this.control = null; this.changed(); }
  }
  async reconcile() {
    if (!this.pending) return { state: this.phase };
    if (this.read) return this.read;
    const handle = this.pending;
    this.read = this.client.packAcquisitionProgress({
      reviewSha256: handle.reviewSha256, operationId: handle.operationId
    });
    this.changed();
    try {
      const value = await this.read;
      if (this.pending !== handle) return value;
      if (["completed", "cancelled", "failed"].includes(value.state)) {
        if (value.cleanup_complete === true) {
          this.pending = null; this.phase = value.state; this.error = null;
          this.controller?.abort(); // Exact terminal evidence proves the server work ended.
        } else {
          this.phase = "unconfirmed";
          this.error = new Error("Download ended, but cleanup is incomplete. Keep this identity for recovery; no new download was started.");
        }
      } else if (value.state === "inactive") {
        this.phase = "unconfirmed";
        this.error = new Error("No terminal cleanup record is available. Inactive does not confirm cleanup; no retry was sent.");
      } else if (this.phase !== "cancelling") this.phase = "running";
      return value;
    } catch (error) { if (this.pending === handle) this.error = error; return null; }
    finally { this.read = null; this.changed(); }
  }
}
