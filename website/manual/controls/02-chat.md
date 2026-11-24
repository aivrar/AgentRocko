# Chat controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/chat/conversation

File: `src/agent_rocko/ui/app.js`

### `renderConversationFoundation` · line 9874

**Buttons**

- Retry conversation

**Headings**

- Opening conversation…
- This retained conversation could not be opened.

**Client calls**

- open


### `mountConversationHandle` · line 9043

**Buttons**

- Refresh
- Stop response
- View work
- Review exact request
- Approve and continue
- Load earlier
- Add setup request
- Dismiss setup request
- Send

**Headings**

- Review saved work
- How modes work
- Exact arguments
- Request identity and permissions

**Accessible names**

- Team workflow
- Exact tool approval review
- Maximum candidates for this request
- Saved candidate IDs to review
- Execution mode
- Automatic action limit
- Allow public web research for this message
- Local preview origins for this message

**Client calls**

- state
- setDraft
- setReviewCandidateDraft
- setQualifySavedCandidateDraft
- setIsolatedBuildDraft
- setExecutionMode
- pendingApproval
- resumeApproved
- approve
- send
- refresh
- loadOlder
- cancel
- subscribe
- watchActivity


### `orchestratorSelector` · line 8550

**Buttons**

- Open agent

**Headings**

- Open by ID

**Accessible names**

- Selected orchestrator
- Agent ID

**Client calls**

- resolveCapsule

## #/chat/canvas

File: `src/agent_rocko/ui/canvas-workspace.js`

### `createCanvasWorkspaceRenderer` · line 1839

## #/chat/canvas browser tools

File: `src/agent_rocko/ui/canvas-browser-tools.js`

### `renderBrowserTools` · line 118

**Buttons**

- button secondary

**Fields**

- Vision model
- Visual question or target
- Image artifact (optional)
- Page element
- Artifact IDs to upload
- Download limit (MiB)
- Script format
- Observation label
- Observation artifact
- HAR artifact
- Recipe name
- Site origin
- Request
- Layout selectors
- Blocked hosts
- Plan kind

**Accessible names**

- Reviewed request URL


### `renderBrowserResearch` · line 37

**Buttons**

- button secondary

**Fields**

- Search query
- Search provider
- Fallback provider
- Research mode
- Search freshness
- Domains (optional)

## #/chat/process

File: `src/agent_rocko/ui/orchestrator-workspaces.js`

### `createProcessRenderer` · line 899

**Buttons**

- Retry refresh
- Next page
- First page

**Headings**

- Jobs

**Accessible names**

- Run to inspect

**Client calls**

- getSelectedCapsuleId
- readExecution
- readOperation
- readExecutionOutput
- readExecutionEvidence
- listOperations

## #/chat/team

File: `src/agent_rocko/ui/orchestrator-workspaces.js`

### `createTeamRenderer` · line 1324

**Buttons**

- Find agent
- Memory
- Previous agents
- Next agents

**Headings**

- Inspect bounded payload

**Accessible names**

- Search team

**Client calls**

- readInbox

## #/chat/context

File: `src/agent_rocko/ui/orchestrator-workspaces.js`

### `createContextRenderer` · line 1480

**Buttons**

- Open message
- Next results
- Close message

**Headings**

- Projects
- Capabilities
- Source verification
- Identity, scope, and routing

**Accessible names**

- Search conversation history

**Client calls**

- invoke
- open
- state
- subscribe

## #/chat/artifacts

File: `src/agent_rocko/ui/orchestrator-workspaces.js`

### `createArtifactsRenderer` · line 1766

**Buttons**

- Open in Media

**Client calls**

- snapshot
- readDetail
- readInbox

## #/chat/evidence

File: `src/agent_rocko/ui/orchestrator-workspaces.js`

### `createEvidenceRenderer` · line 1976

**Buttons**

- Inspect receipt and events
- Inspect provenance

**Headings**

- Archive reference
- Inspect exact bounded payload

**Client calls**

- readOperation
- readDetail
- invoke
- readInbox
- readLogs

## #/chat/manage

File: `src/agent_rocko/ui/orchestrator-workspaces.js`

### `createManageRenderer` · line 2206

**Buttons**

- Review orchestrator API

**Headings**

- Capabilities
- Projects
- Technical details

## #/chat/manage panels

File: `src/agent_rocko/ui/governance-workspaces.js`

### `buildProcessGovernanceControls` · line 663

**Fields**

- Goal ID
- Objective
- Parent goal
- Acceptance check IDs
- Goal
- Next state
- Operation ID
- Attached client IDs
- Typed workloads
- Run ID
- Maximum concurrent workers
- Control
- Steering ID
- Steering instruction
- Observed at (epoch ns)
- Maximum dispatches
- Interval (seconds)
- Schedule ID
- Frequency
- State
- Repeat interval (seconds)
- Reminder
- Reminder state

**Client calls**

- manageOrchestrator


### `buildTeamGovernanceControls` · line 832

**Buttons**

- Read conversation origin
- Refresh models

**Fields**

- Workspace copy
- Source agent
- History point
- Summary checkpoint
- Copy budget
- Starting context
- Capsule ID
- Display name
- Role kind
- Model route
- Objective
- Project IDs
- Capability IDs
- Maximum descendant depth
- May create children
- Share with parent and operator
- Team ID
- Team name
- Member capsule IDs
- Team
- Recipient
- Message ID
- Type
- Message
- Next state

**Headings**

- Conversation origin
- Conversation options

**Client calls**

- conversation
- modelRoutes
- manageOrchestrator


### `buildManageGovernanceControls` · line 1022

**Fields**

- Next state
- Checkpoint ID
- Terminal confirmation
- Trigger
- Summary
- Maximum projected bytes
- Observed at (epoch ns)
- Expected previous policy SHA-256
- Subject capsule
- Grant ID
- Grantee kind
- Grantee ID
- Scope kind
- Scope ID
- Expires at (epoch ns)
- Active grant
- Reason

**Headings**

- Technical details

**Client calls**

- manageOrchestrator


### `buildSelfAwarenessWorkbench` · line 1208

**Buttons**

- Verify donor sources
- Search implementation
- Refresh implementation graph
- Find qualified skills
- Read donor dispositions
- Hash content
- Inspect candidate
- Check readiness
- Review handoff
- Create handoff
- Apply changes and restart
- Check update status

**Fields**

- Implementation query
- Qualified-skill query
- Role ID
- Role authorities
- Donor payload
- Disposition status
- Assessment ID
- Requested capability
- Requirement IDs
- Evidence SHA-256
- Operation ID
- Proposer capsule
- Assessment SHA-256
- Changes JSON
- Approval ID
- Candidate ID
- Review ID
- Verdict
- Evidence IDs
- Recovery checkpoint ID

**Headings**

- Inspect runtime details
- Technical details

**Client calls**

- verifyDonorSources
- refreshImplementation
- searchImplementation
- qualifiedSkills
- donorFeatureDispositions
- selfBuild
- applicationUpdate


### `buildImplementationBrowser` · line 1147

**Buttons**

- Browse files
- Next page

**Fields**

- Code folder

**Headings**

- Browse code

**Client calls**

- implementationInventory
- describeImplementation
