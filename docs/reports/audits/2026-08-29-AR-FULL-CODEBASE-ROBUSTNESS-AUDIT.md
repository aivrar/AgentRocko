# Agent Rocko full codebase robustness audit

Date: 2026-08-29  
Scope: complete current AR repository, current planning authority, retained
portable/build artifacts, and the three creative donor sources.  
UI status: no UI work was performed.

## Executive result

The current AR source is a large, coherent non-UI product foundation rather
than four distros stacked together. Its strongest areas are typed authority,
durability, one-ingress composition, bounded operations, exact process
identity, shutdown, guarded self-build, and the transferred TTS/audio/VME
foundations. The audited code has no known test failure after the repairs in
this pass.

It is not honest to call the whole planned product complete. The principal
remaining risk is breadth and current portable proof: most optional creator
engines do not yet have production install/qualification drivers, the current
VME donor has 88 uncommitted entries beyond AR's pinned donor commit, ComfyUI
and most Omni execution remain unqualified, advanced VME rendering is partial,
and the visible rootfs predates current source.

No suspected stub, compatibility surface, or retained build generation was
removed.

## Inventory and audit method

- 543 Python files in the repository when tests are included.
- 315 Python files and 155,624 lines in the runtime/source scopes
  (`src`, `engines`, and source-checkout shims).
- 144 JSON configuration/contract files, 116 Markdown files, and about 1,161
  Python test definitions were inventoried.
- Standard lint, expanded Ruff security/bug/performance checks, AST stub and
  exception scans, subprocess/URL/SQL inspection, unbounded-read inspection,
  dependency auditing, optimized-mode import, source doctor, focused
  resource-warning tests, the broad CPU-only regression suite, packaging
  tests, and an isolated wheel build were run.
- No GPU, local model, perceptual media, remote service, or UI test was run.
  Those remain deferred by the user's direction and are not represented as
  passes.

Expanded Ruff intentionally produced many donor/style signals: 690 across all
donor and AR source for `S`, `B`, `ASYNC`, `PERF`, `FURB`, and `RUF`; the AR
core accounted for 51 security/bug signals and 39 performance/refurbishment
signals. Most were reviewed false positives around fixed SQL fragments,
validated loopback URLs, and exact no-shell subprocesses. Complexity scanning
reported 773 structural warnings, led by 258 complex functions. These are
maintainability signals, not 773 reproduced defects, and mechanically splitting
them would create more risk than it removes.

## Defects repaired in this audit

### Public-ingress resource exhaustion

The unified ingress used `ThreadingHTTPServer` without a connection timeout or
a global handler-thread bound. Credential concurrency was enforced only after
the server had accepted and parsed a request, so unauthenticated slow clients
could hold unbounded handler threads.

`served_ui.py` now uses a small explicit bounded server:

- at most 64 handler threads;
- 30-second idle/read/TLS-handshake timeout;
- bounded listener backlog;
- excess connections are closed before a handler thread is created;
- accepted sockets are tracked and closed by `server_close()`;
- direct TLS is wrapped after the raw socket receives its timeout, so a stalled
  handshake cannot block the listener indefinitely.

Behavioral tests prove that a second connection is rejected when the configured
one-thread ceiling is occupied.

### Oversized in-memory responses

- ComfyUI retains an 8 GiB streaming artifact ceiling, but `fetch_output()` can
  no longer allocate that amount in RAM. In-memory fetch is capped at 64 MiB;
  larger artifacts must use the existing streaming path.
- MiniMax Music 3 private-worker JSON responses are capped at 4 MiB, with
  bounded reads, strict `Content-Length`, UTF-8, and JSON validation.
- Operation-log rotation now compresses in 1 MiB chunks instead of duplicating
  a complete 32 MiB log in memory. Log tailing parses bounded lines as a stream
  rather than reading every selected archive into one bytes object.

### Improper process and database cleanup

