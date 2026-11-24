# Agent Rocko portable distro build status

Checkpoint date: 2026-08-27

Subsequent source note: this report truthfully records the shutdown-token route
used by that dated portable generation. ADR 0050 replaces it in current source
with the scoped first-party application-service session. The visible portable
has intentionally not been rebuilt during early UI-foundation iterations.

## Current position

The portable Agent Rocko work now has a freshly built and relocated-qualified
rootfs artifact containing the qualified shared foundation, AR-owned TTS
gateway, real SpeechT5 synthesis engine, real Omni MiniMax Music 3 engine, and
the first AR-owned VME project-persistence domain. It uses one direct CPython
3.14.7 installation, one resolved dependency graph, one public ingress, and
the AR-owned lifecycle. The portable artifact is usable as the continuing
product baseline; it is not a claim that every planned donor capability or the
full Agent Rocko creator product is complete. No production-name WSL distro is
left registered, so the portable launcher remains free to import its own exact
`linbox-Agent_Rocko` instance.

The actual Linbox child envelope is now also promoted to the visible project
root. `E:\AgentRocko` contains `AgentRocko.exe`, `app.json`, `webview.dll`,
`artifact-manifest.json`, and `linux/rootfs.tar.gz`; the build directory remains
the immutable qualification record. The rootfs names are NTFS hard links to the
same qualified content, not two separate 10.33 GiB allocations.

## Latest qualification checkpoint

- The fresh artifact is canonical at `linux/rootfs.tar.gz`; it was originally
  emitted as generation `AgentRocko-0.1.0-20260827-114104`:
  11,093,053,440 bytes with SHA-256
  `99131C042D6A6D9266BD240E69401F037078D55B4617FC888D79DA796794F29E`.
  Its adjacent `artifact-manifest.json` records the production distro identity,
  one ingress, direct AR-owned CPython 3.14.7, no donor runtime dependency, and
  no included development directories. An independent post-build SHA-256 pass
  matched the manifest before import.
- The clean builder installed 337 new and 10 updated native packages, verified
  the official CPython 3.14.7 source checksum, passed all 43 PGO training groups
  (9,910 tests run), built the optimized interpreter, installed the seven AR
  candidate groups through the exact qualification lock, reported no broken
  requirements, and installed `agent_rocko` directly under
  `/usr/local/lib/python3.14/site-packages` before export.
- The exact rootfs was imported under the temporary name
  `linbox-Agent_Rocko-fresh-qualify-20260827-114104`. The external qualifier ran
  the rootfs's installed `start.sh` twice, served health/product/VME on 10190,
  passed current-project CAS, named revision CAS, a deliberate 409 conflict,
  path redaction, restart persistence, guarded deletion, two token-authorized
  UI shutdowns, and idempotent `stop.sh`. It then found no owned process and no
  listener on 10190, 18190, or 18291. `sys.prefix == sys.base_prefix` and
  `pip check` remained clean. Evidence is
  `docs/qualification/2026-08-27-fresh-portable-rootfs-cp314.json`.
- The TTS location guard was not disabled for temporary qualification. Its
  explicit `AR_DISTRO_NAME` expectation was bound to the exact temporary name
  and compared with `WSL_DISTRO_NAME`; the production default remains
  `linbox-Agent_Rocko`. The temporary distro and VHD were removed after the
  pass. No donor distro was changed, and no production AR distro is currently
  registered.
- The first fresh-build attempt exposed a PowerShell `-Include` behavior that
  erased every staged file while trying to prune bytecode. The builder now
  enumerates files and filters only `.pyc`/`.pyo` extensions explicitly, then
  fails closed unless the host, manifest, Python package, and Linux setup entry
  point are present. A stage-only proof contained 201 runtime files, both VME
  assets, and zero bytecode files before the successful full build.
- The first end-to-end proof build exported
  `build/portable/AgentRocko-0.1.0-20260827-084930/linux/rootfs.tar.gz`
  (1,495,060,480 bytes). It has no artifact manifest and is not a release
  candidate because it predates the corrected import isolation, hash handling,
  prerequisite list, and dependency lock.
- That proof rootfs was imported only for qualification as
  `linbox-Agent_Rocko-qualify-20260827`. From `/` with `PYTHONPATH` removed it
  proves CPython 3.14.7 at `/usr/local/bin/python3.14`, no virtual environment,
  and `agent_rocko` installed under the matching `/usr/local` site-packages.
  After the fresh artifact superseded it, the user-authorized directory cleanup
  unregistered this old proof distro and removed its VHD and proof rootfs.
