// A failed initial read can lose its error when refresh enters loading.
// Keep an already visible notice until a successful read establishes readiness.
export function connectionNoticeState(state, wasVisible = false) {
  const pending = ["loading", "refreshing", "suspended"].includes(state.status);
  const recovered = state.status === "ready" && state.error === null;
  return {
    visible: state.status === "error"
      || (pending && state.error != null)
      || (wasVisible && !recovered),
    disabled: pending
  };
}
