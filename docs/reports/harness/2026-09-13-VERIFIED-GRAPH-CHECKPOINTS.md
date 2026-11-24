# Harness checkpoints, recovery admission, and UI read efficiency

Five concrete changes shipped through the normal portable installation: verified
automatic graph checkpoints; rejection of unsupported managed Windows CLI routes;
initial status-before-discovery ordering; reuse of unchanged complete agent
directories; and protected settings recovery before background reads. Codex wrote
the harness directly. No AR self-build or model calls were used for this slice.

The native WebView was used throughout. Initial Ready alone missed a later
unavailable state in232, so final Ready is now required too. Source234 then exposed
settings recovery contention;235 exercises that fix with one deliberate initial
read delay instead of repeated cold starts hoping for a timeout. Failed receipts
and screenshots remain available. This is bounded evidence, not a10/10 guarantee.

QA evidence is under artifacts/qa/harness-readiness-20260907: qualified source
manifests229 through235; graph229-qualified-checkpoint; graph231-installed-checkpoint;
native231-checkpoint-ui; native232-settled; native234-acceptance (failed);
startup234-settings-trace; native235-acceptance (QA interception failure),
native235-acceptance-recovery (preload did not execute),
native235-acceptance-recovery2 (accepted), native235-directory-reuse and native235-clean.
Source228's test helper idempotence mistake and233's missing optional hash case
are preserved. The final235 UI checks and prior234 Python checks cover the changed
code; unchanged model/provider trials were reused.

CURRENT: source235 is installed, identity-verified and native-accepted with one
controlled initial-settings timeout. Older current blocks below are historical.
Direct Codex harness work; no AR self-build or new model calls. Portable E:
runtime, native197, guardian171 and routing2.14.0 preserved.

CLOSED STARTUP-SETTINGS-RECOVERY-CONTENTION-235: native234 failed acceptance after
the single settings retry reached5.006s while its starting audit waited2.107s
behind background reads. Source235 reserves that existing recovery interval for
settings; discovery and graph pagination start only after the retry settles.
No extra retry or deadline increase. Final59 UI checks cover success, exhausted
recovery, suspension, disposal and directory reuse. Native235 deliberately delayed
one initial settings read until its own client budget expired; the real automatic recovery then completed in
0.833s. Passive timing verifies discovery and initial
directory pages started after recovery. This is labeled fault injection, not a
natural cold-start speed claim. Failed native234 remains preserved.

CLOSED DIRECTORY-REPEAT-PAGING-233/234: a fresh authorized first page supplies the
graph identity, revision and journal hash. A completed bounded directory is reused
only when all match. Missing hash, unhealthy/omitted data, failed/incomplete reads
or mixed graph versions prevent reuse. Older adapters without the optional hash
keep normal pagination (failed233 exposed that compatibility case;234 fixed it).
Source234:19 Python/57 UI checks passed. Native235 observed
1 normal status poll(s) with0
continuation requests and150 selector options retained,
versus3 repeated continuation requests per unchanged poll observed in232.
No explicit refresh or model call was used for this check.

Also CLOSED: automatic graph checkpoints231, managed CLI admission230 and initial
status/discovery ordering232. Native graph restore verified all2022 journal events
for the unchanged258-agent/revision2021 graph and replayed0 graph changes. Missing
or corrupt checkpoint artifacts fall back to full verified replay; optional archive
failure does not undo committed graph commands. Exact integer-prefix validation
prevents False==0 from weakening revision checks. No history trimming, permission
expansion or process ownership reactivation. Saved3.8MiB fixture restored identically
in0.639s versus1.275s full reconstruction; isolated live startup speedup is not proven.
Managed Windows.exe CLI routes fail before prompt/process creation; native Linux
routes retain containment. Source22936 Python/15 UI,23110 checkpoint and23016
admission/resource checks are retained evidence, not disjoint test totals.

The initial235 helper was blocked on about:blank with0 injected faults; its failed
receipt is preserved. Final235 acceptance below uses a native-view reload with
a one-shot fetch fault, removed afterward; no runtime restart or natural cold-
startup pass is claimed. Final235 install35.615s. Controlled view Ready10.416s,
acceptance15.573s; first status0.216s under15s.
Ready was rechecked before the final screenshot and during the automatic-poll check.
Empty Chat, no page errors, all four resource counts0. Screenshots inspected.
Final cleanup reloaded the native view in16.063s, verified native fetch
and no test hooks, and confirmed Ready/empty Chat/all four resource counts0 again.
The first preload attempt did not inject its script; explicitly enabling the CDP
Page domain fixed the QA setup. That failed receipt remains beside the accepted
native235-acceptance-recovery2.json. A requestfinished listener also missed finite
SSE completion; explicit Network request starts plus passive resource timings
verified the normal poll in8.101s. These were QA instrumentation
limitations, not additional application defects or reasons to rebuild the harness.
Native232 had a later unavailable screenshot after initial Ready; separate automatic
recovery was verified and QA now checks final Ready. That evidence is retained too.

STILL OPEN: overall cold startup/live-update latency (COLD-STATE-AUDIT-DEADLINE-223),
the historical interpreter crash without a reproduced cause, and broader unattended
model reliability. A successful controlled launch does not close general cold-start
reliability. Source232 master-capsule stage19.066s and due CLI update check15.384s
show remaining startup cost. Current installed fatal log had no new trace when
inspected. Existing Linux containment170 and coding trials64/65 remain bounded
evidence; no model trial reruns. Legacy unowned/external Windows recovery remains
unsupported: admission safety does not add arbitrary host-process recovery. Full
runtime backup and full four-distro completion are not claimed. Ratings unchanged:
8/10 capability,7/10 dependable unattended. No speculative crash/storage workaround,
deadline inflation, C: move, weakened audit or10/10 claim.
Details: [docs/reports/harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md](2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md).
