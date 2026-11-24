# C1185: saved overhead after the successful bounded worker task

No model, source app, browser or network call. No production change. The four exact C1184 local requests and actual route result were analyzed offline.

## Findings

- C1184 planning took95.959s to bind the plan. The six initial lead calls inspected routes/files, created agents, previewed, created, ran and reported the queued workflow. They contained no repeated schema lookup or repeated status polling. The separate preview was permitted to be omitted for a simple understood plan by existing C1177 guidance; this does not make this particular context check waste or justify removing validation.
- The lead read routes without view=planning. The exact response was20,897bytes, including14 native instances. Only one native instance was currently configured;13 were stopped/unconfigured history. The actual existing planning handler, replayed against these recorded native rows, returns3,046bytes and preserves all three configured choices plus the exact current native snapshot. This removes17,851bytes. Real resolver status also includes CLI/API snapshots, so this is not a prediction of the full future payload or a model-latency measurement.
- The capability's capabilities action advertises the planning query, but the actual generic tool description given to the lead does not. Requiring another capability lookup to learn the cheaper route lookup is avoidable. A small versioned read-tool hint is justified; silently changing default API responses, filtering unknown resources, or modifying existing saved catalogs is not.
- All four local host notes are already at the tail. Two of three transitions retain prior non-host history exactly; one projects history. All three change complete tool definitions, and all report zero cached tokens. This repeats the bounded association in C1181, not proof of a cache defect. No new cache policy is justified.

## Decision

Expose the existing exact planning query in the read-tool description for a newly versioned discovery policy. Keep the effect tool, dispatch, schemas, approvals, current resource checks, default full API result and old catalogs unchanged. Verify old definitions and the actual advertised query offline. Do not rerun the green interval task or claim that wording guarantees adoption or speed.

The311-second-scale accepted task is a useful scoped result, not a10/10 rating. Remaining general latency, false-approval rate, constrained research/repair, useful learning and installed/cross-platform claims stay open.
