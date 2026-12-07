# User's standing working preference

During an authorized active operation, the main coding assistant must continue until either:

1. The user explicitly asks it to stop or pause.
2. The entire task at hand is finished.

User questions, status requests, FYIs, audits, corrections and steering messages do not cancel or pause the active operation, even when the user does not repeat "keep working." Answer them concisely, then continue the work. Completing a repair, test, checkpoint or bounded subtask does not finish a larger active operation. Preserve the parent objective across restarts and context compaction.

Keep completion claims honest and scoped. Respect the user's existing instruction to avoid unnecessary complexity, repeated unchanged failures and excessive testing. These preferences do not expand authorization or override higher-priority requirements.

# Large rebuilds and migrations

Never start a large, image, or rootfs rebuild without explicit user permission first. Agent Rocko is developed so `src` files can be edited and deployed cleanly via small source transactions, and full rebuilds should be rare or never. This approval rule targets large or heavy image and rootfs rebuilds, whereas small self-contained binary updates (such as the ~1.6 MiB `AgentRocko.exe` stopped-guardian swap) and `src` transactions are exceptions. If a large rebuild ever appears necessary, explain what would be rebuilt, why, expected size/time, and the recovery path, and wait for the user's explicit approval before starting. Finish an already-running authorized operation unless the user asks to stop it; continue independent source work and bounded tests. This does not authorize deleting user data or skipping qualification and recovery safeguards.

# Storage placement

The user prohibits using C: for this project's large working data. Keep model downloads, caches, build staging, exported images and experimental runtime data under this portable installation on E: (or the installation's own drive when relocated). Explicitly set task-specific TEMP/TMP, cache and build-output paths before running tools that could otherwise download large files to the Windows user profile. Do not globally change Windows settings, the page file or other applications' caches. Do not copy large files to C: to improve performance. Keep external auditors informed of this restriction.

Before removing a duplicate, verify its retained copy and record the old-to-new path. Preserve active migration/recovery archives until their owning transaction accepts the replacement. Do not broadly delete Temp, unregister other applications' distros or treat persistent runtime volumes as disposable caches.

# Future portable release

The user asks that current implementation choices anticipate the eventual shared release and lean image split. Keep optional components optional; derive storage and service paths from each installation; keep model weights outside base builds; prefer compatible shared dependencies and small source transactions over repeated full-image rebuilds. Preserve install, update, cleanup and recovery boundaries so runtimes can move to their own volume later without mixing user data into disposable caches. Record tradeoffs and remaining delivery limits. This is a design constraint on active work, not authorization to start another large migration or broaden the current task.
