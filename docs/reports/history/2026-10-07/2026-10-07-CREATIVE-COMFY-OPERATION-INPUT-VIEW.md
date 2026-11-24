# Comfy producing-operation inputs in Media Lineage (C742)

Media Lineage can now show the library inputs from the saved Comfy operation recorded on an artifact. It uses the existing authorized status read with refresh=false, so it does not contact/start a worker or load a model. The manifest's operation and job must match, and the exact output must appear in the final receipt with matching hash, size and media type. Identical bytes reused by a later operation keep the first recorded producer; the view does not merge unrelated provenance.

The heading is explicitly "Inputs of producing operation", separate from direct manifest parents. No artifact or parent list is rewritten, and no graph ancestry is inferred. Bindings are bounded to the existing4096-node limit and displayed20 per page. Clicking an input uses the ordinary artifact detail read and Back navigation. Older receipts without input evidence say it is unrecorded; an explicit empty list means no library bindings. Missing, inaccessible or inconsistent operation evidence leaves accessible manifest parents and details intact.

Seven new behavioral UI cases cover exact output membership, first-producer selection, access denial/cancellation, malformed/duplicate/oversized bindings, paging/input/Back navigation, graceful error display and late results after suspension. Together with25 existing Comfy-client/player cases,32 UI tests pass. The existing whole served-module dependency graph test passes after registering the new module. All unchanged source line bytes remain exact. No tools, catalog, API schema, permissions or backend execution behavior changed.

This is source-tested, not yet a live browser pass. Next is the saved C738 output in the actual visible Lineage screen, with its producing operation stopped; follow its exact input and return. No image regeneration, GPU model, download, app build or installation is required.

Evidence: artifacts/maintenance/creative-comfy-operation-inputs-20261007/manifest.json.

