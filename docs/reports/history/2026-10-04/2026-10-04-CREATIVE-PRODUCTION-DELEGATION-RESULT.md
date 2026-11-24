# C444: human access to Rocko's saved creative production

The visible source app now lists and opens Rocko's completed `Retro Space Story`
production. Its status returns the existing final artifact and the editor opens
the saved revision 3 project. No narration, render or model call was repeated.

The production binding uses the existing live capsule grants. An authenticated
human needs `read_content` to list or inspect a model-owned recipe and both
`read_content` and `control_lifecycle` to control it. Read-only or revoked grants
cannot authorize effects. Another capsule cannot borrow the owner's identity.
Child Speech and render operations retain their original owner. Approval records
identify the actual human requester. Starting a recipe cannot adopt another
owner's production ID. The binding without a fabric retains its former strict
ownership behavior.

Changed code: `src/agent_rocko/creator_production.py`, its wiring in
`src/agent_rocko/cli.py`, and the explicitly recorded new regression file
`tests/foundation/test_creator_production_delegation.py`.

Verification: 12 targeted production/delegation/example cases passed in 18.39 s;
Ruff passed. These results were captured in the tool output, then transcribed
into the packet's verification note without rerunning them. The visible UI listed
the production, opened its completed status, refreshed it and opened its existing
editable project. A first-party UI status read returned HTTP 200 and the exact
C443 final artifact. Read/control isolation and child ownership are covered by
the real-fabric fixture tests; no live destructive action was performed.

Evidence: `artifacts/maintenance/creative-production-delegation-20261004/manifest.json`.
The original sources, final copies, diffs, UI commands, screenshots and journal
are indexed there. Operator startup and Unicode selector errors are retained;
neither was a product failure or an effect. Source shutdown exited 0. The owned
browser closed with zero remaining workers, resources or pending cleanup.

This is source-only. No packaging, installation, activation, download or paid
creative generation occurred. User-owned recipes have not been newly shared
with models. The broader creative plan remains in progress: final reporting,
independent saved-product review, listening/mix/sync, weighted engines,
multi-GPU/cancel/recovery, task-list review loops and skill reuse remain open.
Use Grok or Codex Sol for subsequent CLI calls, as the user requested.
