# Operations

> This chapter describes Operations in the development build as of 2026-10-30, read from the source. Nothing was run. The packaged Tester copy differs in places (chapter 15 lists the differences), and the app is under construction, so labels can change. Source details appear under each page.

> **In plain words.** Operations is the health and safety area. Check Overview and Health when things feel slow, Incidents when something fails, and Rules & approvals to see what is allowed.

Operations is the health of this copy. The eyebrow is "OPERATIONS CENTER" and the description under it is "Check system health, compare results and investigate problems." Home → System status opens Overview. Chat's Checks tab is one agent. Work's History is the portfolio search. This section is service state, workers, incidents, governance, and the activity log.

The tabs are Overview, Health, Compare, Training, Incidents, Rules & approvals, and Investigate. The route ids are unchanged (`observe`, `evaluate`, `respond`, `govern`), and so are the headings in this chapter, so links keep working. Each tab's own page title is given under its heading.

The Training page in this copy reports component availability and cost hints; it does not start training runs.

Use [Overview](#overview) for a summary, [Observe](#observe) (the Health tab) for workers and resources, [Evaluate](#evaluate) (Compare) for saved checks, [Training](#training) for training-related offers, [Respond](#respond) (Incidents) for a problem picture, [Govern](#govern) (Rules & approvals) for tools, permissions and changes, and [Investigate](#investigate) for the activity log.

## Overview

> **In plain words.** A quick health summary: the service, running work, anything needing attention. **Use it to:** check that all is well and jump to the right detail page. **Next:** Health for numbers, Incidents if something is wrong.

Route: `#/operations/overview`
Section: System / Operations
Renderer: `app.js` · `renderOperationsOverview`
Opened from: Home → System status; the sidebar

### What this page is for

A short live summary: service, operations, attention, and collector freshness. It leads to the more exact tabs. The navigation title is "System overview". Its description says to check health, active work and recent problems, and to open a focused status page for details or recovery actions.

### What you see

Two panels, then a closed disclosure. "Current Agent Rocko state" (kicker "CURRENT ACTIVITY") says "A current summary of your app and its work. Open the detailed views below to investigate anything that needs attention." It lists Overall health, Live data, Job status, "Jobs running or needing attention on this page", and File library status. The page is still a read of one snapshot: counts describe the current page.

Beside it (kicker "JOB STATUS"): "Find the right details". Its line says "Follow jobs, check resources or investigate a problem. Counts describe the current page; logs hide sensitive values." It lists Operations on this page, Files on this page, and Agents listed, and holds the four buttons below.

The last item is a closed **Technical background** disclosure. It lists Refresh transport, Independent watermarks, and Cross-provider atomic, and then (kicker "FILE ACCESS") "How these views connect": "These views combine reports from Agent Rocko services. Each service reports its own status and revision; a single snapshot does not mean every service updated at the same instant."

### Controls

| Control | What it changes |
| --- | --- |
| Open Job Center | `#/work/active` |
| Open Inbox | `#/work/inbox` |
| Observe workers & resources | `#/operations/observe` |
| Inspect structured logs | `#/operations/investigate` |

This page does not cancel, install, or recover. Those stay on the pages the buttons open.

### What happens next

Observe for workers and leases. Investigate for the activity log. Respond for the incident picture.

### Requires

Product state. The page is one of the readers of `uiState.productState`. The health words and the stale-snapshot lines are in chapter 01.

### Source read

- `app.js` · `renderOperationsOverview`

## Observe

> **In plain words.** Health and resources (the tab is called Health). **Use it to:** check CPU, memory, GPUs, queues and model connections. **Next:** Incidents if something looks wrong.

Route: `#/operations/observe`
Section: System / Operations
Renderer: `app.js` · `renderOperationsObserve`
Opened from: the Observe tab

### What this page is for

Workers, optional components, routes, broker leases, and host counters. Listener addresses for private workers stay off this page and off Work → Workers. The fields on each card are the ones in the table below. The tab is labelled Health and its page title is "Health and resources". Its description says to check CPU, memory, GPUs, queues and model connections, and that this view reads status and does not load or test models.

### What you see

Kicker "LIVE UPDATES". Heading "Operational inventory". The line under it is "Check running jobs, loaded models and system resources. Status refreshes while this workspace is open." The header lists Workspace state, Last completed read ("not yet" until one finishes), and "More results: Use each section’s page controls". Each card has a status chip. A failed read with nothing retained says "unavailable". A failed read that still has a previous page says "refresh failed / last validated retained". A suspended read says "suspended / last validated retained". A failed read also shows the client error. A card that has nothing to show draws the shared loading line while the read runs, and otherwise the error with a **Try again** style notice and the fallback copy in the table. The five cards, in order (each has a kicker, shown in brackets):

| Card | Loading, failure and empty lines |
| --- | --- |
| Workers & engines [PRIVATE WORKERS] | "Background workers managed by Rocko. Some engines do not report every model or resource detail." Loading: "Loading background workers…". Failure: "Could not read background workers. Use Refresh to try again." An empty page says "No private workers on this page." |
| Installed and available engines [OPTIONAL COMPONENTS] | "Check package and service status here. Manage installations and updates in Models > Install." Loading: "Loading installed software…". Failure: "Could not read installed software. Use Refresh to try again." An empty page says "No optional components on this page." |
| Worker and reviewer connections [MODEL ROUTES] | "See each connection’s provider, model, privacy and type. Viewing this list does not test or load a model." Loading: "Loading model connections…". Failure: "Could not read model connections. Use Refresh to try again." An empty page says "No worker or reviewer connections are listed on this page." |
| Resource use [SYSTEM RESOURCES] | "See active work, reserved capacity, and resources awaiting cleanup." Loading: "Loading memory and GPU reservations…". Failure: "Could not read memory and GPU reservations. Use Refresh to try again." An empty page says "No Agent Rocko resource reservations are listed on this page." |
| Host resources [HOST OBSERVATION] | "CPU, memory, processes, disk, and network activity. GPU memory appears when available; an unknown reading does not mean zero use." Loading: "Loading this computer's resources…". Failure: "Could not read this computer's resources. Use Refresh to try again." An explicit unavailable host says "Host observer unavailable" / "The source explicitly reported unavailable state and unknown freshness." No device rows says "Live GPU/VRAM observation unavailable" / "No qualified device rows were supplied. This page does not infer GPU count, total VRAM, utilization, temperature, power, or driver state." |

A loaded supplemental card lists source state, freshness, completeness, rows on this page, omitted on this page, whether another page exists, and the safe provider error. Each provider read asks for 25 rows, and the cards have no next-page button (the "Additional page" row says whether more exist). Worker rows show the worker id, state, component, capability, operation, generation, warm policy, whether cleanup is verified, and the updated time. Component rows show kind, installed yes or no, update available yes or no, and the shared dependency group count. Installations and updates are on Models > Install. Route rows show role, "remote endpoint" or "local endpoint", provider, privacy, and model. Broker rows are either a broker summary (revision, active, cleanup required, processes, activities, provider quotas, quota reservations) or a lease (operation, workload, kind, admission, preemptible, expires). Host rows show source state, freshness, observed time, logical CPUs, RAM available, RAM total, process count, and cumulative disk and network bytes. A device row shows the device id and "<size> used". An unknown GPU reading is the empty device state above.

### Controls

**Refresh now** rereads all five. While the workspace read is in flight the label is "Refreshing..." and the button is disabled. The workspace state becomes "partial" when at least one card failed and another still has a page, "unavailable" when every failed card has no page, and "ready" when none failed.

### What happens next

A component that is not installed continues on Models → Install. A route continues on Models → Routes. An attention item can continue on Respond or Investigate.

### Requires

The observe snapshot. Listener addresses stay off these cards.

### Source read

- `app.js` · `renderOperationsObserve`, `renderOperationsObserveSnapshot`, `renderWorkerObserveCard`, `renderComponentsObserveCard`, `renderRoutesObserveCard`, `renderBrokerObserveCard`, `renderHostObserveCard`

## Evaluate

> **In plain words.** Saved checks and update readiness (the tab is called Compare). **Use it to:** see whether saved history verifies, what updates are pending, and recent errors. A small passing test does not prove a full workflow works. **Next:** Rules & approvals for updates.

Route: `#/operations/evaluate`
Section: System / Operations
Renderer: `work-operations-workspaces.js` · `evaluate`
Opened from: the Evaluate tab

### What this page is for

Saved checks: history integrity, pending updates, and recent errors. The tab is labelled Compare and its page title is "Compare results". Its description says to inspect recorded evaluations and checks, and that a successful small test does not by itself prove a full production workflow.

### What you see

Kicker "CHECKS". Heading "Checks & update readiness". The line says "Check saved-history integrity, pending updates and recent errors. Test results appear only after tests have actually run." Until the read returns, the empty heading is "Checks not yet available" and the line is the error, or "Reading history integrity, pending updates and recent error summaries."

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh evidence | Rereads component updates, history verification, and the newest 50 log records. The label is "Refreshing…" while loading (the button name in the source is still Refresh evidence) | Disabled while loading |

The summary then shows Saved history, Pending updates, and Recent errors. Saved history is "verified" when history verification says ok, "unavailable" when that verification is missing, and "not verified" otherwise. Pending updates is the count of update requirements, or Unavailable when that list is missing. Recent errors counts ERROR and CRITICAL rows on the page that was read. The Tester's "Promotion readiness: not inferred" row is gone.

Four cards follow, each kicked "READINESS SIGNAL":

| Card | Value | Line under the title |
| --- | --- | --- |
| Saved history | The saved-history word above | "History can be recalled when its integrity check passes." |
| Pending updates | "unavailable", "clear", or "<N> pending update(s)" | "Updates remain explicit and are never started here." |
| Recent failures | "<N> error(s)" | "Open Investigate for recorded error details." |
| Tests | "Not run here" | "This page reports saved checks. It does not run a test suite." |

A chip is the ready tone when the value is clear or verified. Unreadable log entries add "This scan encountered <N> unreadable entry(s). Counts may be incomplete. The original log is unchanged."

### What happens next

A candidate that needs a component continues on Models → Engines or Install. Permissions and changes continue on Govern (Rules & approvals).

### Requires

The component-update read, the history refresh, and the log read. This page does not start a suite.

### Source read

- `work-operations-workspaces.js` · `evaluateRenderer`, `summarizeEvaluationEvidence`

## Training

> **In plain words.** A list of optional training and fine-tuning software. **Use it to:** see what is available and what it needs. The page never downloads anything. **Next:** Models → Install to add training software.

Route: `#/operations/training`
Section: System / Operations
Renderer: `work-operations-workspaces.js` · `trainingRenderer`
Opened from: the Training tab

### What this page is for

The page title is "Training jobs". Its description says to inspect available training tools and jobs, to review resource needs before starting work, and that availability depends on the installed capabilities. The panel says: "Find optional software for training and fine-tuning. Open Models › Install to review installation requirements." The page lists software; it never downloads, builds, allocates a GPU, or starts a run.

This page is a report, even though the navigation description refers more broadly to training work.

### What you see

Kicker "OPTIONAL CAPABILITY". Heading "Model training". The two buttons sit on that panel.

Until the catalog returns, the page shows "Training catalog unavailable" and either the read error or "The optional-component catalog has not returned."

When the catalog is present, a facts row lists Training packages (the number of matching offers) and Python version. An offer is kept when its id, display name, description, or capability text matches `train`, `fine` plus one optional character plus `tun`, `lora`, or `dataset`, ignoring case. The page draws at most 100 of those offers. The Tester also showed Base install, Default virtual environment, Opt-in required and Component state revision; they are gone.

Each card is kicked "OPTIONAL COMPONENT" and titled with the offer's display name. The status chip uses `installed_status`. It is ready when that status is `installed`, a warning when installability is `blocked`, and informational otherwise. The card facts are Environment, Needs compiling (Yes or No), Large installation (Yes or No), Starts automatically (Yes or No), and Installation (the installability status in plain words). The card shows no component ID and has no button.

When the filter matches nothing: "No training software available" / "No training package is listed for this installation. Check Models › Install for available optional software." Dataset, recipe, run, checkpoint, and export controls are not drawn on this page, including when offers are present. There is no run button.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh catalog | Rereads `firstRun` and component `state`. The label is "Refreshing…" while loading | Disabled while `state.status` is `loading` |
| Install training software | Opens `#/models/install` | — |

### What happens next

Models → Install, where you review a component's requirements before installing it. A run is not started from this page.

### Requires

The optional-component catalog (`firstRun`) and the component-state read, loaded together (the state revision is no longer shown). The unavailable line stays up until `firstRun` is present.

### Source read

- `work-operations-workspaces.js` · `trainingRenderer`
- [WRITER-FACTS.md](../WRITER-FACTS.md), Training

## Respond

> **In plain words.** A picture of what went wrong (the tab is called Incidents). **Use it to:** see pressure on the machine, resource use, job state and recent errors, and what recovery is available. Check a job's status before you repeat an action. **Next:** Investigate for log detail.

Route: `#/operations/respond`
Section: System / Operations
Renderer: `work-operations-workspaces.js` · `respond`
Opened from: the Respond tab

### What this page is for

An incident picture: host pressure, resources, operation state, and ERROR/CRITICAL log metadata. The tab is labelled Incidents and its page title is "Investigate a problem". Its description says to open incidents and diagnostic records to see what failed and what recovery is available, and to check job status before repeating an action with an unknown result. The page shows the picture. Recovery of an operation stays on the page that offered the recovery control. Work → Active owns reviewed cancel. Chat → Manage owns agent recovery when the write is available.

### What you see

Kicker "TROUBLESHOOT". Heading "Respond". The intro says "Check memory pressure, background work and recent errors. Open the affected job or software page for recovery controls."

Until a snapshot exists the page shows "Loading recent problems…". A failed read that kept nothing shows the error (or "Recent problems could not be read. Try Refresh status.") with a retry button. The refresh button reads "Refreshing…" during that read.

A snapshot adds six facts. Host state is the host read's state. RAM available is a byte count in B, KiB, MiB, GiB, or TiB when that state is `available`, and "Unavailable" otherwise, including a value that is not a finite non-negative number. Observed processes is the process count on the same condition, otherwise "Unavailable". Resource reservations is the count of items on the global-resources supplemental section. Those rows are not drawn. Recent error/critical records counts log records whose level is `ERROR` or `CRITICAL`. Log view is "Error summaries only" when the log read says content was not included, and "Unavailable" otherwise.

The read asks for host resources, the global-resources supplemental section, and 50 log records. Up to 24 of the error and critical records become cards. The card kicker is the level, the title is the event type, and the line under it is the component and the time. Facts: Outcome, Duration ("Unavailable", or milliseconds, seconds, minutes or hours with one decimal once it passes a second), Truncated (Yes or No), and Event ID.

When that filtered list is empty: "No recent errors reported" / "No errors appear in the latest log page. Use Investigate to look for older problems."

If the log scan skipped records, the same warning used on Investigate appears: "This scan encountered N unreadable entry/entries. Counts may be incomplete. The original log is unchanged."

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh status | Rereads host resources, global resources, and the log page. The label is "Refreshing…" while loading | Disabled while loading |
| Open investigation | Opens `#/operations/investigate` | — |

### What happens next

Investigate for the activity log. The operation itself, if you need to cancel it, is Work → Active. This page does not offer that cancel.

### Requires

The three reads above. A quiet log still shows the picture facts and the "No recent errors reported" card.

### Source read

- `work-operations-workspaces.js` · respond

## Govern

> **In plain words.** Rules, permissions and app updates (the tab is called Rules & approvals). **Use it to:** review what tools may do, who approves what, and controlled updates to Agent Rocko itself. **Next:** Chat → Manage for one agent's permissions.

Route: `#/operations/govern`
Section: System / Operations
Renderer: `work-operations-workspaces.js` · `govern`
Opened from: the Govern tab

### What this page is for

The capability catalog, scopes, contracts, and the current authority boundaries. Tools and approvals meet the person here and on Chat → Manage. The tab is labelled Rules & approvals and its page title is "Rules, access and app updates". Its description says to review permissions and controlled changes, and that advanced update actions prepare and check a separate candidate before it can replace the running app.

Self-build readiness is used from this page (`governance-workspaces.js` imports `self-build-readiness.js`). It is not its own Settings screen.

### What you see

Kicker "TOOLS & CHANGES", heading "Tools, permissions & recovery". The line says "See which tools Rocko can use, review permissions and inspect source changes. Build and recovery actions below require their own review." From top to bottom the page is the header with its three buttons and facts, the Rocko source checkpoints panel, the collapsed "Tool details (<n>)" directory, and then the self-awareness workbench once it has loaded. The page does not reread when product state changes; use Refresh tools. Their labels are under Controls. The navigation list is wider than those three surfaces.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh tools | Rereads. The label is "Refreshing…" while loading | Disabled while the tools list is loading |
| Open API routes | Opens `#/api/routes` | — |
| Open settings | Opens `#/settings/system` | — |

Calls in the renderer: `selfModel`, `discover`. While the tools list is missing, the page shows the checkpoints panel and then "Loading Rocko's tools…", or, after a failed read, the error (fallback "Rocko's tools list could not be read. Try Refresh tools.") with a retry button. If a later refresh fails but a list is already loaded, the page keeps that list and says "The tools list could not be refreshed. The last loaded list is still shown." While self-awareness is still loading: "Checking self-awareness" and "Source inspection is still running. Workspace checkpoints are ready independently." A failed awareness read says "Self-awareness unavailable". The facts line lists Tools, Available, and Unavailable or limited (the Tester's catalog schema and effect-aware counts are gone). The disclosure is "Tool details (<n>)". Each card's kicker is the remote policy in capitals. The card then shows the capability id, summary, availability, scopes, route count, dry-run, idempotency, cancellation, and the status reason. The grid keeps the first 100 capabilities. These cards have no separate approval-required field.

**Rocko source checkpoints** says "Save selected files from Agent Rocko’s installed source and compare them later. Checkpoints keep immutable copies and use storage." Source paths placeholder is `src/agent_rocko/ui/capsule-memory-panel.js`. The help says one file or folder per line, relative to Agent Rocko’s installed source, up to 64 paths and 512 files. **Save checkpoint** refuses a bad list with "Enter 1–64 unique source paths." While it saves: "Saving checkpoint…". Success: "Checkpoint saved · <N> file(s) · <bytes> bytes." Opening the disclosure loads the first page: "Reading checkpoints…", then "<N> checkpoints shown." or "No checkpoints saved." **Browse checkpoints** reloads that page. **Next page** stays hidden until the page says more exist. Each page holds at most 20 snapshots. A bad page says "The checkpoint response is invalid. Browse checkpoints to inspect saved state." A checkpoint row offers **Make experiment**, **Compare with source**, and **Prepare candidate**. Make experiment says "Restoring checkpoint…" and then "Checkpoint restored as a separate copy. No command ran and source was unchanged." Compare says "Comparing source…" and then "Source changes found. Review the comparison below." or "No source changes since this checkpoint." The groups are Added, Deleted, Modified, and Permissions changed. Prepare candidate says "Preparing source candidate…" and then "Candidate saved. Review its immutable changes; no installation was performed." A candidate row offers **Compare candidate**, which says "Candidate comparison loaded. Review is independent from its author."

**Experiments** says "Reading experiments…". A normal row is "Experiment · <N> file(s)" and "A separate copy of the selected files at this checkpoint." An interrupted row is "Interrupted experiment". **Inspect removal** says "Removal review ready. Nothing has been deleted." **Remove experiment** then asks "Remove this experiment copy, including its changes and <N> retained test records and their logs? The saved checkpoint is kept." Success: "Experiment copy removed. Saved checkpoint preserved." **Compare experiment** says "Compared the experiment with its saved checkpoint." **Release conversation** says "Release review ready. No files will be deleted." If it is already released: "Conversation already released. Inspect removal to remove the separate copy." **Release reviewed owner** asks "Permanently release this archived or interrupted conversation from its workspace? Files are kept until you inspect and confirm removal separately." Success: "Conversation released. Files are kept; inspect removal when ready."

**Edit copy** says edits are UTF-8 text up to 512 KiB in the separate copy, that saves check the current file identity, and that Agent Rocko’s installed source and the saved checkpoint stay unchanged. File placeholder is `src/module.py`. **Browse copy files** lists 25 paths at a time. **More copy files** continues that list. **Open file** says "Reading copy file…", then "File loaded from the copy." or "New file. Saving will create its folders inside this copy." A dirty editor asks "Discard the unsaved text and open this file?" **Save file** and **Delete file** stay refused until that path is open: "Open this file before saving." Delete asks "Delete this file from the copy? The saved checkpoint and Agent Rocko source are kept." **Download opened file** refuses unsaved text: "Open or save this file before downloading. Unsaved text is not downloaded." A download says it is the exact opened file and is not a review approval. The download itself is limited to 512 KiB and refuses bytes that no longer match the opened SHA-256. **Use file in Canvas** stays hidden until an existing file is open and the editor is clean. Otherwise: "Open the saved file before using it in Canvas. Unsaved text is not published."

**Run and debug** says to bind the copy to a conversation first, and that commands run offline in the managed Linux sandbox with 256 MiB memory, 16 processes, and up to 30 seconds. Runtime is Python or Bash. Arguments start as a JSON array for unittest discovery. The help says it is a JSON array of arguments, and that there is no package installation or network access. Timeout starts at 15 seconds and allows 1–30. A bad command says "Use a JSON array of 1–32 arguments and a 1–30 second timeout." **Run** says "Running in the offline sandbox…". **Stop** says "Stop requested. Inspect this run to confirm its outcome." and is disabled until a run is in flight. **Inspect run** rereads the Run ID. **Run history** says "<N> retained runs (limit 128)." Each row has **Inspect** and **Remove record**. Remove asks "Remove this run record and its diagnostic log? Workspace files and checkpoints are kept." Success: "Run record removed. Workspace files are kept."

**Find saved review** takes a Review ID of at most 256 characters and no spaces or control characters. A bad id says "Enter a saved review ID." **Read review** says "Reading saved review…" and then "Saved review loaded." A candidate comparison is headed "Candidate review" and says an independent reviewer must inspect the saved changes, and that the decision does not install or modify source. With no file differences: "No changes from the base checkpoint." Review reason allows 16,384 bytes. An empty reason says "Explain the review in up to 16 KiB of text." **Approve candidate** and **Reject candidate** say "Saving independent review…", then "Independent review saved." or "Previous review confirmed." Changing the decision or the reason after a review has been staged says "Confirm the previous review or discard this draft before changing its decision." **Discard review** says "Review draft closed." Starting another checkpoint action while a review draft is open says "Finish or discard the current review before navigating." A failed write adds "Browse saved checkpoints or experiments before trying again; the save may have completed." A failed review adds "Retry the same decision to confirm an uncertain save." Leaving the page mid-request says "Request interrupted. Browse checkpoints to check saved state." A shown review is headed "Review approved" or "Review rejected" and says "No installation performed."

`buildSelfAwarenessWorkbench` is mounted here after awareness loads. Its opening panel (kicker "ABOUT ROCKO") is "What Rocko knows about itself": "Browse the app’s current tools, model connections, jobs, resources and creative services." The runtime facts (Build, Python, Default venv, Harness, Agents, Unified domains, Implementation integrity) sit in a closed **Technical details** disclosure. A closed **Original source files** disclosure holds the check line and **Verify original source files**, which says "Checking original source files and integrity. This can take a moment." The check line reads "Original source files have not been checked.", "Original source files verified. Source preservation does not establish working feature parity." or "Original source file verification needs attention. Inspect runtime details for the recorded errors." A failure says "Verification incomplete: " plus the error. The search panel is "Search code and capability ownership", and its copy says "These read-only searches inspect the installed code. Results do not grant permission to run it." Fields: Implementation query (placeholder "canvas routing ownership"), Qualified-skill query (placeholder "browser automation"), Role ID (starts as "orchestrator"), Role permissions (placeholder "browser.control, artifacts.read"), Donor payload, and Disposition status. Idle lines: "No search run.", "No skill search run.", and "No donor-disposition page read." **Search implementation**, **Refresh implementation graph**, **Find qualified skills**, and **Read donor dispositions** print bounded JSON and stay disabled while that request runs. Find qualified skills sends the query (at most 512 bytes), the role id, the permission ids, and a limit of 16. An empty query fails review as "Skill query must be bounded nonempty text". The button does not open a skill store. **Browse code** holds Code folder (placeholder `src/agent_rocko`), **Browse files**, and **Next page**. Next starts disabled. The idle line is "Browse the saved index. Refresh the graph when source changes." While reading: "Reading indexed files…". An empty folder says "No indexed files in this folder. Refresh the graph if needed." Changing the folder says "Folder changed. Browse to load its files."

Below the search panel the workbench is a six-step self-build path, each step headed by a kicker such as "SELF-BUILD 1/6". Read it from top to bottom; nothing on it promotes a change into the installed product except the last panel, and that one hands the change to the guardian. The view keeps the last assessment, proposal and prepared candidate only while this page stays mounted. Leave and return, and the Candidate ID fields must be filled in by hand. Every Candidate ID field accepts an id you type, and when it is blank the step uses the candidate that Step 3 prepared in this view. Identifiers in these forms are 1–256 characters, start with a letter or digit, and may then use letters, digits, dot, underscore, colon, slash, and hyphen. A bad one says "<field> must be a bounded opaque identifier". A list is separated by spaces or commas, holds unique ids, and has at most 256 entries.

Steps 1, 2, 3, qualification, and 5 are review forms. Each has **Review request**, which prints the request that would be sent and says "Reviewed locally. Nothing has been sent yet.", and **Run reviewed request**, which stays disabled until a review matches the current fields. Before any review the panel says "No request has been sent." (and its preview box "Review the request before running it."). Editing any field says "Settings changed. Review them again before continuing." A request that no longer matches its review says "The reviewed request is stale. Review it again." While it runs: "Applying the settings you reviewed…". On success: "The reviewed request completed. Durable state is refreshing." and the result is printed below.

| Panel | Fields and what they check | What it does |
| --- | --- | --- |
| 1/6 Check a missing capability | Assessment ID (placeholder "assessment-capability-gap"). Requested capability (placeholder "capability.requested"). Requirement IDs (placeholder "requirement.one, requirement.two"), at least one, else "Requirement IDs needs at least one identifier". Evidence SHA-256 (optional, placeholder "Optional sha256 hashes"); each value must be 64 lowercase hex characters, else "Evidence values must be SHA-256 hex" | Observational. The result records a canonical digest (`assessment_sha256`) that a later proposal cites |
| 2/6 Propose a sealed candidate change | Operation ID (placeholder "operation-self-build"). Proposing agent (starts as `rocko`, placeholder "Agent ID"). Assessment SHA-256 (placeholder "Paste assessment_sha256 or run assessment above"); when blank it uses the digest from Step 1 in this view, and a missing or malformed one says "A valid assessment SHA-256 is required". Changes JSON, a 10-row text box (placeholder "Changes (JSON array)") that starts with a one-entry example for `src/agent_rocko/example.py`; its help says "Patch: supply a prior SHA-256 and 1–8 exact old/new edits. The host computes the result hash." Text that is not JSON says "Changes must be valid JSON". A list of anything other than 1–8 entries says "Changes must contain 1–8 closed-contract entries" | Proposes only. The copy says it does not mutate the running repository or qualify anything. **Hash content** fills each add or replace entry's `expected_after_sha256` with the SHA-256 that this browser computes from its `after_content`. Delete and patch entries are left alone. An add or replace entry without `after_content` text is refused ("Add/replace changes need after_content text") |
| 3/6 Approve and prepare this proposal | Approval ID (placeholder "approval-self-build"). It needs the proposal from Step 2 in this view, and otherwise says "Run and inspect a proposal in this mounted workbench first" | Uses the proposal you reviewed and checks its fingerprint. It creates a separate update workspace and leaves the running source unchanged. The candidate id it returns is remembered for the later steps |
| 4/6 Inspect or independently qualify a sealed candidate | Candidate ID (placeholder "candidate ID (or use prepared candidate)"). **Inspect candidate** reads the sealed identity and state; before the first read the output says "No candidate read." | A read. The copy says neither inspecting nor qualifying promotes or replaces the installed product |
| Qualification, headed "Run independent candidate qualification" | Candidate ID. The page says "Checks run against the prepared update within its resource limits." | Runs qualification against that sealed candidate only, through the same review pair |
| 5/6 Record an independent review | Candidate ID. Review ID (placeholder "review-candidate"). Verdict, approved or rejected. Evidence IDs (placeholder "evidence IDs from qualification"), at least one | The signed-in UI principal becomes the reviewer. Evidence ids must refer to qualification evidence already produced for this candidate |
| 6/6 Readiness and guardian handoff | Candidate ID. Recovery checkpoint ID (placeholder "checkpoint-self-build"). **Check readiness** says "Checking source review and retained-data formats…". **Review handoff** and **Create handoff** work as described below. The handoff request names the same checkpoint, and an empty one fails as "Checkpoint ID must be a bounded opaque identifier" | Readiness is observational. The panel says it checks readiness only and that sending the request asks the portable builder and restart helper to prepare the update; it does not install it or restart Agent Rocko. A handoff creates a durable, path-free request for the host portable builder and native guardian. It does not promote, restart, or change the running installation |

The last panel, **Apply changes and restart** (kicker "APPLICATION UPDATE"), uses the Step 6 Candidate ID and Recovery checkpoint ID, so a missing checkpoint fails as "Recovery checkpoint ID must be a bounded opaque identifier". Its idle line is "Check the candidate above, then apply its reviewed changes." and a ready state says "Ready for a qualified application update." Pressing it says "Checking this update and saving a recovery point…". When the result carries a source-backup notice, the panel shows that text (at most 1,024 characters) under the status line. While the update is queued or restarting the page checks its status about every 1.5 seconds. If that check fails during a restart, it says "Agent Rocko is restarting. Waiting for the verified result…" and keeps trying. A cancelled update says "Update cancelled. No new restart will be requested.", and an unavailable one prints the reason it was given. **Check update status** rereads the state once.

The same workbench holds the candidate actions named above: Hash content, Inspect candidate, Check readiness, Review handoff, Create handoff, Apply changes and restart, and Check update status. **Apply changes and restart** says "Apply reviewed Python, UI and supported engine script changes without rebuilding Linux. Agent Rocko keeps recovery files and verifies the update after restart. Library and native changes use their separate update paths." The button is disabled while the update state is `queued` or `restarting`. Status lines include "Update saved. Waiting for the current task and other jobs to finish.", "Applying checked changes and restarting Agent Rocko…", "Update verified. Accepted source revision …", and "The new version did not pass startup. The guardian restored the previous working code." **Create handoff** stays disabled until **Review handoff** matches the current candidate and checkpoint. Reviewing says "Review this transfer. Agent Rocko checks approval and data compatibility before creating it." If the form changes: "Handoff changed. Review it again." A saved handoff says "Handoff saved. Portable build and guardian admission are still required."

The five mixed capabilities and the live tool id shape are in [WRITER-FACTS.md](../WRITER-FACTS.md). The donor harness library is separate from the production registry; its tool names are not buttons on this page.

The catalog snapshot has no published skill-route assignments. This page does not provide a skill store.

### What happens next

A change to a component continues on Install. A runtime update panel lives on Settings → System. Server access lives on API → Server.

### Requires

The capability catalog.

### Source read

- `work-operations-workspaces.js` · `governRenderer`
- `governance-workspaces.js` · `buildSelfAwarenessWorkbench`, `buildImplementationBrowser`
- `workspace-checkpoints.js` · `createWorkspaceCheckpointPanel`, including experiment edit, run, and candidate review
- `self-build-readiness.js`

## Investigate

> **In plain words.** The activity log. **Use it to:** look up what Agent Rocko has been doing, newest first, and search past entries. It only reads; it grants no permissions. **Next:** Incidents for the bigger picture.

Route: `#/operations/investigate`
Section: System / Operations
Renderer: `app.js` · `renderOperationsInvestigate`, `renderOperationsLogsSnapshot`, `renderLogCorrelation`
Opened from: the Investigate tab; Respond → Open investigation

### What this page is for

The activity log. The page title is "Inspect how Agent Rocko works". Its description says to look up available features and implementation details, and that these are read-only queries that do not grant permission to perform actions. Recent metadata from the active log, newest first. Sanitized message detail loads when you request it. Search of retained archives is part of this screen. The page is a log index. Global trace replay is a later layer, and the navigation description already says so.

### What you see

Kicker "DIAGNOSTICS". Heading "Activity log". The line under it: "Recent activity metadata from the active log file, newest first. Search retained archives for older records. Sanitized message details load only when requested." A status chip shows the read state: "Not loaded — press Refresh", "May be out of date", "Paused while hidden", "Reading…", "Loaded", or "Could not read logs", and "Partial" when the ready payload says partial. The first read happens on entry with no filter and asks for 50 records. Under the form: "Showing up to 50 newest matching records. Choose an event suggested by these results, or type another event/request ID. Search retained archives for older history."

"Read details" lists Read state, Source state, Rows returned, Rows visible, Applied event type ("all" when none), Applied request ID ("all" when none), Archive files searched ("yes", or "no; active file only"), Content included, Last completed read ("not yet" before one finishes), and "Automatic refresh: off". The rows are listed under the name "Newest sanitized log metadata records".

Each row shows the event type, the local time, and the level. "Event details" lists Event ID, Component, Occurred, Outcome ("not supplied" when absent), Duration (milliseconds, or "not supplied"), Redactions (a count), Metadata truncated (yes or no), and "List payload: metadata only", then the correlation list.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Event type (optional) | Filters the read. Placeholder `operation.completed`. Max 128. The box suggests the event types found in the rows already loaded. Pattern is a lowercase type that starts with a letter or number, then letters, numbers, dots, underscores, or hyphens. Enter in the field submits the same Refresh | An invalid type blocks Refresh and reports "Use a lowercase event type containing letters, numbers, dots, underscores, or hyphens." |
| Request ID (optional) | Narrows the read. Max 256. Must start with a letter or number, then letters, numbers, and `. _ : / -` | An invalid id blocks Refresh and reports "Enter the request ID from the failed action." |
| Search retained archives (slower) | Includes older archive files | — |
| Errors only (this page) | Checkbox. Shows only ERROR and CRITICAL rows among the 50 already loaded; it changes "Rows visible" in Read details and does not reread | — |
| Refresh | Submits the filter. The label is "Reading..." while loading | Disabled while loading |
| Copy debug report / Download debug report | The same pair that Chat → Chat shows (chapter 03). Here the report is scoped by the Request ID box (blank means no request filter) and by the archive checkbox as it stands now, not as last applied | — |
| Hide results | Hides the rows in the browser. The empty state says "Results hidden" and "Saved logs are unchanged. Choose Refresh to show results again." | Disabled while loading, and when no value is loaded |
| Read diagnostic detail | Loads sanitized detail for that event (up to 50 records and 256 KiB, partial results allowed, matched by event id). While reading: "Reading sanitized detail..." A failure shows the error, or "Diagnostic detail unavailable." | Disabled during the read. If the event is gone: "This event is outside the retained detail page. Narrow by Request ID; older records may have rotated out." |

Empty and failure copy:

- Loading: "Reading safe log metadata" / "The first page loads when you open this view."
- Unavailable: "Structured log index unavailable" / "The canonical observability authority supplied no available records."
- No rows: "No matching records returned". With no event filter: "No records were returned from this searched range." With a filter: "No records of type <type> were returned from the searched range." With Errors only on: "No errors on this page" / "No ERROR or CRITICAL records appear in the loaded page. Turn off Errors only to see other activity."
- Failed read with nothing retained: "No validated log index is retained." With an older page kept: "Last validated log index retained."
- Unreadable entries: "This scan encountered N unreadable entries. Counts may be incomplete. The original log is unchanged."

When a log record has no correlation identities, its **Event details** disclosure ends with "No safe correlation identities". That is the only place the sentence appears.

### What happens next

Inside Event details, correlation is a definition list. Each name is a humanized field name and each value is plain text. An empty correlation says "No safe correlation identities". The list does not link to Work or to Evidence.

### Requires

The log snapshot. The empty and failure lines are quoted under Controls.

### Source read

- `app.js` · `renderOperationsInvestigate`, `renderOperationsLogsSnapshot`, `renderLogCorrelation`

## Figures worth capturing

- Overview at 1440×900 on a quiet copy: service up, empty attention queue, freshness readable.
- Observe with the worker card and the broker card both in frame, and no listener address visible.
- Training on the empty offer state ("No training software available"), both buttons visible, the panel line about opening Models › Install cropped in full.
- Respond with the six facts and "No recent errors reported", and a second frame where one ERROR card is visible and no message body is shown.
- Investigate with three metadata rows, newest at the top, message body still collapsed. A second frame with one sanitized detail open, secrets absent.
