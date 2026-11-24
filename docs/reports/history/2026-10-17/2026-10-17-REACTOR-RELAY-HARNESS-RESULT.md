# Reactor Relay '86: hosted/local harness and browser result

This bounded exercise is complete. AR built a playable four-file game, the final workflow was accepted, AR itself performed real browser actions, and a separate operator browser pass verified the remaining gameplay cases. It was **not a one-prompt or unattended completion**. This report preserves that distinction rather than treating a reviewer approval as proof of behavior.

Open the offline game: `E:\AgentRocko\artifacts\maintenance\hosted-local-reactor-20261017\final-game\index.html`.

Frozen acceptance: `2026-10-17-REACTOR-RELAY-HARNESS-PLAN.md`.
Evidence: `artifacts/maintenance/hosted-local-reactor-20261017/`.
Receipt: C1235. Qualification used current source, **not a rebuilt or installed distribution**.

## What was made

An eight-turn green CRT reactor console with callsign entry, three difficulties, three stations, numeric and range settings, visible state/history, Start, Execute, pause/resume, Help, restart confirmation, and Space/P/1/2/3 hotkeys. It runs offline without external libraries or assets. It is a training game and input-testing fixture, not a claim of commercial game balance.

The exact final files are:

| File | SHA-256 |
| --- | --- |
| index.html | 84e468f4ba6f758ba808b157d0a92fcd9c72e6abd2c274557194c99091b9aa54 |
| style.css | 79f1aa18f5d7c150f1cd8d280771e0366ed7c1ffc75f22a1865f5be2d25fc37c |
| engine.js | c74c34eaff3ddc075fd62c5a1faba2391f1010f65804bbe84c84c7d2fe263341 |
| game.js | 3f1ac3a720c9a0ae83b56e6127ae174522a7d33b50f7a95a1e8a389efef7ac5b |

All game code was written by AR's models through the bounded workspace grant. The operator did not manually repair the game files. The final export matches the accepted v8 files exactly.

## Team execution and preserved failures

- Qwen3.8-27B Q4_K_M loaded through managed stock CUDA on the 3090 with **two verified 32K slots**, reasoning off. This proves the configured capacity; it does not prove two simultaneous local workers were exercised. The initial Qwen engine and Gemini interface work overlapped across local/hosted routes.
- The engine passed an independent operator-run three-path Node oracle, including input immutability and terminal-state protection. These are not model-run tests.
- Initial Sol reviews found genuine controller defects. Qwen made real edits but did not reliably finish the controller correctly. Several final answer-only rounds requested unavailable tools; those attempts stayed blocked. These failures were not disguised as malformed JSON repairs or insufficient context.
- Gemini's first worker also attempted an overlapping engine save. A stale-hash write was refused. The outer permission covered four files; narrower per-worker file ownership was prompt guidance, not a separately enforced grant.
- The lead automatically attempted to salvage saved work through a Groq repair. Groq made one successful call, then refused the larger request with HTTP 413 and an observed 8K-token/minute account budget. That is not the model's declared context limit. No paid route was silently selected.
- One later Qwen write was refused because the operator had omitted the existing UI permission-continuation selection. The original grant was still active. This was a setup omission, not Qwen's fault; the UI continuation was then used without renewing paths, count or expiry.
- Qwen's bounded controller repairs were stopped after repeated real review findings. It was released normally. Gemini's subsequent repair also ended without a final worker output. Sol then made one localized controller save in v8, with Cohere as the distinct workflow reviewer.
- Final operation: `workflow-e84209243b8c3c8ebfaa86ac424324a8-r0`, accepted. Earlier blocked records remain unchanged. Recorded identities are `gpt-6.1-sol` and `command-a-03-2025`; no Astra was used.

Cohere's final approval used one model call and made no fresh source-read tool calls. It is an approval record, not sufficient independent proof of code or behavior. The operator's independent source inspection, engine oracle and browser counterexamples provide the additional qualification. This does **not** establish that Cohere's earlier review-quality weakness is universally solved.

## What AR actually did in the browser

