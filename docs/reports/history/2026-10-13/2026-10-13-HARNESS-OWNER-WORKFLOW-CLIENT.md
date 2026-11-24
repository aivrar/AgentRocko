# C1057: owner-list client bound integrated

The shadow auditor found a real C1056 integration omission before the next model Send. The backend can scan more than the requested number of owner results, but the UI still capped scanned/failed counts at that result limit. Existing UI tests passed because they did not exercise a sparse refilled page. C1056 remains immutable; this receipt corrects it.

Only the owner listing validator now allows scanned/failed counts up to4*limit (maximum128). Returned rows remain capped at limit32 and every existing owner, identity, continuation, consistency and partial-result check remains. The separate global workflow_directory validator is untouched. No privileges, catalog, API schema or policy changes.

## Verification

A new cross-language integration test creates real workflow journals, including foreign-owner rows and a damaged configuration, invokes the real Python application service, then sends its exact response to the shipped Node UI client. It fails before this fix at the scan-count validator and passes after it. The first two fixture attempts used nonexistent/unauthorized child identities and never reached that boundary; those logs are retained and are not bug reproductions.

Final verification:1 cross-language test and28 UI tests pass. The UI boundary test also refuses counts over the scan ceiling, too many results and inconsistent failed/partial counts. Source and unchanged line endings are preserved. All backend tests from C1056 remain valid because no backend file changed.

C123's whole letter and linked report were read, fingerprinted in audit-C123-ack.json, and the exact incoming letter archived. Its independent confirmation of blocked original workflows, narrow history-read savings and remaining quality/review limits is retained. No source model inference or build occurred in this correction. The source UI was restarted before the next ordinary assisted follow-up so the final client bytes can be used.

Packet: `artifacts/maintenance/harness-owner-workflow-client-20261013/`. Next: one natural follow-up to finish the incomplete note correction; do not claim single-prompt autonomy, original independent approval or controlled latency improvement.