- The unified direct interpreter now contains and passes the resolved TQ core,
  TQ capability, shared ML/vLLM, and common audio/TTS substrate. `pip check`
  reports no broken requirements after all four groups are installed together.
- The selected current ML line is Torch 2.13.0, TorchAudio 2.11.0,
  TorchVision 0.28.0, TorchCodec 0.16.0, Transformers 5.15.1, Tokenizers
  0.22.2, Triton 3.7.1, and vLLM 0.28.0. Real CPU math, serialization,
  TorchAudio/TorchVision transforms, an offline Transformers forward pass,
  vLLM CUDA-platform detection, and a CUDA tensor operation passed. Both the
  RTX 3060 and RTX 3090 were detected through the shared runtime.
- The current common audio line passes WAV encode/decode, Librosa and SciPy
  resampling, noise reduction, loudness measurement, Pydub parsing, Rubber
  Band time stretching, Numba JIT, Whisper mel generation, and offline Whisper
  model construction.
- Qualification exposed two forward-port requirements that old donor layouts
  did not express correctly: `audioop-lts==0.2.2` replaces the stdlib `audioop`
  removed before Python 3.14, and Ubuntu's `rubberband-cli` supplies the native
  executable behind `pyrubberband`. Both are now declared in the AR recipe.
- The exact resolved shared foundation plus the SpeechT5 and first Omni
  dependency deltas are constrained by
  `packaging/linux/requirements/qualified-foundation-cp314.lock`; setup installs
  the seven AR candidate input groups through that lock and then runs
  `pip check`. This is an AR qualification lock, not a copied donor lock.
- Machine-readable evidence is under `docs/qualification/`, including the
  post-union TQ regressions, ML/vLLM GPU probes, and common audio probes.
- The allowlisted TTS gateway source now lives under `engines/tts_server` with
  AR-owned configuration. It rejects venv execution, removes donor override
  environments and runtime installers, binds only a private loopback listener,
  stores state under AR roots, and is supervised by AR.
- Public TTS model/schema/job/voice/audio/worker routes are proxied through
  `127.0.0.1:10190`; the private engine port and token are not public product
  endpoints. The product lifecycle proof exercised the actual CLI, page,
  unified models route, authorized UI shutdown, port closure, and zero-survivor
  cleanup.
- SpeechT5 is the first real local TTS engine qualified on the same Python.
  Current PyArrow 25.0.1 was added to the shared lock. Pinned managed content
  produced a valid mono 16 kHz WAV through 10190 (4.744 seconds in the latest
  cold-worker run), then unloaded to zero
  workers and shut down cleanly.
- The first Omni capability is also transferred: AR-owned workload controls
  raise worker file-descriptor limits, support optional cgroup v1/v2 placement,
  fail visibly when an existing boundary rejects a spawn, and reclaim cache
  only after the workload group is empty. The qualifier raised the soft
  `RLIMIT_NOFILE` to 65,536; its absent optional cgroup was reported as an
  explicit degraded mode. A post-transfer real SpeechT5 regression still
  passed through 10190 with zero survivors.
- Omni no-weight placement is now AR-owned and live-qualified on the direct
  CPython 3.14.7 runtime. It discovered the RTX 3090 and RTX 3060 by stable GPU
  UUID despite CUDA and `nvidia-smi` exposing different numeric orders. The
  proof kept dedicated workers single-device, permitted standalone HF
  sharding across both GPUs, and returned a physical component pool without
  turning component placement into layer sharding. Evidence is
  `docs/qualification/2026-08-27-omni-placement-cp314.json`.
- The first concrete Omni engine now passes that separate execution gate.
  Current stable Diffusers 0.40.0 runs in the same direct Python and replaces
  the donor's pre-release Diffusers override. Pinned MiniMax Music 3 managed
  content (28,517,647,673 bytes in the Diffusers-only subset) loaded offline
  in one dedicated RTX 3090 worker and produced a 0.998-second stereo 44.1 kHz
  PCM-24 WAV. A second real run loaded and generated through public port 10190,
  served only a public artifact URL, unloaded through the public API, and then
  used the UI shutdown-token route. Ports 10190, 18190, and 18291 closed and
  no owned worker survived. Evidence:
  `docs/qualification/2026-08-27-minimax-music3-real-generation-cp314.json`
  and `2026-08-27-minimax-music3-public-ingress-cp314.json`.
