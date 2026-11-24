# Creative donor source preservation

Date: 2026-08-30

## Why this tranche exists

The sweeping foundation audit showed that AR contained substantial working
TTS, Omni, ComfyUI, and VME adaptations, but selected transfer files were being
mistaken for the complete donor backend. That was unsafe: Omni and VME contain
large, sophisticated backend families that must not disappear merely because
their old daemons and ports are intentionally retired.

This archive retains exact backend source as inert adaptation evidence. On
2026-08-31 the same singular boundary was extended with the previously absent
TTS and Omni skill packages and Linux VME role prompts. It does not import
donor Python or skills, execute donor programs, activate prompts, start a donor
daemon, install a package, add a port, change routing, or qualify a feature
merely because its source is present.

## Exact retained payloads

The authoritative machine manifest is
`config/product/donor-source/source-manifests.json`.

| Payload | Exact files | Bytes | Aggregate SHA-256 | Provenance |
| --- | ---: | ---: | --- | --- |
| Omni backend | 56 | 1,380,442 | `4c788b49050d9b507c18c3a49198a164908247f3a3adc44feb1807322c273468` | clean donor commit `0d03820f443e74b34fae5b604a1924157ba80505` |
| VME backend | 73 | 2,730,020 | `49b89cb05909554d193df7d725750113639ff099bca2b6b9c760742cffd663ec` | dirty donor tree at commit `189789d69f07392d7876077d41658c2a35747a5d`; feature review remains mandatory |
| TTS backend Python | 17 | 562,783 | `5e0450b4a618c30f87205406d662b41462be084451611d803bd2f660e1388abd` | source tree has no Git metadata; includes three donor regression tests absent from the engine copy |
| TTS installers | 2 | 66,343 | `4617688aa0aca17476a42d6690b4f90fe6b848576086a04a09f884ae3764bb4a` | source tree has no Git metadata |
| TTS skill package | 6 | 20,838 | `3276ed8fc55fa41e3b8657c5e44f707d2f0711d7519dbac6378e461894760e1d` | source tree has no Git metadata |
| Omni skill packages | 22 | 108,964 | `67300ee44dd136b3c2917d6efdcf69ce41c28dfdb469e664d61a0a414205e52c` | clean donor commit `0d03820f443e74b34fae5b604a1924157ba80505` |
| Linux VME role prompts | 9 | 11,640 | `e782f22a186d4cb6bd80e21dea9959edbba65bb5c954d4b2516c6dfe3d7d5774` | exact files from dirty donor tree at commit `189789d69f07392d7876077d41658c2a35747a5d` |

The 185 retained files total 4,881,030 bytes. Donor UI/static files other than
the named behavioral references, generated outputs, caches, models,
environments, evidence dumps, and Windows VME runtime artifacts are not
included.

## Feature families protected from accidental loss

Omni preservation covers the twelve-engine worker catalog, worker placement,
Comfy instance management, the gateway/router surface, jobs, schedules, chats,
outputs, keys/security, maintenance, metrics, shutdown, snapshot acquisition,
dependency constraints, and installer logic.

VME preservation covers the project/CAS and render backend, FFmpeg jobs,
reliability/storage/cache, beats, animation/keyframes/effects, ONNX quality
models, TTS timeline workflow, allowlisted Omni control, Codex/Grok/OpenAI/xAI
providers, its multi-agent orchestrator, generated HTTP contracts, domain
controllers, discovery, and portable-environment containment.

TTS preservation now covers all 17 donor backend Python files as exact evidence,
including its gateway, consolidated multi-engine worker, worker/job lifecycle,
audio and path/text helpers, and three backend regression tests. It separately
covers dependency and selected-model acquisition programs. The production
engine contains six byte-identical modules and eight reviewed adaptations;
preserving the originals prevents those adaptations from hiding lost behavior.

Behavioral preservation additionally covers the complete six-file TTS skill,
all six Omni skill packages and their 22 files, and all nine authoritative
Linux VME specialist prompts. The packages and prompts are
`preserved_unbound`: their old paths, ports, direct commands, and resource
assumptions require AR-owned adaptation before any import, activation, or
routing. See
`creative-donor-behavioral-asset-preservation-2026-08-31.md` for the exact
boundary.

## Runtime boundary

`DonorSourceArchive` verifies every retained file with bounded, symlink-safe
reads and exact aggregate hashes. It exposes metadata-only summary and paging
through AR self-awareness (`implementation.read`, action
`donor_source_archive`). The response explicitly says imports, execution,
installer execution, skill import, prompt activation, and production routing
are disabled.

Every feature still needs one disposition:

- adapt into an AR-owned implementation;
- unify with an existing AR authority and prove semantic coverage;
- keep optional behind an immutable component transaction;
- retire as replaced, unsafe, or obsolete with recorded reasoning; or
- reject after review.

Source preservation is therefore a completeness guard, not a production-ready
claim. Existing adapted paths continue to be judged by their own contracts,
resource ownership, cancellation, shutdown, remote API, and qualification.

## Verification

The archive has zero hash mismatches against all 37 newly selected behavioral
donor files and retains the earlier backend aggregates. On 2026-08-31, 27
focused archive/disposition tests passed, covering all seven payloads,
exactly-once coverage, bounded filtering, tamper and unmanifested-file
rejection, and fail-closed import/execution/prompt-activation/routing policy.
The focused self-awareness integration test also passed, as did targeted Ruff.
No donor helper, process, model, GPU workload, listener, or installer ran.
