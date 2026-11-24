# Chat Canvas and remaining audit work

Status: this bounded UI/caller-binding repair pass is installed and verified.
The broader qualification work below remains unfinished. This follows the orchestration smoke in
`docs/reports/harness/2026-09-04-ORCHESTRATION-SMOKE-REPAIRS.md`; it does not replace that evidence.

## Requested behavior

- Optional resizable Canvas beside chat; full-width chat when closed.
- Focused preview and browser controls, with the full Canvas still available.
- Current content, honest retained feedback, readable narrow-window layouts.
- Continue addressing the audit concerns, including CLI caller isolation and
  manual/conversational parity, archive coverage, creative qualification and
  measured resource efficiency. Qualify each independently; no blanket claim.

## Initial findings

Canvas already has an AR-owned browser session API, semantic page controls and
artifact screenshots. Its full editor exposes too much detail for a sidebar.
Canvas change checks are currently manual. Browser cleanup failures currently
lose their visible state, and a failed navigation can erase its error on close.
These need correction alongside the companion layout.

## Implemented source

- Chat now has an optional Canvas button, a focused right pane, pointer and
  keyboard resizing, Close/Escape/focus return, and a Full workspace link.
  The last chosen width is retained locally. Chat remains full width until
  opened. Below 850 pixels of actual workspace width Canvas uses a dedicated
  view; it does not squeeze chat below 480 pixels or Canvas below 340 pixels.
- The focused view previews canonical notes and saved media/text outputs,
  provides manual page/note creation, and retains the selected item across
  full-workspace navigation using the existing exact workspace handle.
- Visible Canvas changes use the existing product-state refresh cycle, bounded
  coalesced revision checks and failure backoff. No new timer or poller. Closed
  and suspended views release their document/browser/media resources. Form
  drafts survive preview completion. Saving a new item selects its preview.
- Removed the 1480-pixel outer workspace cap. Chat height follows desktop
  resizing down to 640 pixels; the full Canvas also uses available height.
  The user's later screenshot clarified the inner message column too: removed
  its centered 980-pixel cap and 780-pixel bubble cap. Replies fill the available
  area, user messages stay right aligned, and message text is 14 pixels.
  Idle Stop response is hidden.
- Browser controls have concise labels, inline activity, collapsed page/session
  details, and automatic screenshots after navigation and confirmed actions.
  Navigation errors survive cleanup; failed close retains the exact session
  for retry; a session opened after view disposal is explicitly closed.
- Browser readiness is checked before Open browser; an unavailable runtime
  stays disabled with its observed reason and a Browser setup link to the
  exact optional component. No browser binary or Python graph was installed.
- Native CLI dispatches now clone only their execution configuration and bind
  AR_MCP_CALLER_ID to the exact capsule, including default and explicit routes.
  Codex receives the identity explicitly in its MCP configuration. Shared
  adapter state is not mutated. This is a caller-binding repair, not proof of
  CLI mutation parity, OS sandbox isolation, or live private-history parity.

## Verification so far

- 150 Python checks passed across native CLI, route execution, orchestrator
  fabric, protocol stdio, browser control, Canvas application services and
  served UI. 44 UI module checks passed. Do not add overlapping earlier counts.
- Isolated DOM/API fixtures pass late-open cleanup, retained navigation
  failure, failed-close retry, and newly saved selection. These fixtures did
  not start a product browser; distinguish them from live browser qualification.
- Native layout checks passed 390, 760, 850, 1100, 1441, 1920 and 2560 pixels.
  Main content exceeds the old width cap at large sizes. At 1441 pixels the
  Canvas height grows from 463 to 723 pixels as window height grows from 740
  to 1000. Real pointer/keyboard resizing and chat draft retention passed.
- A first add-item automation attempt used a label locator that did not match
  the select (its accessible role/name was correct); the driver now uses the
  combobox role. It then exposed a real post-save selection bug, corrected
  above. The complete native saved-note replay passed: external revision shown
  automatically in 9.673 seconds through the existing refresh cycle, exact
  content in full Canvas, chat draft retained, zero page errors, and QA note
  removed. `artifacts/qa/chat-canvas-20260904/native-canvas-results.json`.
- Native browser setup flow passed: URL creation, disabled Open browser with
  unavailable reason, exact tools.browser-control selection in Models, and
  Escape/focus return. Its initial driver passed null to a fixture requiring an
  object; the isolated installed-module replay subsequently passed all four
  cases. `native-browser-results.json` and `canvas-installed-dom-results.json`.
- The Windows computer-use helper failed twice with "native pipe is
  unavailable". No outer-window input was issued. The responsive measurements
  above used actual AR WebView2 viewport sizes, not OS-level window drags.

## Browser and broader boundary

The actual native browser API reports unavailable. Direct CPython 3.14.7
inspection finds neither Playwright nor Camoufox installed. The component
`tools.browser-control` and shared graph `python.browser-control` both remain
`pending_ar_qualification`, with no exact qualified target/payload. A cosmetic
UI change or development-host browser must not be reported as product browser
installation. Its qualified optional package lifecycle remains required.

The creative lock/engine qualification, full archive coverage and outside-
compaction recall, CLI mutation/resume parity, private-child live isolation,
background parent wakeup/revision loops and adaptive resource qualification
from the previous report remain separate unfinished work.

## Final native checkpoint

Normal launch PID 27680 at 2026-09-05 03:52:56 UTC (September 4 locally), the
existing OpenRouter GPT-4.1 / Gemini reviewer qualification profile. All seven
changed source/runtime files match installed hashes under direct CPython
3.14.7 (`installed-source.json`). The final 390–2560-pixel native replay passed
after the inner message-width correction, including exact draft/selection
retention, no page errors, full-workspace handoff and cleanup. Its update arrived
in 0.905 seconds; the earlier 9.673-second result demonstrates dependence on
the existing shared refresh cycle, not a promised subsecond update interval.

At a 1920-pixel viewport, the closed-Canvas message row is 1520 pixels wide and
the assistant reply is 1480 pixels wide. `final-wide-chat.json` and the visually
inspected `final-wide-chat.png` show the centered strip is gone. The temporary
QA draft is cleared and all QA notes/URLs removed; the original Qualified VME
audio node remains. Broker leases, processes and activities are all zero.
The user is actively inspecting/resizing the app, so preserve their current
Canvas open/closed choice. `final-state.json` records the last observed state.
No UI automation script remains running. The final served-UI 42 and focused
Node 6 reruns passed; these overlap the 150 Python / 44 Node totals above.

No local model execution, donor writes, portable promotion or assistant
sub-agents. Preserve existing user state and the pre-existing dirty tree.
