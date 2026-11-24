# Private-worker lifecycle and complete shutdown

This is the operational contract for pre-UI Area 4. It describes current
source, not the older retained portable rootfs.

## Singular authority map

| Concern | Existing owner | Area 4 composition |
| --- | --- | --- |
| Listener collision, generation, readiness and expiry | `internal_listener_authority` | persisted inside `PrivateWorkerLifecycleAuthority` |
| Exact PID incarnation, process group and cgroup | `DistroProcessContainment` | referenced, never copied as mutable process truth |
| CPU/RAM/VRAM/process/I/O admission and cleanup | `GlobalResourceBroker` (H2) | exact MiniMax process binding and shutdown finalizer |
| TTS graceful stop and engine token | `AgentRockoRuntimeSupervisor` | worker adapter callback |
| MiniMax load/unload/generate and worker token | `MiniMaxMusic3Supervisor` | worker adapter transitions |
| Final product shutdown receipt | `DistroShutdownCoordinator` | worker and H2 participants run before final process proof |

The worker SQLite file is
`<AR_STATE_ROOT>/lifecycle/private-workers.sqlite3`. It uses full synchronous
transactions, strict metadata binding, bounded JSON, 4,096 worker identities,
and 25,000 retained internal command receipts. It is not a second resource or
process authority.

## Start and readiness sequence

For a private service the sequence is fixed:

1. validate the adapter, direct AR Python, content, placement, and input;
2. reserve the worker generation and private listener;
3. for a heavy worker, admit the complete H2 resource vector;
4. spawn into the distro process group/cgroup;
5. register the exact PID and start token with containment;
6. attach that process to the worker and H2 lease;
7. pass the declared readiness probe;
8. commit listener readiness and begin lease/resource heartbeat;
9. only then report the private worker ready to its in-process adapter.

Any failure reverses the completed portion. A port conflict releases a
preallocated listener and H2 lease. A spawn/readiness failure stops the exact
process before resource release. The external application-service catalog does
not expose a private address.

## States, health, and load

Worker state is one of `reserved`, `process_live`, `ready`, `loading`,
`loaded`, `busy`, `draining`, `unloading`, `stopping`, `stopped`, `degraded`,
`quarantined`, or `failed`. Process liveness, HTTP readiness, model residency,
busy work, and cleanup are deliberately different facts.

Heartbeat defaults to five seconds with a 30-second listener lease. It checks
that exactly one contained component process has the recorded PID start token,
runs the adapter readiness probe, renews any adapter resource lease, then
renews listener discovery. Three consecutive failures stop renewal and mark a
legal live state degraded. Stale listeners therefore disappear without
pretending that the process or model was safely cleaned.

`snapshot()` returns bounded state counts, discoverable listener count, exact
process count, cleanup-pending worker IDs, and retained command count.
`integrity_check()` verifies SQLite, instance/build metadata, row bounds,
listener linkage, and duplicate process ownership.

## Restart and update reconciliation

Construction never trusts persisted readiness. Live reservations are demoted
and expired ones are quarantined. Reconciliation requires one exact component
process, the recorded start token, and a fresh adapter probe. TTS can be
adopted because its token is stored in the private run directory. A MiniMax
process cannot be adopted after supervisor loss because its secret is
deliberately memory-only; it is stopped and restarted under a new token.

When packaging starts a new distro instance, the prior containment identity is
opened explicitly and every prior worker process is stopped before worker
metadata is rebound. A build ID may advance without discarding process
evidence. Orphaned MiniMax H2 process bindings are confirmed only after exact
absence and their narrowly identified runtime lease is then released.

## Resource behavior

Fresh resource configuration observes stable NVIDIA UUID and total VRAM
without creating a CUDA context. The usable H2 ceiling leaves 512 MiB outside
the schedulable total on every GPU. Runtime placement still checks current free
VRAM and unmanaged compute processes; configured capacity is not a claim that
a busy device is available.

MiniMax currently requests its dedicated stable device, 22 GiB VRAM, selected
CPU-offload RAM, one process slot, CPU, and I/O before spawn. Its exact process
is bound to that fenced lease. H2 renewal and listener readiness share the
plain heartbeat. Cleanup confirms the exact stopped incarnation before H2
release. TTS job resource lifecycle remains owned by the existing per-job H2
adapter; the lightweight gateway is contained but does not reserve model VRAM.

## Whole-product shutdown

The normal remote, CLI, guardian, failure, and update paths call the same
`DistroRuntimeComposition.shutdown()` coordinator. Participants are ordered by
stable IDs. Embedded runtimes request graceful engine shutdown first. The
private-worker participant then releases every remaining worker/listener and
proves zero component processes. The H2 finalizer recovers proven-missing
bindings, refuses unconfirmed activities, releases clear leases, and proves
zero active/cleanup-required ownership. Finally containment terminates and
checks the entire registered process set and cgroup. The durable receipt is
clean only when participants, exact processes, and cgroup all pass.

No global cache drop, sibling-model cancellation, guessed PID, task-string
process search, or client-disconnect cleanup is used as authority. Legacy
script-argument process scanning remains only the non-contained development
fallback; packaged execution uses exact containment.

## Current adapters and next boundary

- `tts-gateway`: warm CPU gateway, health probe, synthesis cancellation at the
  owning job API, graceful shutdown, hard group/cgroup release, audio/timing/
  caption outputs.
- `omni-minimax-music3`: on-demand dedicated single-device worker, health,
  load/unload, graceful/hard stop, audio output, no advertised in-flight cancel,
  and complete H2 process/resource ownership.

ComfyUI and the remaining creator workers are deliberately not fake entries in
this runtime catalog. Area 5 transfers their real headless workflows and adds
their adapters to this authority. No visual UI work began.