- The first VME Linux capability is now AR-owned. `vme.project` version 1
  current and named projects persist beneath the AR state root with bounded
  JSON, atomic writes, three backups, recovery, SHA-256 current change tokens,
  and named revision CAS. Public `/api/project/*` routes use port 10190 and do
  not disclose private Linux paths. Direct CPython 3.14.7 qualification passed
  a deliberate 409 conflict, ingress restart/persistence, guarded deletion,
  UI shutdown, and port closure without using a VME donor runtime, listener,
  dependency, venv, or second Python. Evidence:
  `docs/qualification/2026-08-27-vme-project-public-ingress-cp314.json`.

The remaining dependency work is the other TTS engines plus Omni Comfy,
standalone-sharded models, other Omni engines, and the remaining VME media,
timeline, render, and editor capabilities.
Controlled fixtures must still cover vLLM engine
execution and TorchCodec decoding. Remaining VME capabilities must be
transferred and qualified from `E:\video-maker-editor`; the separate
`E:\video-maker-editor-windows` packaging/staging tree remains excluded. No
isolation environment has been needed or justified so far.

## Implemented

- The Linbox child contract is defined at `packaging/linbox/app.json` for one
  product and one distro: `Agent Rocko` / `linbox-Agent_Rocko`.
- Both the app and bridge port are the single AR ingress port `10190`.
- `packaging/linux/setup.sh`, `start.sh`, `stop.sh`, and
  `initialize_state.py` define the first direct-Python Linux lifecycle.
- `src/agent_rocko/runtime_supervisor.py` starts, health-checks, authenticates,
  stops, and performs exact-source fallback cleanup for private TTS and lazy
  MiniMax processes.
- `engines/omni` is an AR-owned source-forward adaptation with a dedicated,
  authenticated, single-device worker. Stable GPU UUID selection avoids the
  donor's numeric device-order assumption; `/api/minimax_music3/*` remains on
  the one public ingress.
- `engines/tts_server` is staged as AR-owned source; donor setup/install scripts,
  runtime data, venvs, models, secrets, outputs, caches, and disks are excluded.
- `src/agent_rocko/vme_project_store.py` and ADR 0012 define the first VME
  domain without copying the donor bridge. It is installed with the AR package,
  stores mutable projects under the AR state root, and shares the existing
  ingress and shutdown lifecycle. The full timeline/render semantics are
  explicitly still unqualified.
- `packaging/build-portable.ps1` stages only an explicit runtime allowlist,
  imports a uniquely named temporary build distro, installs the runtime,
  verifies it, exports a rootfs, records hashes, and unregisters only that
  temporary build distro.
- The AR ingress now has a visible shutdown button and a per-launch-token
  protected `/api/shutdown` route. An authorized request completes the
  injectable runtime cleanup hook before stopping ingress; the page then calls
  the Linbox native `closeApp` binding. The native host already stops its
  managed process groups and terminates only the per-app WSL distro.
- The package allowlist excludes the Windows development `.venv`, `.git`, test
  and tool caches, recovery archives, historical migration registries, build
  outputs, donor environments, and donor disks.
- The stage builder now also removes ignored `__pycache__`, `.pyc`, and `.pyo`
  products after allowlisted source copying so qualification bytecode cannot
  enter the rootfs; the installed CPython compiles its own cache if needed.
- The current Python target is AR-owned CPython 3.14.7, built from the official
  checksum-locked source release directly into the distro. Ubuntu 24.04's
  Python 3.12 is not used as the AR runtime. Python 3.13.15 is only a fallback
  after a required dependency proves 3.14 incompatibility.
- The focused VME, portable-contract, product-manifest, served-ingress,
  shutdown, CLI, PowerShell syntax, and Linux shell syntax checks pass. The
  VME/served/CLI/packaging gate reported 49 passing tests before the fresh
  rootfs rebuild; the final post-build gate is recorded below after it runs.
- The complete repository gate after the VME transfer reported 1,086 passed
  tests, 1 skipped test, and 399 passed subtests in 47.67 seconds. Ruff, Linux
  shell syntax, engine bytecode compilation, and target CPython 3.14.7
  `pip check` also pass. After the builder repair and relocated qualifier were
  added, the closing full gate reported 1,087 passed and 1 skipped in 43.79
  seconds; the focused portable-contract gate reported 8 passed.

## Portable output retention

The qualified portable baseline generation is:

- `AgentRocko-0.1.0-20260827-114104`

Earlier stage-only, failed, and proof directories were generated local evidence
and were never release candidates. In particular, the empty-file failure
at `20260827-113932` exposed the bytecode-filter defect, and the corrected
stage-only run at `20260827-114053` proved the allowlist before the successful
full build. After their results were documented and unique smoke evidence was
preserved under `docs/qualification`, the generated `build` tree was removed.
It is reproducible and is not a source input.

