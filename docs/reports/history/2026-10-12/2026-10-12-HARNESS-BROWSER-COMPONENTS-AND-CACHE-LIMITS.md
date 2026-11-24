# C1006: browser components and bounded cache investigation

AR snapshots now discover controls in nested open shadow roots. Light-DOM slotted
controls are reported once; all roots share the existing scan/output limits and
ordinary handle-based actions. Closed roots remain inaccessible. Explicit inert
ancestry across hosts/slots marks controls disabled; modal dialogs still escape
an inert ancestor unless explicitly inert themselves. No permissions, actions,
tool schemas, catalogs or routing policy changed.

Four of five new real-Edge cases failed before. All 30 targeted cases pass on the
final code, including nested discovery, real fill/click, slot inertness, bounds,
hidden/closed roots and modal escape. This uses the existing headless Edge test
fixture, not a live external website. Implicit modal backdrop inertness remains
open; this correction does not claim a complete accessibility-tree replacement.
Unchanged line endings are preserved. Self-review checked traversal duplication,
global bounds, ephemeral ancestor caching and normal action/authority paths.

An initial edit helper refused an ambiguous text anchor before modifying source.
The shell nevertheless ran the tests on the old imported module (4 failed, 26
passed); that unnecessary run is retained separately, not counted as final.
The corrected helper edits only the snapshot literal; the final 30-case run
started after the edit. No app build/install/activation was performed. The
running source/browser controller still have their earlier imported module.

Eight direct local-inference API diagnostics returned ACK with two output tokens
each. In their final load generation the engine evaluated 7,750 tokens on the
first call and only 41-491 on later calls, including changing real host notes.
The route/configuration was unchanged. The original six-call workflow's repeated
full prefill remains unexplained. The actual-note group inherited warm prefix
checkpoints from the first group; this is not a fresh causal A/B, and moving a
system note into a user message changes instruction priority. No prompt-placement
or cache-setting change, speedup, or general worker-quality claim follows.

The full engine log includes older loads. Qualification explicitly bounds its
eight rows to the final load marker and verifies the earlier four-call log is an
exact prefix. Association is by isolated sequence/task/order/timing, not request
IDs. The first qualification helper correctly refused the unbounded 42 rows;
the corrected script selects the load generation, not an arbitrary last-eight
slice. Setup's 120-second plan timeout is distinct from the successful normal
900-second retry and diagnostic calls. No further inference repetitions planned.

The idle diagnostic model was released through the visible Loaded page after all
eight calls: zero active calls, zero contained processes, no failure. The source
UI remains running for continued work. No unrelated model was released.

Shadow C92/C93 were read whole and exact-hash acknowledged; C93 letter archived.
C92 called C1005's 17+58 cases overlapping. A collect-only check confirms 75
distinct node IDs across those five files, with five newly authored cases. No
tests were rerun for that correction. C93's projection/replay cautions are kept.
Its conditional mixed Media/workflow destination edge is not a confirmed defect.

Next: scoped research capability and evidence delivery, then held-out skill
usefulness if a real reusable lesson exists. This is a checkpoint, not closure of
the larger harness operation. Native/installed acceptance remains separate.
