# ADR 0026: Reviewed candidate command and test tools

Date: 2026-08-28

Status: accepted and qualified in source, wheel, and fresh installed portable

## Context

ADR 0024 established one canonical mediated-tool registry and durable provider
turn path. Its H4 extension lets a provider assemble a bounded multi-file
candidate and select reviewed qualification identities, but it deliberately did
not expose day-to-day command or test execution. A generic shell, free-form
Python, caller-selected executable, or parallel command scheduler would undo
the exact H1/H2/H3/H4 authority boundaries that Agent Rocko already qualified.

The user requires **No fancy precarious voodoo code**, **Speed is King; Quality
is God**, one product Python, no routine venv, complete operation logging, and
clean whole-product shutdown. The command surface therefore has to be a small
closed projection over existing authorities rather than an embedded terminal.

## Decision

### Closed reviewed catalog

Agent Rocko may expose two repository tools only when composition receives an
explicit `MediatedCandidateCommandRunner`:

- `repository.candidate_check_catalog` is a bounded read-only projection of
  exact host-reviewed command identities; and
- `repository.run_candidate_check` is an exact-approval external effect that
  accepts only a sealed `candidate_id`, its expected build SHA-256, and one
  disclosed `command_id`.

The provider never supplies the executable, argument vector, working
directory, timeout, resource floor, environment, evaluator, reviewer,
guardian, or promotion behavior. The catalog is sealed, content-addressed,
limited to 64 commands and 32 KiB, and binds the size and SHA-256 of every
installed executable. The executable is reverified before and after use.

The command must already be required by the exact sealed H4 candidate. The H4
effect policy must independently allow both `candidate.process` and its
executable identity. The working directory is the immutable candidate root or
a reviewed child below it. The live source tree and sealed candidate are
snapshotted before execution and reverified afterward.

This is candidate preflight evidence. It does not mark an H4 check qualified,
perform evaluation or review, or grant promotion authority. Those remain the
independent H4 chain.

### Existing authority chain

The tools are visible only to role `worker.repository-self-build` with selected
skill `repository.command-test` and authority
`repository.candidate.execute`. Every effect additionally requires the exact
H3 operation/workload/attempt, H2 lease/fence/owner, unexpired exact-invocation
approval, and terminal/replay rules from ADR 0024.

`ResourceGovernedNativeProcessRunner.run_borrowed` runs one nested native
process under the already admitted H2 workload lease. It does not reserve a
second envelope or release the caller-owned lease. It still uses explicit argv
with `shell=False`, a minimal environment, exact PID/start-token binding,
bounded log output, cancellation/timeout handling, process-tree termination,
containment cleanup, and broker confirmation. A unique invocation identity
gives every command an immutable native log path.

Cancellation propagates through the existing mediated tool context. Completed,
non-zero, cancelled, timed-out, and output-limited native outcomes become
bounded evidence. A completed invocation replays its terminal receipt without
another process. A crash after native execution but before a terminal tool
receipt remains indeterminate after restart and is never automatically rerun.

### Explicit trust boundary

This surface is an authority-level candidate-only boundary for independently
reviewed command templates; it is not a hostile-code operating-system sandbox.
A reviewed executable could technically address paths outside its working
directory. Such a command must not enter the catalog unless its implementation
and arguments have been independently reviewed for observational candidate
behavior. Post-execution source/candidate verification detects prohibited
mutation but is not represented as rollback or prevention. Stronger isolation
for untrusted browser/computer/service backends is separate future work.

### Logging and result bounds

The command runner emits correlated start, completion, candidate-mutation, and
source-mutation events to the comprehensive operation log. Native output is
stored in an exact hash-bound file. The provider receives only a sanitized,
bounded UTF-8 preview, status, identities, hashes, and explicit false flags for
shell, qualification, review, and promotion authority.

## Qualification

The focused H1/H2/H3/H4 and native-process gate passed 58 tests. The broad
source gate passed 1,509 tests with 6 expected skips and 399 subtests in
123.14 seconds. Ruff was clean. A fresh 768,998-byte no-venv wheel with SHA-256
`96366D5805D382C9F737147E506D5DF84E47CBAE8B06709E3F1111E5C4DCF14F`
passed isolated target qualification, including the new public exports and
installed strict schema.

The first wheel command failed because the repository's `build/` directory
shadowed the `build` frontend package. A second attempt from `packaging/`
showed that the optional frontend was not installed. The successful build used
the ordinary installed `pip wheel --no-deps --no-build-isolation` path. The two
empty failed targets and attempt directories are retained; neither failure is
rewritten as success.

Fresh generation `AgentRocko-0.1.0-20260828-153013` contains the corrected
qualifier and passed independent installed-product qualification. Its rootfs is
1,241,784,320 bytes with SHA-256
`1EEB680D75B6DDD049D57F9E2803B7F74E2E6768B6EA048399E07B875798A94B`.
It has one direct AR-owned CPython 3.14.7, no venv or user site, no build
toolchain, and no donor runtime dependency. Its PGO workload passed 43/43 test
files, 9,910 tests run and 273 skipped in 5m44s; both 114-module checks had
zero missing or failed imports; 93 build/development packages were purged.

The installed command gate passed success, non-zero exit, timeout,
cancellation, exact approval, role/skill filtering, terminal replay, bad-build
rejection, crash ambiguity, immutable source/candidate verification, and zero
residual H2 process/activity state. It produced 68 comprehensive log lines,
71,071 bytes, SHA-256
`CD8932F6F97E9E37A66A456FB331A8FFF3C32300492561556FFB9658C58F19D0`.
All five native process bindings were stopped; the final broker had zero active
leases, process bindings, or activity bindings. The canonical evidence is:

- `docs/qualification/2026-08-28-reviewed-candidate-commands-relocated-portable-backend.json`;
- `docs/qualification/2026-08-28-reviewed-candidate-commands-relocated-portable.json`;
- `docs/qualification/2026-08-28-reviewed-candidate-commands-operations/operations.jsonl`;
  and
- `docs/qualification/2026-08-28-reviewed-candidate-commands-portable-release.json`.

The final focused packaging/routing/mediator/native gate passed 62 tests in
13.56 seconds, and Ruff is clean over `src`, `tests`, and `packaging`. A
whole-repository Ruff audit also found 43 pre-existing `E402` findings in the
donor-derived TTS server/worker only. They are recorded as separate product
debt and were not silently rewritten during this harness slice.

Failed qualification history remains explicit. The first fresh artifact's
command qualifier started cancellation before exact approval; the first
corrected host preflight still allowed cancellation before native binding; the
second host preflight omitted the explicit H2 release required after H3
completion. Those two implementation assumptions were corrected and the
final host preflight passed. The first corrected-rootfs installed invocation
omitted the installed `source/` path segment, and the second omitted
`PYTHONNOUSERSITE=1`; both temporary distros were unregistered, both driver
failures are preserved, and the unchanged rootfs passed with the correct
installed isolation envelope.

No source or installed qualification uses UI, a local model, a GPU, a venv,
another Python, a public port, or a second scheduler.

## Consequences

Agent Rocko gains useful command/test execution without a generic shell and
without copying TQ's parallel command authorities. Reviewed checks can run
inside the exact already-admitted operation envelope, keeping execution fast,
while approval, fencing, immutable evidence, replay, crash ambiguity, and
independent H4 qualification preserve quality.

Every new command is a code-review decision, not a provider-created string.
Web, browser, computer, creator, and publication tools must use equally closed
service-specific contracts; this ADR does not authorize them by analogy.
