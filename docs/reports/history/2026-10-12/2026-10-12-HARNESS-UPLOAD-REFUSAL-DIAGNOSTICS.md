# C1040: honest bounded upload refusals

The upload guard now distinguishes a bounded scan/ancestry limit from an unavailable, disabled, inert or modal-blocked target. It still refuses all these cases before assigning files. The finite reason is reported without echoing page text; an unknown result becomes target_unavailable.

No scan cap, permission, key uniqueness check, Chromium identity bracket, deadline or upload limit changed. Hidden legitimate file inputs still work. Non-Chromium implicit modality remains unqualified; this change does not fix or claim that broader boundary.

A real Edge regression first issues a valid file-input key, then inserts12,000 elements before that input. Before the fix, the refusal incorrectly says inert/disabled/outside-modal. Afterward it reports scan_limit, with zero files and zero input/change events. The29 final targeted upload/form/modal cases pass, including legal hidden/slotted inputs and stale-modal refusal; F lint and unchanged-line checks pass. No unrelated suite, model run, build or installation was needed.

This closes the source diagnostic in C113, SA-BROWSER-UPLOAD-BOUNDED-SCAN-REASON-01, at the Windows Chromium fixture scope. Exact preimages, before/final logs, source diff and final hashes are in `artifacts/maintenance/harness-upload-diagnostics-20261012/checkpoint-C1040/manifest.json`. The R13 live run finished and its C1039 packet was sealed before these production edits.
