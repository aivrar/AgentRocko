# C1002: chat copy identity and live foreground Stop

New ordinary chat requests now receive their inherited workspace copy ID from
the immutable host branch record, matching the identity already given to workers.
The label distinguishes a capsule ID from an experiment ID, exposes no filesystem
path, and explicitly grants no permission or guarantee of file availability.
Existing workspace reads still validate the live binding, receipt and release.

Exact older user requests keep their original context when its recorded hash
matches. New requests reconstruct the same copy metadata after release, so saved
replies remain replayable. Notifications and their context variants are unchanged.
This adds no tool, policy version, permission, filesystem effect or retry behavior.
The helper factors the existing bounded ancestor traversal; access still passes
through the same bound_workspace_root validation. No global workspace search or
source fallback was introduced.

Two meaningful new cases fail on old code for the missing ID. Final code passes
all 50 tests across chat copy context, assignment context, workspace binding/release,
saved reply recovery and workflow notification context. Real chat requests reach a
fixture provider; both legacy and new completed replies replay after release with
no extra call. Unbound parents cannot inherit a sibling copy. These tests are not
live model qualification. Unchanged line endings are preserved.

Separate live check on C999: a normal UI prompt started Qwen, then the visible
Stop response button was clicked during prompt processing. The canonical request
became cancelled 0.568 seconds after the stop helper began (includes its UI queue).
The llama log confirms task 3163 started, received cancellation and released its
slot. No tools ran. The inspected screenshot shows the active model indicator and
visible Stop control; the settled UI reports exact-request cancellation. The model
remained loaded. This qualifies foreground Stop, not background workflow steering.

The delta export preserves all 4,240 prior events and adds 17 events/one blob with
valid chains and no unresolved artifacts. The larger operation continues. The
copy-ID fix will next get one fresh local-lead trial after a source-only restart;
no app distro build, installation or activation is required.

References:
- artifacts/maintenance/harness-swarms-20261012/chat-copy/
- tests/foundation/test_chat_workspace_reference.py
- artifacts/maintenance/harness-swarms-20261012/chat-copy-final.txt
- artifacts/maintenance/harness-swarms-20261012/s6-foreground-stop-qualified.json
- artifacts/maintenance/harness-swarms-20261012/s6-foreground-stop-engine.txt
- artifacts/maintenance/harness-swarms-20261012/s6-stop-export/