- The guardian runtime previously discarded a live `Popen` wrapper after
  registering the exact process. Containment later stopped the OS process, but
  Python could destroy the unreaped wrapper while it still looked live. The
  controller now retains local handles, reaps them on exact stop, and performs
  cleanup if state publication fails.
- Comfy restart/adoption cleanup now reaps its original local process wrapper,
  closes its log stream, clears local records, and releases resources on the
  lifecycle-absent path.
- SQLite tamper fixtures no longer use `sqlite3.Connection` as if its context
  manager closed the connection. They explicitly commit and close.
- The affected suite passes with both `ResourceWarning` and pytest unraisable
  process warnings promoted to errors.

### Correctness checks that disappeared under optimization

All production `assert` statements in `src/agent_rocko` were replaced with
explicit typed integrity/runtime errors. They covered finished-media execution,
job documents, observability, Omni runtime selection, optional-component and
shared-dependency parsing, product artifacts, TTS sanitization, and VME command
rows. `python -O` can no longer silently remove these checks.

The endpoint port validation expression and a loop-captured quantile helper
were also made explicit. VME's `__import__("re")` expressions were replaced by
a normal import.

### Dependency vulnerability

The qualified base and foundation locks pinned `setuptools==80.9.0`, affected
by CVE-2026-59890 / GHSA-h35f-9h28-mq5c. All live build, setup, test, core-lock,
and foundation-lock pins now use `setuptools==84.0.0`. The shared graph binds
the new foundation-lock SHA-256
`ba953b3ea5f690161e0daf31f79a91630bfb55787f968baa99560ec17e3c7444`.
ADR 0022 retains its historical text and has a dated security supersession.

Primary references:

- <https://github.com/advisories/GHSA-h35f-9h28-mq5c>
- <https://pypi.org/project/setuptools/>

Both the lean core and complete foundation locks now report no known
vulnerabilities through `pip-audit`.

### Audit delivery failures

The combined application-service audit sink and the model-observation fallback
could lose both durable sinks without any final indication. They still fail
open so telemetry cannot break an operation, but a last-resort standard logger
now records double-sink failure instead of a silent `pass`/`continue`.

## Suspected stubs and legacy code: notice before any removal

The following items look incomplete or abstract. They were not removed.

### Genuine incomplete or qualification-dependent behavior

1. `engines/omni/server/ace_step_loaders.py` contains explicit
   `NotImplementedError` paths for changed upstream LM/VAE attachment APIs,
   unsupported LoRA attachment layouts, and modes unsupported by the selected
   checkpoint. Several unavailable LoRA packages are correctly marked
   unavailable in the catalog. The remaining community/optional branches need
   real model qualification; deleting the checks would turn an explicit block
   into unsafe guessing.
2. `src/audiogen/synth/voices/__init__.py` says granular sample resynthesis is
   a separate roadmap item. There is no empty callable to delete; the shipped
   subtractive/FM/physical/pad/percussion/SFX voices are real.
3. `NativeCliModelAdapter._command()` and `_parse()` are abstract adapter seams
   implemented by the Codex and Grok subclasses. Removing them would break the
   provider contract.
4. The generic Omni worker's "TTS not implemented" route and the donor TTS
   worker's default "Inference not implemented" error are fail-closed dispatch
   guards for models without that modality, not abandoned methods.

### Intentional compatibility that is not safe to delete yet

1. The root `agent_rocko`, `audiogen`, `vme_core`, and `tts_audio_core` packages
   replace their module entry in `sys.modules` to load the canonical `src`
   package during source checkouts. This is unusual import machinery, but it
   prevents duplicate class identities. It should be removed only after the
   repository/test invocation contract is changed and proven.
2. `served_ui.py` still owns the one public ingress and a legacy loopback
   projection. The visual projection may eventually be replaced, but the
   module is not merely old UI code.
