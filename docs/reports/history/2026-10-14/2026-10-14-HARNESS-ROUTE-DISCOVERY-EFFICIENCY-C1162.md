# C1162: compact configured-route discovery

The saved C1159 route lookup returned 19,580 bytes including twelve stopped, unpublished local instances. That history is useful for management but unnecessary for choosing among the three configured routes. The recorded provider timeouts separately came from an operator-selected 120-second test setting; this does not establish an intrinsic product limit or explain provider latency.

Added an explicit read option: `models.fleet` with `{"action":"routes","view":"planning"}`. It returns the exact configured route catalog and matching owner status snapshots, counts omitted unconfigured statuses and explains that missing status/health remains unknown. Per-request context, busy or stopped states and resource-admission fields remain intact. It neither probes endpoints, chooses a model, reserves capacity nor assesses quality.

The existing full inventory remains the default, including for the UI. Explicit `view:"full"` is equivalent. Existing route selection remains separate; mixing selection with the planning view is rejected before observations. Capability help advertises both queries. No tool catalog, permission, routing policy, model limit or configuration was changed. The planning view is opt-in; automatic model adoption is not claimed.

Validation: **25 distinct cases pass on final production and respective final test bytes**: 18 unchanged selection/admission cases and the final seven discovery cases. These check exact snapshot retention, a configured route stopping between observations, unknown remote status, default parity, input refusals and absence of execution/probes. The public API payload schema accepts the query.

A saved-inventory replay through the real service preserves the full result exactly and reduces the planning result from 19,446 to 3,030 bytes, omitting twelve unconfigured status records. These numbers exclude the outer tool envelope and use only the captured native status rows. Additional current CLI/API/LM Studio observations may change the size. This is data-volume evidence, not a measured live speed improvement.

Self-audit preserved all unchanged-line bytes, including the file's pre-existing mixed endings. The initial atomic edit refused at that mixed boundary without writing source; its consequent old-code test log is retained. The successful 24-case cohort was not rerun wholesale: only the expanded seven-case file reran after adding the stopped-between-observations case. Exact commands and pre/post identities are saved. No app/model/browser was launched, installed or built.

C192's full shadow review and mail were read and archived exactly. It closes C1161's response guidance at the source/deterministic-test level, with live adoption still open. C1159 remains incomplete and ratings unchanged.

Next: a bounded browser-path diagnostic, using AR's own controls and visible UI, to distinguish current source-access failures from model behavior before another local research attempt. No unchanged research rerun or wider timeout is justified by this packet.

Evidence: `artifacts/maintenance/harness-route-discovery-efficiency-20261014/manifest.json`, including saved result, actual service replay, self-audit, final test receipts and shadow intake.
