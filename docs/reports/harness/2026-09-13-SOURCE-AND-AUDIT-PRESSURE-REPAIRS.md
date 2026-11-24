# Source coherence and routine audit pressure

Source237 is installed and accepted through the native Windows app. Native197,
guardian171, routing 2.14.0 and the portable E: installation remain in use. Codex
made these harness changes directly. No AR self-build, model call, history deletion,
database rewrite, CLI executable update or broad scheduler change was performed.

## Result and limits

| Audit item | Current disposition |
|---|---|
| A237-01 source provenance | Repaired and verified for the accepted components. All 35 Windows host source files match its receipt and binary identity; installed Python/UI source also matches. Native-host self-building remains explicitly unsupported. |
| A237-03 routine poll audit traffic | Repaired for successful local HTTP Product State and orchestrator reads without operation ownership. Both lifecycle records remain in the rotating debug log. Required action, remote, operation-owned, rejection and failure records retain both sinks. |
| A237-06 startup release discovery | Mitigated: successful checks are reused for 12 hours; degraded checks retry after 30 minutes. A stale or missing cache still performs synchronous discovery, including its existing DNS limitation. This residual startup isolation issue remains open. |
| A237-07 Python compatibility | Corrected package metadata to Python >=3.11. Installed metadata agrees. The shipped and qualified interpreter remains AR-owned Python 3.14.7; this is not new qualification of every 3.11+ interpreter. |
| A237-08 qualification overhead | One frozen bundle, one installation, one native launch acceptance and one focused poll/Settings observation. Generic helpers now measure preparation and support verification without reinstalling. One verifier error was corrected, described below. |
| A237-09 current references | The scorecard is the concise authoritative status index; directives and remaining-gaps point to it. Previous contents are preserved byte-for-byte in dated history files. Two encoding errors in the cold-start report were corrected. |

Telemetry rollover/search continuity (A237-02), retained graph/capsule lifecycle
(A237-04), aggregate artifact ownership/storage lifecycle (A237-05), and remaining
startup/storage latency are still open. This release does not claim 10/10 readiness
or completion of the four creative distro ports. Ratings remain 8/10 capability
and 7/10 dependable unattended operation.

## What changed

The previous Linux snapshots inherited old native source while Windows builds used
newer source. The bundle now contains the accepted native receipt and its complete
35-file source set, including the two previously absent HTTP probe files. A portable
source verifier compares missing, added and changed files, checks receipt identity
against the release envelope, and connects the receipt's binary hash to that envelope.
Build-machine paths are descriptive only. Qualification invokes the check before
testing; installation verifies the installed source projection with the same check.

The runtime audit collection policy now distinguishes the two routine local read
capabilities from records requiring permanent telemetry. It introduces no queue,
timer, sampling cache or extra thread. If the rotating debug sink fails during a
routine read, the permanent sink is attempted as fallback. Failures remain visible
through the existing independent diagnostic paths. Chat transcripts, canonical
operation history, model/tool evidence and authorization decisions are unchanged.
The policy is deliberately narrow: Settings, initial supplemental reads and other
capabilities still use the existing permanent audit path and can incur storage waits.

CLI discovery retains the existing explicit refresh operation and official-source
checks. Restart checks use bounded cached data when recent. Clock rollback, invalid
cache or a changed catalog causes a new check. Failed authorities preserve the last
successful per-component timestamp. Settings shows that timestamp and explains the
freshness policy. No additional worker or background lifecycle was introduced.

## Verification and measured behavior

- **61 focused Python checks passed**, including action/failure audit delivery,
  both-sink failure isolation, poll fallback, offline authorities, cache boundaries,
  clock rollback, corrupt cache, catalog changes, source drift and source relocation.
  Existing atomic collector/crash tests and CLI composition tests passed as part
  of this set. No test threads remained.
- Qualification took **14.602 seconds including source preparation**; its test
  wrapper took 6.726 seconds (pytest reported 5.65 seconds). Earlier qualification
  receipts started timing after source copying/hashing, so they are not directly
  comparable to this new total.
- The installed projection verified **1,162 source files**, all installed package
  source entries, the accepted native receipt and binary identity, and the installed
  runtime/guardian identity. Generated package metadata is checked semantically.
- Native launch reached Ready in **51.869 seconds after installation**. This is not
  a fresh Windows reboot or cache-controlled cold benchmark. Source236's previously
  accepted app-cold observation was 52.118 seconds; no meaningful total startup
  improvement is claimed from these two different launches.
- The cached CLI release stage took **0.126 seconds**. First Settings and Product
  State HTTP reads took 2.460 and 3.831 seconds respectively. Both succeeded.
- One normal, unchanged status poll took **0.337 seconds**, with 150 selector options,
  no repeated directory continuation and no page errors. Its two actual native
  request IDs were correlated against a bounded debug-log tail and indexed SQLite
  queries: **four lifecycle log records and zero permanent telemetry rows**.
  At the previous continuous ten-second cadence this removes approximately 34,560
  permanent telemetry records per day of continuously active unchanged polling.
  This calculation does not apply to hidden views or all application activity.
- Settings/System showed both CLI timestamps and the freshness explanation. Native
  screenshots were inspected. The app was returned to Chat, Ready, with an empty
  draft. Launch acceptance found all four resource/cleanup counts zero.

The expanded installation verifier initially compared regenerated
`src/agent_rocko.egg-info/PKG-INFO` with its inherited source copy. Setup had already
completed successfully. That was a verifier defect, not an installation failure:
setuptools regenerates these files, particularly after changing Python metadata.
The verifier now excludes generated metadata from source-byte comparisons and
checks installed Requires-Python against pyproject.toml. Verification alone was
resumed and passed in 15.516 seconds; setup was not repeated. The initial installer
output and failure evidence remain. Its full duration was not captured in a final
receipt, so this report does not invent an installation timing.

## Next bounded work

Prioritize A237-02: preserving telemetry rollover with searchable old/new records,
stable identity/duplicate detection, interruption recovery and visible capacity
pressure. Qualify this with small fixtures before using it on the live 945 MB store.
Then address the remaining stale-cache startup isolation and explicit retained-state
capacity limits. Keep long-term artifact/capsule lifecycle work separately identified;
do not rerun every provider or coding smoke merely because another issue was found.

Evidence is in `artifacts/qa/harness-readiness-20260907/`: `linux-preflight237.json`,
`candidate-source-237.json`, `install-preflight237-run.json`, `install-preflight237.txt`,
`install-preflight237.json`, `native237-acceptance.json`, `native237-stable.json`,
`native237-poll-audit.json`, `native237-chat.png`, `native237-stable.png`,
`native237-update-settings.png`, and `startup237-saved-trace.json`.

The complete diagnosis and original closure criteria remain in
[the codebase audit](../audits/2026-09-13-CODEBASE-AND-COMPLETION-AUDIT.md). Current statuses
are maintained in [the readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).
