# Generic Omni private-worker foundation

Status: production-composed non-UI lifecycle plus typed generic inference/artifact boundary complete; weighted qualification remains gated.

## Boundary

Agent Rocko owns one generic private-worker manager for the eleven non-MiniMax
engine families transferred into `engines/omni/server/omni_worker.py`. It does
not restore the donor gateway, registry, raw proxy, or public listener. Workers
use token-authenticated loopback listeners in the reserved private pool
`18400..18463`; the product still exposes only shared public ingress `10190`.

Each worker identity is immutable across engine ID, catalog variant ID,
caller-supplied instance ID, analyzed placement and stable GPU UUIDs (or an
explicit bounded CPU plan), and one private port. The manager rejects identity
and port collisions and permits at most 32 live or starting workers. MiniMax
Music 3 remains under its separately qualified supervisor.

## Engine truth matrix

| Engine | Closed operation modes | Streaming/cancellation truth |
| --- | --- | --- |
| ACE-Step | analyze, audio-to-audio, complete, cover, create-sample, edit, extend, extract, format-sample, generate, lego, lyric-to-vocal, repaint, text-to-samples, understand, vocal-to-BGM | dedicated best-effort cancel flag |
| Stable Audio Lab | audio-to-audio, CLAP score, generate, inpaint, unconditional, VAE encode/decode/reconstruct | dedicated best-effort cancel flag |
| AnyGPT | chat | token streaming and exact stream-job abort |
| MiniCPM-o | chat, speech | chat streaming and exact stream-job abort; speech is batch |
| Moshi | chat declared but unavailable | no false full-duplex support; the transferred worker has no qualified Moshi audio stream |
| MOSS SoundEffect | sound effect | batch only |
| MOSS TTS | speech | batch only |
| Nemotron Nano Omni | chat | batch only; transferred audio/video inputs remain unwired |
| Qwen3 Omni | caption, chat | batch only; transferred audio/video inputs remain unwired |
| Qwen2.5 Omni 3B | chat | token streaming and exact stream-job abort; transferred audio/video inputs remain unwired |
| Qwen2.5 Omni 7B | chat | token streaming and exact stream-job abort; transferred audio/video inputs remain unwired |

Audio Lab `generate_ranked` remains explicitly unsupported because it depended
on fan-out and cross-worker CLAP orchestration in the retired donor gateway. A
source route or idle worker is never reported as weighted inference success.

## Exact ownership order

1. Validate the one direct active AR Python, source, engine/variant, placement identity, and port.
2. Reserve the generation and listener through the sole `PrivateWorkerLifecycleAuthority` (H1).
3. Obtain a fenced lease from the sole `GlobalResourceBroker` (H2) before launch.
4. Launch through distro containment, attach the exact PID incarnation to H1, and bind it to H2.
5. Accept readiness only from token-authenticated health with matching engine and variant.
6. Renew H1 and H2 together through heartbeat.

Shutdown reverses ownership: stop heartbeat, request exact-operation
cancellation when available, kill the contained generation, prove that process
absent, confirm the H2 binding stopped, then release H2. A survivor retains its
resource ownership and makes shutdown fail closed. Tokens are ephemeral and
never persisted, logged, or returned.

## Bounded protocol and load behavior

The supervisor selects routes from a closed engine/mode matrix. No public
method accepts a raw route, endpoint, host, token, or proxy target. Invocation
JSON is finite and rejects nested transport/path/URL fields. Bounds include 32
MiB requests, 64 MiB responses, 4 KiB error details, 4,096 SSE events, 256 KiB
per SSE event, timeouts within `(0, 7200]`, and one serialized
load/invoke/unload effect per worker while exact abort remains responsive.

Status is content-free. Standard workers accept no load options. ACE-Step and
Audio Lab accept only closed loader options; no load request can change the
selected engine variant. Failures degrade H1 instead of returning synthetic
success.

All eleven families remain `source_transferred` and
`weighted_runtime_qualified=false` until optional content/dependencies and
representative inference are proven.

## Production lifecycle composition

The root composition creates exactly one `OmniPrivateWorkerManager` when H2 is
present. It receives the shared containment, H1, H2, operation log, direct AR
Python, state/cache/run/log roots, and product instance ID. Its shutdown
participant runs before shared private-worker and resource finalizers. No
second authority or public listener was added.

`omni.manage` exposes only `worker_start`, `worker_list`, `worker_status`,
`worker_load`, `worker_unload`, `worker_lora_list`, `worker_lora_attach`,
`worker_lora_detach`, `worker_abort`, and `worker_stop`. Start reruns live
catalog/component/placement analysis; callers cannot assert a valid plan.
Load, unload, and stop require exact worker-bound confirmations. LoRA controls
are limited to the exact loaded ACE-Step worker; attach/detach require exact
worker/name confirmations, renew H2, serialize with inference, and expose no
path or private endpoint. They operate only on already-installed content and
do not acquire a missing LoRA pack. Trusted remote model code requires an exact
engine/instance confirmation. Discovery separates source transfer, manager
availability, start readiness, optional installation, loaded state, and
weighted qualification.

The application-service catalog, API examples, generated OpenAPI/manifest,
donor source truth, and exactly-once disposition ledger describe this state.

