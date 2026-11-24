# Agent Rocko four-donor continuation report

Date: 2026-08-31

## Scope and architectural result

This bounded continuation moved proven backend behavior from the retained
creative donors into Agent Rocko without stacking donor applications or adding
another public service. The work remains inside the singular AR product:

- one authenticated public ingress on port 10190;
- one planned direct CPython 3.14.7 distro interpreter, with no default venv;
- shared CAS, durable operations, H2 resource ownership, shutdown, and logs;
- private contained donor-derived workers only where an in-process call is not
  the truthful boundary;
- no donor UI or donor state authority.

This tranche did not rebuild the portable rootfs and did not change TQ harness
behavior. It completed thirteen direct creative-backend seams needed by the same
whole product: Omni-style artifact curation, Linux VME frequency-focused beat
analysis, VibeVoice ordered speaker references, donor-exact manual-BPM strobe
and vignette rendering, canonical VME white light-flash rendering, donor-exact
static VME pixelate and posterize rendering, safe TTS catalog examples/default voices and
shared audio profiles, live Comfy node-schema and installed-model-name search,
plus saved Comfy workflow-catalog search. No UI work occurred.

## Completed: principal-scoped artifact curation

The singular product artifact SQLite/CAS authority now owns the useful output-
management subset that had remained in the Omni donor:

- tags, collections, notes, and true indefinite pins;
- principal identity sourced only from authenticated application context;
- immutable artifact manifests and immutable global inventory projection;
- schema version 4 with exact atomic v1, v2, and v3 migration paths;
- all-or-none batches of at most 64 artifacts;
- optimistic revision/change-token checks and durable idempotent replay;
- opaque per-artifact, domain-separated reference and owner hashes so ordinary
  reference reads do not disclose or correlate a principal key;
- bounded indexed pages/counts and bounded durable replay history/tombstones;
- no curation content copied into product-state projections or operation logs.

The generic reference namespace is unchanged. Curation pins and VibeVoice
reference pins have separate reserved namespaces and ownership rules.

Primary implementation:

- `src/agent_rocko/artifact_curation.py`
- `src/agent_rocko/product_artifacts.py`
- `src/agent_rocko/product_application_services.py`
- `contracts/product/artifact-curation.schema.json`
- `docs/foundation/principal-scoped-artifact-curation.md`

Independent focused verification: 50 tests passed; targeted Ruff passed.

## Completed: fixed-frequency Linux VME beat focus

The existing artifact-native `vme.beats` operation now accepts exactly four
public focus values. Callers cannot submit filter grammar:

| Focus | Private fixed FFmpeg filter |
| --- | --- |
| `full` | none |
| `low` | `lowpass=f=220` |
| `mid` | `highpass=f=200,lowpass=f=2500` |
| `high` | `highpass=f=2500` |

Focus participates in the immutable plan, request/idempotency identity, beat
map, processing receipt, capability catalog, API example, and public result.
The same bounded linear donor-equivalent analyzer, singular CAS lineage,
contained native process authority, H2 lease, cancellation, recovery, and
shutdown participant remain in force.

Primary implementation:

- `src/vme_core/audio_beat_analysis.py`
- `src/agent_rocko/vme_beat_analysis.py`
- `contracts/product/vme-beat-analysis-operation.schema.json`
- `tests/foundation/test_vme_beat_analysis.py`

Independent focused verification: 21 tests passed; the broader bounded VME
tranche passed 58 tests; targeted Ruff passed. No real decoder was launched.

Explicit VME residuals remain unchanged: project `audio_track`, generated/mix
source materialization, and render attachment require an exact CAS stem/beat-
map lineage design. They were not approximated with hidden paths or silent
fallbacks.

## Completed: donor-exact VME strobe, vignette, light flash, and `club_flash`

The existing manual-BPM reactor/compiler seam now binds `strobe.strength`
without accepting donor or caller filter expressions. AR emits the donor's
fixed capped beat flash, `min(0.95,0.65*value)`, through one compiler-owned
brightness filter. Repeated strobe bindings combine once. The complete
`club_flash` preset is now available because both of its exact strobe and
saturation targets are qualified.

The same existing compiler first bound `vignette.strength` from the broader
vignette family. It emits the donor's fixed dark, forward, centered filter with
`angle=max(0.35,1.05-value*0.250)`, frame evaluation, and enable threshold
`value>0.025`. Repeated vignette bindings combine once. The donor-proven
`vignette.radius` seam is now also bound for both manual and exact analyzed
events, but only with base 0, amount 1, bounds 0..2, override mixing, and
response intensity 1. Those controls make the value expression exactly the
enable envelope, avoiding a new dual-expression abstraction. Generalized
radius controls and `drop_flash` remain closed; no additional whole preset is
claimed.

The eighth qualified expression-safe effect is canonical
`light_flash.strength`. Both manual grids and exact CAS-attached analyzed events
may use it, but only with base 0, amount 1, min 0, max 1.5, override mixing,
response intensity 1, and at most one applicable binding per target clip. Those
controls again keep value and enable envelope identical. The compiler emits
only the fixed donor white-flash grammar: brightness `0.450*value` when that
value/envelope exceeds 0.025. Noncanonical or repeated bindings, color, black,
invert, cyclic rate/duty behavior, and every donor preset containing light
flash remain fail closed.

No route, schema, service, worker, cache, dependency, process, GPU/model work,
UI, or framework was added. `club_strobe`, unsafe incoming transition pre-roll,
raw expressions, unsupported sources, and all unqualified targets still fail closed. The
independent pre-vignette root gate passed 59 tests with one native CPU render
deselected. The final complete static compiler gate passed 64 with the same
native render excluded, and the vignette/fence selection passed 16. Targeted
Ruff passed.

The later canonical-radius seam passed 82 focused compiler/reactor tests with
the same native render intentionally deselected. Its public capability metadata
states the exact fixed controls. No route, service, process, dependency, or
framework was introduced.

The canonical light-flash continuation brings the current bounded VME gate to
87 passing tests with the one native render intentionally deselected; targeted
Ruff is clean. A single cross-feature adaptation gate for the TQ same-turn
dedup, generic Omni WAV facts, and current VME beat-reactor/compiler surface
passes 137 tests with that same native render excluded. No AR-owned Python,
FFmpeg, or FFprobe process remained after the checks.

