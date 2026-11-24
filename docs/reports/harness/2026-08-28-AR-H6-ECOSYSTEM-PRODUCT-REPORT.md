# Agent Rocko H6 ecosystem/product report

Date: 2026-08-28

Status: backend ecosystem/product foundation materially advanced and qualified;
the exact native component acquire/install/release lifecycle and a fresh
relocated portable Linux artifact now pass. Live ecosystem breadth, donor
runtime journeys, whole-product replacement, and UI remain open.

## Outcome

AR now has bounded Agent Skills import/publication, MCP and ACP projections,
remote-node trust/admission, product doctor/update/diagnostics commands, a lean
base dependency lock, and an exact optional native component lifecycle.

Implemented and qualified:

- Agent Skills-compatible package import into immutable content-addressed
  storage, inert assets/scripts, H5 qualification, independent publication,
  and exact `HarnessSkill` projection;
- MCP negotiation/list/call and ACP v1 sessions over AR's canonical H3
  authorities, without adding another public listener;
- explicit remote pairing, authenticated attestations, H2 admission, fencing,
  signed completion, cleanup-required handling, restart, and revocation;
- backend product doctor, read-only update projection, deterministic redacted
  diagnostic bundles, and CLI commands;
- a lean core lock containing only PyYAML 6.0.3 and setuptools 80.9.0 beyond
  AR itself;
- exact Codex CLI 0.150.1 x86_64 Linux lock and safe archive driver;
- bounded exact HTTPS acquisition with a saved review bundle and explicit
  confirmation;
- H2-owned transactional native install and exact release, including a shared
  execution lock, tree verification, atomic staging/rename, state revision
  CAS, fsync-backed journals, rollback, and restart recovery;
- public root exports plus isolated built-wheel data/import qualification;
- a fresh Ubuntu 24.04 portable rootfs with one direct AR-owned CPython 3.14.7,
  no venv, and the complete build toolchain purged before export;
- independent relocation qualification of the exact exported rootfs.

No visual or UI work was started.

## Doctrine applied

**No fancy precarious voodoo code** means strict schemas, ordinary dataclasses,
explicit dispatch, exact hashes, bounded I/O, dependency injection, durable
state machines, and visible failures. Native lifecycle code does not use a
shell, dynamic code loading, reflection-heavy wiring, task-text routing,
generic archive extraction, secret guessing, or silent success.

**Speed is King; Quality is God** means H2 owns resource-consuming activity,
the base distro does not preload optional dependency graphs, compatible
dependencies are shared, and observation/planning remain fast and read-only.
Those speed choices do not bypass confirmation, hashes, fencing, rollback,
recovery, or comprehensive operation logs.

## Evidence

- Focused native lifecycle/product gate: **90 passed, 1 skipped in 10.72
  seconds**.
- Broad backend gate: **1,362 passed, 6 skipped, 353 subtests passed in 154.30
  seconds**.
- Packaging qualifier correction gate: **14 passed**; Ruff is clean.
- Built wheel:
  `build/wheel-release-20260828-054610/agent_rocko-0.1.0-py3-none-any.whl`,
  **700,429 bytes**, SHA-256
  `1BE0700B6C4D6A4B8CE717E9D6DC7429C37CD4148F64B1D447A2E393899B4C8E`.
- Historical ADR 0023 portable artifact (superseded by the addendum below):
  generation `AgentRocko-0.1.0-20260828-054840`, rootfs
  **1,240,401,920 bytes**, SHA-256
  `D8F52255AB2BB633DE50E2CD373829556D4CE105994A36D28F5843ED46272DD0`.
- The artifact manifest hash matches the file. A separate WSL import proved
  installed-site-package imports, native Python modules, first-start H2
  configuration, all three component lifecycle profiles, exact Codex lock
  resolution, build-toolchain absence, and a passing product doctor.
- The qualification helper's stale list index was caught during relocation,
  replaced with an explicit component-lock constant, re-tested, incorporated
  into a clean re-export, and independently requalified.

Machine-readable records:

