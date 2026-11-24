# FluidSynth and installed-pack repair: C768

R09 now has a live end-to-end path: the visible Soundtrack Composer planned and generated a 12-second acoustic-folk composition through actual FluidSynth, saved it to Media and played to the end. No GPU/model was loaded. The plan states FluidSynth, 44.1 kHz, C major, tempo100 and seed76801. The completed operation took about4.42 seconds. This checks this recipe/backend and does not claim every one of the15 symbolic recipes or autonomous composition.

Product: sha256:6db51af72f72b20d79bd69b6be4f4909cca76a5f0a381d1d3ddef8cab1093795. Operation: vme-audio-operation-479b08b9-67dc-49ba-80b0-b47f3263881a. Exact copy: products/acoustic-folk.wav. It is stereo PCM16,44.1kHz,12seconds,2,116,844bytes. No integer clipping; peak0.0535 and RMS0.008423 are low. Listening/loudness suitability remains R19, not a quality pass. The actual unmuted browser player ended at12seconds with no error.

## Setup failure and source fix

The installed native FluidSynth binary, shared mido module and original SoundFont already existed. This isolated source-test state had copied installed metadata but no matching SoundFont pack view. Check composition and Verify files correctly refused it. This is a test-state projection issue, not evidence that the original install lacks the pack.

The installed-pack UI offered verification and enable/disable/removal but no repair. It now exposes the existing reviewed repair path. Review repair chooses only that installed/disabled pack, ignores unrelated bulk selections and refuses absent/native selections. Existing expensive-package acknowledgement, exact-license acceptance, acquisition and fresh install confirmation remain. Selection changes discard the review; source APIs/permissions/dependencies/catalogs are unchanged.

The visible UI performed review, license acceptance, acquisition, fresh confirmation, repair and Verify files. Verification reports3files with shared-hardlink storage. The repair reused existing product lifecycle mechanisms; no zero-network-byte claim is made for acquisition. No application package build, install, activation or shared-Python pip change occurred; the optional content pack was repaired in isolated test state. A screenshot confirms the repair controls are visible and usable.

## Verification and self-review

24 targeted final UI/client tests pass, including2 new repair cases that fail before the action exists. They verify exact scope, no acquire/install without renewed approvals, unaffected unrelated components, and selection invalidation. Unchanged lines keep their exact bytes in both files. The source-only app was shut down through the UI and restarted normally to test final app.js; both launch identities are retained. One unrelated supplemental read-only API helper still held its prior UI session after restart and received401; a fresh normal first-party session read the completed operation successfully. This was helper session reuse, not product generation failure.

Auditor181148 and the complete linked C766/C767 report were read and archived with exact hashes. Its121 independent isolated checks found no additional blocker; they are not added to our24tests. Prior C766/C767 source-only claims remain distinct; this FluidSynth run does not qualify their new guard or cards.

Browser closed cleanly with zero remaining workers/resources. The source app remains running at10218 for the next engine/resource tests; no source-shutdown claim is made for that retained process. No new credentials, GPU LLM or paid media service. The full26-row queue remains open.

Evidence: artifacts/maintenance/creative-fluidsynth-and-runtime-check-20261008/manifest.json.

