# C453: guided and bounded full-auto creative execution

The user explicitly requested both approval-guided control and trustworthy full auto. Every orchestrator chat now offers an **Execution mode** selector. Full auto is attached to that exact user request, with a finite local-action allowance (1–128, default 32). It is not enabled by a model, repository content, or a global unrestricted setting.

The existing executor still checks tool availability, scopes, ownership, resource leases, fences and exact invocation fingerprints. Automatic permission covers a fixed list of local creative lifecycle/generation/edit/render actions and saved-image review. Downloads, installation, paid media services, deletion, publication and arbitrary commands are excluded. Coding edits, tests and builds retain their separate exact permissions; denial there cannot fall back to creative authority. Delegated workflows share the original request's allowance only when their canonical user lineage and live execution authority are proven. Read-only helpers gain no mutation capability.

The composer selection applies to new requests. Exact retries reuse the original grant without renewing its lifetime or allowance. The saved-permissions panel lists usage and allows revocation. Revocation stops future automatic effects; it does not undo delivered media or cancel an already-running job. The existing guided approval clock has not been changed. Full auto removes the per-action waits for eligible effects, rather than claiming that all approval timing is now fixed.

## Live result

On the visible source UI, normal root Rocko using **Grok 4.6** received:

> Make a gentle ten-second synth welcome tune and save it in my library. Use local tools; no downloads or paid services.

It completed in **195.687 seconds**, using six model calls and 15 tool calls, with **one automatically authorized generation, zero operator approval clicks and zero follow-up prompts**. The only failed tool call was an unsupported `schema` request to the contract reader; Rocko continued using the actual audio dry-run/examples. No generation was repeated.

Output: `sha256:cf75764ccdb20c14402b12821e7f34ad9e8616d1fd5f9065bc9fa55706ef4297`. The copied evidence file is `artifacts/maintenance/creative-execution-modes-20261004/products/welcome-tune.wav`. Its content hash, 10-second duration, stereo 44.1 kHz PCM format and non-silent samples verify. FFmpeg measured −13.51 LUFS and −1.42 dB true peak; this music-only request had no −16 LUFS requirement. No subjective listening quality is claimed.

The chat's Media link opened the exact artifact. Edge loaded its native audio player and the governed browser clicked Play; a screenshot shows active playback. The UI then revoked the completed request's grant, and the server reports `revoked`, 1/32 attempts used. The media remains intact. This qualifies a small autonomous local-music request, not a complete autonomous narrated-video or weighted-model production.

The root session was explicitly updated to the existing 2.80 routing policy through its supported exact-hash action before this run. No routing policy or model tool catalog changed in C453. The operator selected Full auto and its action budget; these are disclosed user controls, not decisions credited to the model.

## Verification and self-audit

- **109 distinct Python cases pass**: 92 permission/build/workspace cases across the primary run and a corrected stale catalog assertion, 15 concurrency/integration cases, and two served-UI/security cases. These are separate logs, not a claimed single 109-case run.
- **64 UI client/panel cases pass.** A later app mounting correction was checked in the visible browser, not misrepresented as covered by that earlier client run.
- New regressions exercise exact retries, finite budgets, revocation, malformed arguments, local-human-only grants, scope preservation, combined instruction-size limits, real chat/executor integration and concurrent context bookkeeping.
- All six generated API files still match their published bytes. Catalog/routing definition source files remain unchanged since C451. Unchanged line endings are preserved against saved originals. Ruff reports only the pre-existing E731 lambda in the unchanged area.
- The guided UI remains selectable; ordinary requests omit the new execution-policy field. Tests exercise the existing guided pause and unchanged exact workspace/build permissions.

Operator setup corrections are retained in the packet: the new asset was initially absent from the served-module list, the panel object was initially appended instead of its element, and a scratch contract regeneration omitted external schemas. These were corrected before the successful live run; the published manifest is byte-identical to its saved original. An audio-check helper initially expected approval events in a filtered activity view; the corrected check uses the prepared invocation's automatic approval ID and the complete operation export. An initial guarded player click was refused when the screen changed; the later stable click succeeded. None of these failed helper checks reran a generation.

No build, package, installation, activation, download or credential copy was performed. All application changes are **source only**. Continue with the fair four-image SD1.5 generation/review/pick test, then a fresh integrated product. Keep larger creative families, multi-GPU splitting, crash recovery, independent review and skill reuse explicitly open in the creative plan.

Evidence and original/final source index: `artifacts/maintenance/creative-execution-modes-20261004/manifest.json`. One-time edit/record helpers are historical records and must not be rerun.