Three saved, operator-steered browser-only messages followed the implementation/repair messages. Exact action approvals were clicked through the visible AR UI and are separately retained in `browser-approval-*.json`; this was not unrestricted Full auto browser permission.

AR's own governed session really:

1. Opened a blank 1280x800 session and navigated to the configured exact local preview.
2. Inspected the configuration, captured a screenshot, filled callsign `p123` and selected Normal.
3. Pressed Space in the callsign field and observed the configuration remained open.
4. Clicked Start and observed turn 0, heat 35, integrity 100, energy 0.
5. Pressed Execute's Space key and, in the next saved turn, observed **exactly turn 1, heat 49, integrity 100, energy 10**.
6. Read its session journal and explicitly left other cases unclaimed.

Its attempted P press was rejected before execution by the old browser key whitelist. That product limitation was corrected in source and qualified after a normal restart. The model's earlier public-loopback refusal also remained a genuine refusal; no allowlist or ownership check was bypassed.

The visible Windows Edge AR UI was kept open during work, including the side Canvas preview. AR's separate model-owned browser was headless. The operator inspected exported screenshot pixels; the text-only model route is not claimed to have visually reviewed those pixels.

## Additional executable browser qualification

The operator used a **different user-owned Canvas browser** through AR's normal browser API, taking fresh observed references before every action. No arbitrary page JavaScript or model impersonation was used. There are 33 named assertions, including per-turn state checks; these are not 33 independent scenarios or additional model tests.

- Real letter/digit/Space callsign typing stayed in setup; P inside the numeric field did not pause.
- Numeric 99 visibly clamped to 3 without advancing; keyboard End set the cooling slider to 3.
- Focused Execute Space advanced once. Pause, button-based Resume and P-based resume preserved the game turn.
- Help isolated the station key; Escape closed it without opening Pause. Restart cancellation preserved progress; confirmation returned to setup.
- Reverse Tab moved focus to the first confirmation button; its visible focus state is captured. A full accessibility/focus matrix was not run.
- **Win:** cooling station, power 3, cooling 3 for eight turns gave turn 8 / heat 0 / integrity 100 / energy 96 and visible MISSION WON. Further Space did not advance.
- **Loss:** core station, power 3, cooling 0 for two turns gave turn 2 / heat 119 / integrity 85 / energy 68 and visible CORE FAILURE. Further Space did not advance.
- All three station hotkeys selected the expected action without advancing by themselves. Hard mode was selected and its three subsequent state transitions matched its heat multiplier.
- Final journal: zero console entries, zero route blocks, zero connection failures. Common-laptop 1280x800 screenshots were inspected; this is not an all-device layout certification.

Operator setup errors are retained, not hidden: the first session-list probe used the wrong response field; the first script encountered the real P-key rejection; a dialog assertion initially expected a role omitted by the semantic snapshot; the first unsafe-path setup retained cooling=3 across Restart and correctly produced heat=62. Subsequent checks corrected the test setup. The preview helper's initial restrictive style CSP caused three gauge-style errors; allowing local inline styles, while retaining self-only scripts and no network connections, removed those helper-induced errors.

## Product corrections and verification

Eleven production/configuration/test/generated files are enumerated with originals, final snapshots and predecessor receipts in `source-changes.json`.

1. **Codex tool transport:** the installed CLI now receives its supported `--output-schema` for mediated host-tool requests. The finite outer envelope carries JSON-string arguments decoded once by the existing strict reader. Permissions, tool schemas, disabled native facilities and raw-response hashes remain enforced. No Markdown extraction, guessed parameters or silent JSON repair was added. Temporary schema files are bounded, dispatch-unique, portable and cleaned on success/failure/cancellation.
2. **Updater contract:** future Codex candidate qualification requires the advertised schema flag. The installed pinned release passed the no-auth help check. Installed release records and current execution leases were not invalidated.
3. **Browser guidance:** four real API examples cover opening, exact private navigation, snapshots and interactions. Errors name allowed fields and explain the existing private-origin option. Tests still reject unlisted origins, absent confirmation and stale references.
4. **Browser keys:** ordinary ASCII letters/digits and Shift+Tab are now accepted. Arbitrary modifier/system chords and multi-key strings remain rejected. Existing confirmations, exact approvals, resource fences and ownership checks are unchanged.

