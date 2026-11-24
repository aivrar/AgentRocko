# ADR 0025: Native Windows guardian and installed-product replacement

Date: 2026-08-28

Status: accepted and qualified

## Context

ADR 0020 qualified isolated content-addressed self-build, independent H2
qualification/review, guardian-only release promotion, Linux cgroup
containment, health, rollback, and objective resume. ADR 0024 then completed a
real provider-authored multi-file plan through that authority chain. Two
installed-product boundaries remained: the running portable product could not
replace its complete Windows/Linux envelope, and no compiled process outside
the replaceable runtime could recover a failed start or enter safe mode.

The governing rules remain **No fancy precarious voodoo code** and **Speed is
King; Quality is God**. The survival boundary must therefore be small,
explicit, bounded, independently inspectable, and unable to acquire model,
agent, scheduler, UI, or generic-shell authority.

## Decision

### Stable survival boundary

Root `AgentRocko.exe` is a Rust-standard-library-only Windows guardian with
identity `agent-rocko.windows-guardian/1`. It is the stable survival kernel and
is intentionally outside the ordinary replaceable envelope. The replaceable
Windows host is `AgentRockoRuntime.exe`.

The guardian owns only:

- one exact Windows named mutex for the installed root;
- bounded strict native control files and SHA-256 verification;
- replacement staging, same-volume switch, durable journal, rollback, and
  restart recovery;
- exact child-handle monitoring;
- loopback readiness for the expected build identity;
- recovery-handoff delivery and acknowledgement;
- bounded restart counting, safe mode, and exact-build safe-mode clear;
- exact `wsl.exe --terminate linbox-Agent_Rocko` when maintenance or failed
  health requires whole-distro stop;
- comprehensive append-only `guardian-state/operations.jsonl` events.

It has no crate dependencies, HTTP framework, shell, PowerShell, Python,
model, provider, routing, scheduler, optional installer, product UI, or agent
logic. The only unsafe Rust is the minimal documented kernel32 mutex FFI.

### Exact replaceable envelope

Installed-product replacement is limited to these six paths:

1. `AgentRockoRuntime.exe`
2. `app.json`
3. `artifact-manifest.json`
4. `linux/rootfs.setup_hash`
5. `linux/rootfs.tar.gz`
6. `webview.dll`

`InstalledProductReplacementAuthority` hashes that complete envelope, binds it
to an exact active-build compare-and-swap, requires an exact request-hash
approval, refuses links/traversal/cross-volume candidates, writes canonical
request/handoff/native-plan files durably, and only then arms
`guardian-state/pending.guard`. Preparation never performs promotion.

The native guardian independently rereads and rehashes the active and
candidate files. It hard-links or copies immutable staging/backups, journals
every switched file, writes the new active identity only after all six files
verify, and automatically restores the exact prior envelope after a switch or
health failure. Incomplete prepared/switching journals recover on the next
guardian start. Unknown prior identity is never invented.

### Runtime identity and recovery handoff

Managed serving exposes exact `build_id` and `instance_id` at
`/api/runtime-identity`. The guardian accepts readiness only from a loopback
HTTP 200 response carrying the expected build and an instance identity. The
Linux launcher accepts only a bounded regular recovery-handoff file with its
expected SHA-256, installs it atomically into the AR-owned recovery inbox, and
writes the exact host acknowledgement before readiness can complete.

The guardian passes Windows-to-WSL strings with `/u` and paths with `/pu` in
`WSLENV`; `/w` is deliberately not used because it suppresses Windows-to-WSL
propagation.

### Safe mode

The guardian retries only the configured positive bound, at most five. A
repeatedly failing build enters an explicit safe-mode state and returns a
stable failure code rather than opening a retry loop. Safe mode clears only
for the exact active build. Status is read-only and reports active build,
pending transaction, recovery requirement, safe mode, crash count, and last
transaction.

### Stable guardian updates

The ordinary six-file transaction cannot replace the executable currently
providing survival. A future update to `AgentRocko.exe` itself requires a
separate independently qualified bootstrap handoff. This is an explicit small
remaining H4 boundary, not an implicit self-overwrite trick.

## Qualification

