# C501: Comfy can start through the current source UI

The backend's shared VRAM-reserve field introduced earlier was missing from
the browser client's exact response schema. Check start therefore refused a
valid plan, preventing the Start button from enabling. The client accepts this
one known informational field and validates its finite nonnegative value; CPU
plans cannot claim a nonzero VRAM reserve. Older responses without it still work.
Unknown fields, changed configuration, effects and authority are still refused.

The new regression fails before the fix. All 21 Comfy client tests pass on final
bytes. Predecessor hashes and unchanged line endings verify. No tool-catalog,
approval, resource-admission or native-code change.

Correction to C500's live timing: the first page reloads still used assets cached
at server startup. They do not qualify the edited module live. The source test
app subsequently shut down cleanly and restarted without a build. Both served
modules now match the source bytes exactly. The visible start check enables
Start and the feasible private Comfy instance reaches ready with ten native
video-node schemas and all three verified weight bindings.

Operator setup: an initial 32 GiB RAM claim exceeded the WSL broker's usable
capacity and was correctly refused. Changing its durable configuration requires
a new instance ID; the successful instance uses 24 GiB RAM and 22 GiB on the
3090 with low-VRAM mode and a 2 GiB shared reserve. No worker ran on the refused
configuration. No unrelated runtime or installed app was stopped.

The one-prompt model-built Wan video test is in progress. This receipt closes
the UI contract regression, not weighted-video or autonomous-setup qualification.

Evidence: artifacts/maintenance/creative-comfy-wan5b-20261005/start-manifest.json.