- `docs/qualification/2026-08-28-h6-native-component-lifecycle.json`
- `docs/qualification/2026-08-28-h6-native-lifecycle-relocated-portable-backend.json`

The qualification used no GPU, local model, provider credential, provider
inference, listener, UI, venv, second Python, optional component install, or
donor runtime.

## Honest rating

H6 backend ecosystem/product completeness is **72%**. Updated whole-harness
ratings are:

- TQ behavior transferred into AR: **86%**.
- Competitive behavior built: **60%**; neutrally proven superior: **0%**.
- Complete planned AR harness: **75% (7.5/10)**.

This is not 10/10. Material remaining work includes:

- broad live tools/providers/browser/computer/Git/catalog execution through
  the canonical permission, role, skill, routing, and operation authorities;
- representative live recursive supervisor/worker, continuation, repair,
  schedule, and retained-operation journeys;
- authenticated live MCP/ACP composition, A2A only where it adds a necessary
  product boundary, and real multi-node remote transport;
- compiled Windows survival/safe-mode behavior and transactional whole-product
  self-replacement;
- representative TTS, Omni/ComfyUI, VME, and inference-engine journeys with
  shared dependency qualification and optional installation;
- live semantic learning and neutral competitor benchmarks;
- the unified product UI, which still requires advance notice before work.

## Next harness move

Return directly to the remaining TQ-to-AR harness gap. The next non-UI vertical
slice should connect qualified tool/catalog execution to AR's existing
permission, system/role/skill routing, H2 resource, and H3 retained-operation
authorities, then qualify a representative CPU/Codex-CLI recursive operation.
Local-model and GPU qualification remains deferred while the GPUs are occupied.

## Post-H6 addendum: ADR 0024 mediated tools

The next harness move above is complete in source. AR now owns a sealed bounded
tool catalog, exact H1/H2/H3 mediation, durable approvals and effect receipts,
finite resumable provider turns, and headless/MCP tool control. A CPU-only live
Codex CLI qualification completed two turns and one `repository.file_hash`
call with zero surviving resources or processes and no GPU, local model,
listener, UI, venv, or second Python.

The superseding estimates are H6/backend **80%**, TQ behavior transferred
**91%**, competitive behavior built **68%**, neutrally proven superior **0%**,
and complete planned AR harness **80% (8.0/10)**. The exact behavior and
remaining gaps are maintained in ADR 0024 and
`docs/reports/harness/2026-08-28-AR-MEDIATED-TOOLS-AND-CODEX-LIVE-REPORT.md`.

Fresh wheel
`build/wheel-mediated-20260828-075937/agent_rocko-0.1.0-py3-none-any.whl`
passed isolated target qualification. Fresh portable generation
`AgentRocko-0.1.0-20260828-080134` then passed independent relocated backend
qualification and is promoted at `linux/rootfs.tar.gz`. Its rootfs is
**1,241,047,040 bytes**, SHA-256
`21874EE0C03D58E89171737F2E65FD620B9F2A2D461443D18E2926858B706025`.
The two precondition failures and final pass are preserved under
`docs/qualification`; the temporary qualifier distro and superseded generated
portable directories were removed.

## Superseding installed-product survival checkpoint

ADR 0025 closes the previously open installed whole-product replacement and
compiled Windows survival/safe-mode backend. A strict Python authority binds
one exact six-file candidate manifest, active-build CAS, approval, and recovery
handoff. A small Rust-standard-library-only guardian independently rehashes,
stages, journals, activates, rolls back, recovers incomplete work, monitors the
exact runtime, verifies loopback build identity, and enters bounded safe mode.
It creates no second product authority or port.

Fresh generation `AgentRocko-0.1.0-20260828-124856` passed wheel, relocation,
native fixture, real 1.24 GB envelope apply/rollback, visible promotion, and
final source/native gates. H6/backend is now honestly **88%**; TQ transfer is
**95%**, competitive behavior built **77%**, neutrally proven superiority
**0%**, and the whole planned harness **87% (8.7/10)**. Remaining H6/product
work is broad qualified tool/integration transport and donor/UI breadth, not
permission to add duplicate runtimes, schedulers, ports, or dependency graphs.