## Completed: ordered VibeVoice CAS speaker references

`tts.synthesize` now preserves the useful donor VibeVoice behavior without
porting its raw path-list transport:

- one to four ordered `reference_artifact_ids`, including repeated slots;
- mutually exclusive with symbolic/dynamic `voice`;
- exact `Speaker N:` bounds and explicit voice-consent receipt;
- 50 MiB per reference and 200 MiB aggregate limits;
- exactly WAV/x-WAV/FLAC, matching the qualified metadata/decoder path;
- CAS verification and exact internal pins created only after durable
  reservation and H2 admission;
- one fixed private multipart request with job-owned streamed staging;
- path-free durable descriptors, strict root/regular-file/no-link/stat/hash/
  signature checks, and exact recovery revalidation;
- metadata-first preparation: short inputs are not redundantly decoded and long
  inputs decode at most 15 seconds within 8--96 kHz and one/two channels;
- a 32-entry job-owned prepared PCM cache, bounded to about 176 MiB disk and
  about 11 MiB transient decode memory, with stat invalidation, rollback,
  eviction, teardown, and job-tree cleanup;
- strict successful-response semantics: exact safe job ID,
  `status=submitted`, and `model=vibevoice`;
- path-free worker/gateway errors plus conservative public path redaction;
- recovery preflight always clears the in-flight registration;
- output import releases the source H2 activity and exact pins while retaining
  ordered unique CAS lineage;
- private deletion and age cleanup report removal only after exact absence is
  proven, and no storage root can be treated as a job directory.

Primary implementation:

- `src/agent_rocko/tts_static_planning.py`
- `src/agent_rocko/tts_private_api.py`
- `src/agent_rocko/tts_application_services.py`
- `engines/tts_server/server/reference_artifacts.py`
- `engines/tts_server/server/reference_audio.py`
- `engines/tts_server/server/tts_api_server.py`
- `engines/tts_server/server/tts_worker.py`
- `engines/tts_server/server/job_manager.py`
- `docs/foundation/headless-tts-application-services.md`

The bounded focused-and-adjacent agent gate passed 92 tests. A separate final
review gate after the last cleanup/root/error-redaction repairs passed 43 tests.
Targeted Ruff passed.

### Explicit VibeVoice residual

If the private gateway commits a 202 but the response is lost, the current
private protocol has no atomic, probeable submission identity. AR therefore
fails closed: the public operation becomes indeterminate, automatic retry is
forbidden, and exact pins/H2 remain. They may be released only through the
explicit confirmed cleanup action after a proven private 404 or the bounded
72-hour indeterminate rule. A new registry was not improvised merely to make a
completeness number look better.

## Completed: safe static TTS catalog extras

The same gateway-independent static synthesis catalog is now version `1.5.0`
and reports exactly 46 safe public request fields. It exposes exactly ten donor
text examples and five donor default voice
identifiers that pass the existing public voice validator. These values are
model-scoped metadata only and do not silently satisfy an omitted required
voice. Donor free-form notes were deliberately excluded along with every
private/raw field. The same increment also makes the complete donor-exact audio
profile table singular: AR owns all 19 engine profiles, fallback `default`, and
Bark-private `history_reset_every`; the private engine module is only a
compatibility export. Public catalog rows project nine editable values plus
read-only `sample_rate`, and dry-run reports the effective validated profile.
This was a direct table projection in the existing planner, not a new catalog
service or abstraction.

The earlier catalog/profile increment's independently repeated focused TTS
planning/regression gate passed 39 tests; targeted Ruff passed. No gateway
import, process, model, network, GPU, or artifact effect was introduced.

## Completed: path-free named TTS project grouping

`tts.synthesize` now accepts optional, length-bounded, portable single-segment
`project_name` and optional `output_stem`. An explicitly present empty value,
absolute/drive/UNC syntax, separators, traversal or dot segments, controls, and
Windows-reserved names fail closed before private submission. `output_stem`
requires `project_name`. The private gateway resolves a unique job directory
only beneath its existing project root with an explicit containment check.

The public dry-run remains filesystem-free and path-free. AR operations and
content-addressed artifacts remain authoritative; the private donor project
directory is only a compatibility grouping/view, not a new editable AR-wide
project object. Omitted fields preserve the existing temporary-job behavior,
and no private path is returned through the public plan, result, receipt, or
error surface.

The proven ordered VibeVoice reference-artifact seam remains staged under
`JOBS_DIR`. Combining `project_name` or `output_stem` with
`reference_artifact_ids` therefore fails closed before submission rather than
silently weakening pin, replay, cancellation, recovery, or cleanup behavior.
The completed gates were 65 focused static-planning/private-wiring tests, 31
full TTS application-service tests, and 14 exact donor-ledger tests; targeted
Ruff, machine-ledger JSON parsing, diff/contradiction checks, and the final
AR-owned process-survivor check also passed. No model, GPU, service, port,
dependency, UI, second Python, or venv was introduced.

## Completed: bounded live Comfy node and model-name search

The existing authenticated `comfy.manage` action now accepts `node_search` for
one explicitly named instance that is already ready. It makes exactly one
bounded `/object_info` read, matches class/display/category/description/alias
text case-insensitively, sorts exact/fuzzy results before limiting, and can
project bounded recognized input/output schema. Query length is capped at 160,
result limit at 200, each schema at 256 KiB, and the full response below the
existing 4 MiB capability ceiling. Drive, UNC, file-URI, and known absolute
Unix paths fail closed while safe relative model identifiers can remain.

This ports the useful subset of the retained Omni `routers/comfy.py` through
the existing route, private client, and runtime. It does not start Comfy, query
stats or model inventories, submit/queue work, load weights, write artifacts,
acquire H2, or add a process, listener, dependency, capability, or search
framework. The rest of the donor router remains explicitly unresolved. The
new sibling `model_search` action requires one exact safe relative folder and
makes exactly one bounded `/models/<folder>` request. It rejects unsafe or
duplicate names, sorts before limiting, and reports honest catalog/match/return
counts. It exposes no host path, size, hash, compatibility, qualification,
loadability, or readiness claim and performs no stats/node scan, model load,
process, workflow, artifact, or H2 effect. The combined independently repeated
Comfy gate passed 42 tests; targeted Ruff passed.

## Completed: saved Comfy workflow catalog search

