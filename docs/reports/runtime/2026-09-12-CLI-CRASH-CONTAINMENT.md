Agent Rocko: CLI crash containment, 2026-09-12

Source170 adds automatic cleanup of new Linux CLI process trees after AR's
interpreter dies, including tools that detach into another session. It also
prevents a CLI from executing before AR durably records ownership of its child.
Codex repaired the harness directly; AR did not author these harness changes.

The runner uses the already-installed Bubblewrap0.9.0 to create dedicated user
and PID namespaces with parent-death handling. When the namespace's init process
dies, Linux terminates its remaining processes. Filesystem paths and networking
remain available to the existing CLI configuration; the CLI retains its own
sandbox policy. This is a process-lifecycle boundary, not a new filesystem policy.
See the [installed Bubblewrap implementation](https://raw.githubusercontent.com/containers/bubblewrap/v0.9.0/bubblewrap.c)
and [Linux PID namespace documentation](https://man7.org/linux/man-pages/man7/pid_namespaces.7.html).

A small exec-only gate consumes one unbuffered control byte from stdin. AR writes
that byte only after the existing process observer saves ownership. The gate
refuses EOF and invalid acknowledgements, preserving the original prompt bytes.
This covers parent death before child registration or Bubblewrap's parent-death
setup. Bubblewrap's own --block-fd was unsuitable because its read releases on
EOF. The gate execs the original CLI; no separate resident Python watcher remains.

The existing resource governor now records local-owner activity before a Linux
CLI launch, as it already does for endpoint calls. Recovery can release an unused
reservation after a pre-launch owner dies. After a bound launch, source166's exact
child-incarnation/group/operation ownership checks still govern recovery. Interrupted
work remains indeterminate; recovery neither repeats execution nor claims success,
and unknown provider quota remains charged. Missing containment refuses the launch.

Real CLI compatibility testing caught and fixed CLI-NESTED-SANDBOX-01 before
installation. Dropping all capabilities inside the outer user namespace prevented
Grok from creating its own Bubblewrap sandbox. Keeping Bubblewrap's defaults in
that new namespace resolves the failure. The new nested-sandbox regression also
verifies that its read-only filesystem restriction is enforced.

Qualification covers 114 distinct passing cases across168/169/170. Batch168 passed
110 in71.804s,169 added3 in5.692s, and final170 passed all12 containment cases in20.961s.
Unchanged regression passes were retained. No test threads remained. Cases include
worker/reviewer hard exits before spawn, before binding, after binding and during
detached-tool execution; normal completion; timeout; cancellation; rejected ownership;
missing containment; nested sandbox enforcement; and restart without duplicate calls
or completion events. The original uncontained-process tests remain as legacy coverage.
An initial167 fixture expected progress events on a nonstreaming request; that fixture
was corrected to observe actual tool readiness before injecting its deliberate crash.

The actual Codex CLI returned the requested marker in45.086s. Grok4.6 at xhigh returned
it in22.701s after the nested-sandbox fix. Both released all four tracked resource
categories and left no helper threads. Four CLI execution attempts total were made:
one Codex and three Grok, including the initial startup failure and one diagnostic
attempt. These small requests tested real authentication, inference and containment
compatibility, not coding-task quality or general unattended acceptance. No OpenRouter
request or local model load was added; retained campaign spend is$0.06470370/$4.

Only three product files changed: the new native_cli_launch.py gate and the existing
native_cli_provider.py and resource_governed_execution.py. The qualified manifest is
`b100352550bb85cc8349ea6234ff029a5a640eeb274f6eaf9242c460b21cfcc4`.
All six changed product/test workspace files match that qualified source. Source166
was shut down normally through its native UI, with HTTP200 and exact native/distro
exit. One installation took27.824s; installation and installed-runtime verification
returned0. Source170/native141/guardian112 is installed and accepted. Launcher7820
started at2026-09-12T15:50:58.8078103Z. Native acceptance observed Ready128.291s/full
148.373s from observer start, no page errors and all four tracked resource counts zero.
Chat rocko was restored with an empty draft and the native screenshot inspected.
Routing2.13.0/discovery7 and native/guardian identities are unchanged. Main41's historical
transcript was preserved; its accepted app repair remains integrated since154.
These timings verify startup acceptance, not a startup performance improvement.

The slice began15:29:51 UTC and native acceptance/screenshot inspection completed
by15:53:58 UTC, about24minutes before final checkpoint documentation. No qualification,
installation, model request or QA helper remains pending. The app is open and Ready.

Limits remain explicit: this does not establish cleanup for old uncontained records,
Windows executable interop, or arbitrary host services started outside the Linux CLI
tree. Missing ownership evidence still blocks recovery. It contains the consequences
of interpreter death; the earlier Python3.14.7 SIGSEGV cause remains unresolved.
Long context/archive/large-state behavior, startup/read performance and broader
unattended lifecycle acceptance remain open. The four-distro/UI/creative backlog is
separate. Ratings remain about8/10 capability and7/10 dependable general unattended use.

Evidence:

- [Distinct checks and exact source comparison](../../../artifacts/qa/harness-readiness-20260907/cli-containment-qualification170.json)
- [Expanded regression results](../../../artifacts/qa/harness-readiness-20260907/linux-preflight168.txt)
- [Final containment checks](../../../artifacts/qa/harness-readiness-20260907/linux-preflight170.txt)
- [Initial CLI compatibility results](../../../artifacts/qa/harness-readiness-20260907/contained-cli-compat168.json)
- [Grok diagnostic receipt](../../../artifacts/qa/harness-readiness-20260907/contained-grok-diagnostic169.json)
- [Corrected Grok4.6 xhigh compatibility](../../../artifacts/qa/harness-readiness-20260907/contained-grok-compat170.json)
- [Installed source verification](../../../artifacts/qa/harness-readiness-20260907/install-preflight170.json)
- [Native acceptance](../../../artifacts/qa/harness-readiness-20260907/native170-acceptance.json)
- [Native Chat screenshot](../../../artifacts/qa/harness-readiness-20260907/native170-chat.png)
- [Canonical readiness ledger](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
