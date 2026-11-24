# Agent Rocko: feedback and efficiency repairs

This checkpoint follows the initial reconnaissance and the user's subsequent authorization to fix the findings. It supersedes the audit-only boundary in `docs/reports/audits/2026-09-04-INITIAL-RECON-AUDIT.md`. The priorities remain accepted task quality, short completion times, efficient resource use, clear user control, and useful feedback without toast pop-ups.

**Implemented behavior**

- Chat now shows a compact activity summary with the current stage, elapsed time, tool count, and issue count. Expand Details to inspect actual model steps and tool calls, their arguments, failure causes, timings, and saved result references. Repeated events update the same invocation. A later successful answer does not erase an earlier failed tool.
- Activity comes from the real execution path. Mediated AR tools emit lifecycle events; native Codex tool events are projected while its process runs. Raw reasoning is excluded and diagnostic details use the existing redactor and explicit size limits. Provider activity now also binds to the existing resource lease, including cleanup on failure and native process observation. No second resource admission is introduced.
- Recent activity is bounded to three turns and 96 rows per turn. It survives workspace navigation while retained in memory. Saved tool receipts remain in the existing evidence system. The progress panel itself is not a new permanent event store.
- Stop response allows up to five seconds for the server's terminal confirmation before closing the stream and reconciling. Timers are cleared when the turn ends or its handle is disposed. Transcript refresh also updates previously unconfirmed activity. An unknown external-tool outcome remains unknown.
- Hidden approval and pagination controls now stay hidden. The desktop Chat layout keeps the composer visible while messages and expanded details scroll. Drafts survive navigation and may be written during a response; an unsent draft is protected from hot-handle eviction. Failed submission restores the draft without resending it.
- Toasts were replaced with retained, collapsible inline feedback. The latest message stays visible without covering controls. Feedback history is bounded. Animation is limited to meaningful active-state indicators, respects reduced motion, and stops when inactive or hidden.
- Headers, selected action labels, and repeated introductory material were shortened. Structural sidebar count badges were removed. Welcome and Create receive updated product state; Welcome also updates after the agent directory resolves. The video editor's media area now provides Import file, with normal user instructions instead of a `register_artifact` command.
- Optional workspace modules load on demand, with an inline opening state and retry action. Navigation cancellation and late-result guards preserve ownership. Initial startup status gets a bounded 15-second deadline; subsequent reads retain the five-second deadline. Delayed startup no longer claims there is a previous status when none exists.
- Models, Training, and several Settings views now accept the valid optional component catalog. Their client had incorrectly required built-in dependencies to appear in the optional-offer list. Full dependency integrity remains validated against the server's complete catalog; the client retains field, identity, bound, and shared-group checks.
- VME project creation and media commands now accept the shared API's immutable JSON request containers. Previously, direct handler tests passed while the native API rejected these requests as non-finite JSON. Canonical serialization now converts the immutable containers without weakening finite-value or size checks. A registry-level regression covers project creation, idempotent replay, media import, and deletion.
- The video editor's missing result-panel helper was restored. Creating a project or producing an editor result could otherwise crash its view. Command previews, render diagnostics, and other detailed results now open on demand rather than occupying the initial editor view.

**Execution and resource improvements**

The recursive supervisor now records each completed workload and releases its resources immediately, then admits eligible dependent work while unrelated work continues. A persistent bounded executor replaces the batch barrier. Pause, cancellation, errors, and pass limits still drain submitted work and record its outcome. A separate backpressure path that incorrectly dereferenced a tuple was repaired.

The scheduler scans past a task that cannot currently fit, so later eligible work can use available capacity. Rejected candidates do not consume the successful-admission limit. Resource admission, dependency ordering, and the qualified concurrency ceiling remain authoritative.

The shared UI request coordinator coalesces identical in-flight reads and lets independent queries proceed within its existing bounds. Each subscriber owns its cancellation. Cancelling one view does not cancel another view's shared read. Mutations separate read generations; there is no response cache. Active transport retains its capacity slot until it settles.

Lean Linux resource observation now uses standard-library `/proc` counters, without requiring psutil. CPU guest time and duplicate disk-device accounting are excluded. CPU, RAM, processes, disk, and network readings are available in the lean distro. An empty GPU-memory map still means unobserved, not zero utilization.

Implementation indexing was doing unnecessary AST parsing and expensive full-table FTS deletes, and could descend into copied pytest scratch repositories. It now hashes and skips unchanged source parsing, deletes obsolete FTS entries by indexed row identity, indexes relation/symbol paths, excludes pytest scratch trees, and checks its deadline through both file iteration and SQLite execution. Transactions and rollback are retained; durability settings were not weakened.

**Measured results**