The existing authenticated `comfy.workflows` action on the shared public port
now exposes read-only `catalog_search` over only saved AR API-format workflows
already held in the singular CAS. Query matching is case-insensitive and tags
use all-of semantics. Stored name, description, tags, node classes, model
references, bounded node titles, and bounded Note text may participate in
matching only after the graph is CAS-verified.

One deterministic keyset scan page is capped at 100 rows, 16 MiB of graph
bytes, 2 MiB of searchable text, 64 KiB per entry, 4 KiB per value, depth 24,
and 10,000 visited items. Results expose metadata, matched field names, and
bounded class names only. Raw graphs, snippets, paths, Note text, and secrets
never leave the search owner. Cursor, counts, budget exhaustion, and content
truncation are explicit, while corrupt CAS fails closed.

The root adversarial review found and repaired real resource-bound defects
before acceptance. Nested Note traversal now stops immediately at the 10,000-
item cap, large strings are sliced before whitespace normalization, catalog
documents over the existing 8 MiB workflow invariant fail before pagination,
composite authorization/cookie/private-key names are excluded, and row, CAS,
and text traversal cooperatively rechecks request cancellation and deadlines.

This reused the saved catalog, CAS, capability, public port, and application
service. It added no schema, migration, service, process, dependency, model/GPU
work, or UI. Templates, filesystem crawling, caches, package workflows, and an
index daemon remain closed. The accepted focused implementation gate passes 24
tests plus Ruff. The direct remote-discovery example is
`comfy-workflow-catalog-search`. The combined catalog, generated API, and two
donor-ledger gates pass 46 tests with clean targeted Ruff.

## Completed: verified analyzed-beat maps in VME render

The previously separate `vme.beats` producer and `vme.render` consumer are now
joined by one explicit immutable seam. This is a direct port of the useful
donor behavior, not a new service or framework:

- a timeline-level `audio_clip` descriptor selects one concrete registered
  audio clip;
- `audio_track` is accepted only when the selected audio track contains exactly
  one concrete audio clip;
- every descriptor binds both a beat-map artifact and its processing-receipt
  artifact; generated, mix, and ambiguous track sources remain closed;
- project mutation retains both CAS products and prevents removal of the bound
  clip or media until the descriptor is removed;
- render analysis and execution independently verify the exact current source
  -> map -> receipt manifests, producer/job identity, parents, provenance,
  metadata, request/settings hashes, fixed engine/backend/media facts, H2/native
  evidence, and map/receipt summaries;
- strict bounded duplicate-key-safe JSON is parsed without paths or fencing
  tokens, and only ordered, finite, unique, nontruncated exact events enter the
  pure compiler;
- event placement is `source timeline start + (event source time - source in)
  + source offset + reactor phase`, with exact strength/filter/division and
  bounded attack/release envelopes;
- no more than 48 selected events may affect one target clip and every emitted
  expression retains the existing 4,096-character bound; a selected source
  with no qualifying events fails instead of becoming a silent zero envelope
  or an estimated BPM grid; and
- deduplicated source/map/receipt dependency identities participate in replay,
  request/plan hashing, output parents, and the processing receipt, while only
  real media identities remain positional FFmpeg inputs.

This added no capability, route, listener, worker, cache, process, dependency,
Python, venv, model, GPU work, network access, UI, or donor bridge. A final
resource review also removed duplicate source hashing: render analysis and
execution now reuse the exact source manifest each stage has already verified,
while map and receipt artifacts still reverify. One submit therefore reads a
large source once during preflight and once immediately before execution,
rather than twice in each stage; no cross-stage/global cache was added. Public
capability metadata now scopes minimum-strength fixation and BPM-period response
clamping to `manual_bpm`, while analyzed sources advertise their actual 0..1
minimum-strength range and exact unclamped event windows. The final combined
project/CAS/reactor/compiler/render/API/ledger adaptation gate passed 220 tests
with only the intentional real native FFmpeg render deselected. Targeted Ruff
passed.

Post-gate cleanup resolved and removed exactly `E:\AgentRocko\.pytest_cache`
and `E:\AgentRocko\.ruff_cache`. Both were ordinary regenerable directories
inside the workspace, not links. No `.pyc` file existed, no source/artifact/
dependency/model/user data was touched, and the final cache-directory count is
zero. A final command-line-filtered process inventory found zero Agent Rocko
Python, FFmpeg, or FFprobe processes; unrelated external workloads were not
touched.

## Generated public contract truth

The generated package was rebuilt after the shared files were serialized:

- 50 capabilities across 51 OpenAPI paths;
- 68 API examples, including VibeVoice ordered-CAS dry-run, bounded live Comfy
  node/model-search examples, and saved workflow `catalog_search`;
- 115 product schemas, including the exact VME beat-map and processing-receipt
  schemas;
- OpenAPI SHA-256
  `44c5be41adbd68dea8f99a19ca721bb011c453789a9cb9e3e733ba27283a9d7c`;
- examples SHA-256
  `0fc9a4b9d2feb21f1a54b51df77cebcc06d35df90065e10502ed8d8bc4646e8e`.

The TTS synthesis catalog now truthfully reports 46 safe public request fields,
ten safe examples, five validated default voice identifiers, and nine editable
audio-profile defaults plus read-only `sample_rate` per engine.
Path-free named private project grouping is also bound as a compatibility view;
ordered VibeVoice reference artifacts remain on the proven `JOBS_DIR` seam and
cannot be combined with that grouping.
The broad TTS donor group remains `adapted_partial`: this bounded binding does
not claim that all optional engines, weights, installers, dependency packs, or
GPU inference are qualified.

## Resource and execution evidence

No GPU, model load, model download, network acquisition, install, WSL instance,
donor daemon, new listener, FFmpeg process, second Python, venv, or UI process
was used by this continuation. Tests were CPU/static/fake-client seam tests.
All observed test Python processes exited. No AR-owned Python, FFmpeg, or
FFprobe process is intended to survive this tranche.

After verification, exactly 31 generated cache directories containing 699
`.pyc` files were resolved and validated inside `E:\AgentRocko`, then removed.
The targets were only `__pycache__`, `.pytest_cache`, and `.ruff_cache`; they are
nonrecoverable as deleted files but fully regenerable. No source, contract,
artifact, model, dependency, or user data was removed. The final inventory is
zero cache directories, zero `.pyc` files, and zero surviving Python/FFmpeg/
FFprobe processes.