3. Legacy checkpoint decoding, TTS lifecycle aliases, Audiogen recipe
   projections, and VME legacy transition conversion are migration readers.
   They are bounded and must remain until a declared compatibility sunset.
4. The six TQ `isolated_side_work` dashboard prototypes remain unimplemented
   design references. They are not runtime code in AR, and no UI work was
   started.

## Archaic structure and bottlenecks

### Eager package facade

`src/agent_rocko/__init__.py` is 3,383 lines with roughly 150 import statements
and 1,545 exported names. A fresh `import agent_rocko` loads 418 modules and
takes about 1.18 seconds on the current Windows development interpreter. Every
console entry point pays this package import cost before loading its submodule.

This is the clearest startup bottleneck, but it was not "fixed" with dynamic
lazy-import metaprogramming because that would be precisely the precarious
voodoo the project forbids. The safe later repair is a staged explicit-public-
API split with deprecation evidence, not a giant `__getattr__` map.

### Retained build growth

The repository contains about 20.07 GB under `build/` and 1.24 GB under the
visible `linux/` directory:

- `build/portable`: about 14.97 GB across ten retained generations/rollback
  envelopes;
- `build/qualification`: about 5.02 GB, primarily duplicated real-envelope
  guardian fixtures and rootfs backups;
- visible `linux/rootfs.tar.gz`: about 1.24 GB.

The portable builder creates timestamped generations but has no retention or
operator-approved prune command. This is unbounded build-machine disk growth.
Some promoted rootfs files are hard links, but most retained generations are
independent physical copies.

Nothing was deleted. Before cleanup, the user must choose the rollback depth
and which qualification envelopes remain necessary. A safe cleanup utility
should inventory exact hashes, preserve the visible active generation and the
chosen rollback generation, require confirmation, and delete only resolved
paths beneath `build/portable` or `build/qualification`.

The top-level name `build/` also shadows the optional Python `build` package.
On this machine the package is not installed, but `python -m build` from the
repository resolves the local directory and fails misleadingly. The qualified
wheel was therefore built with isolated `pip wheel`. Renaming the retained
tree requires a planned migration of packaging scripts and was not attempted.

### Remaining bounded-resource concerns

- The implementation graph permits up to 512 MiB of text in one in-memory
  refresh. Current AR source is far smaller, and file/time/total limits exist,
  but a maximum-size workspace can still cause a large RSS spike.
- Most durable authorities deliberately use SQLite DELETE journaling for
  portable/full durability. This serializes writers and needs a real
  contention benchmark before any WAL migration; switching mechanically would
  change crash/portable semantics.
- Observability intentionally fails closed at its event/database ceiling and
  has no automatic retention policy. This prevents silent evidence loss but
  can stop new telemetry until an operator intervenes.
- Native API artifact transfer still uses JSON/base64 for some routes. The
  internal CAS and Comfy production workflow stream, but generic Omni/TTS donor
  paths include bounded or not-yet-qualified base64 responses. A reviewed
  binary streaming transport remains necessary for large remote artifacts.
- The generic Omni MiniCPM TTS helper still reads its produced WAV before
  base64 encoding. It is behind an unqualified generic worker and is not part
  of the current production-ready surface. It must be converted to common CAS
  streaming before qualification.

## Security and no-voodoo review

- No production `eval`, arbitrary `exec`, `pickle`, unsafe YAML load,
  `shell=True`, `os.system`, or generic archive `extractall` path was found.
- Self-build static qualification uses `compile(..., "exec")` only to parse
  source syntax; it does not execute the compiled result.
- Core subprocess paths use explicit argv, `shell=False`, bounded output,
  exact process identities, timeouts/cancellation, and containment.
- SQL strings flagged by Ruff are composed only from internal allowlisted
  columns/placeholders; values are parameterized.
- URL-open warnings are on typed endpoints constrained to loopback or reviewed
  HTTPS origins.
- The remaining dynamic source-checkout shims and upstream model compatibility
  probing are visible exceptions, not hidden general-purpose execution.

