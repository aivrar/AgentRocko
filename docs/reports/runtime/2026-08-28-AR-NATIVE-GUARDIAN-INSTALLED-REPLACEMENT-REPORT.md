# Agent Rocko native guardian and installed replacement report

Date: 2026-08-28

Status: compiled Windows survival boundary, real installed envelope
replacement/rollback, safe mode, fresh portable rebuild, relocation, and
visible promotion qualified

## Outcome

AR now launches through a small native Windows guardian and keeps the donor
portable host as `AgentRockoRuntime.exe`. The guardian survives ordinary
runtime replacement, owns exact recovery state, and never owns agent or model
logic. The Python product authority and native guardian share one closed
six-file replacement contract with exact hashes, active-build CAS, approval,
handoff, per-file journal, rollback, and restart recovery.

Implemented and qualified:

- strict installed-product request, approval, handoff, manifest, and guardian
  state schemas;
- exact six-file candidate inspection with 64 GiB per-file and bounded control
  files;
- a Rust 1.95.0, standard-library-only, dependency-free Windows guardian;
- one named mutex, independent SHA-256, strict native state parsing, same-
  volume staging/backups, and per-file durable switching;
- automatic recovery of interrupted preparation/switching and exact explicit
  rollback;
- exact child-handle monitoring and whole-distro WSL termination on forced
  stop;
- exact build/instance readiness at `/api/runtime-identity`;
- bounded recovery handoff plus acknowledgement across Windows/WSL;
- bounded retry, safe mode, status, and exact-build safe-mode clear;
- bootstrapped guardian state in the portable generation and stable visible
  root promotion with the native guardian switched last;
- retained prior visible launcher/envelope under
  `build/portable/visible-envelope-pre-native-guardian-20260828-135401`.

No dashboard or visual UI work was started.

## Doctrine

**No fancy precarious voodoo code** is enforced through closed tab-delimited
native state, closed JSON schemas, ordinary immutable dataclasses, exact path
lists, exact hashes, explicit subprocess argument vectors, one minimal Win32
mutex FFI, finite loops, and visible failure. There is no shell construction,
reflection dispatcher, runtime injection, process-name kill, hidden fallback,
or self-overwrite trick.

**Speed is King; Quality is God** is enforced by same-volume hard links where
available, a 370,688-byte survival binary, loopback-only health, and a single
stable guardian instead of a second product runtime. Those speed choices never
bypass rehashing, approval, compare-and-swap, durable journals, rollback,
handoff acknowledgement, or post-promotion verification.

## Qualification results

- Native guardian fixture: passed successful replacement/handoff, automatic
  rollback, tamper rejection, exact two-attempt safe mode, exact-build clear,
  and 31 native events.
- Real portable envelope: passed old-to-new apply in 107.044 seconds and exact
  rollback in 42.09 seconds; all six files were rehashed at each trust
  boundary; 12 events retained.
- Fresh wheel: 760,843 bytes, SHA-256
  `08C8E8854FE8A0B2F67BC3A35334406E9CA796F273F4E34C2D4BD321D4767B15`;
  isolated target qualification passed with no venv.
- Fresh rootfs: 1,241,681,920 bytes, SHA-256
  `47B4A4ECF86B26EE6304893AAF1729295B56C2EA1467E3B78E801226241E6CF4`.
- CPython 3.14.7 PGO: 43/43 files, 9,910 tests run, 273 skipped, result
  `SUCCESS` in 3m51s; 114 compiled modules checked, 0 missing, 0 failed.
- Runtime dependency health: `pip check` passed; 93 build/development packages
  purged; build toolchain absent.
- Independent relocation: passed direct `/usr/local/bin/python3.14`, no venv,
  no user site, installed contracts/locks, clean H2 broker, native modules,
  optional-component review-only plan, and product doctor.
- Final gates: Ruff clean; 1,502 passed, 6 expected skips in 120.39 seconds;
  Rust format clean; 4 Rust tests passed; Clippy clean with warnings denied.
- Visible guardian status: exact new build active; safe mode false; no pending
  replacement, recovery requirement, crash count, running AR process, or AR
  WSL distro.

The CPython build emitted GCC LTO diagnostics in bundled `libmpdec`; they did
not fail compilation. The PGO decimal tests, both 114-module checks, relocated
`decimal` import, and product/package health checks all passed. Pip's generic
root warning is expected because this owned distro intentionally installs its
one Python directly in `/usr/local`, not in a venv.

## Preserved corrections

- Native fixture attempt 1 found noncanonical install-volume comparison;
  install root is now canonicalized.
- Native fixture attempt 2 found HTTP whitespace compaction erased the raw
  status boundary; status is checked before compact JSON matching, with a Rust
  regression test.
- Direct WSLENV experiments proved `/w` suppresses Windows-to-WSL propagation;
  strings now use `/u`, paths `/pu`.
- The first real-envelope qualification completed apply/rollback but read the
  wrong native log filename; the failed record and rolled-back journal remain,
  and the final fresh run passed.
- Visible promotion completed but the local .NET lacked a three-argument
  `File.Move` overload for publishing evidence. All eight product hashes and
  rollback files were rechecked, the retained evidence was published without
  repeating the switch, and the script now uses the available two-argument
  move with a fresh-path guard.

## Honest completeness

- TQ harness behavior transferred: **95%**.
- Competitive behavior built: **77%**; neutrally proven superior: **0%**.
- Complete planned AR harness: **87% (8.7/10)**.
- H4 transactional self-building/survival: **98%**.
- H6 ecosystem/installed-product backend: **88%**.

These estimates keep a five-point uncertainty band and are not a 10/10 claim.
The native guardian itself deliberately requires a separately qualified
bootstrap update. Material remaining work also includes safe command/test,
browser/web/computer/creator/publication tools; broader recursive supervisor,
repair, schedule, and semantic-learning journeys; neutral competitor
benchmarks; and integrated TTS, Omni/ComfyUI, VME, optional engine/CLI, and
unified UI product journeys. Tell the user before visual UI work.
