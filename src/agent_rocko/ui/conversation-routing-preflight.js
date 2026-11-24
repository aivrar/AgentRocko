"use strict";

// Advisory UI snapshot only. Chat's server-side policy check remains authoritative.
// Source261: a check that failed is tried again by itself, 10 s then doubling to at most 60 s, until one succeeds.
// A routing check right after a restart can outlast the 5 s request window while the server verifies history; the
// notice then clears without the person pressing Refresh. Only failed checks are retried; a good snapshot polls nothing.
const RETRY_FIRST_MS = 10000, RETRY_MAX_MS = 60000;
const STILL_CHECKING = "orchestrators.read.routing_check_unfinished";
const laterTimer = (run, ms) => { const handle = setTimeout(run, ms); handle?.unref?.(); return () => clearTimeout(handle); };

export function createConversationRoutingPreflight({invoke, capsuleId, sessionId, onState, isMounted, later = laterTimer}) {
  if (typeof invoke !== "function" || typeof onState !== "function" || typeof isMounted !== "function"
      || typeof capsuleId !== "string" || !capsuleId || typeof sessionId !== "string" || !sessionId) {
    throw new TypeError("Routing preflight needs this conversation's identity and callbacks");
  }
  let generation = 0, controller = null, disposed = false, retryMs = 0, cancelRetry = null;
  let state = Object.freeze({pending:false, requiresUpdate:false, message:""});
  const publish = value => {
    if (disposed || !isMounted()) return;
    state = Object.freeze(value);
    onState(state);
  };
  const suspend = () => { generation++; controller?.abort(); controller = null; cancelRetry?.(); cancelRetry = null; };
  const api = {
    state: () => state,
    suspend,
    dispose() { disposed = true; suspend(); },
    async check() {
      if (disposed || !isMounted()) return;
      suspend();
      const version = generation;
      controller = new AbortController();
      const signal = controller.signal;
      publish({...state, pending:true});
      try {
        const query = new URLSearchParams({action:"routing", capsule_id:capsuleId});
        const result = await invoke(`/orchestrators?${query}`, {method:"GET", signal, timeoutMs:5000});
        if (disposed || version !== generation || !isMounted()) return;
        if (!result || result.session_id !== sessionId || result.snapshot_only !== true
            || typeof result.rebind_required !== "boolean"
            || !["current","uninitialized","rebind_ready","blocked"].includes(result.status)) {
          throw new Error("Routing snapshot did not identify this conversation");
        }
        if (result.status === "blocked" && result.system_policy_match === false) {
          publish({pending:false, requiresUpdate:false, reviewAvailable:true,
            message:"This conversation uses older system instructions and cannot continue. Copy your draft, then use New agent to start another conversation. This agent's history stays saved."});
        } else if (result.rebind_required && ["rebind_ready","blocked"].includes(result.status)) {
          publish({pending:false, requiresUpdate:true,
            message:result.status === "blocked"
              ? "This conversation cannot be updated while work is unfinished or after a system change. Review unfinished work in Manage, or use a new conversation after a system change. Your draft and options are preserved."
              : "This conversation needs its routing updated. Open Manage to review the update, then refresh Chat. Your draft and options are preserved; Send still checks the current policy on the server."});
        } else if (result.status === "current" || result.status === "uninitialized") {
          publish({pending:false, requiresUpdate:false, message:""});
        } else {
          throw new Error("Routing snapshot was inconsistent");
        }
        retryMs = 0;
      } catch (error) {
        if (disposed || version !== generation || !isMounted()) return;
        // sw28: the server stopped a long history check at this request's deadline and kept its progress. That is
        // "still checking", not a failure: show the server's own words; the retry below goes on from where it got.
        const stillChecking = error?.code === STILL_CHECKING && typeof error.message === "string"
          && error.message.length > 0 && error.message.length <= 300;
        publish({pending:false, requiresUpdate:false, reviewAvailable:true,
          message:stillChecking ? error.message
            : "Could not check this agent's instructions. Open Manage to review the status; Send still checks on the server."});
        retryMs = Math.min(retryMs ? retryMs * 2 : RETRY_FIRST_MS, RETRY_MAX_MS);
        cancelRetry = later(() => { cancelRetry = null; if (!disposed && isMounted()) api.check(); }, retryMs);
      } finally {
        if (version === generation) controller = null;
      }
    }
  };
  return api;
}
