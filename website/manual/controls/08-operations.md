# Operations controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/operations/overview

File: `src/agent_rocko/ui/app.js`

### `renderOperationsOverview` · line 1152

**Headings**

- Current Agent Rocko state
- Inspect without creating a second command plane
- Donor depth, AR authority

## #/operations/observe

File: `src/agent_rocko/ui/app.js`

### `renderOperationsObserve` · line 1553

**Client calls**

- readSupplemental
- readHostResources


### `renderOperationsObserveSnapshot` · line 1509

**Headings**

- Operational inventory


### `renderWorkerObserveCard` · line 1277


### `renderComponentsObserveCard` · line 1320


### `renderRoutesObserveCard` · line 1358


### `renderBrokerObserveCard` · line 1395


### `renderHostObserveCard` · line 1455

## #/operations/evaluate

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `evaluateRenderer` · line 418

**Client calls**

- updates
- invoke
- readLogs

## #/operations/training

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `trainingRenderer` · line 458

**Buttons**

- Open model components

**Client calls**

- firstRun
- state

## #/operations/respond

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `respondRenderer` · line 491

**Buttons**

- Open investigation

**Client calls**

- readHostResources
- readSupplemental
- readLogs

## #/operations/govern

File: `src/agent_rocko/ui/work-operations-workspaces.js`

### `governRenderer` · line 528

**Buttons**

- Open API routes
- Open settings

**Client calls**

- selfModel
- discover

## #/operations/investigate

File: `src/agent_rocko/ui/app.js`

### `renderOperationsInvestigate` · line 1913

**Client calls**

- readLogs


### `renderOperationsLogsSnapshot` · line 1710

**Buttons**

- Clear view
- Read diagnostic detail

**Headings**

- Activity log
- Read details
- Event details

**Accessible names**

- Newest sanitized log metadata records

**Client calls**

- invoke


### `renderLogCorrelation` · line 1695