After contract regeneration, one combined bounded gate covering the generated
API, both Comfy searches and runtime seam, TTS catalog/profile compatibility,
VME compiler, and both donor ledgers passed 167 tests with only the intentional
native FFmpeg render deselected. Targeted Ruff passed. This complements the
independent slice gates above without repeating full donor-runtime testing.

## Completed: generic Omni WAV shape at CAS import

The generic Omni output boundary now retains the donor-proven WAV probe subset
without reviving its filesystem router. After the existing base64 and 48-MiB
checks, AR parses the decoded bytes in memory with the standard library before
calling the singular artifact store. Immutable manifest metadata derives
`duration_seconds`, `channels`, `sample_rate_hz`, and `sample_width_bytes` from
the container rather than trusting private response fields. Malformed or
unsupported WAVE headers fail before that output receives a CAS manifest or
operation reference.

The exact application seam passes 21 tests, including deterministic replay,
the 1-channel/16-kHz/2-byte/0.02-second fixture, path/base64/prompt redaction,
and a malformed RIFF/WAVE impostor with no artifact/reference residue. Ruff is
clean. This added only `io` and `wave` from the standard library: no path probe,
FFmpeg, service, worker, process, dependency, model, GPU/network work, port,
cache, UI, Python, venv, or framework.

## Continue from here

Choose the next direct donor feature by evidence: prefer a tested, bounded
backend behavior with an obvious AR authority and seam test. Do not add a new
framework just to transport it. Keep optional installs/model qualification
separate, preserve one shared dependency graph, and tell the user before any UI
work.

## Completed: TQ workspace manifest through the existing mediator

The retained donor `system_workspace_manifest` behavior is now adapted as
`repository.manifest`, beside AR's existing hash/range/search tools. It uses
the same exact repository authority, inspection skill, sealed catalog,
execution receipt, and CAS result plane. No donor registry or dispatcher was
revived. Results contain no file contents or host-absolute paths and expose
bounded file/directory counts, extension counts, samples, largest-file
metadata, filter counts, and explicit truncation truth.

The final donor comparison retained default hidden-entry exclusion and the
known `.git`/`.hg`/dependency/venv/cache/bytecode directory skips. Root
adversarial review also closed four shared defects: directory entries are
capped before sorting; cancellation is checked throughout traversal and
verification; Windows junction/reparse points are rejected and every queued
target is re-authorized before open; and manifest/search projections have
aggregate UTF-8 JSON budgets below the existing 60-KiB result contracts.

The entire mediated-tool test file passes 37 tests and targeted Ruff passes.
This added no UI, route, listener, service, process, dependency, model/GPU or
network work, Python/venv, schema, role, skill, router, or framework.

## Completed: TQ restricted safe-regex search

The existing `repository.search` tool, now version `1.1.0`, directly retains
TQ's `safe_regex_v1` matcher without importing its coding dispatcher, map,
index, parser, source-capture plane, or tool framework. Literal mode remains the
default. Safe regex accepts only fixed-width literals, dots, character classes,
and boundary anchors; unsafe or malformed constructs and unknown modes fail
before filesystem traversal.

Root adversarial review caught and repaired three real resource/correctness
issues before acceptance. Safe-regex lines now stop at 64 KiB and elapsed regex
work at nine seconds; cancellation is checked between every line; and
case-insensitive literal matching retains Unicode casefold equivalence while
mapping folded offsets back to original-text preview coordinates. The shared
repository boundary additionally rejects/skips multi-link files, preventing a
workspace hard link from exposing outside content.

The complete mediated-tool gate passes 55 tests; the exact headless and
self-awareness catalog integration checks pass two tests; targeted Ruff is
clean. No UI, GPU/model, network, install, process, dependency, service, route,
port, public schema, role, skill, router, or framework was added.

## Completed: TQ local-reference audit through the existing mediator

TQ's useful `system_local_ref_audit` behavior is now adapted as the always-
present read-only `repository.local_ref_audit`. It stays inside AR's existing
repository authority, inspection skill, sealed catalog, cancellation, receipt,
and CAS-result plane; no donor dispatcher or new service was revived.

The deliberately bounded scanner covers exact HTML `href`/`src`, CSS `url()`,
and complete unescaped static-string JavaScript `fetch`/`import` forms. It
reports incomplete language coverage, fails closed on ambiguous or dynamic
syntax, strips query/fragment data, and normalizes entity/percent encodings
before containment. Traversal, absolute/drive paths, links/reparse points,
multi-link files, unstable identities, Windows ADS/device names, and every
file/byte/reference/token/result excess are rejected or explicitly truncated.
It returns no content or absolute paths.

The complete mediated-tool file plus exact headless catalog gate passes 63
tests and targeted Ruff is clean. This added no UI, GPU/model, network,
dependency, install, process, service, route, public port, role, skill, index,
parser framework, Python, or venv.

## Completed: Comfy PNG output admission and durable cleanup

The existing Comfy history-to-CAS path now directly retains the useful donor
PNG shape probe without restoring the donor filesystem output router. AR
captures the exact 33-byte signature/IHDR prefix and 12-byte tail from the
authoritative stream, validates the IHDR fields and CRC, then sequentially
walks and hashes the same receipt-bound staged bytes. A parsed zero-length IEND
must end the file exactly, and the observed size and SHA-256 must match the
stream receipt before metadata is usable. Dimensions, channels, alpha-channel
presence, and color type become immutable facts. It does not decode IDAT or
claim `tRNS` transparency.

Within fixed encoded-byte and 4,096-chunk budgets, AR recognizes at most one
Comfy `prompt` and one `workflow` tEXt, zTXt, or iTXt chunk. Recognized chunks
require valid CRC and supported bounded encoding/compression. Duplicate-key-
free finite UTF-8 JSON is capped at 8 MiB, depth 64, and 250,000 values; a
token-content-free lexical pass enforces depth and item limits before
`json.loads`, and post-parse traversal cannot enqueue beyond the remaining
budget. Immutable metadata retains only canonical identity/count facts. Raw or
parsed JSON is not separately copied into metadata, receipts, or logs.

