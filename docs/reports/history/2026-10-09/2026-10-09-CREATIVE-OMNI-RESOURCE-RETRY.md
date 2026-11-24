# C831: retry a safely deferred Omni request from the UI

The full original CR01-CR10 / 26-row operation remains open. This is an in-scope correction found during MiniCPM audio qualification, not completion of the larger operation.

## Finding and change
The real third MiniCPM diagnostic request was safely deferred before inference (`omni.resource_wait`). The backend already resumes that exact request through a CAS-protected path. The panel instead allocated a fresh operation ID and idempotency key on every generate click, so its advice to retry the exact request was not actionable there.

The mounted panel now retains one bounded checked request and offers **Retry saved request** only for its current durable reserved/resource-wait outcome. It reuses the complete original options, operation ID and idempotency key. Edited inputs disable retry without redrawing the focused field; a fresh check only enables it if the settings match again. The click handler rechecks the condition. Cancel or a terminal outcome removes the retry; a changed new request can start after cancellation. Ordinary reserved/indeterminate work cannot be silently replaced from this panel. No automatic retry loop, model call, permission, resource limit, API contract or historical tool change.

The status correctly says waiting/nothing started instead of Running. This is mounted-panel continuity; no new cross-reload storage or recovery claim.

## Verification and self-audit
- Final 60 UI cases pass in `final-tests-3.txt` (operation feedback, Omni client and creative controls), after the final source/test edit. No Python product code changed.
- Both new final regression cases fail against the saved pre-change source in an isolated scratch tree (`before-tests-final-fixture.txt`).
- Initial new test had an incorrect exact label (Text versus Text *); the corrected test then caught a real stale enabled-button state during typing. Both were corrected. Intermediate failed logs are retained, not counted as passes. An edit script assertion also refused an ambiguous anchor before writing; its following repeated failed test log is retained.
- Unchanged lines preserve exact bytes; the two source/test fingerprints are in `source-proof.json`.
- Identity checks remain server authoritative. The UI does not infer that an unknown call is safe to repeat; only the explicit resource_wait state gets the retry. Cancellation/terminal/stale status behavior is covered by the existing focused suite.

## Live boundary
Before this fix the deferred diagnostic was cancelled using the visible UI, then the exact MiniCPM worker stopped with clean lifecycle/process/resource results. Source and its sole visible browser stopped; no scoped processes or ports10218/10228/10229/18400 remain,3090 is6MiB idle. Evidence is in the still-active full-operation packet and will be sealed with that batch. The first two audio calls completed: a combined prompt only described quality; a simple ASR prompt exactly transcribed the known narration after number spelling normalization. This is an audio-understanding pass, not a MiniCPM speech-output pass or human listening.

A normal source-only restart is loading C830 recipe32 and this UI. Live retry qualification remains pending. No build, install, activation, download of weights, paid creative call or global WSL shutdown. Continue R06-R08, R16, R19, R21 and final R24-R26; do not stop at this slice.

