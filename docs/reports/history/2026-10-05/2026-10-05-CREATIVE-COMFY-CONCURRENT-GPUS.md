# C491-C492: two independent Comfy jobs, real overlap and cleanup

Two 512x512 SD1.5 images completed on separate AR-owned Comfy instances.
Native execution intervals overlap by 62.567 seconds (64.507 s on the 3090,
62.943 s on the 3060). Six observations also show nonzero utilization on both
GPUs together. Native job intervals include loading/preparation; they are not
GPU kernel traces. Each process exposes only its declared physical GPU UUID.
Both PNGs match their exact native graph and recorded SHA-256. Both pictures
were inspected and are coherent retro space illustrations, accepted as drafts.
The 3090 result was opened via visible Media Library search and Load media;
the Player screenshot was inspected. No model perceptual review is claimed.

C491 fixes a real default-policy concurrency gap. Each Comfy process reserved
128 MiB/s read and write indefinitely. Two processes consumed the whole default
256 MiB/s host allowance, before its interactive/recovery reserves or job leases.
The second instance was therefore refused despite adequate RAM and separate GPUs.
The two fields now match the existing Omni process policy: 64 MiB/s read and
32 MiB/s write. No host budget, reserve, CPU/RAM/VRAM claim, permission, route or
tool catalog changed. These are admission estimates, not hard disk-rate limits.

The new regression starts two real fixture processes under the actual default
policy and refuses an over-budget third request before spawning; then it verifies
all process/lease cleanup. It fails on the old code at the second launch. Eighteen
distinct targeted cases pass on the final source across the retained logs.
The new test initially used the wrong record field (identity.pid instead of pid);
only that failed case was corrected and rerun. Lint and byte-level self-audit pass.
The source starts from its prior recorded hash and preserves unchanged endings.
One source restart was needed to exercise the fix, with clean shutdown recorded.

C492 uses unchanged symbolic nodes, params and checkpoint from the earlier saved
plan, selecting primary GPU for CLIP/VAE within each independent process.
Operator resource qualification: it is not autonomous Rocko generation.
No new model, model download, app build, install, activation or paid service.
Each instance reserves 6 GiB of GPU memory and 4 GiB of host RAM. An additional
20 GiB request on the 3090 is refused before spawning/loading. The failed worker
record is retained; existing PIDs and two leases remain unchanged. Both exact
owned workers were then stopped, leaving zero active resource leases, process
bindings or cleanup-required records. Unrelated workers were not stopped.

Device-total peaks were 2,446 MiB (3090) and 4,899 MiB (3060), from first samples
of 262 and 2,807 MiB. These include desktop/browser/other device allocations and
are not isolated process-memory claims. Ready launch times after repair were
75.418 and 16.738 seconds. No throughput/performance ranking is inferred.

Outputs:
- 3090: sha256:9062ded945e341540012aff5964523d987649087cb36877fa278d62b1822b90f
- 3060: sha256:567706afc457809b041da0b3514a18b0498293ee15f04bbe8c9bca93a9c7fb91

Self-audit: too many operator-helper mistakes preceded the resource pass.
The first helper guessed an unpublished route; another omitted dry_run:false and
created plans only. The actual first startup exceeded a 20-second test-client
deadline but was recovered by reading its running record, without repeating it.
The second actual startup exposed the real disk-admission gap. A cleanup helper
used the public prefixed worker ID where stop requires the raw configured ID;
that was a verified no-op, then both correct IDs were stopped. Searching an exact
artifact already opened Player, so an extra Open Player attempt was unnecessary.
All receipts and refusals are kept. Further helpers must read the handler/response
shape before effects, use execution flags explicitly and reconcile late effects.
No successful generation was repeated, and no unrelated test suite was expanded.

Read qualification-summary.json, native-verification.json, source-self-audit.json,
admission-verification.json, final targeted logs, exact cleanup receipts and
media-player-visible.png in the manifest folder. Helpers are one-time records.
The broad creative operation remains open: saved-result presentation, weighted
video/native template work, remaining engine families, campaign/review delivery
and useful skill reuse. The source app and visible browser remain available.