There is no registered `linbox-Agent_Rocko` or
`linbox-Agent_Rocko-build-*`/fresh-qualification distro at this checkpoint.
No donor distro was changed by building or qualification.

## Legacy-directory classification so far

- Former `.venv`: 59,210,341 bytes, Windows Python 3.13.11,
  development/test tooling only. It was inactive during the build and has been
  permanently removed after its exact package record was preserved under
  `docs/legacy/`. It was never part of the distro.
- `.pytest_cache`, `.ruff_cache`, and `.test-tmp`: generated development
  caches; removed and excluded.
- `build/`: generated output formerly containing the qualified portable record,
  earlier wheel, and incomplete stages; removed after promotion and evidence
  preservation. The builder recreates it when deliberately invoked.
- `.recovery`: intentional recovery evidence; retained and excluded.
- `config/migration` and `contracts/migration`: historical migration evidence;
  retained in the repository and excluded from the installed product.

No questioned source directory was deleted. The user-authorized cleanup removed
only the obsolete AR proof registration, generated build/cache state, the empty
`.agents` placeholder, and the recorded retired venv. The small pre-repair
rollback archive remains.

## Immediate next gate

### Source work after the qualified rootfs

The cleaned source tree now contains ADR 0013, the strict structured operation
debug-event schema, and the first AR-owned durable `OperationDebugLog` runtime
integration for MiniMax load/generate/unload. The post-slice source suite reports
1,100 passed, 2 skipped, and 399 passed subtests. This work is newer than the
qualified rootfs and is not yet installed in that immutable artifact. It must
pass a later deliberate portable rebuild and relocated lifecycle qualification.

No UI implementation was started. The user must be notified before UI work.

The source tree now also contains ADR 0014, two strict product schemas, the
32-entry opt-in component catalog, a side-effect-free component planner, and a
revisioned installed-state authority. The catalog includes all 20 TTS donor
engine choices plus TTS core, Omni/ComfyUI packs, vLLM, four llama.cpp variants,
and Codex/Grok CLIs; every entry is off by default. Planning deduplicates five
shared dependency groups, reports unknown costs honestly, requires expensive-
work confirmation, exposes updates, and blocks unqualified targets. State is
atomic, cross-process locked, restartable, revision-CAS protected, catalog-
fingerprinted, and operation logged. The initial focused gate reports 33 passed
and 1 skipped; the expanded focused gate reports 43 passed and 1 skipped. The
closing complete suite reports 1,112 passed, 2 skipped, and 399 passed subtests
in 97.07 seconds, with the maintained Ruff scope clean.

This is planning and persistence only: no installer commands, downloads,
builds, model acquisition, venvs, processes, ports, or UI were added. The
promoted rootfs still contains vLLM 0.28.0 in the older qualified base lock and
predates both ADR 0013 and ADR 0014. A future clean rebuild must move optional
payloads out of the base after the transactional executor and per-component
locks are qualified; until then, the artifact is not described as lean under
the new optional-component architecture.

The next source-only checkpoint adds ADR 0015 and transactional execution. A
complete reviewed plan is SHA-256 bound, revalidated under one cross-process
execution lock, staged and verified through explicit drivers, committed and
reverified, then recorded as one atomic installed-state revision. Strict
bounded journals support reverse multi-step rollback and deterministic restart
recovery on either side of the state commit. State-CAS races restore the prior
filesystem, and duplicate operation identities are refused.

The first managed-tree driver proves bounded source/target path ownership,
symlink rejection, per-file hashes, atomic backup/rename, restoration, and
cleanup without commands. There is no generic subprocess/shell driver and no
production Python/native/CLI/model-content driver yet. Therefore this source
checkpoint still runs no real optional component and cannot bypass any catalog
qualification blocker. Its focused gate reports 36 passed and 1 skipped with
Ruff clean. The closing complete suite reports 1,127 passed, 3 skipped, and 399
passed subtests in 72.28 seconds. No UI work started.

Source newer than that checkpoint now also includes ADR 0016's canonical
event/context/model harness and ADR 0017's strict system/role/skill routing.
Optional Codex and Grok CLI transports use the same provider-neutral execution
contract and add no Python, venv, SDK, model, engine, or port. Live Codex CLI
routing passed after child-environment minimization; Grok is installed but its
live gate is authentication-blocked. Deterministic qualification requires no
network, credentials, local model, or GPU and includes a complete Codex-worker/
Grok-reviewer route. The expanded focused gate reports 145 passed and 2
platform skips in 24.04 seconds; the complete source suite reports 1,192 passed
and 5 platform skips in 96.01 seconds, with broad Ruff clean.

