# C1083: visible workspace cleanup qualification

The C1081 cleanup warning and ordinary removal path work in the source app's real UI. One visible Edge window used AR's BrowserControlRuntime. This was operator-driven UI qualification, not model autonomy or installed/native delivery.

Two fresh disposable copies each received one actual harmless offline Python command through the normal workspace service. Their owners were archived and released through the existing public actions. No earlier copy was removed, no model was loaded or called, and no distro build occurred.

## Observed result

- Operations > Govern > AR source checkpoints > Experiments displayed the correct copy and its one retained test record in the cleanup review.
- Declining confirmation preserved that copy and its exact history.
- Explicitly confirming removed the selected copy and its history. The second copy's history remained byte-equivalent as a public result until a separate explicit cleanup of that disposable copy.
- Both test copies were then removed. The preceding 37-experiment directory was restored exactly, and the saved checkpoint and original source fixture stayed intact.
- The UI reported `Experiment copy removed. Saved checkpoint preserved.` The two saved screenshots were visually inspected: the review is readable without overlapping controls, and the removed copy disappears while the control copy remains.

AR's browser runtime normally dismisses native JavaScript confirmation dialogs. This test used a test-only factory with a one-shot operator confirmation for the exact displayed cleanup message; every other dialog was dismissed. It does not prove that a model can accept native confirmation dialogs using current browser tools. The first factory attempt called a nonexistent public listener-removal method and failed before navigation; its log is retained. The corrected helper uses the test emitter. The failed process exited with no owned Playwright Edge process remaining before retry.

## Separate observation and recovery limit

The Govern self-awareness scan timed out while these controls remained usable. The screenshot labels this section unavailable. The cause was not diagnosed in this cleanup check, and increasing its timeout or rerunning it is not a fix claim.

This UI run used the C1081 cleanup implementation, before the next final-directory recovery correction. Shadow C143 identified that separate receipt-unlink/rmdir failure case; the happy-path UI result does not close it. Its targeted source fix and fault-injection evidence follow separately.

## Cleanup and evidence

Normal UI shutdown completed; AR's browser reports zero remaining workers/resources. The source listener is closed, no matching app/model process remains, the isolated resource broker has zero active counts, and its resource configuration fingerprint is unchanged. No global WSL shutdown or Omni modification occurred. Two archived fixture owners and the small immutable checkpoint remain as evidence; no disposable copy/test-history storage remains.

Packet: `artifacts/maintenance/harness-workspace-cleanup-ui-20261013/`. Key files: `setup.json`, `qualification.json`, `operator-ui-final/review-declined.png`, `operator-ui-final/removed.png`, operator dialog/command journals, `linux-cleanup.json` and the C1083 manifest. Test-only source startup composition is explicitly recorded in the launch sheet; this was not an immutable installed-image startup test.
