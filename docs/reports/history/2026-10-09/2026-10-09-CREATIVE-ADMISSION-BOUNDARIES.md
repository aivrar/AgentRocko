# C861 ? late cancellation and bounded resource admission

C857's final predispatch check now also runs after the loading transition. A cancelled/expired request performs no native POST, returns the exact lifetime to ready and then releases its cold phase. If state reconciliation fails, the existing worker handle and phase remain available for exact cleanup. Dispatched timeouts retain their existing uncertain-outcome behavior.

Cold admission makes at most four fresh attempts within its existing 15-second budget (an in-flight observer remains separately bounded). Fresh host domains now distinguish requested RAM exceeding total minus margin from temporarily unavailable RAM. The former returns host_capacity_exceeded and is not retried by this path. Smaller or resident requests independently observe resources; no healthy-result reuse or new negative cache.

61 targeted final Python tests pass, including cancellation/deadline inside transition, reconciliation failure, post-dispatch timeout fencing, fresh capacity refusal with exact phase release, changing domain capacity and smaller/resident work. Ruff and unchanged-line byte checks recorded. Source only: running C857 parent does not contain these changes. No hard peak/resource guarantee, no claim that Qwen NF4 fits, no package delivery or extra native run.

