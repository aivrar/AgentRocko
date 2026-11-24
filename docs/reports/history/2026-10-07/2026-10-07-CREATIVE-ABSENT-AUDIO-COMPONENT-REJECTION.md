# Missing Stable Audio component is a pre-inference rejection: C679

The shadow auditor's SA-C677-01 is confirmed: a healthy loaded AudioLab worker can return valid component state sa=null. C677 then raised a generic conflict before any inference, and the application mislabeled it as 503/unknown private outcome. The new regression reproduces that exact 503 on the saved C677 module.

The smallest fix changes only that known component-absence exception to ValueError with the existing load-required message. The unchanged application rejection path now returns a useful 400, records rejected/omni.private_request_rejected and discards its empty retained-result reservation. The same process/generation stays loaded, with no cancellation reset or inference POST and no artifact. Its actual component still needs to be loaded; no state is promoted or fabricated. Arbitrary conflicts, state/protocol errors and post-dispatch uncertainty retain their existing handling.

Four final targeted cases pass in 6.49 seconds: the new public null-component rejection plus C677's native/Diffusers and public invalid-control regressions. The baseline fails on the expected 503-versus-400 assertion. Ruff passes, unchanged source/test lines are byte-exact, and self-audit confirms only the explicit absence exception changed under the original lock. Tests use an isolated fake HTTP worker, no model weights/GPU. No builds, downloads, installation, activation, policy/catalog or permission changes.

C678's real neural artifact is kept. Its missing final chat report and incomplete saved-work delivery remain separate next work; do not rerun generation to conceal them. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-audio-component-absence-20261007/manifest.json.
