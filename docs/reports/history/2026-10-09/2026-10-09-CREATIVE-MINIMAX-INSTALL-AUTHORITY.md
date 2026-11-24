# MiniMax managed installation authority: C836

C835 fixed path resolution but its legacy-shaped fixture still included the donor completion sentinel. The actual pack's verified publication has no .install_complete file, so the live UI load was refused before starting a worker. This exposed a second integration gap, not a model failure or a failed installation.

Host status/load, native catalog readiness and the private native runtime now share minimax_content_ready. Legacy installations require the sentinel and five required native files. Managed installations use the bounded exact MiniMax publication manifest, unique required-file records, current file existence and exact recorded sizes. Wrong component, malformed/missing publication, missing files, duplicate required entries and size mismatches refuse. No fake marker, model copy, hash bypass or native model call was used to resolve installation readiness. Install-time content verification remains authoritative; these quick readiness checks do not detect same-size content tampering and do not claim to replace it.

18 final affected supervisor/readiness cases pass; Ruff clean. An actual Linux no-weight comparison on the newly installed managed pack confirms C835 status false and corrected status true, using the same model directory without creating any marker. Native startup/generation remain pending. Existing stable GPU selection, exact cancellation, failed cleanup ownership and legacy load cases continue passing. No old catalog, routing, authorization or dependency changes. Unchanged source lines retain exact bytes.

Self-review: the same function is used in all three checks, avoiding a host-only workaround. The manifest reader is bounded and refuses symlink manifest files using the existing bounded JSON reader. No large model hashes are repeated merely to display status. Required indexes remain interpreted by the native loader; universal model integrity/quality is not claimed. C835 UI action653 was refused before worker creation; screenshot654 records the failure. Source/browser18 shut down cleanly at655/656. Next normal restart and real weighted UI load.

Full26-row creative operation remains open. Evidence: artifacts/maintenance/creative-minimax-install-authority-20261009/manifest.json.

