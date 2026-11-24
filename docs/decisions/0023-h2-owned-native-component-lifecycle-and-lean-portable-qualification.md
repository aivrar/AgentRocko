# ADR 0023: H2-owned native component lifecycle and lean portable qualification

Date: 2026-08-28

Status: accepted and backend-qualified

## Context

ADR 0022 qualified the first exact Linux native-component lock and transaction
driver, but deliberately left acquisition, installed-product composition,
release, and a clean current-source portable build open. A usable optional
component cannot stop at “the archive can be extracted.” The product needs one
reviewable path from planning through acquisition, verification, installation,
state, update observation, and eventual removal. Every resource-consuming step
must remain under H2, while first-start planning must remain read-only.

The governing rules remain **No fancy precarious voodoo code** and **Speed is
King; Quality is God**. Optional components exist to prevent base-image bloat;
their lifecycle must not create a shell installer, a second Python, an implicit
venv, another public port, or an unowned cache.

## Decision

### Exact H2-owned acquisition and installation

`QualifiedNativeArtifactAcquirer` downloads only the artifact named by the
current qualified lock. The HTTPS transport has bounded redirects, time,
bytes, and approved hosts. The artifact sink is atomic and content addressed;
size and SHA-256 must match before cache publication. No response body is piped
to a shell and no generic command is accepted from a component plan.

`NativeComponentProductService` is the installed-product composition root. Its
read-only plan binds the catalog target, exact lock digest, artifact projection,
dependency plan, confirmation requirement, and `executes_commands: false`.
Execution accepts that saved bundle, explicit confirmation, an operation ID,
and a bounded timeout. It opens the product's one H2 database, reserves the
declared download and native-probe profiles, and delegates commit/recovery to
the existing component transaction.

The first qualified product path is Codex CLI 0.150.1 for Linux x86_64. Codex
and Grok remain optional; neither is placed in the lean core or used as a
second product daemon.

### Crash-recoverable exact release

`NativeComponentReleaser` owns removal of one exact installed native tree and
its qualified source tree. A release plan is read-only and binds:

- component and qualified-lock identity;
- current component-state revision;
- exact installed version/ref;
- target/source presence and estimated reclaimed bytes;
- action, blocker, plan digest, and `executes_commands: false`.

Execution requires explicit confirmation and the saved plan. It shares the
same component execution lock as installation, verifies both managed trees
against every locked path, byte count, digest, and mode, then atomically moves
them to a private release work tree. Only after staging succeeds does the
optional-component authority commit `absent` state through revision CAS.

A bounded fsync-backed journal records prepared, staged, state-committed,
completed, or rolled-back phase. Before state commit, failure or restart
restores both trees. After state commit, restart completes private-tree cleanup.
Ambiguous state, path escape, links, unexpected files, changed bytes, stale
plans, competing trees, or a journal requiring a different lock fail closed.
Terminal journal history is bounded. Release itself executes no component
command and runs under a non-preemptible H2 `component_release` lease.

The installed CLI surfaces are:

- `agent-rocko product component plan COMPONENT`
- `agent-rocko product component install COMPONENT --plan ... --confirm ...`
- `agent-rocko product component release-plan COMPONENT`
- `agent-rocko product component release COMPONENT --plan ... --confirm ...`

These are backend product operations. No UI was added.

### One direct Python and a purged build toolchain

The portable build compiles AR-owned CPython 3.14.7 directly into `/usr/local`
with PGO and LTO. Runtime package installation targets that interpreter; no
venv is created and `sys.prefix == sys.base_prefix` is required. Build-only
compiler/header packages are captured before the compile and purged after AR
installation. Runtime native-module providers remain explicitly qualified.

First-start resource configuration is derived from observed host and cgroup
ceilings and includes distinct component download, probe, and release profiles.
Product doctor fails an installed product missing any of those profiles.

## No-voodoo consequences

- No shell string, runtime code generation, reflection-based driver discovery,
  task-text guessing, retry maze, hidden fallback, or monkeypatch-dependent
  production behavior was introduced.
- Acquisition, install, and release are ordinary explicit state machines with
  typed immutable inputs, exact roots, bounded files, digests, locks, CAS, and
  fail-closed recovery.
- “Absent state plus orphan files” is a blocker, not silent success or an
  opportunistic recursive delete.
- Tests inject failures to prove seams; production recovery does not depend on
  those injections.

## Speed and quality consequences

- A qualified artifact is cached once by exact digest and shared by repeated
  plans/installs; the base distro remains lean when components are not selected.
- Planning and update observation do not start H2, touch the network, execute a
  process, or create installed state.
- One shared execution lock prevents install/release races. Atomic moves make
  rollback fast without copying large component trees.
- H2 accounts for download, executable proof, and release I/O separately,
  preserving interactive/recovery reserves and cleanup attribution.
- None of those speed choices bypasses exact verification, confirmation,
  comprehensive logs, state authority, restart recovery, or final-rootfs proof.

## Rejected alternatives

- Keep optional tools in the base image “just in case.”
- Install or remove through a component-provided shell script.
- Trust state alone and delete an unverified directory recursively.
- Use a second Python or component-specific venv for a native CLI.
- Give acquisition, release, or each optional tool its own service port.
- Mark state absent before both managed trees are safely staged.
- Treat a source-tree or wheel test as proof of the exported Linux rootfs.

## Qualification evidence

- Native lifecycle/product/resource focused gate: 90 passed, 1 expected
  platform skip.
- Broad backend/contract/packaging gate: 1,362 passed, 6 expected skips, 353
  subtests.
- Full `src`, `tests`, and Linux packaging Ruff gate: clean.
- Seven release tests prove success, no-change behavior, confirmation/stale/
  orphan/tamper refusal, rollback on state failure, pre-commit restart restore,
  and post-commit restart cleanup.
- A 700,429-byte wheel with SHA-256
  `1be0700b6c4d6a4b8ce717e9d6dc7429c37cd4148f64b1d447a2e393899b4c8e`
  qualified from a plain target without a venv or source import. It contained
  the release implementation, all three release contracts, and the exact
  Codex lock.

The exact current-source portable artifact and relocated-rootfs results are
recorded in the maintained H6 report and `docs/qualification/` after export.
No local model, GPU, provider credential, provider inference, second Python,
venv, public listener, new port, optional component install, or UI was used by
this slice.

Owners: ADR 0015, ADR 0018, ADR 0020, and ADR 0022
