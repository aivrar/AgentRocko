"use strict";

const MIN_INTERVAL_MS = 100;
const MAX_INTERVAL_MS = 15 * 60 * 1000;
const MAX_BACKOFF_EXPONENT = 10;

function boundedInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function requiredFunction(value, name) {
  if (typeof value !== "function") throw new TypeError(`${name} must be a function`);
  return value;
}

/**
 * One non-overlapping recursive timeout scheduler.
 *
 * The task owns its request cancellation. This class only owns scheduling,
 * bounded retry delay, and deterministic timer disposal.
 */
export class RecursivePollScheduler {
  constructor(
    task,
    {
      intervalMs = 10000,
      maximumBackoffMs = 60000,
      jitterRatio = 0.1,
      setTimeoutImpl = globalThis.setTimeout?.bind(globalThis),
      clearTimeoutImpl = globalThis.clearTimeout?.bind(globalThis),
      random = Math.random,
      onError = () => {}
    } = {}
  ) {
    this._task = requiredFunction(task, "task");
    this._setTimeout = requiredFunction(setTimeoutImpl, "setTimeoutImpl");
    this._clearTimeout = requiredFunction(clearTimeoutImpl, "clearTimeoutImpl");
    this._random = requiredFunction(random, "random");
    this._onError = requiredFunction(onError, "onError");
    this._intervalMs = boundedInteger(
      intervalMs,
      "intervalMs",
      MIN_INTERVAL_MS,
      MAX_INTERVAL_MS
    );
    this._maximumBackoffMs = boundedInteger(
      maximumBackoffMs,
      "maximumBackoffMs",
      this._intervalMs,
      MAX_INTERVAL_MS
    );
    if (!Number.isFinite(jitterRatio) || jitterRatio < 0 || jitterRatio > 0.5) {
      throw new RangeError("jitterRatio must be within [0, 0.5]");
    }
    this._jitterRatio = jitterRatio;
    this._timer = null;
    this._running = false;
    this._suspended = false;
    this._disposed = false;
    this._inFlight = null;
    this._epoch = 0;
    this._failureCount = 0;
    this._pendingImmediate = true;
  }

  get disposed() {
    return this._disposed;
  }

  get running() {
    return this._running && !this._suspended && !this._disposed;
  }

  get inFlight() {
    return this._inFlight !== null;
  }

  start({ immediate = true } = {}) {
    if (this._disposed) throw new Error("Poll scheduler is disposed");
    if (typeof immediate !== "boolean") throw new TypeError("immediate must be boolean");
    this._running = true;
    this._suspended = false;
    this._pendingImmediate = immediate;
    if (this._timer === null && this._inFlight === null) {
      this._schedule(immediate ? 0 : this._intervalMs, this._epoch);
    }
  }

  suspend() {
    if (this._disposed || this._suspended) return false;
    this._suspended = true;
    this._epoch += 1;
    this._clearOwnedTimer();
    return true;
  }

  resume({ immediate = true } = {}) {
    if (this._disposed) throw new Error("Poll scheduler is disposed");
    if (typeof immediate !== "boolean") throw new TypeError("immediate must be boolean");
    this._running = true;
    this._suspended = false;
    this._pendingImmediate = immediate;
    if (this._timer === null && this._inFlight === null) {
      this._schedule(immediate ? 0 : this._intervalMs, this._epoch);
    }
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    this._running = false;
    this._suspended = true;
    this._epoch += 1;
    this._clearOwnedTimer();
    return true;
  }

  _clearOwnedTimer() {
    if (this._timer === null) return;
    this._clearTimeout(this._timer);
    this._timer = null;
  }

  _schedule(delayMs, epoch) {
    if (
      this._disposed ||
      this._suspended ||
      !this._running ||
      this._timer !== null ||
      this._inFlight !== null ||
      epoch !== this._epoch
    ) {
      return;
    }
    this._timer = this._setTimeout(() => {
      this._timer = null;
      this._run(epoch);
    }, delayMs);
  }

  _nextDelay() {
    const exponent = Math.min(this._failureCount, MAX_BACKOFF_EXPONENT);
    const base = Math.min(
      this._intervalMs * (2 ** exponent),
      this._maximumBackoffMs
    );
    let sample = 0.5;
    try {
      sample = Number(this._random());
    } catch (_ignored) {
      sample = 0.5;
    }
    const normalizedSample = Number.isFinite(sample)
      ? Math.min(Math.max(sample, 0), 1)
      : 0.5;
    const jitter = (normalizedSample * 2 - 1) * this._jitterRatio;
    return Math.min(
      this._maximumBackoffMs,
      Math.max(MIN_INTERVAL_MS, Math.round(base * (1 + jitter)))
    );
  }

  _run(epoch) {
    if (
      this._disposed ||
      this._suspended ||
      !this._running ||
      this._inFlight !== null ||
      epoch !== this._epoch
    ) {
      return;
    }
    const taskPromise = Promise.resolve().then(() => this._task());
    this._inFlight = taskPromise;
    taskPromise.then(
      () => {
        if (this._inFlight === taskPromise) this._inFlight = null;
        if (epoch !== this._epoch || this._disposed || this._suspended) {
          if (!this._disposed && !this._suspended && this._running) {
            this._schedule(this._pendingImmediate ? 0 : this._intervalMs, this._epoch);
          }
          return;
        }
        this._failureCount = 0;
        this._schedule(this._intervalMs, epoch);
      },
      (error) => {
        if (this._inFlight === taskPromise) this._inFlight = null;
        if (epoch !== this._epoch || this._disposed || this._suspended) {
          if (!this._disposed && !this._suspended && this._running) {
            this._schedule(this._pendingImmediate ? 0 : this._intervalMs, this._epoch);
          }
          return;
        }
        this._failureCount = Math.min(
          this._failureCount + 1,
          MAX_BACKOFF_EXPONENT
        );
        try {
          this._onError(error);
        } catch (_ignored) {
          // Scheduler integrity must not depend on an observer callback.
        }
        this._schedule(this._nextDelay(), epoch);
      }
    );
  }
}

export const POLL_SCHEDULER_LIMITS = Object.freeze({
  minimumIntervalMs: MIN_INTERVAL_MS,
  maximumIntervalMs: MAX_INTERVAL_MS
});
