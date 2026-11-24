# C1124: keep the latest answer visible across rapid chat updates

The expense task's final answer was saved but the screenshot stayed on the
earlier queued-work message. A deterministic regression reproduces one cause:
delivery and activity settlement render before the browser's next animation
frame. The second render measures the enlarged transcript at the old scroll
position and overwrites the pending instruction to follow the latest answer.

The correction retains pending follow intent until scrolling settles. It changes
only UI scroll behavior in `app.js`; no model instructions, catalog, permissions,
requests, workflow state or history are changed. Readers above the bottom retain
their position. Existing earlier-history adjustment and unmount guards remain.

Before: three targeted controls pass, the rapid-settlement regression fails
(`60 !== 660`). After: all **11** targeted UI cases pass, including the new four
cases plus mounted approval and background-activity coverage. Source was final
before that run and unchanged afterward. No unrelated suite was rerun.

The first reload served cached old assets, verified by byte hash; its screenshot
is not changed-source qualification. A normal source-only restart served exactly
the tested new JavaScript. The saved final answer was reopened and visually
inspected in one visible Edge window. That proves rendering on the new bytes,
not a new live delivery race. The deterministic regression covers the race.
The initial inspection captured a loading screen; the next capture waited for
the saved answer. Both are retained.

One helper failed to print Node's Unicode result marker to the Windows console
after already saving the complete red test log and return code. The result was
read and verified; no test rerun was needed for that wrapper output error.

The UI-only restart loaded no model and sent no chat prompt. Normal UI shutdown
and browser stop completed; owned process/resource checks are clean. Line endings
are preserved. No build, installed/native qualification or broad scroll-behavior
claim is made.

Evidence: `artifacts/maintenance/harness-transcript-follow-20261014/manifest.json`.