The at-most-256 output batch is aggregate-byte-bounded, completely staged, and
structurally validated before publication. Every CAS import is bound to the
stream's exact size and SHA-256. Duplicate content reuses verified bytes while
each output keeps its own bounded descriptor and operation-reference receipt.
Definite failure removes only state created by that attempt; exact save
replay/read resolves response loss, and ambiguous commit outcomes retain
possibly committed output.

Core completion becomes durable before H2 release. If release or its follow-up
save is interrupted, terminal refresh and resource reconciliation replay one
deterministic cleanup command until known/released truth is durable. Root
adversarial review found no residual cleanup race after that repair.

Final CPU/static acceptance is the complete runtime file at 45 passing tests,
two exact donor-ledger checks, and clean targeted Ruff. This seam used no UI,
GPU/model, download, network, service, process, new dependency, second
Python/venv, public route, port, or framework.

## Completed: VME static pixelate through the existing compiler

The production VME compiler now directly preserves the donor's bounded static
`pixelate` effect. It clamps strength to 0..2, `pixel_size` to 1..128, and mix
to 0..1, then uses the exact donor effective-size calculation
`1 + round((pixel_size - 1) * strength * mix)`. Only `avg`, `min`, and `max`
may enter the fixed `pixelize` filter grammar; every other value falls back to
`avg`, and caller expressions are never interpolated. Strength at or below
0.001 and effective size at or below 1 are inert.

This is a static clip/track effect only. It does not claim beat-reactive
`pixelate.strength`, keyframes, arbitrary expressions, donor preset parity, or
any broader effect family. Capability discovery exposes it through the existing
compiler projection; no route, service, worker, lifecycle, dependency, GPU,
model, port, framework, or UI was added.

The complete compiler test file passes 79 tests, including its existing bounded
CPU FFmpeg render, and targeted Ruff is clean. That subprocess exited within
the test; no AR-owned Python, FFmpeg, or FFprobe survivor remains.

## Completed: VME static posterize through the existing compiler

The production VME compiler now directly preserves the donor's ordered static
clip/track `posterize` effect. Finite/defaulted strength clamps to 0..2 and mix
to 0..1; either at or below 0.001 is inert. Requested levels default to 32 and
clamp/round to 2..256 before the exact donor calculation
`max(2, min(256, round(256 - (256 - requested) * strength * mix)))`. Steps
default to 2 and clamp/round to 1..8, while seed defaults to 0 and clamp/rounds
to 0..999999.

Only `color` and `luma` are recognized. Unknown modes fall back to `color`;
`luma` emits fixed `hue=s=0` immediately before fixed compiler-owned
`elbg=codebook_length=N:nb_steps=S:seed=D`. Track effects remain before clip
effects in their existing ordered filter chain. Caller expressions cannot
enter either filter. This is static only: it adds no posterize beat target,
keyframe, dynamic expression, preset, UI, route, service, worker, dependency,
GPU/model/network operation, process, port, cache, or framework.

The complete compiler file passes 87 tests, the two exact donor-ledger files
pass 14 tests, and targeted Ruff is clean. No extra native smoke was added or
run beyond the compiler file's already-qualified bounded CPU check. The final
command-line-filtered inventory found zero AR-owned Python, FFmpeg, or FFprobe
survivors.

## Completed: VME static edge detect through the existing compiler

The production VME compiler now directly preserves the donor's ordered static
clip/track `edge_detect` effect. Finite/defaulted strength clamps to 0..2 and
is inert at or below 0.01. Omitted thresholds retain the donor runtime formulas:
low clamps `0.04 + strength * 0.04` to 0.01..0.30 and high clamps
`0.18 + strength * 0.12` to 0.05..0.80. Explicit low/high values clamp to
0.01..0.5 and 0.05..1.0, then high is raised to low when necessary. This keeps
omitted strength-1 runtime defaults at 0.08/0.30 while preserving explicitly
supplied catalog defaults such as 0.08/0.42.

Only `wires`, `color`, and `canny` modes are recognized. Unknown modes fall
back to `wires`; `color` maps to fixed FFmpeg `colormix`. Mix clamps to 0..1,
and values below 0.999 append the donor's exact bounded post-edge `eq`
adjustment. Track effects remain before clip effects. Caller thresholds, mode,
mix, beat/keyframe fields, and expressions cannot enter filter grammar. This
adds no UI, route, service, worker, dependency, GPU/model/network operation,
process, port, cache, or framework.

The complete compiler file passes 96 tests, the two exact donor-ledger files
pass 14 tests, and targeted Ruff is clean. No separate native smoke was added
or run; the donor's retained native Phase-2 smoke remains the execution proof,
while the existing full compiler file retains its bounded CPU render check. The
final command-line-filtered inventory found zero AR-owned Python, FFmpeg, or
FFprobe survivors.

## Completed: VME static lens distortion through the existing compiler

The production VME compiler now directly preserves the donor's ordered static
clip/track `lens_distortion` effect. Finite/defaulted strength clamps to 0..2
and is inert at or below 0.001. Distortion defaults to 0.25, clamps to 0..1,
and is multiplied by strength. Edge stretch defaults to 0, clamps to -1..1,
and is likewise multiplied by strength. The effect remains inert when effective
distortion is at or below 0.001 and absolute effective edge stretch is at or
below 0.001.

Only `barrel` and `pincushion` modes are recognized; invalid or missing modes
fall back to barrel. Their fixed -1/+1 signs feed exact donor coefficients:
`k1 = clamp(sign * amount * 0.65, -1, 1)` and
`k2 = clamp(sign * edge * 0.35, -1, 1)`. Centers default to 0.5 and clamp to
0..1. Emission is fixed to three-decimal `lenscorrection` cx/cy/k1/k2 with
`i=bilinear:fc=black@0`. Track effects remain before clip effects. Caller
interpolation, custom fill, preset, beat, keyframe, and expression fields never
enter filter grammar. This adds no UI, route, service, worker, dependency,
GPU/model/network operation, process, port, cache, or framework.

The complete compiler file passes 103 tests, the two exact donor-ledger files
pass 14 tests, and targeted Ruff is clean. No separate native smoke was added
or run; retained donor/current binary evidence is the native proof and the
adjacent accepted compiler seams already exercised the environment. The final
command-line-filtered inventory found zero AR-owned Python, FFmpeg, or FFprobe
survivors.

## Completed: VME qualified static transparent key color