## Saved Comfy workflow catalog search

The existing authenticated `comfy.workflows` route on the shared public port
now includes read-only `catalog_search` over saved AR API-format workflow graphs
already retained in the singular CAS. It does not search live Comfy instances,
templates, packages, caches, or the filesystem. Query matching is case-
insensitive; supplied tags use all-of semantics. Searchable content is limited
to stored name, description, tags, node classes, model references, bounded node
titles, and bounded Note text, and every graph is CAS-verified before it is
inspected.

One deterministic keyset scan page is capped at 100 catalog rows, 16 MiB of
graph bytes, 2 MiB of searchable text, 64 KiB per entry, 4 KiB per value, depth
24, and 10,000 visited items. Results contain catalog metadata, matched field
names, and bounded class names only. They never return a raw graph, snippet,
path, Note text, or secret. Cursor, scan/return counts, budget exhaustion, and
content truncation are explicit; corrupt CAS content fails closed.

Root adversarial review made the advertised bounds operational. Nested Note
traversal stops at the item cap, large values are sliced before normalization,
stored graph sizes over the existing 8 MiB invariant fail before pagination,
composite sensitive-key names are excluded, and row/CAS/text traversal
cooperatively checks request cancellation and deadlines.

This is a local read-only action on the existing catalog owner, public route,
and CAS. It adds no schema, migration, service, process, dependency, model/GPU
work, or UI. Templates, filesystem crawling, caches, package workflows, and an
index daemon remain closed. The accepted focused implementation gate passes 24
tests plus Ruff. The direct remote-discovery example is
`comfy-workflow-catalog-search`.

## Production inference and artifact boundary

The production `omni.generate` binding now receives the same generic manager
as `omni.manage`. Thirty-four supported modes across ten transferred engines
have closed public schemas, including ACE-Step lyric-to-vocal,
text-to-samples, sample creation/formatting, and bounded understanding. Moshi
remains explicitly unsupported because the transferred worker has no qualified
full-duplex audio stream; Audio Lab `generate_ranked` remains explicitly
unsupported for the reason above.

Generic requests bind an exact engine, managed worker, mode, durable operation,
idempotency key, streaming choice, and bounded timeout. `schema`, `status`, and
`dry_run` do not load weights or execute inference. `generate` requires the
exact worker to already be loaded. Replays return the committed result without
repeating the private effect; an ambiguous prior attempt is never repeated.
Generic workers do not retain a recoverable output file, so `recover` reports
that fact instead of pretending recovery or rerunning generation. `cancel`
reads the exact worker and invocation identities from the caller-owned durable
operation and cannot be redirected by caller input.

Public media fields use artifact identities such as
`init_audio_artifact_id`, `audio_artifact_id`, `image_artifact_id`,
`video_artifact_id`, and `latent_artifact_id`. Raw base64, routes, hosts,
ports, URLs, tokens, and filesystem paths are rejected. Inputs are integrity-
verified, media-type checked, limited to 20 MiB each, cumulatively checked
against the 32 MiB private request envelope, and read through the product
artifact authority without hashing twice.

Recognized private `audio_base64` output must decode to RIFF/WAVE. Before that
output receives a CAS manifest or operation reference, the already-decoded,
48-MiB-bounded bytes are parsed in memory with Python's standard `wave` module.
The immutable manifest derives `duration_seconds`, `channels`,
`sample_rate_hz`, and `sample_width_bytes` from those bytes; private worker
claims do not supply these facts. Malformed headers and unsupported compressed
WAVE shapes fail closed. Private latent output is decoded but never
deserialized by the public boundary. At most 16 outputs are imported, each
receives immutable CAS lineage back to all input artifacts, and is referenced
to the durable operation. Private base64, paths, URLs, request echoes, private
error detail, and prompt echoes in worker metadata are removed before the
result is returned or persisted. The final public result is bounded to 8 MiB.

The generic status remains deliberately `unqualified` and partial even when a
worker is loaded. The application path is production-composed; this is not a
claim that optional dependencies, weights, representative inference, output
quality, or every engine/variant has weighted evidence.

## Remaining production qualification

Qualify optional packs and representative weighted execution one
engine/variant at a time without changing one Python or one public port.

Restart adoption is deliberately absent because the loopback token is
ephemeral. Recovery must retire any prior H1/containment/H2 incarnation before
a new generation starts; unauthenticated adoption is forbidden.

## No-weight qualification

`tests/foundation/test_omni_private_worker.py` uses a deterministic
standard-library loopback subprocess with the active Python. It loads no model,
imports no ML framework, allocates no GPU, and downloads nothing. Tests prove
catalog coverage, unsupported-mode honesty, protocol bounds, authenticated
readiness, H1/H2/process ownership, load/invoke/stream-abort/unload, collision
rejection, replay-safe stop, transport-field rejection, and admission denial.
Application tests separately prove closed schema coverage, raw-base64
rejection, input lineage, private-field redaction, exact-once replay, output
CAS import, worker identity fencing, dry-run non-execution, and exact durable
cancellation.

Production composition tests additionally prove live placement recomputation,
qualification-state separation, exact confirmations, direct-Python manager
construction, API generation, readiness, schedule clock, and clean shutdown
failure when the schedule thread survives its join bound.
