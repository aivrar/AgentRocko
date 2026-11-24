# C449: bounded image repair and separate GPU placement

2026-10-04. Continuation of C448 under the [creative execution plan](2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md).
Evidence: [packet](artifacts/maintenance/creative-image-repair-20261004/README.md).

Codex Sol selected a revised seven-node symbolic plan, submitted one generation
and collected its exact output into Media. AR constructed the executable graph.
The [replacement PNG](artifacts/maintenance/creative-image-repair-20261004/products/repaired-postcard.png)
is 640 x 640, 760,424 bytes; its artifact is
`sha256:881ac3e3da0b9042ebf425a277e99ebab5258cdc3b769b4775c5225abc53806b`.
The embedded prompt exactly matches submission. The earlier C447 artifact is
unchanged, and the visible Media player opened the replacement.

**Technical delivery passed; visual acceptance failed.** One independent local
Qwen pixel review took 8.382 seconds and correctly described a yellow bulb-like
object on a lattice tower, a barn and grassy ground. It rejected the requested
recognizable observatory above clouds. Operator inspection of the actual PNG
agrees. This repair ends at its one-generation limit; do not try further seeds
on the same setup or call this a completed illustrated product.

## Resource and model evidence

Comfy ran on the 3060 while Qwen remained loaded on the 3090. The 199 samples
cover the generation and show total device peaks of 4,825 MiB / 97% utilization
on the 3060 and steady 18,316 MiB residency on the 3090. Comfy reports the actual
3060 device and 65.48 seconds for its cold prompt, including model preparation.
Qwen's later review reports 558 prompt and 267 reply tokens in 8.256 seconds of
runtime processing. That review is outside the GPU sampling window.

This proves separate GPU assignment and co-residency, not splitting one model
over GPUs or simultaneous diffusion and vision inference. No global budget,
interactive reserve or recovery reserve was relaxed.

An initial 8 GiB Comfy RAM request plus 24 GiB Qwen request exceeded the broker's
30.6 GiB available batch RAM. Qwen was refused before its process started.
Changing the small Comfy request to 4 GiB through the UI made the 28 GiB total
fit. The route's static load review did not predict that global admission result;
this is a setup-feedback gap to investigate, not a permission bypass.

## Assistance, mistakes and bounded conclusion

The operator configured the child, Sol route, runtime placement and grants;
supplied C448's exact review as evidence; and pointed at the existing submit
example. Sol selected nodes, parameters and connections. There were two approved
effects: submission and collection. One empty node-search query was refused.

The original collection approval expired while the operator was inspecting
records. A collection-only follow-up recovered the already-generated output;
no second generation ran. The first stream has seven model calls and thirteen
prepared tools; the follow-up has five calls and four prepared tools. Exact
provider-reported usage is in result-summary.json. This is assisted repair,
not single-prompt autonomy or an autonomous formal reviewer workflow.

Two additional operator mistakes are retained: a readiness helper omitted
`start_failed` and waited unnecessarily; stopping Comfy reset the GPU form,
which briefly started a replacement instance on CPU. Both were corrected before
generation. The helper now distinguishes an old failed state from a new load
attempt. These are qualification setup mistakes, not new orchestration defects.

No production code, coding orchestration, routing, permission, timer or scheduler
changed. No tests reran, download, app build, install or activation occurred.
The nine C447 production/configuration/test files remain byte-identical.
All eighty events and saved results in the two final streams re-hash correctly.
Only those current streams are exported; older full histories are not duplicated.

Source, browser, Comfy, Qwen and resources shut down cleanly. Ports 10218, 10228,
18388 and 18523 are closed; the 3090 is back to 6 MiB, and the 3060 retains its
desktop usage. Unrelated WSL/Omni workloads were not terminated.

## Next work

Use a different image model or a different visual approach before another
semantic repair. Meanwhile, qualify the existing Comfy cancellation and restart
paths without another quality retry. CR06 has narrow placement evidence, but
single-model split/offload and broader creative resource scheduling remain open.
Weighted Omni music/video, formal reviewer/tasklist loops, skill reuse and the
other CR01-CR10 gates are still in progress. No separate audit or build is needed
for this evidence-only checkpoint.