| Check | Before | After | Scope |
|---|---:|---:|---|
| Initial UI JavaScript and CSS | 33 assets, 2,102,993 decoded bytes | 23 assets, approximately 1.26 MB | Actual native WebView2 resource entries; about 40% fewer initial bytes. Other modules load when opened. |
| Cold implementation refresh | 1,830.926 ms | 1,261.416 ms | Controlled Linux CPython 3.14.7 fixture: 400 files and 16,000 verified symbols. |
| Unchanged implementation refresh | 1,113.476 ms | 153.606 ms | Same fixture and verified search/symbol results; about 7.25 times faster. |
| Cold product status | Five-second timeout, followed by retry | Successful initial reads around 8.7-9.0 seconds | The longer startup deadline avoids a false failure; this is not a claim that cold collection itself became faster. Warm observed reads were substantially shorter. |

The mixed-duration supervisor regression uses an event-gated slow workload: the fast workload's dependent must start before that unrelated workload is allowed to finish. The scheduler regression verifies useful admission behind an oversized task. These establish the removed barriers; they are not a whole-product throughput benchmark.

**Verification and evidence**

The final relevant automated checks comprise 295 distinct Python tests and 232 JavaScript tests. Python validation combines the 249-test foundation/integration run, 23 component/catalog tests, 22 VME application-service tests, one additional streamed-cancellation regression, and the final 42-test served-UI rerun within the original 249. The three-test final cancellation run also repeats two existing backend lifecycle checks. Ruff passed for changed Python and test files. Superseded failed logs remain as diagnostic history; the final logs below carry the passing results.

The actual native WebView2 passed all 53 workspace/tab projections, including loaded modules, visible control labels, selected tabs, duplicate IDs, nested controls, and horizontal overflow. The clean sweep recorded no console errors, page errors, failed requests, or HTTP failures. Expected owned cancellations during navigation were recorded separately. This checks navigation and rendering, not every effectful action or optional engine.

Native Chat checks cover actual tool success and an intentional missing-file failure, expandable diagnostics, retained drafts during navigation, reduced motion, and composer visibility. Final cancellation, import, and shutdown observations are recorded in the closing runtime checkpoint below.

Evidence directory: `artifacts/qa/feedback-repairs-20260904/`.

- `final-foundation-tests.log`, `component-tests-final.log`, `vme-registry-tests.log`, `served-ui-final-tests.log`, `stream-stop-tests.log`, and `final-ui-tests.log`.
- `native-route-check.json` and `native-feedback-check.json`, with accompanying screenshots and repeatable QA scripts.
- `index-benchmark-linux.json` and `benchmark_index.py`.
- `source-change-manifest.json` and `installed-source-check.json` for hashes of the 21 changed source files and the installed direct-Python package.
- Original source copies under `.recovery/20260904-feedback-fixes-before/`; the workspace's pre-existing changes were preserved.

**Remaining delivery boundaries**

These repairs do not establish full four-donor completion. The existing ledgers still retain optional synthesis installers, Omni/Comfy component packs and bridge binding, FluidSynth, and broader VME effect/source combinations requiring implementation or qualification. No qualification status, engine lock, or donor disposition was changed to make those programs appear complete.

Adaptive concurrency recommendations are still not wired into the production supervisor. GPU telemetry and accepted-quality mixed CPU/GPU/provider benchmarks remain necessary before claiming optimal hardware-wide concurrency. General SQLite contention outside the confirmed index defect was not proven and did not justify changing database durability globally. Provider quota reservations remain conservative; exact multi-turn cost settlement was not redesigned here.

The native development runtime receives these changes through normal launcher setup. No new portable rootfs was built, no guardian-promoted release was published, and no live self-build promotion or weighted engine matrix was qualified. The published portable remains the earlier release identified in the succession handoff.

One restart briefly exposed a native connection-refused page before the listener became available; Refresh restored the ready app. This isolated native-host startup/navigation race was observed, not reproduced or repaired here. It remains a follow-up boundary rather than evidence that every startup path is qualified.

**Closing runtime checkpoint**

Closed at 2026-09-04 22:21 UTC. Native cancellation reached the confirmed cancelled state in approximately three seconds, displayed Request stopped, and reported no issues for that cancellation. The deliberate tool failure retained its separate diagnostic evidence. Live resource observation reported 12 logical CPUs, available RAM and process/disk/network counters; the broker showed zero active leases, activities, processes, or cleanup obligations after the chat check.

The native editor imported the 8,044-byte `feedback-check.wav` into the separately named QA project and displayed Media added to your project inline, with zero toast elements. The QA project was then deleted through its exact named-project confirmation. Its small immutable test audio artifact remains under normal artifact ownership. Earlier project creation succeeded through the native UI after the request-container repair; the final import replay reused that QA project.

All 21 changed source files matched the installed `/usr/local/lib/python3.14/site-packages/agent_rocko` package under direct CPython 3.14.7. Final native Shut down closed the app. Independent host checks found no AgentRocko/AgentRockoRuntime process, no listener on 10190 or 9229, and no running WSL distribution. The application was left stopped after verification; normal launch uses the updated local runtime.

Closing evidence: `native-feedback-check.json`, `native-media-import-check.json`, `native-resources-final.json`, `installed-source-check.json`, `native-shutdown-final.json`, and `native-exit-state-final.json` in the evidence directory above.
