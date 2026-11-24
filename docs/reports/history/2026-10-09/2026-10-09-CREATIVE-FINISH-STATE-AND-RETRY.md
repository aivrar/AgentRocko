# Preserve creative finishing state and retry feedback: C872

The actual Audio Edit & Finish page lost its selected tab, plan, operation ID and result when global product/resource state changed. Its mount had no onProductState handler, so the app's existing coordinator remounted it. A single explicit no-op handler now keeps this independently managed workspace mounted; its own capability/operation reads still control its data, and navigation/disposal still cleans up normally. It does not silently resubmit work. The real extraction had completed in904ms native time, and was recovered read-only by its original operation ID; it is not regenerated.

The shadow auditor's SA-C870-MINIMAX-RETRY-NOTICE-01 is fixed in the same feedback path: both Omni worker and MiniMax runtime actions clear the prior lifecycle warning at the beginning of an explicit new action. Busy guards, typed confirmation, reviewed settings, single-effect calls and failure reconciliation remain unchanged. A distinct retry failure is still displayed.

Two actual-renderer regressions fail on the prior source: retained MiniMax warning during a manual retry, and absence of the hook that prevents the real coordinator's remount. Final56UI/client cases pass, covering pending-request signal, preserved draft and completed result across product updates, exact submission/catalog counts, and new MiniMax error retention. A test-only expected-progress regex was made case-insensitive to match existing title capitalization. No product policy/schema/routing/native code changed. Every unchanged line keeps its exact bytes.

Correction to C871's page-reload statement: reload918 did NOT load C870 JavaScript. The source server retains startup UI bytes. A direct asset comparison now proves both served modules were older than their current files. AnyGPT's real native plain/stream/cancellation/cleanup evidence stands, but the claim that the page used C870 is withdrawn prospectively; C871 sealed history is untouched. UI955's missing field was the old page resetting again, not a failure of the new hook. One earlier browser helper timed out and retired its session; stop_all reported no remaining workers/resources, then one replacement visible window was opened. No claim about that timeout's cause.

Source restart and exact served-byte verification are next. This receipt is source/tests, not yet live acceptance of the two UI fixes. The completed mixed-audio output is sha256:55aeb19bb6195fa8ff63e0d2c7f2e5091c4ec5e029403a7ad3ee743c72b40b28 from original Last Beacon; its completed operation is media-finish-operation-2027aecc-2232-4bb0-a011-62f0bcd1e924. Read-only lookup was operator assistance after UI state loss. No package build/install/activation or new model call.

Full shadow204245 and its C870 review were read and archived unchanged. The whole CR01â€“CR10/R01â€“R26 operation continues with final mixed ASR, visual check, music-only cancellation and evidence reconciliation.

Evidence: artifacts/maintenance/creative-finish-state-and-retry-20261009/manifest.json.