This harness work is source-only relative to the promoted artifact. The
immutable `linux/rootfs.tar.gz` predates ADR 0016 and ADR 0017 and must not be
described as containing them until a deliberate clean rebuild and relocated
lifecycle qualification. No local model or GPU inference test ran, no user
authentication was changed, and no UI implementation was started.

The next Omni gates are the component/staged Comfy workflow lifecycle and a
real standalone multi-GPU sharded model, now that resource admission and one
dedicated audio-worker lifecycle are verified. In parallel, remaining TTS
models are qualified one at a time; no model-specific environment is accepted
without a reproduced conflict and explicit decision.

The fresh rootfs rebuild and relocated lifecycle/VME qualification are now
complete. The immediate product work resumes capability transfer: the next VME
slice is timeline/render preflight plus a private AR-owned FFmpeg worker; the
next Omni slices are component/staged Comfy lifecycle and a controlled real
standalone multi-GPU sharded model. Remaining TTS engines continue one at a
time. The portable rootfs must be rebuilt and requalified whenever a transferred
runtime capability changes its installed source or dependency graph.

## Historical foundation build log

### First active foundation build

A clean temporary `linbox-Agent_Rocko-build-*` distro is currently exercising
the end-to-end builder. It imported the Ubuntu rootfs, installed only the
declared system/media/compiler prerequisites, verified the official CPython
3.14.7 source checksum, and entered the optimized PGO/LTO compile. It has not
used any donor Python installation or donor virtual environment.

The CPython configure probe found `_zstd` absent because the first prerequisite
allowlist omitted `libzstd-dev`; it also lacked the optional Linux Bluetooth
header. The reusable recipe now includes `libzstd-dev` and `libbluetooth-dev`.
The active first build predates that recipe correction, so it is a
builder/lifecycle proof and qualification foundation, not the final release
rootfs. A final candidate must be rebuilt from the corrected recipe and prove
the expected standard-library modules before release qualification.

The same proof run exposed an installation-verification contamination risk:
WSL inherited the Windows workspace as its current directory, so the first
`import agent_rocko` check resolved to `/mnt/e/AgentRocko/src/...` instead of
the newly installed package. The setup and outer builder checks now change to
`/`, remove `PYTHONPATH`, resolve `agent_rocko.__file__`, and require it to be
under `/usr/local/lib/python3.14/site-packages`. State initialization now runs
under the same clean import context. The active proof artifact predates this
correction and therefore cannot be release-qualified even if its export
completes successfully.

The proof build did complete its Linux setup, CPython PGO training (9,910 tests,
success), optimized installation, AR wheel installation, and WSL export. The
Windows finalization step then found a third harness defect: its DJB2 setup-hash
calculation masked with a PowerShell signed hex literal, allowing an
intermediate value larger than `UInt32` to reach the cast. The calculation now
uses explicit modulo `4294967296` arithmetic and reproduces the expected Linbox
hash `62a25c29`. Temporary build-distro cleanup still completed; no build distro
was left registered. The exported proof rootfs remains an incomplete generated
output without a release artifact manifest.

That proof rootfs was imported under the explicitly temporary name
`linbox-Agent_Rocko-qualify-20260827`. A clean direct check from `/` proved that
the installed module really is
`/usr/local/lib/python3.14/site-packages/agent_rocko/__init__.py` on CPython
3.14.7. The first attempt to express that check through nested PowerShell/Bash
quotes exposed another builder argument-transport bug. The builder now avoids
nested shell quoting: it uses WSL's `--cd /` option and passes the verification
program as a single explicit argument. This exact form passed in the temporary
qualification distro.

At that checkpoint, the next required work was CPython 3.14.7 qualification
against the donor foundation union. That foundation gate has since passed with
real native, CUDA, Torch, Transformers, audio, media, and agent-harness probes;
donor engines still advance only when their own executable evidence passes.

The historical plan after that gate was:

1. Reconcile and lock one shared dependency baseline, recording only proven
   isolation exceptions.
2. Assemble the initialized, self-contained rootfs with the selected AR Python.
3. Import a fresh final AR distro from that rootfs in a relocated package copy.
4. Verify startup, `127.0.0.1:10190`, persistence, restart, the UI shutdown
   control, graceful cleanup, final per-distro termination, and absence of
   remaining AR-owned processes.
5. Only then describe the artifact as a portable AR Linux distro and advance
   its packaging qualification status.