There were **223 distinct targeted passing cases across the recorded runs**, not one combined 223-case run: 126 native-provider cases, 55 updater compatibility cases and 42 browser/API cases. Earlier overlapping runs are not added again. Existing unrelated UI suites were not rerun. The published API files regenerate; four request schemas remain byte-identical. All unchanged lines in the eleven changed files retain their exact bytes/endings.

Tool-definition/routing files were not edited. The old versioned browser hint still lists its original navigation-key subset; the updated live API example documents the added page keys. That preserves saved catalog text but leaves a discoverability limitation for callers relying only on the older hint. No broad historical catalog matrix was rerun or claimed.

## Efficiency, remaining gaps and next use

The completion required substantial assistance and repair. This is not a new 10/10 autonomy rating. The durable weaknesses are:

- The lead's bounded working rounds require multiple foreground continuations for long sequential browser checks. Exact browser-read/action approvals also add friction. This run did not add blanket browser auto-approval or raise turn limits.
- Qwen was useful for the pure engine but unreliable on this controller's modal/keyboard repair. The run supports narrower worker assignments and finite escalation, not declaring Qwen incapable of all code work.
- A free-route label does not establish practical input-rate budget or current availability. Whole-pool exhaustion, automatic cooldown recovery and every hosted provider were not requalified here.
- Workflow acceptance alone does not guarantee source inspection or behavior verification. Thin approvals still require counterexamples and recorded execution evidence.
- The game's two ranges lack distinct accessible names. They were exercised using their actual fresh snapshot order; this remains game accessibility polish, not a hidden pass for screen-reader usability. The training balance and raw math notation in Help are also modest demo polish limits.
- No learned skill was published or claimed from this exercise. Installed-app delivery and other operating systems remain outside this source qualification.

Saved model observations: 130 Sol calls, 58 local Qwen calls, 34 Gemini calls, one successful Groq call and one Cohere call. Eight additional prepared model calls have no successful observed result. `run-metrics.json` has the measured token/latency totals. Logical prompt tokens include resent context and may include cached input; they are not billed-cost figures or generic tokens-per-second benchmarks.

The next meaningful harness test can reuse this verified game or a small new task, with tighter component assignments and explicit browser acceptance. It should not repeat the failed local controller loop or rerun unchanged broad suites.

## Evidence and cleanup

- `final-game/`: standalone playable files and hashes.
- `browser-artifacts/`: six verified PNGs with product manifests, including model startup capture, win, loss, reverse-Tab focus and Hard-mode controls.
- `operator-browser-observations.json`, `operator-snapshot-audit.json`: exact normal-API observations and corrected heading-based checks.
- `state-export/`: 85 verified streams / 1,993 events, public authority database backups and 802 verified content-addressed blobs. CLI profiles and secret vaults are excluded. Known API account values were scanned and not found.
- `CODEX-PROTOCOL-SELF-AUDIT.md`, `BROWSER-SELF-AUDIT.md`, test logs, prompts, operation observations, `checkpoint-notes.md`, `source-changes.json`, `run-metrics.json`.
- Normal shutdown released all 50 recorded reservations and stopped all 137 recorded processes. Test UI/preview listeners 10268/10269 are closed. Qwen is unloaded; no global WSL shutdown or unrelated workload stop was used.
- The exact task-only ephemeral Linux state, including copied test credentials, was confirmed absent after the stopped runtime ended; the export had completed first. The cleanup guard initially found the volatile folder already gone. Portable account credentials and model files were retained unchanged.
- Deleting the task's Windows browser temporary folder was rejected by automatic approval review with **blocked by policy**, without a detailed reason. It was left in place; the owned browser process is stopped. Its path is `C:\Users\chris\AppData\Local\Temp\ar-hosted-local-reactor-browser-20261017`.

The packet is sealed by `evidence-manifest.json`; C1235 records that manifest's hash. No git commit or app build was performed.
