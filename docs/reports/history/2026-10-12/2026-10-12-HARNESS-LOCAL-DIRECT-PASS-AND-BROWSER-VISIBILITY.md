# C1004: useful direct local work and hidden browser controls

The corrected fresh local chat completed the cache comparison from one ordinary
UI prompt, with no follow-up, file path, tool-name or answer hints. Dense Qwen 27B
used the host copy ID, listed its files, read both complete files and correctly
explained both planted false claims. Only read/schema tools ran. The exact source
and note hashes match the frozen fixture. The final visible answer was inspected.

Measured: six local calls, seven tools, 63,459 prompt tokens plus 1,030 completion
tokens, 116.990s summed provider latency, 130.326s accepted-request-to-answer.
Three initial app-inventory reads were unnecessary. This is bounded direct local
usefulness, not fast performance or broad autonomous orchestration. A fresh owner
was used on C1002 with the same fixture/model/context; it is not a controlled
latency A/B. C1003's extra fresh missing-copy refusal remains test-only.

Operator setup mistakes are retained. An initial owner creation was correctly
refused before its local route became ready, then its exact request succeeded.
A checkbox action and later agent-select action timed out before task Send; their
browser sessions closed cleanly. Open by ID succeeded. The task was sent once.
The model stayed warm for the next task; final app cleanup is not yet claimed.

The background steering trial reached a local worker but its UI control failed
before a steering request was sent. That workflow later completed with no steer.
It cannot count as a steering pass. The failure led to a real browser defect:
closed details and content-visibility:hidden descendants can have positive layout
rectangles. AR's semantic snapshot advertised such hidden controls, creating
ambiguous targets and waits on controls that the user could not see.

Source fix: honor the browser's checkVisibility() when available before the
existing style/rectangle tests. There is no click retry, hidden-control force,
permission expansion or text-to-action conversion. Older browsers without that
API retain the prior fallback; the demonstrated correction is on installed Edge.
Two real headless Edge cases failed before the change, then passed together with
the relevant browser suites: 25 final tests. They cover closed/open/closed panels,
exact visible-input interaction, nested details and skipped content. No browser
download or app build. Unchanged line endings are preserved.

C90's whole report, supplement and reply were read and exact-hash acknowledged;
the incoming letter is archived. It found no concrete C1002/C1003 defect and
confirmed the narrow diagnostic boundary. Its scope does not independently
qualify this live local result. Literal text shaped like tool calls remains a
quality risk for later bounded diagnosis; it is never executed as a real call.

Evidence: s6c-export preserves 4,257 old events and adds 83 events/21 blobs with
valid hashes and no missing references. Some new events are later steering-task
setup; they are not terminal qualification. See s6c-qualification.json for exact
per-run claims and browser-visibility/ for originals and the small diff.

Next: one justified UI steering retry after the reproduced snapshot correction,
then measured efficiency work and remaining role/skill qualification. No general
10/10 or GitHub popularity claim follows from these bounded results.
