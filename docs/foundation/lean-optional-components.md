# Lean optional components

## Product rule

The Agent Rocko base is one self-contained Linux product with one direct
CPython 3.14.7 and no virtual environment by default. Heavy inference engines,
llama.cpp forks, Codex/Grok CLIs, TTS engines, Omni/ComfyUI families, trainers,
enhancers, and model content are optional packs. An unselected pack downloads
and starts nothing.

The catalog is `config/product/optional-components.json`. A catalog entry is a
declaration, not proof that its runtime works. Only a target with a qualified
lock and production driver may execute.

## Frontend-neutral services

`components.read` accepts these actions:

- `first_run`: lean base identity and all opt-in offers;
- `catalog`: the validated source catalog;
- `state`: durable installed-state observation;
- `plan`: bounded dependency/shared-group planning without effects;
- `updates`: explicit version differences without execution;
- `capabilities`: supported actions and current limits.

`components.manage` accepts `plan`, `pack_review`, `pack_acquire`,
`pack_install`, `pack_recover`, `pack_verify`, `pack_disable`, `pack_enable`,
and `pack_release`, plus the separately qualified native actions
`native_review`, `native_install`, `native_release_plan`, and
`native_release`. There is no generic shell executor or permission to run a
donor installer. Every executable target requires an injected qualified
manager and an exact catalog/lock/operation binding.

Example first-run request:

```json
{"action":"first_run"}
```

Example no-effect plan:

```json
{
  "action":"plan",
  "component_ids":["cli.codex"],
  "confirm_expensive":false
}
```

Unknown download/time/cost, licensing, and hardware values remain null or
explicitly unknown. They are never converted to a misleading zero. The public
first-run shape is validated by
`contracts/product/optional-component-first-run.schema.json`.

## Execution and recovery

Planning is deterministic and never invokes a driver. Expensive selections
require an explicit confirmation. The generic transaction authority binds an
exact reviewed plan to an operation, stages the result, verifies staging and
live targets, publishes atomically, changes installed state once, and reverses
completed steps if a later step fails. Durable journals support deterministic
restart recovery.

The qualified native lifecycle additionally binds exact release metadata,
archive size, SHA-256, acquisition URL, executable identity, and app-local
target. Remote receipts omit private cache paths. Releasing an installed
component uses a reviewed release plan and exact operation identity.

The qualified shared-blob pack lifecycle covers source, model, custom-node,
media, and build-input packs. A lock names every file, byte count, digest,
executable bit, license set, dependency group, and target view. Install
consumes only the AR artifact CAS or the already verified qualified cache.

`pack_acquire` is the separate cache-filling effect. It accepts only the exact
current reviewed bundle, accepted license hashes, explicit confirmation, an
operation identity, and a bounded timeout. A cache miss may use only a
credential-free HTTPS source and the exact host derived from that lock. One H2
`component_download` lease owns every missing blob in the reviewed bundle;
cache-only replay starts no network work and acquires no lease. Downloads are
byte- and SHA-256-bound, written to private temporary files, fsynced, atomically
published, and reverified. Cancellation and deadlines are checked during cache
verification, each bounded download chunk, and immediately before publication,
and the H2 activity is stopped and released on every terminal path.

HTTPS delivery uses a bounded `read1` cadence and a public socket timeout that
is tightened to the remaining absolute operation deadline. This gives request
cancellation and the total deadline an interruption point even when the remote
peer stalls or trickles data; the connection still closes before H2 release.
Download staging names are AR-owned and content-qualified. Under the exact
cross-process acquisition lock, a bounded sweep removes only old regular AR
partials, while preserving fresh files, unrelated names, directories,
symlinks, and junctions. The current partial is removed on every failed
transfer attempt.

Acquisition never installs, enables, imports, loads, or executes the acquired
content. Install creates immutable managed views, reference-counts the
underlying blobs, journals publication, recovers interrupted release
deterministically, and rolls back completed steps after failure. Verification
rechecks the exact managed view; release removes only the matching references
and managed tree.

Pack installation has reviewed-lock-specific streaming tree bounds rather than
the unrelated generic 256 MiB tree ceiling. A maximum valid lock may contain
4,096 files; the generated `pack-manifest.json` is explicitly accounted for as
the 4,097th managed file. Transaction and release journals retain compact
lock/manifest identities instead of duplicating thousands of file records, so
the generic 2 MiB durable-journal ceiling remains intact.

Global CAS identity is content-first. When exact bytes already exist from VME,
TTS, Omni, Comfy, a model pack, or another pack, installation verifies and
adopts that artifact instead of trying to replace its immutable producer/MIME
metadata. Pack-specific source, MIME, qualification, executable, and storage
truth lives in the reviewed installed manifest and deterministic references.
Views hardlink to a canonical mode-specific read-only/executable projection
when the filesystem safely supports it; otherwise each fallback copy is
reported and checked against current free space. Review reports best- and
worst-case new disk bytes, logical view bytes, unique CAS bytes, canonical
projection bytes, and the isolated-copy upper bound. The acquisition cache,
global CAS, and a mode-isolated projection remain deliberately distinct safety
layers; this avoids one full copy per installed pack but does not falsely claim
that those three lifecycle layers occupy one inode.

