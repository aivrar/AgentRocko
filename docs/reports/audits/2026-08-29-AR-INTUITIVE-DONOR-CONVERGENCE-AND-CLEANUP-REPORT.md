# Agent Rocko intuitive donor convergence and cleanup

Date: 2026-08-29

## Direction applied

This pass follows the user's instruction to treat TQ, TTS, Omni Studio, and
Video Maker Editor as capability donors for one new Agent Rocko Linux product.
A dirty donor worktree is not itself a reason to ignore useful behavior. Each
selected behavior is instead inspected, adapted to AR ownership, bounded,
tested at the adaptation boundary, and recorded with its exact source hash.

The pass preserves the standing product rules:

- one direct AR-owned CPython 3.14.7 and no default venv;
- one public ingress on `127.0.0.1:10190`;
- one capability registry, artifact store, operation/log plane, resource
  broker, optional-component authority, and whole-product shutdown owner;
- optional expensive engines and model/content packs remain opt-in;
- no donor public gateway, donor runtime image, or duplicate scheduler;
- no GPU or local-model work while the user's GPUs are occupied;
- no visual UI work before the required UI-options discussion;
- no persistent Codex goal, no hidden fallback, and no precarious dynamic
  implementation.

## Safe storage cleanup

`packaging/prune-build-artifacts.ps1` is now an operator-visible, reusable
retention command. It resolves every candidate, accepts only direct children
of `E:\AgentRocko\build`, rejects reparse points, previews by default, and
requires `-Apply` before removal. Portable retention is based on generation
time and keeps the requested generation rollback depth plus, by default, the
newest exact pre-promotion visible-envelope rollback. Qualification evidence under
`docs/qualification` is not touched.

The first applied cleanup retained the two newest complete portable
generations and removed 60 generated build/qualification directories totaling
17,565,368,312 logical bytes (about 16.36 GiB). It retained:

- `AgentRocko-0.1.0-20260829-061857`;
- `AgentRocko-0.1.0-20260829-014249`.

This was generated material only. No source, contract, planning file, donor
file, visible portable envelope, or qualification document was deleted.
After the new current-source portable generation is qualified, the same
bounded command is applied again so only the two newest portable rollback
generations remain.

Regenerable Python and test caches (`__pycache__`, `.pytest_cache`, and
`.ruff_cache`) are removed only after the final verification run, because
tests and packaging recreate them. Their final exact count and bytes are
recorded in the closing checkpoint below.

## TQ symbolic Comfy workflow compiler

The useful TQ source is:

- `E:\linux\template\app\apps\TQ_Server\tools\comfyui_compiler.py`;
- 52,099 bytes;
- SHA-256
  `15E81D76F32AD11778C966E24CC4192D9A19CF11CB8979FB1EF7E4EAEDC3C6AA`.

The adapted AR implementation is:

- `src/agent_rocko/comfy_symbolic_compiler.py`;
- 20,369 bytes;
- SHA-256
  `3C72F66B659388FDAD95D0B8FD04399B583CB423E67C1F664437BF21D967F4FC`.

It is deliberately smaller because it takes only the reusable compiler
semantics and joins them to AR's existing Comfy authority. It does not copy
TQ's old command wrapper, filesystem output behavior, service URL, or another
gateway. `ComfyWorkflowRuntime.compile` and the `compile` action on the
existing `comfy.workflows` service now provide the behavior to direct AR calls,
mediated model tools, and authenticated remote clients through the same
definition on port 10190.

The compiler provides:

- symbolic node names compiled to deterministic Comfy API node IDs;
- exact validation against the live `/object_info` node schema;
- live input classes, defaults and order;
- Comfy v3 dynamic-combo/autogrow handling;
- named output resolution and connection type checking;
- duplicate input ownership, missing-required-input, and cycle rejection;
- unused-branch warnings;
- finite JSON and explicit limits of 8 MiB, 4,096 nodes, 16,384 connections,
  and 50,000 live node types;
- no process, model, network, or filesystem execution inside the compiler.

Malformed plans fail as `comfy.plan_invalid`. Focused unit and application-
service tests cover valid compilation and all important fail-closed paths.

## Dirty-tree VME full-production assembly

The useful current donor source is:

- `E:\video-maker-editor\bridge_ai_production.py`;
- 65,045 bytes;
- SHA-256
  `F75C241BEAB4EB64B3B51A35999DF2F0880860564D0D44BE042FC4D885419142`.

The adapted AR implementation is:

