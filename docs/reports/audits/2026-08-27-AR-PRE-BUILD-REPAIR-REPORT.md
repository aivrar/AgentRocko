# Agent Rocko pre-build repair report

Date: 2026-08-27

## Outcome

The bounded repair gate identified by the codebase/plan alignment audit is
complete in the current Windows checkout. Agent Rocko is now the active product
identity and configuration boundary. The project is prepared to continue the
full build as its own Linux distro on one dedicated local ingress port.

This report does not claim that the full Agent Rocko product is built. It
records the corrected foundation from which that build can safely proceed.

Historical clarification: at the time of this bounded repair there was no
portable Linux root filesystem, distro archive, disk image, installer, or
bootable artifact. That statement is superseded by the fresh portable build
record below; the wheel documented in this report remains only the earlier
Python application package.

## Superseding fresh portable build record

Later on 2026-08-27, the repaired builder produced generation
`AgentRocko-0.1.0-20260827-114104` and relocated-qualified its rootfs. The
generated build tree was later retired after promotion; the artifact is now
canonical at `linux/rootfs.tar.gz`.
It is 11,093,053,440 bytes with SHA-256
`99131C042D6A6D9266BD240E69401F037078D55B4617FC888D79DA796794F29E`.
It uses direct CPython 3.14.7, no venv, and one `pip check`-clean dependency
graph. Its installed start/stop lifecycle passed twice through public port
10190 with VME restart persistence and zero process/port survivors. Evidence:
`docs/qualification/2026-08-27-fresh-portable-rootfs-cp314.json`.

The artifact is a qualified portable baseline, not a claim that the full Agent
Rocko product and all four donor capability sets are finished.

## Recovery point

- Archive: `.recovery/agent-rocko-pre-repair-2026-08-27.tar.gz`
- Entries: 728
- Size: 2,249,482 bytes
- SHA-256:
  `DA20285BC3AAEC52CF2B6FAB880BFBF40B4B76183204086516A782406AA8DE58`
- Scope/exclusions and recovery notes are recorded in `.recovery/README.md`.

The archive predates all repairs in this report. It is ignored local recovery
state and was not committed or used to replace the dirty working tree.

## Product authority and distro preparation

- ADR 0010 supersedes ADR 0001 for final topology.
- The canonical installed service identity is `agent_rocko`.
- The target distribution is the `agent-rocko` Linux distro.
- The default runtime contract is one Agent Rocko-owned Python installed into
  directly, with no venv by default.
- This report originally left the Python version unset. The active fresh-distro
  record now selects AR-owned CPython 3.14.7; 3.13.15 is only a fallback after a
  reproduced required-dependency incompatibility.
- The active manifest is `config/product/agent-rocko.json`, schema `2.0.0`.
- The dedicated local endpoint is `127.0.0.1:10190`; a real bind/close smoke
  test succeeded on that address.
- HTTP is implemented for the current preparation slice. WebSocket transport,
  authentication, TLS, and donor capability proxying are not yet claimed.
- Non-loopback serving is rejected until authentication exists.

## Donor configuration correction

The active F0 registry was removed from installed configuration because it
required four permanent `preserve_runtime` islands and modeled the separate
native Windows VME build.

Its exact contents are retained only as migration evidence:

- `config/migration/f0-donor-service-registry.json`
- `contracts/migration/f0-donor-service-registry.schema.json`

Neither file is included in the wheel. The VME Windows build remains out of
scope; the user-designated VME distro still needs a current source inventory
before its migration begins.

## Identity and state repairs

- `agent_rocko` was added to every identity-bearing contract-spine schema and
  the Python identity validator.
- The four donor IDs remain accepted for migration provenance.
- New default sessions and rejection context identify Agent Rocko rather than
  TQ.
- The 26 directly identity-bearing schema files were mechanically updated and
  the complete 37-file spine schema set was revalidated through the tests.
