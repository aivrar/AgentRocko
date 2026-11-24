# Work controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/work/active

File: `src/agent_rocko/ui/app.js`

### `renderWorkActive` · line 2463

**Client calls**

- readInventory
- readOperation
- cancelOperation


### `renderWorkActiveSnapshot` · line 2299

**Headings**

- Tasks
- Read details
- Operation summaries

**Accessible names**

- Operation summaries on the loaded page


### `renderOperationDetailPanel` · line 2079

**Buttons**

- Retry exact read
- Review cancel
- Cancel reviewed operation

**Headings**

- Selected operation detail
- Owner-checked cancellation
- Canonical lifecycle
- Normalized jobs
- First bounded event page

## #/work/orchestrators

File: `src/agent_rocko/ui/app.js`

### `renderWorkOrchestrators` · line 2741

**Headings**

- Bounded orchestration ownership
- Loaded ownership hierarchy

**Accessible names**

- Loaded master and sub-orchestrator ownership hierarchy

## #/work/workers

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `workersRenderer` · line 259

**Client calls**

- readSupplemental

## #/work/schedules

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `schedulesRenderer` · line 296

**Buttons**

- Open owner process

**Client calls**

- invoke

## #/work/inbox

File: `src/agent_rocko/ui/app.js`

### `renderWorkInbox` · line 3025

**Client calls**

- readInbox


### `renderWorkInboxSnapshot` · line 2870

**Buttons**

- Return to newest
- Read older messages

**Headings**

- Selected orchestrator messages

**Accessible names**

- Chronological messages on this mailbox page

## #/work/history

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `historyRenderer` · line 330

**Accessible names**

- History query

**Client calls**

- panel
- reportError
- invoke