Native fixture qualification proves successful replacement/handoff,
automatic rollback, candidate tamper rejection, exact two-attempt safe mode,
exact-build clear, and 31 durable events. The final guardian is 370,688 bytes,
SHA-256
`378A7217F5E236D4CCEB1A85AEC9EEC834C53F62A8E033A443F7ABA26A4EC477`.

A second no-runtime qualifier used the previously qualified 1,241,384,960-byte
portable generation as installed state and the new 1,241,681,920-byte
generation as candidate. The guardian switched and rehashed the real six-file
envelope, activated build
`build-47b4a4ecf86b26ee6304893aaf1729295b56c2ea1467e3b78e801226241e6cf4`,
then explicitly rolled back and reverified the exact prior build. Twelve native
events survive in the audit state.

Fresh portable generation `AgentRocko-0.1.0-20260828-124856` contains direct
AR-owned CPython 3.14.7, no venv, no build toolchain, no donor runtime
dependency, the native guardian, the replaceable runtime, and bootstrapped
guardian state. Independent relocated qualification passed. Its rootfs
SHA-256 is
`47B4A4ECF86B26EE6304893AAF1729295B56C2EA1467E3B78E801226241E6CF4`.

The final source gates are Ruff clean, 1,502 Python tests passed with 6
expected skips, four Rust unit tests passed, Rust formatting passed, and
Clippy passed with warnings denied.

Machine-readable evidence:

- `docs/qualification/2026-08-28-windows-guardian-installed-product-replacement.json`
- `docs/qualification/2026-08-28-native-guardian-relocated-portable-backend.json`
- `docs/qualification/2026-08-28-native-guardian-real-portable-envelope-replacement.json`
- `docs/qualification/2026-08-28-native-guardian-visible-promotion.json`
- `docs/qualification/2026-08-28-native-guardian-portable-release.json`

Failed attempts and their precise repairs remain beside the passing evidence;
none is rewritten as a first-attempt pass.

No qualification opened UI, loaded a model, used a GPU, created a venv or
second product Python, installed an optional component, or used an external
network except the portable build's expected Ubuntu/Python/package acquisition.

## Consequences

H4 is now estimated at **98%**, not 10/10. The compiled survival, installed
whole-product transaction, rollback, handoff, restart recovery, and safe-mode
gaps are closed. Remaining H4 work is a separately qualified stable-guardian
update/bootstrap and broader representative production-duration recovery
evidence. Safe command/browser/creator breadth, recursive supervisor journeys,
semantic learning, neutral competitor benchmarks, donor integration, and the
unified UI remain other harness/product horizons.

## 2026-08-30 source amendment: installed WSL generation replacement

The original six-file envelope transaction did not by itself replace an
already registered `linbox-Agent_Rocko` distro. The retained Linbox host reuses
a registered distro, so Linux startup could correctly reject a stale build ID
while leaving a newly activated rootfs unable to start. Current source closes
that identity/lifecycle gap in the native guardian.

Portable bootstrap now explicitly records one strict WSL configuration for
`linbox-Agent_Rocko`. Fixture guardians and unrelated installations do not
receive distro-replacement authority. Before launching a configured AR
runtime, the guardian reads the bounded installed Linux build identity. A
mismatch performs this direct transaction:

1. stop the exact AR distro;
2. stream an uncompressed archive of AR-owned persistent `/var/lib`,
   `/var/cache`, and `/var/log` state to the guardian state tree;
3. export the complete prior distro as the recovery image and fsync both
   archives before unregistering anything;
4. unregister only the exact configured distro;
5. import the verified active envelope rootfs into a generation-specific WSL2
   directory and restore the preserved AR state; and
6. reimport the complete prior distro if candidate import or state restoration
   fails, retaining the backup when even recovery cannot complete.

The imported rootfs still obtains its build identity through the existing
bounded `setup.sh` manifest verification; the guardian does not forge Linux
identity. Candidate health/handoff failure continues through the existing
envelope rollback, after which the same generation transaction restores the
prior rootfs while preserving current state. Exact native events record start,
completion, recovered failure, and recovery-required failure.

This amendment is source-qualified, not a claim that current source has been
rebuilt into or exercised as a newly promoted portable rootfs. Rust formatting,
five unit tests, Clippy with warnings denied, all 17 static portable-contract
tests, and the focused Python authorization gates pass. A deliberately
installed stale-distro replacement/rollback qualification remains a later
release gate because running that proof unregisters and reimports a real WSL
distro.