The production compiler now binds the donor's ordered static clip/track
`key_color` behavior only where the existing alpha-aware overlay path is
qualified. Transparent mode alone is accepted. Color defaults to `#00ff00`
and explicit values must be exact `#RRGGBB`; similarity defaults to 0.25 and
clamps to 0.01..1, while blend defaults to 0.05 and clamps to 0..1. Emission is
fixed to `format=rgba,colorkey=0xRRGGBB:S:B`.

Qualification requires normal blend, cut endpoints, no transition
participation, final-enabled-effect placement, no keyframes or beat
expressions, canonical finite strength 1, and absent/zero spill suppression.
The donor ignores strength in this branch, so AR rejects misleading non-one
values. Matte, inverse/invert, spill processing, caller fields, and broader
dynamic keying remain explicitly unbound.

The complete compiler file passes 120 tests, including exactly one new tiny
two-layer CPU pixel render proving green transparency, background survival,
and non-key foreground survival. The two machine-ledger files pass 14 tests,
targeted Ruff is clean, and no UI, GPU/model, network, service, process,
dependency, port, cache, second Python/venv, or framework was added.

## Completed: VME bounded static mirror

The production compiler now directly preserves the donor's ordered static
clip/track `mirror` effect. Finite/defaulted strength clamps to 0..2 and is
inert at or below 0.001; above that threshold it only gates emission and does
not alter geometry. Split center defaults to 0.5 and clamps to 0..1. Only
`horizontal`, `vertical`, and `quadrant` are accepted, with invalid or missing
modes falling back to horizontal.

Emission is the donor's exact fixed `format=rgba` plus per-channel GEQ grammar.
Horizontal mirrors X, vertical mirrors Y, and quadrant mirrors both axes around
the split center; alpha samples the same fixed coordinates. Track effects remain
before clip effects. Caller coordinate/channel expressions, keyframes, beat
reactors, and presets never enter grammar. No separate native smoke was added
or run because the retained donor dramatic smoke already executes all three
modes through FFmpeg.

The complete compiler file passes 129 tests, the two exact donor-ledger files
pass 14 tests, targeted Ruff is clean, and the targeted diff check is clean.
No UI, GPU/model, network, service, process, dependency, port, cache, second
Python/venv, or framework was added. The final command-line-filtered inventory
found zero AR-owned Python, FFmpeg, or FFprobe survivors.

## Completed: VME bounded static emboss

The production compiler now directly preserves the donor's ordered static
clip/track `emboss` effect. Finite/defaulted strength clamps to 0..2 and is
inert at or below 0.01. Low/high thresholds default to 0.08/0.36, clamp to
0.01..0.5/0.05..1, and high is raised to low when necessary. Contrast defaults
to 1.12 and clamps to 0.1..3; mix defaults to 1 and clamps to 0..1.

Only `wires`, `color`, and `canny` modes are accepted. Invalid or missing modes
fall back to color, which maps to fixed `colormix`. The compiler emits only
fixed `edgedetect` grammar followed by `eq` contrast equal to
`contrast * max(0.1, mix)`. This deliberately preserves the donor's
edge-plus-contrast behavior rather than inventing directional convolution.
Caller threshold/contrast/mix/mode strings, beat/keyframe fields, and dynamic
expressions cannot enter the filter.

The complete compiler file passes 138 tests, the two exact donor-ledger files
pass 14 tests, targeted Ruff and diff checks are clean, and no additional
native smoke was added or run. No UI, GPU/model, network, service, process,
dependency, port, cache, second Python/venv, or framework was added.

## Completed: VME bounded static glow

The existing production compiler now preserves the donor's ordered static
clip/track `glow`. Strength defaults/clamps to 1/0..2 and is inert at or below
0.001. Radius defaults to 10, clamps to 0..32, strength-scales, and above 0.05
emits fixed `gblur` sigma `radius*0.45` with two steps. Intensity defaults to
0.65, clamps to 0..2, scales by `min(1,strength)`, and above 0.001 emits the
fixed bounded brightness/contrast/saturation adjustment. Color mix defaults to
0, clamps to 0..1, scales the same way, and above 0.001 emits donor-exact HSL
`colorize`; only exact `#RRGGBB` is parsed and invalid/missing color is white.

Disabled effects and all inactive gates emit nothing. Caller enable,
expression, keyframe, beat, and preset grammar is excluded. The complete
compiler file passes 147 tests and the exact two ledger files pass 14 tests.
The cumulative disposition reason was compacted from 4,749 to 3,321 characters
without dropping asserted claims. No extra native smoke or UI/GPU/model/
network/service/process/port/dependency/cache/framework was added.

## Completed: VME static grain fine controls

The existing ordered track-before-clip `grain` branch now preserves the donor's
remaining static controls. Strength defaults/clamps to 1/0..2 and is used only
for missing/invalid noise default `strength*10`; explicit noise can therefore
emit at strength zero. Noise clamps to 0..30 and rounds before blend opacity
clamps to 0..1, scales it, and rounds again. Amount at or below zero is inert.

Temporal and uniform default to 1 and use >=0.5 thresholds in fixed t-then-u
order; both false falls back to `u`. Seed defaults to 0, clamp/rounds through
999999, and appends only when positive. Caller flags, enable expressions,
beat/keyframe fields, and presets never enter the fixed noise grammar. The full
compiler file passes 158 tests and the exact ledger files pass 14 tests. No
extra native smoke or UI/GPU/model/network/service/process/port/dependency/
cache/framework was added.

## Completed: TQ truthful recursive read-plane routing

The production routing policy is now `agent-rocko.default@1.9.0`. Its phase
catalog contains only six current routes: chat, application-service
observation, browser observation, repository analysis, repository read tools,
and independent review. Recursive self-build, web-research, computer-control,
creator, and publication routes were removed because their reviewed operations
require effects and the recursive executor has no durable approval-resume
boundary. The associated effect-only skills remain retained but disabled;
`repository.tool-inspect` remains enabled.

Browser specialization remains real but observational: the sole worker tool
is `application.browser.control.observe`, restricted to `status` and
`session.list`. Every browser mutation and all other effects remain available
only through their existing master/API approval owners. No fabric/registry
mechanism, authority, fallback, API, process, dependency, port, UI, model, or
GPU path changed. Explicit test/qualification-only policies preserve low-level
effect contract coverage without falsely advertising those routes in
production, and immutable historical qualification evidence was not edited.