- `src/agent_rocko/vme_production.py`;
- 29,119 bytes;
- SHA-256
  `3F331EE521294AD1B252A2FEC1FF1D43DB9E38BB60D2D3AA8F0EBE28C54C0C73`.

This transfer intentionally accepts the current donor worktree as a behavior
reference while making no claim that its uncommitted tree is a released donor
version. The exact file hash freezes what was reviewed.

The AR-owned `agent-rocko.vme.production/1` builder now accepts up to 32 visual
shots and 32 audio tracks, all by immutable AR artifact ID. It preserves the
useful donor semantics for static/push/pan motion, clean/cinematic/noir/dreamy/
vintage looks, editable title and caption keyframes, non-overlapping shot
scheduling, audio roles/fades/volume, all 22 transition identifiers, output,
background, intro/outro, and sanitized provenance. It rejects paths, reserved
project IDs, invalid media types, non-finite values, unsafe names, undersized
shots, and malformed projects.

`vme.projects` now exposes `production_preview` and durable idempotent
`production_create`. Both reuse the existing VME project authority, common
artifact store, generated API, mediated model-tool projection, and port 10190.
There is no VME listener or copied Windows implementation. The public contract
is `contracts/product/vme-production.schema.json`; the generated OpenAPI,
manifest, examples, and independent-client surface were regenerated from the
same registry.

During adaptation, an actual common-artifact retention defect was found and
repaired: reference candidates are now verified as a complete set before they
are retained, partially added references are rolled back on failure, and a
project-save failure also rolls back the new references. Tests prove these
failure paths in addition to the successful production journey.

## Unified creator-to-harness disposition

TQ's creator wrapper tools were not copied as additional HTTP tools. AR already
projects every request-ready TTS, Omni, Comfy, VME, artifact, and shared-media
application service into a capsule-scoped in-process mediated model tool.
Master Rocko sees ready services; child capsules see only explicitly assigned
capability IDs. Read-only operations can run directly, while effects require
approval bound to the exact invocation and durable operation identity.
Independent applications use the same capabilities remotely on 10190.

That is the intended convergence: AR itself uses direct functions where the
authority is in-process, private APIs where an engine such as Comfy naturally
requires a worker, and one authenticated public API for outside clients. All
three paths meet at the same contracts and ownership boundaries.

## Stub and compatibility disposition

The source was rescanned structurally and textually after the transfer. No
empty production callable or abandoned useful stub was found to remove or
invent. In particular:

- ellipsis bodies are Protocol or abstract-interface declarations;
- `NativeCliModelAdapter` abstract methods are implemented by the Codex and
  Grok adapters;
- six `NotImplementedError` branches in `ace_step_loaders.py` exactly retain
  the donor's fail-closed guards for unknown upstream attachment APIs,
  unsupported LoRA targets/modes, and incompatible checkpoints;
- generic worker “not implemented” responses reject unsupported modalities;
- Audiogen granular resynthesis is roadmap prose, not an empty callable;
- source-checkout import shims and legacy readers remain bounded compatibility
  mechanisms, not abandoned code.

Replacing these guards without real upstream packages/checkpoints would be
guessing and would violate the no-voodoo rule. No suspected stub or
compatibility reader was deleted.

## Verification completed before portable assembly

- Whole source/test Ruff gate passed.
- Python compilation over `src`, shims, engines, and packaging passed.
- Optimized-mode public imports expose the new VME production and Comfy
  compiler definitions.
- Focused VME/Comfy adaptation tests passed (32 in the final focused group;
  earlier overlapping focused groups passed 40).
- Generated API/schema/reference-client tests passed (9 in the final API
  group), with 22 public examples.
- Contract schema validation and `git diff --check` passed; the latter reports
  only the pre-existing Windows line-ending notices.
- No GPU, model-weight, donor-runtime, or UI test was performed.

## Rational disposition of work that still requires a later real gate

The instruction to use good dirty-tree work removes a provenance hesitation;
it does not make missing dependencies, weights, or upstream APIs safe to
fabricate. These remaining items are explicit product/qualification work, not
forgotten stubs:

1. The full advanced VME project-to-FFmpeg compiler still needs bounded ports
   of the remaining effect/animation/beat/subtitle rendering paths. AR now has
   the production document assembler and exact render preflight, but does not
   falsely label the shared finish/transcode worker as that full compiler.
