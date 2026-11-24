# C1186: discoverable compact route planning

New sessions now see the exact existing `{"action":"routes","view":"planning"}` request at the beginning of the read-only model-fleet tool's help. The same help explains unknown health, no reservations/probes and the full diagnostic alternative. It changes no routing behavior, capability, approval, endpoint, effect, runtime configuration or resource limit.

The measured motivation is C1185: the prior lead fetched20,897bytes including13unconfigured historical instances. Replaying the existing planning handler over the same native observations retained all three configured choices and the exact current native status in3,046bytes. Additional real resolver CLI/API snapshots can change that size. This patch makes the existing option discoverable; it does not force model adoption or claim a measured speedup.

## Compatibility

Routing policy2.92.0 enrolls new sessions in discovery68. The read projection is version1.2.0; the effect projection remains byte-identical1.1.0. Argument schemas, handler identity, scopes and default API result are unchanged. The67earlier enabled model-fleet catalogs match the exact pre-edit fingerprint; this is a scoped comparison, not a claim about thousands of unrelated tool combinations. The policy's machine-readable phase record was advanced to the same version; phase content is unchanged. Existing conversations retain their saved policy. No automatic migration or rewrite occurred.

## Verification and self-audit

42distinct targeted cases passed on the final production code:35in the initial run and7in the corrected follow-up. The initial run also exposed two setup omissions: six workspace cases were incorrectly placed under the repository and were correctly refused by the outside-source storage boundary, and the phase disposition record still named2.91.0. The seven failed cases alone were rerun using an external temporary folder after updating that one version field. No passing case was repeated, no scope check weakened and no product bug hidden by the test correction. Exact commands, timings, logs and file identities are saved.

The new integration check extracts the advertised JSON and passes it through the real handler. It preserves route choices, unknown health and zero resource admission; makes only catalog/snapshot reads; and compares both projection contracts. Existing routing and workspace discovery/permission visibility cases remain green. All unchanged lines preserve their original endings. No UI code changed, so no duplicate browser run was needed. The production help will first be exercised in a distinct future workflow, not another copy of the successful interval task.

There was no app build, install, activation, model call or dependency change. Test state is retained and inventoried. Ratings remain scoped judgments; do not mark universal10/10 or a demonstrated latency improvement from this wording change. Next meaningful qualification should address a remaining research/coordination boundary with the bounded local reasoning profile and Sol review, while keeping cold setup separate.
