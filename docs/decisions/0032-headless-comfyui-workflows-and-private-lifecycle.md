# ADR 0032: Transfer ComfyUI through typed workflows and private lifecycle

- Status: accepted
- Date: 2026-08-28

## Context

Omni Studio contains useful ComfyUI workflow, discovery, queue, history,
output, and process-lifecycle behavior. Its donor implementation also contains
an Omni public gateway, a generic Comfy proxy, fixed donor ports, a donor venv,
and donor-owned output paths. Copying those boundaries would contradict Agent
Rocko's one public ingress, direct shared Python default, common operation and
artifact authorities, and complete-shutdown contract.

Comfy API workflows also have two important truth boundaries. A UI-format
workflow is not automatically an executable API graph, and a lost `/prompt`
response can mean that work was accepted even though no prompt identity was
durably confirmed. Neither case may be hidden by a guessed transformation or
automatic retry.

## Decision

Agent Rocko exposes the existing `comfy.manage` and `comfy.workflows`
application-service definitions through the authenticated v1 ingress. It does
not expose a generic donor proxy or a public Comfy listener. A bounded standard-
library client can call only reviewed loopback endpoints for system/node/model
discovery, prompt submission, queue, history, job progress, exact cancellation,
and output retrieval.

Workflow input is an API-format graph. AR validates finite JSON, total bytes,
node count, depth and item count; safe node, model and node-reference shapes;
and, when a live instance is required, every node type against current
`/object_info`. Analysis never loads weights. AR does not invent a UI-to-API
conversion.

`ComfyWorkflowRuntime` durably reserves a normalized operation before calling
`/prompt`. Operation identity, owner, idempotency key, graph digest, selected
private-worker generation, resource recheck, lifecycle phases and client ID are
persisted. Exact replay returns the existing operation. A crash or ambiguous
transport response before durable prompt confirmation becomes terminal
`indeterminate` and is never submitted again; only an explicit 4xx response is
a known rejection.

Queue, history and the optional Comfy job endpoint update the common operation,
job and event projections. Completed image, audio, video, animated and bounded
binary outputs stream into AR temporary storage, receive signature and MIME
checks, enter the content-addressed artifact authority, and gain deterministic
operation references and provenance. Technical verification is recorded
separately from perceptual review.

Cancellation first persists intent. Pending work uses exact queue deletion;
the reviewed exact job-cancel endpoint is preferred for running work. Global
`/interrupt` is allowed only when the instance is dedicated and the target is
its sole running prompt, preventing sibling cancellation.

`ComfyPrivateSupervisor` launches an installed managed ComfyUI `main.py`
directly with the active AR Python, refuses venv execution, binds only managed
loopback ports 18388-18399, redirects input/output/temp/cache/log roots into AR
ownership, and uses closed launch options. H1 reserves the worker before spawn
and commits readiness only after `/system_stats`. GPU starts require H2
admission for stable GPU UUID VRAM plus CPU/RAM/process/I/O, exact process
binding, renewal and cleanup-before-release. Durable launch configuration and
exact filtered reconciliation support safe gateway restart without disturbing
another private-worker subsystem.

The supervisor is created during product composition but ComfyUI remains
on-demand. Whole-product shutdown includes the Comfy supervisor participant and
the existing private-worker/H2 finalizers.

## Consequences

- Authorized external tools can analyze, discover, start/stop, submit, inspect,
  stream operation events and cancel through port 10190; internal Rocko callers
  use the same bindings directly.
- Donor ports, public proxy, venv, caches, outputs and Windows packaging are not
  transferred.
- Comfy remains an optional component. This decision does not claim that its
  source, nodes, models or dependency set are installed in the retained
  portable rootfs.
- The CPU/local-HTTP fixtures qualify contract, persistence, lifecycle and
  cleanup behavior without loading a model or using the occupied GPUs. A real
  installed workflow, retrieved remote bytes, applicable perceptual review and
  Linux portable cleanup evidence remain required before full creator
  capability qualification or UI support.
- Component placement, staged workflows and standalone sharding remain distinct
  later Omni adapter work; exposing several GPUs to one Comfy process is not
  described as those mechanisms.