2. Eleven non-MiniMax Omni families have their reviewed source, catalog, and
   no-weight worker proof, but still need optional dependency/model packs,
   typed production supervisors, and load/generate/unload/CAS evidence.
3. TTS families beyond the proven SpeechT5 path need current compatible source
   and model packs plus load/synthesize/unload evidence. Incompatible old
   environments are not copied into a hidden venv.
4. The Comfy stack and real installed workflow/custom-node/model combinations
   need an exact shared lock and live proof. The compiler/control plane is now
   ready for those optional packs.
5. General Python/source/model optional-component drivers, resumable transfer,
   license/SBOM acceptance, repair/disable, and shared-blob removal accounting
   still need their own reviewed transactions.
6. GPU, mixed-load, soak, perceptual-output, and neutral competitor evidence
   remain external qualifications. They are not claimed from CPU-only tests.
7. Visual dashboards remain intentionally untouched.

## Closing portable checkpoint

The fresh current-source portable generation is:

- `build/portable/AgentRocko-0.1.0-20260829-123904`;
- 1,248,808,960-byte rootfs;
- SHA-256
  `6FA378BA2BEC153981899A757002682C428B58871B94979A7BDDA9DC71ACFDF1`;
- one direct PGO/LTO CPython 3.14.7, no venv, no build toolchain, and one
  public 10190 ingress.

CPython's PGO run passed all 43 profile files, executing 9,910 tests with 273
expected skips. The AR wheel built and installed inside the fresh distro and
`pip check` reported no broken requirements.

The first relocated-only attempt correctly failed because it was run before
first-start had created `/var/lib/agent-rocko/resources/config.json`. The same
ordering condition had been documented in an earlier campaign. Failed evidence
is retained as
`docs/qualification/2026-08-29-intuitive-donor-relocated-attempt-1-missing-first-start-config.json`.
The proven sequence was then used:

1. Fresh qualification passed two real `start.sh` runs, authenticated health,
   generated contracts, 40 capabilities, 40 OpenAPI paths, 88 schemas, 16
   concurrent health requests, SSE, resumed verified artifact transfer, VME
   persistence/conflict/delete, native and compatibility shutdown, idempotent
   stop, and zero checked open-port or owned-process survivors.
2. Relocated installed qualification then passed direct Python/native modules,
   no venv/user site, complete runtime packages, absent build packages, clean
   H2 resource state, exact optional Codex plan, and product doctor.
3. An installed convergence smoke proved
   `vme-production.schema.json`, `agent-rocko.vme.production/1`, and the 4,096
   node Comfy compiler limit in the exported image.

Passing evidence is:

- `docs/qualification/2026-08-29-intuitive-donor-final-fresh-portable.json`;
- `docs/qualification/2026-08-29-intuitive-donor-final-relocated-portable.json`.

The exact generation was atomically promoted to the root-level visible
portable envelope. The stable guardian was switched last; visible
`guardian-state/active.guard` names build
`build-6fa378ba2bec153981899a757002682c428b58871b94979a7bdda9dc71acfdf1`.
Promotion evidence is
`docs/qualification/2026-08-29-intuitive-donor-visible-promotion.json`.
The immediately preceding visible envelope is retained at
`build/portable/visible-envelope-pre-native-guardian-20260829-133031`.

The final retention pass kept the current generation, prior qualified
generation `20260829-061857`, and the one exact visible rollback. It removed
the superseded `20260829-014249` generation plus empty temporary build roots,
reclaiming another 1,254,022,982 logical bytes. Across both cleanup passes,
63 generated directories and 18,819,391,294 logical bytes (about 17.53 GiB)
were removed.

Regenerable source/test cache cleanup is recorded in the final cache-cleanup
paragraph below. No UI, GPU, model weights, donor runtime, venv, or second
Python was used by qualification or promotion.

## Final cache cleanup

`packaging/prune-developer-caches.ps1` provides the same preview-first,
exact-target safety for regenerable local caches. The applied final pass
removed 31 Python/test cache directories plus the compiled Rust guardian
`target` directory: 32 directories and 59,906,306 logical bytes. Every target
was an allowlisted cache name or the exact
`native/windows_guardian/target` build output beneath the resolved repository;
reparse points and outside paths are rejected.

Including build retention and developer caches, this operation removed 95
generated directories totaling 18,879,297,600 logical bytes (about 17.58 GiB).
The Rust guardian executable remains in the current portable generation and
visible envelope; deleting its source-tree `target` only removes regenerable
compiler output. No source or retained qualification evidence was removed.