## Donor-source comparison

### TTS donor: `E:\tts_server`

- 20 Python files outside generated environments; the donor is not a Git
  repository, so there is no immutable donor commit identity.
- AR retains the sophisticated server/worker/job/audio code and has transferred
  its application-service and artifact boundary.
- The major missing work is not source discovery: it is production packaging,
  direct-Python compatibility, managed weights, load/infer/unload/shutdown
  evidence, and remote route normalization for the remaining engine families.

### Omni donor: `E:\linux\template\app\apps\Omni_Studio`

- Clean commit `0d03820f443e74b34fae5b604a1924157ba80505`, 135 Python files
  outside generated environments.
- AR transferred the model/loader/worker sources and replaced several donor
  authorities with AR-owned registry, job, artifact, security, lifecycle,
  placement, proxy, shutdown, and scheduling authorities.
- File-name comparison therefore correctly shows donor modules such as
  `jobs.py`, `scheduler.py`, `security.py`, `state.py`, `proxy.py`, and
  `worker_manager.py` absent; blindly copying them would create duplicate
  authorities.
- Missing behavior remains: a qualified unified Comfy dependency graph,
  install/manager/custom-node/assets workflows, real Comfy workflow fixtures,
  and load/generate/unload/artifact proof for the other weighted adapters.

### VME donor: `E:\video-maker-editor`

- Pinned donor commit
  `189789d69f07392d7876077d41658c2a35747a5d`, 364 Python files outside
  generated environments.
- The current donor worktree has 88 modified/untracked entries. AR's transferred
  render contract is pinned to the commit and cannot honestly claim those
  uncommitted AI/provider/media/test changes.
- AR has real project/timeline CAS, the 22-transition contract, finished-media
  preflight/runtime, and the full Audiogen composer core. Exact advanced
  project-to-FFmpeg graph parity, effects/animation/keyframes, beats,
  subtitles, and perceptual output remain incomplete.
- The separate VME Windows build remains intentionally ignored.

The next VME transfer must first freeze or commit the intended donor state,
then map behavior. Copying the dirty tree directly would make provenance and
regression evidence ambiguous.

## Planning and concept gaps still open

The following are present in current plans/concepts but not complete in live
AR. UI-only items are listed separately and are not counted as audit defects.

1. Ordinary natural-language "missing feature" recognition through approval,
   candidate build, qualification, guardian promotion, and automatic objective
   resume is not yet one normal end-to-end chat journey.
2. Learned artifacts have admission/evaluation/canary/activation mechanics,
   but broad promoted-policy consumption and a durable real replay corpus are
   incomplete.
3. Live ecosystem breadth is partial: browser/computer/connectors, broad safe
   everyday tools, remote-node execution, and complete MCP/ACP protocol
   journeys need production proof.
4. Grok and broader provider routes remain unproven. Codex has qualified paths;
   no live Grok claim is made.
5. Recursive orchestration is durable and bounded, but large-scale semantic
   memory, physical capsule isolation, and broad resident-agent assignment are
   not complete.
6. Competitive benchmark evidence against the named external harnesses remains
   incomplete. Mechanism tests are not a neutral benchmark win.
7. Observability has no production collectors yet for all planned
   context/memory, training, governance, incident, update, and evaluation
   domains.
8. Optional-component production drivers, resumable/cancellable transfer,
   complete SBOM/license acceptance, shared-blob reference accounting,
   repair/disable, and removal proof remain incomplete.
9. The Comfy shared lock is still `pending_ar_qualification`; the one-direct-
   Python rule remains intact because no hidden venv exception was created.
10. Most Omni/TTS optional engines lack controlled current load/infer/unload and
    resource-release proof. No GPU/model claims were fabricated.
11. VME advanced rendering and full donor parity remain incomplete.
12. The visible portable rootfs has not been rebuilt from the source in this
    audit. The retained package is evidence of an earlier state, not current
    source qualification.