Python/rootfs graph packs are intentionally build inputs. The running direct
Python installation is never mutated in place. A selected dependency graph is
assembled into a complete candidate distro and reaches users only through the
normal whole-product guardian replacement.

## Sharing and compatibility exceptions

Shared dependency groups express install-once graphs such as media tools,
native build tools, accelerated inference, media Python packages, and the
Comfy/Omni graph. Sharing is allowed only where exact compatibility matches.
Different pack manifests or guarded views may expose a layout without copying
the underlying content.

A future compatibility environment is not an invisible donor venv. It must
name the conflict and owning engines, pin its Python and dependency graph,
declare storage/resource budgets, have its own lifecycle, and pass removal.
No such exception is currently qualified.

## Current qualification boundary

The source-qualified boundary includes catalog validation, lean first-run
truth, dependency deduplication, expensive-work confirmation, durable CAS
state, update visibility, exact license/SBOM lock metadata, reviewed-lock HTTPS
acquisition, content-addressed cache publication, H2 ownership and cooperative
cancellation, interruptible absolute-deadline transport, owned-orphan cleanup,
shared-blob accounting, large reviewed-pack bounds, mode-safe shared
projections with truthful copy fallback, strict installed-manifest validation,
source/model/content/custom-node managed views, verification/release,
transactional recovery/rollback, and exact-hash native install/release paths.

Still gated per concrete pack are its exact reviewed lock, any source-specific
authentication policy that cannot use the credential-free transport, large
mid-transfer resume proof, compatibility with the final selected GPU stack,
weighted model execution, warm-policy performance, and perceptual output.
There is currently no qualified TTS, Omni, ACE-Step, Audio Lab, or Comfy pack
lock, so none of those engines becomes downloadable merely because the general
acquisition authority exists. Those are pack qualifications, not missing
lifecycle foundations. They remain visible to future UI and remote clients.

The bounded Omni/Comfy evidence boundary is now machine-readable at
`config/product/omni-comfy-lock-inventory.json` and explained in
`docs/foundation/omni-comfy-static-lock-evidence-2026-08-30.md`. It binds the
locally provable source revisions, retained payload hashes, all twelve live
Omni family/variant registries, and exact missing file/license/SBOM/dependency
facts. It deliberately names zero component-pack locks and does not change any
target or `python.comfy-stack` from `pending_ar_qualification`.

The equivalent Linux VME boundary is
`config/product/vme-optional-dependencies.json`, with its strict schema and
report in `docs/reports/creative/2026-08-30-AR-VME-OPTIONAL-DEPENDENCY-TRANCHE.md`. It classifies
FFmpeg/FFprobe as one common base-image suite, binds the exact qualified
`python.media-core` plan used by 36 NumPy/SFX recipes, and keeps
`python.vme-midi`, FluidSynth, the default SoundFont, and the shared
`tts.whisper` runtime/model as precise non-installable gates. The core
`vme.transcription` adapter is not an optional install payload. A Windows-only
package observation or truncated SoundFont digest cannot become an AR lock.

The TTS dependency boundary is now equally explicit at
`config/product/tts-engine-lock-status.json`, validated by
`contracts/product/tts-engine-lock-status.schema.json`. It inventories all 19 synthesis engines
plus the separate Whisper transcription auxiliary. The
inventory preserves only locally visible full source commits, donor dependency
pins/ranges, and remote file selectors. Selectors are not file locks: every
entry remains `installable: false` because exact file bytes, SHA-256, size,
license review, SBOM, and a production component-pack driver binding are still
absent. There is no TTS engine component pack in `config/product/component-packs`.

The exact reusable CPython substrate is narrower and independently proven.
`python.media-core` now includes the previously omitted qualified
`audioop-lts==0.2.2` and `pyrubberband==0.4.0` roots. The new
`python.service-core` shares the qualified FastAPI/HTTPX/Pydantic/multipart/
Uvicorn roots between `tts.core` and `omni.core`; it does not authorize another
public port. `python.speech-transcription` contains the exact no-weight
Whisper runtime roots already exercised by the 2026-08-27 shared-audio proof.
The singly owned `python.vllm-runtime` group contains only `vllm==0.28.0` and
must compose with `python.accelerated-inference` for `inference.vllm`; it is not
part of the lean core lock and no other component receives it. All four remain
immutable candidate-rootfs inputs: no live pip, venv, automatic download,
model load, or running-runtime mutation is allowed. The reviewed plan is not
yet connected to the portable builder, guardian promotion, or installed-state
reconciliation. Whisper itself remains pending because its exact `base.pt`
pack does not exist.