Machine truth is recorded in
`config/product/harness-library/recursive-phase-dispositions.json`. Focused
gates passed as 21 routing/application/backend tests, three
candidate/self-build contract tests, and three fabric tests; targeted Ruff and
qualification-only policy construction also passed. No service, model, GPU
workload, or browser process was started.

## Completed: VME static sharpen fine controls

The existing ordered `sharpen` branch now preserves donor kernel, chroma, and
threshold controls. Omitted sharpness uses strength clamped to 0.1..3; present
invalid/nonfinite sharpness defaults to 1. Kernel defaults to 5 and
clamp/rounds to odd 3..11. Threshold above 0.001 applies exact donor attenuation
before fixed three-decimal `unsharp`; strength zero remains active. The retained
sample is `unsharp=7:7:1.085:7:7:0.390`.

Dynamic/keyframe/beat/caller grammar remains excluded. The full compiler file
passes 165 tests and the exact ledger files pass 14 tests; Ruff/diff/JSON are
clean, the disposition record is 3,640 characters, and no native smoke or new
runtime surface was added.

## Completed: VME static cinematic grade parity

The existing ordered `cinematic` branch now preserves donor omitted-field
strength formulas, constant defaults for present invalid/nonfinite values, and
unscaled valid overrides. Strength zero emits neutral grade grammar. The donor
sample is `eq=contrast=1.400:saturation=0.750:brightness=-0.080`; the existing
`.62` production look compiles to
`eq=contrast=1.099:saturation=0.913:brightness=-0.015` without an adapter
change.

Film-warm/cool, matte, and dynamic/keyframe/beat/caller grammar remain excluded.
The full compiler file passes 173 tests and the exact ledger files pass 14
tests. No native smoke, production rewrite, or runtime surface was added.

## Audited only: optional browser-control packaging

The TQ-derived Rocko-callable browser runtime and unified remote API surface are
present; portable Linux packaging is not complete and remains
`pending_ar_qualification`. The narrow recommended target is stock
`playwright==1.60.0` with Chromium headless shell only. Camoufox is not
justified for AR's current generic deterministic Playwright operations, and no
1.60 browser revision, archive/tree hash, license, or executable fact has been
inferred from the host's Playwright 1.58 cache.

The closed continuation is three seams: exact offline CPython 3.14 wheelhouse
and optional Ubuntu system lock; exact 1.60 headless-shell tree/license with a
component-state-owned executable; then an AR-owned worker whose children
inherit distro cgroup containment plus fresh-rootfs offline install/update/
rollback/shutdown qualification. Concrete blockers are missing transitive
wheel and browser-payload facts, absent optional system-group activation,
cache/range-based backend selection, unproven child containment, native archive
format/member limits, and incomplete builder/guardian/state reconciliation.
Browser control remains expensive, explicit, optional, and default-off. This
audit changed documentation only; it installed, downloaded, launched, or
qualified no browser payload.

## Completed: VME static scanlines fine controls

The existing ordered `scanlines` branch now preserves donor spacing, opacity,
thickness, scrolling, flicker, and RGB split. Strength supplies only the
omitted/invalid opacity default; explicit opacity may emit at strength zero,
while zero opacity is inert. Fixed drawgrid/RGBA-rgbashift grammar shares the
same optional flicker enable and accepts no caller, beat, keyframe, preset, or
enable expression. Gates passed as 181 compiler tests and 14 exact ledger
tests; no native smoke or new runtime surface was added.

## Completed: VME static blur fine controls

The existing ordered `blur` branch now preserves donor radius scaling and
rounding, pass bounds, and fixed box/Gaussian/directional grammar. Zero
effective radius is inert. Zoom/radial remain explicitly donor `dblur` aliases:
centered values retain the bounded angle and offsets beyond 0.001 derive a
normalized angle. Caller/beat/keyframe/preset/enable grammar, separate
`zoom_blur`, and genuine radial/zoom-kernel claims remain excluded. Gates passed
as 194 compiler tests and 14 exact ledger tests; no native smoke or new runtime
surface was added.

## Completed: VME static vignette fine controls

The existing ordered static `vignette` branch now preserves donor modes,
centers, strength/intensity default-angle formulas, explicit-angle behavior,
and independent exact-hex/black-fallback HSL color mix. Strength zero may emit
colorize alone; both inactive gates emit nothing. Caller/beat/keyframe/preset/
enable grammar remains excluded and the fixed manual-beat path is unchanged.
Gates passed as 206 compiler tests and 14 exact ledger tests; no native smoke or
new runtime surface was added.

## Completed: CAS-native Comfy PNG input staging

The existing `comfy.workflows` submission now accepts only bounded path-free
product-CAS PNG bindings for exact `LoadImage.image` selectors. Full hash,
size, media type, bounded PNG structure, graph target, and live generation are
verified before pins and atomic digest-named per-operation staging beneath the
exact real Comfy input root. No caller path or private path is accepted or
returned. Exact replay neither stages nor submits twice; definite rejection
cleans only operation-owned files and pins, ambiguous submit retains both, and
existing durable terminal/restart cleanup covers completion, failure,
cancellation, and generation change without deleting shared/CAS data.

Accepted gates are 27 API tests, 52 runtime tests, 2 passing non-launch
supervisor tests with 1 host-symlink-privilege skip and 4 deselections, and 14
exact ledger tests. JSON validation and targeted Ruff are clean. No Comfy
process, model/GPU work, network, service, port, dependency, or UI was added;
the mandatory pre-UI user conversation checkpoint remains in force.

## Completed: VME static saturate parity

The existing ordered static branch now distinguishes omitted `1 + strength`
from present-invalid constant 2 and unscaled valid 0..4 saturation. Strength
zero stays active; exact three-decimal grammar excludes caller dynamics and
leaves manual-beat saturation unchanged. Gates passed as 216 compiler and 14
ledger tests; no native smoke or runtime surface was added.

## Completed: VME static temperature parity

The existing ordered static branch now preserves omitted
`temperature_shift = strength - 1`, distinct present-invalid zero defaults,
unscaled -1..1 shift/tint overrides, and the donor's fixed three-decimal
four-channel `colorbalance` grammar. Strength zero stays active. Caller
dynamics remain excluded and existing manual-beat paths are unchanged. Gates
passed as 226 compiler and 14 ledger tests; no native smoke, process, UI, or
runtime surface was added.

