# Reactor Relay '86: hosted/local browser qualification

Resume point: C1232 calculator and C1234 source-UI closeout. Use the current source UI visibly at port 10268, new isolated state, and a new four-file workspace copy. Preserve the sealed Tetris/calculator/UI packets. No app rebuild, new model download or paid API fallback is required. Codex CLI uses 6.1 Sol; no Astra.

## User-visible product and acceptance, fixed before model implementation

Build a polished offline, turn-based 1980s reactor-console game, Reactor Relay '86. A short training mission should be playable in a few minutes. It needs meaningful win/loss states, clear rules, restart, pause, button and hotkey equivalents, station selection, numeric/range settings, and an editable operator callsign. Let Rocko plan the rules and implementation; the operator supplies acceptance criteria, not game code.

Four files only: index.html, style.css, engine.js and game.js. Prefer a small pure engine module plus the interface/controller so local worker assignments remain concrete and readable at 32K per slot. No external assets, libraries, eval, downloads or unrelated filesystem access.

Acceptance checklist:

1. Fresh launch explains the goal, controls and hotkeys. Start creates a playable state; the displayed settings match the selected mode.
2. Mouse buttons and their documented keyboard equivalents perform the same action once, without double dispatch.
3. Selectors/radio controls, range and numeric inputs affect the intended game setting. Invalid settings produce clear feedback without corrupting the game.
4. Typing callsigns containing hotkey letters/numbers does not advance, pause or reset the game. Native input/selection keyboard behavior remains usable.
5. Pause preserves the turn/state and blocks game progression. Resume continues it. Help and confirmation dialogs handle Escape without accidentally triggering another game action.
6. A short deterministic training path reaches a real win; an unsafe path reaches a real loss. Terminal state blocks further progression and restart works. Ask for a correction if the mission is impossible or trivially broken.
7. Hotkeys are discoverable and keyboard focus stays visible. The game fits desktop/laptop layouts without hiding necessary controls.
8. Rocko uses its actual governed browser tools to open the preview, fill inputs, click and press keys. Save actual observations/action receipts. Operator browser checks alone do not satisfy this new model-operated check.
9. Independently review code and observed behavior before approval. Unsupported reviewer claims are investigated, not accepted automatically. Preserve accepted/blocked history when correcting saved work.

## Weaknesses to address from the previous run

- Cohere approved an incorrect calculator formatter. Use executable behavior checks and counterexamples before treating review as correctness evidence.
- Qwen's polish timed out after edits. Keep assignments small, preserve complete source context and stop repeating a failing approach. Use an authorized distinct backup when justified; never silently redo uncertain writes.
- HTTP400 fallback was tested on final source but the prior live server predated the fix. This fresh server contains the fix. Do not deliberately burn provider calls to force another refusal.
- Prior previews were operated by Codex, not Rocko. Browser-enabled authority and exact loopback-origin navigation must be verified before claiming model browser autonomy. Existing Full auto does not itself authorize arbitrary browser interaction; disclose any exact operator approvals, and do not silently widen it.
- JavaScript tests were operator-run, not a supported workflow runner. Actual model-driven browser checks are the executable acceptance path in this slice; do not invent model test-run receipts.
- Free account labels do not establish balances or practical input-rate budgets. Keep retries finite, honor unavailable routes, and report all-unavailable as blocked rather than choosing a hidden paid route.

## Execution and evidence

Use managed stock-CUDA Qwen27B on the 3090 with two verified 32K slots, reasoning off, bounded CPU/RAM/VRAM admission. Preserve the 3060 desktop and avoid unnecessary reloads. Use working free-hosted routes for complementary assignments and 6.1 Sol for coordination/review. A reviewer must not approve its own authored component; explicitly check backup compatibility.

Let Rocko create a dedicated sub-orchestrator and plan/preview/run its team through normal tools. Grant only the bounded four-file copy writes through the existing user UI, sized for the actual edit regions with margin. Start with one implementation prompt; disclose any later operator assistance. Keep the source UI window open and show the progress. Use the existing browser resource/ownership controls, not arbitrary page JavaScript or an ungoverned browser integration.

Packet: `artifacts/maintenance/hosted-local-reactor-20261017/`. Save source/helper fingerprints, prompts, frozen acceptance, model/provider choices, workflow events, action journals, failures and cleanup. Export isolated state before removal, excluding credentials. Self-review material source changes with targeted tests only. Finish with a working product or a concrete bounded blocker, not repeated speculative retries.
