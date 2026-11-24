# Saved automatic-continuation facts: C586

After an actual stop/resume in C582, Rocko wrongly said automatic continuation remained stopped. The status response exposed neither the saved enrollment nor the stop marker. Full and compact production status now include `automatic_continuation: {enrolled, stop_requested}` from the already-authorized production row.

These are saved facts, not a promise that a turn is queued or will execute. Enrollment does not imply that the root/grant has remaining time, tools or permissions. No enrollment, stop, deadline, resource, permission or retry behaviour changes. Reads still require existing owner/user grants. No root IDs or additional private data are exposed.

The new registry-level regression fails on the old source with the missing field. On final source10 related control/summary tests pass; Ruff is clean. The new test checks enrolled, stopped, cleared-stop and legacy-unenrolled records; full/compact reads leave the row and receipts unchanged. At every step the stage snapshot equals the previously saved notice snapshot. The production stage-delivery source itself is unchanged, so existing occurrence/accepted context identity is not widened or rebuilt.

Unchanged source/test lines and endings are exact. No tool catalog, routing policy or public generic request schema changes. Existing UI production validation accepts additional response fields. This is source-tested only: the currently running independent Starlight review uses its already-imported startup source. Restart the isolated source app only after that work is terminal; do not interrupt it to qualify this small response field.

No app build, installation, activation, generation, model load, download or credential copy. Evidence: `artifacts/maintenance/creative-production-continuation-status-20261006/manifest.json`. Next: collect the pending independent project/receipt review, then one source restart to check the status facts; perceptual and broader creative qualification remain open.