## Completed: category-aware model-free Comfy requirement readiness

The existing `comfy.workflows` `analyze` action retains its flat
`model_references` compatibility field and now projects bounded canonical
requirements from direct inputs of the validated API graph. It uses only the
donor's 19 fixed field/category mappings, numeric-suffix handling, and explicit
class-sensitive exceptions. It does not restore the donor's recursive walker,
filesystem scan, Manager lookup, or arbitrary live-schema inference.

Static results contain safe relative category/name/selectors and explicit
unclassified weight-looking inputs. Live analysis uses one selected ready
instance, one `object_info` read, and one `models(category)` read per distinct
recognized category. Case-insensitive matching retains exact bounded display
names; missing, ambiguous, unclassified, or missing-node truth blocks
`execution_ready`. Gates passed as 83 focused API/runtime tests and 2 exact
Comfy ledger checks; JSON validation and targeted Ruff are clean. No host path,
URL, install action, hash/loadability claim, model load, process, service, port,
dependency, GPU work, or UI was added. The mandatory pre-UI user conversation
checkpoint remains in force.

## Completed: VME static brightness/contrast parity

The existing ordered static branch now preserves donor strength-derived
omitted brightness/contrast formulas, distinct present-invalid defaults 0/1,
unscaled bounded overrides, and fixed three-decimal `eq` grammar. Strength
zero remains active. Caller dynamics stay excluded and the already-qualified
manual-beat path is unchanged. Gates passed as 236 compiler and 14 ledger
tests; no native smoke, process, UI, or runtime surface was added.

## Completed: bounded asynchronous VME render ownership

`vme.render` now durably reserves before enqueue and immediately returns a
queued operation. It has one fixed CPU worker, exactly three queued slots, and
four admitted operations total. Schema v1 retains the existing state vocabulary
and adds explicit `admitting`, `queued`, `running`, `recovery_required`,
`recovery_queued`, `recovering`, and terminal execution phases. Exact replay
does not enqueue twice; fresh over-capacity submission is durably failed and
mapped to HTTP 429.

Accepted jobs no longer retain request cancellation or deadlines. Queued
cancellation removes the exact item without native/CAS work; running
cancellation signals the exact owned event. Restart never auto-rerenders:
abandoned pre-execution work cancels, interrupted execution becomes
`recovery_required`, and recovery considers only preserved temporary output.
The render shutdown participant closes admission, closes queued work, signals
running work, joins within a fixed bound, and sorts before creative-resource
and final containment. Clean shutdown requires zero survivors across its deque,
queued map, active map, and worker thread.

Gates passed as 19 focused render-runtime tests, 2 canonical CLI
serve-composition tests, and 1 generated API-manifest/schema test. Targeted
Ruff, Python compilation, and JSON parsing passed, and all test-owned workers
joined. No native FFmpeg, service, browser, model/GPU work, dependency, port,
or UI was launched or added. The mandatory pre-UI user conversation checkpoint
remains in force.

## Completed: bounded static VME chromatic aberration

The existing ordered static compiler now preserves donor offset/strength
rounding, bounded angle and red/blue scales, wrap/smear edges, fixed integer
RGBA `rgbashift`, and optional compiler-owned jitter gating. Zero effective
shift is inert. GEQ/keyframe/beat/preset/caller-expression paths remain
excluded, and no broader preset is claimed. Gates passed as 13 focused compiler
and 14 exact ledger tests; no native smoke, process, UI, or runtime surface was
added.

## Completed: VME static matte grade parity

The ordered static compiler now preserves donor strength-derived omitted
contrast/saturation/brightness formulas, distinct present-invalid constants
0.9/0.92/0.04, unscaled bounded overrides, and fixed three-decimal `eq`
grammar. Strength zero remains active and neutral. Named preset values are only
a test vector; film-warm/cool, dynamics, keyframes, beats, preset registries,
and caller grammar remain excluded. Gates passed as 7 focused compiler and 15
exact ledger tests; no native smoke, process, GPU/model, UI, or runtime surface
was added. The mandatory pre-UI user conversation checkpoint remains in force.

## Completed: hardened Omni Audio Lab ranked generation

The existing `omni.generate` authority now composes the donor's ranked Audio
Lab behavior without reviving the donor gateway or enabling direct private
`generate_ranked`. One exclusive per-worker session owns bounded state
validation, one-to-sixteen serial single-waveform generations, immediate CAS
publication, and serial CLAP scoring. One decreasing deadline covers session
wait, state, native cancel-clear, and every native round.

Durable cancellation now wins before private abort; the worker publishes exact
active identity before cancel-clear and rechecks cancellation before inference.
Late partial output cannot overwrite cancelled result labels. Exact replay and
fixed-reference recovery do not repeat uncertain effects. Tests prove CAS is
present before scoring and that prompts remain absent from durable documents,
SQLite, debug logs, and public results. Direct private ranked invocation is
behaviorally rejected. No model/GPU, service, port, dependency, or UI ran.

## Completed: TTS saved-voice transcription

`tts.manage` now binds the retained `/api/voices/{filename}/transcribe`
behavior through the existing shared ingress and private gateway. Strict
filename and canonical Whisper/task validation occur before durable
reservation. Exact replay invokes once, changed inputs conflict, definite 4xx
failure is rejected, and timeout/5xx truth remains indeterminate without an
automatic retry. Results are sanitized and path-free. The existing optional
Whisper qualification remains the live execution gate; no new capability,
worker, queue, dependency, service, port, Python/venv, GPU test, or UI was
added.

## Completed locally, still dormant: reviewed Git publication hardening

The retained exact-plan publisher now holds one cross-process repository lock
around the complete transaction and atomically persists a bounded verified
commit receipt under the real repository metadata. Push fails before native
execution if that receipt is absent, malformed, tampered, belongs to another
operation/workload/plan/configuration, or names a different HEAD. The generic
backend wrapper also preserves an irreversible effect that completed before a
late cancellation observation.

Publication remains disabled and unrouted. Activation still needs explicit
operator decisions for outbound send authority, credential ownership,
independent-review identity, and exact production catalog injection. No
network, credential, route, policy, or publication action was enabled. The
mandatory pre-UI user conversation checkpoint remains in force.