13. GPU/mixed-load/soak/perceptual and neutral competitor proof remain deferred
    external gates.
14. UI/dashboard work remains intentionally deferred and requires advance
    notice to the user.

## Verification evidence

- Focused modified-path suite: 108 passed.
- Logging/ingress/Comfy/guardian focused suite: 79 passed, 1 skipped.
- Broad CPU-only regression after the primary repairs: 1,756 passed, 10
  skipped, 399 subtests passed in 8m16s. It surfaced 14 resource warnings.
- After repairing those warnings, the exact guardian/self-build/SQLite affected
  suite passed 34, skipped 1, with `ResourceWarning` and pytest unraisable
  warnings promoted to errors.
- Packaging/shared-graph suite after the setuptools update: 27 passed.
- Standard Ruff over `src`, `tests`, and source shims: clean.
- `compileall`: clean.
- `pip check`: no broken requirements in the development interpreter.
- `pip-audit` on qualified core and foundation locks: no known
  vulnerabilities.
- Optimized-mode import and shared graph validation: passed; direct target is
  CPython 3.14.7.
- Wheel: `agent_rocko-0.1.0-py3-none-any.whl`, 1,326,460 bytes,
  SHA-256 `6acb7857112eaa895daa196c2ff838bfa1fb7cae432cb7704f240398fa43a6ab`.
  It was built through isolated PEP 517 `pip wheel`, installed to an isolated
  target, imported from that target, and reported public port 10190.

The current shell interpreter is Windows CPython 3.13.11 with setuptools
80.10.2. Source-mode doctor correctly warns that it is not the product runtime.
This does not change the direct CPython 3.14.7 distro contract, and the audit
did not install or create another environment.

## Final disposition

### Why some work remains unresolved

“Unresolved” does not mean known bounded defects from this audit were ignored.
The reproduced defects were repaired. The remaining items fall outside a safe
audit repair for one of four concrete reasons:

1. **User decision required:** deleting roughly 20 GB of retained generations
   requires the user to choose rollback depth; suspected stubs and compatibility
   readers require notice before removal.
2. **External or deliberately deferred proof required:** most Omni/TTS/Comfy
   qualification needs large optional installs and GPU/model execution, which
   the user explicitly deferred while the GPUs are occupied. Live Grok proof
   also needs an authenticated provider.
3. **Source authority is ambiguous:** the VME donor has 88 uncommitted entries
   beyond AR's pinned commit. AR must not silently treat an uncommitted donor
   worktree as a reproducible source release.
4. **Substantial planned product construction, not a repair:** advanced VME
   compilation, remaining optional-pack drivers, broader ecosystem tools,
   natural-language self-build integration, and the explicit package-facade
   split are future implementation bodies. Compressing them into an audit pass
   would invite shallow or precarious code.

The portable rebuild is intentionally last: rebuilding before the selected
source checkpoint is stable would immediately create another stale 1.24 GB
generation. None of these limitations changes the green status of the repaired
core paths.

The core can move forward without a rollback or emergency repair. The defects
found in the audited paths were repaired and proportionally verified. The code
is substantially more resource-safe than at audit start, and no precarious
metaprogramming was introduced.

The repository is not "10/10 complete" as a whole product. Its honest current
state is roughly:

- core non-UI authority/harness correctness: **9/10**;
- repaired runtime/resource discipline: **8.7/10**;
- planned whole non-UI product breadth: **about 8/10**;
- complete current creator-donor behavior and optional-pack qualification:
  **about 6.5/10**;
- current-source portable Linux proof: **not current until rebuilt**.

Highest-value next work is not UI: approve a bounded retained-build cleanup
policy; freeze the intended VME donor state; finish production optional-pack
drivers and shared Comfy qualification; replace remaining large base64 artifact
paths; then rebuild and qualify a fresh CPython 3.14.7 portable generation.