- `SupervisionAuthorityState` is now a frozen value with read-only mapping
  projections, defensive serialization, canonical process-target keys, exact
  lifecycle/readiness values, exact key parity, exact schema version, and
  strict missing/unknown-field rejection.

## One checkpoint and one ingress path

- Public `operation run` and `operation resume` now drive
  `RepositoryVerticalSliceOperation`.
- `operation status`, restart recovery, the connection projection, and the
  served UI reconstruct that same atomic checkpoint family.
- The old `SingleAssignmentOperation` runner remains internally tested for
  compatibility, but it is no longer the public CLI workflow.
- `agent-rocko serve --checkpoint <path>` is the canonical server command.
  `ui serve` remains a compatibility alias.
- The single listener provides `/`, `/health`, `/api/health`, `/api/ready`,
  `/api/product`, `/api/state`, and `/api/events`.
- The prior client-only `/api/update` projection surface is disabled by
  default, so the installed command does not expose an unauthenticated second
  mutation authority.
- External inspection, worker result, verification, and independent-review
  inputs are required unless `--allow-synthetic-demo` is explicitly selected.

## Packaging and Linux lane

The wheel now includes:

- one active Agent Rocko product manifest;
- 43 active foundation/product/spine JSON schemas;
- zero migration registry/schema entries; and
- zero old `service-registry.json` entries.

Built artifact at repair time (generated file later cleaned):

- `build/repair-wheel-2026-08-27/agent_rocko-0.1.0-py3-none-any.whl`
- 135 wheel entries
- SHA-256:
  `0B592873FDDE6E151C4DEC17F16437CB3AEF5F134E29CF63C8C24553411758C2`

At repair time the wheel was installed into the plain target directory
`build/repair-wheel-install-2026-08-27` (not a new product venv). Its installed
public API loaded the packaged manifest and reported `agent_rocko`, `linux`, and
port `10190`.

`.github/workflows/linux-foundation.yml` adds Linux checks on Python 3.10 and
3.13 for product validation, Ruff, the complete deterministic suite, and wheel
construction. This lane is committed configuration but was not executed by a
remote Linux runner during this local Windows repair. It verifies the currently
declared package range; it does not select the final distro Python.

## Final local verification

- Full pytest: `1041 passed, 1 skipped` in 44.73 seconds on Windows/Python
  3.13.11. The skip is the existing symlink-capability case.
- Ruff: passed for `src`, `tests`, and `agent_rocko`.
- `compileall`: passed for `src` and the public package shim.
- Product manifest CLI validation: passed.
- `git diff --check`: passed; emitted only the repository's existing
  informational LF-to-CRLF warnings.
- Focused product/identity/CLI qualification: 32 passed.
- Contract/export qualification: 256 passed.
- Supervision/work-path/repository qualification: 60 passed.
- Unified runner/status/UI/CLI qualification: 58 passed.
- Default ingress bind smoke: `127.0.0.1:10190` succeeded.

## Full-build work that remains

The repair deliberately did not fabricate implementation evidence for the
large build. The following are still real work:

1. Locate and inventory the authoritative VME distro without opening the
   separate Windows build.
2. Re-inventory current TQ, Omni, TTS, and VME distro dependency graphs and
   qualify one exact canonical Linux Python.
3. Port the real TQ-derived harness/provider/model execution into the
   repository checkpoint and evidence authorities.
4. Implement the real unified HTTP/WebSocket transport, authentication,
   streaming, cancellation, artifacts, and private internal routing on the one
   ingress.
5. Add OS process control, measured readiness, hardware observation, resource
   admission, recovery executables/services, and update/rollback mechanics.
6. Migrate and requalify TTS, Omni, and VME capabilities rather than stopping
   at typed adapters and synthetic transports.
7. Build and render-qualify the coherent chat/creator UI.
8. Assemble, boot, install, update, recover, and release-qualify the actual
   Agent Rocko Linux distro.

The dependency-ready next phase is the donor/dependency qualification and one
real TQ-harness execution slice through the unified repository checkpoint and
port `10190`.
