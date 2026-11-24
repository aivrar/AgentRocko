# Work

> This chapter describes Work in the development build, read from source on 2026-10-30. Source details appear under each page. The build is under construction, so labels can change.

> **In plain words.** Work answers "what is running anywhere?" Use Active for jobs, Agents for who is available, Schedules for timed work, Inbox for messages, and History to search the past.

Work is the portfolio. It lists jobs, agents, workers, schedules, the selected agent's inbox, and history you are allowed to search. Chat → Process and Chat → Team stay inside one agent. Come here when the question is "what is running anywhere I can see?"

The section eyebrow is "JOBS AND AGENTS". Its description is "Follow jobs, manage agents and schedule work." The six tabs are Active, Agents, Workers & reviews, Schedules, Inbox, and History.

## Active

> **In plain words.** A list of running and recent jobs across everything you can see. **Use it to:** open a job to see its progress, problems and results, or cancel a job you own. Refresh only re-reads status; it does not restart anything. **Next:** if a job came from a studio, that studio shows the same job.

Route: `#/work/active`
Section: Start / Work
Renderer: `app.js` · `renderWorkActive`, `renderWorkActiveSnapshot`, `renderOperationDetailPanel`
Opened from: Home → Browse recent work (when jobs exist); Chat → View work; the sidebar

### What this page is for

Active is a paged list of tasks (the source calls them operations). The navigation title is "Running and recent jobs". Its description says to open a job to see progress, failures and outputs, that you can cancel jobs you own, and that Refresh reads status and does not restart a job. A row opens lifecycle, job, and event detail inside an explicit bound. Cancel is a reviewed action, and it is checked against the owner.

### What you see

A summary panel titled "Tasks", kicker "PAGE" plus the page number. The line under it is "Browse tasks and open one to see its progress and results." Under it, "Page read at <time>" (or "Waiting for work history" until the first read has a time) and "<n> tasks on this page; <n> active or needing attention." "Read details" opens a list with Client state (ready, loading, error, or suspended), Provider health, Provider completeness, Summaries on this page, Active or attention states on this page, Omitted while reading this page, Additional pages, and Safe provider error. The disclosure stays open or closed as you left it. A page holds up to 25 summaries, shown with the most recently updated first. The page says so: "This page shows its most recently updated tasks first. Previous and Next browse pages by task ID, so later pages may also contain recent work." While a page is being read the line "Reading page…" appears. Under that, "Tasks on this page" (kicker "CURRENT PAGE") says "Open a task to see its progress and results."

Each summary is a card with the label Job, a title, and a state chip. The title is the task's title or name, and "Task · <updated time>" when it has neither; the job id is the card's tooltip ("Job ID: <id>"). Its rows are Phase, Jobs, Failed jobs, Outputs, and Updated. A closed **Job IDs and source** disclosure holds the Job ID, Source, and Mode. A failed operation adds "Failure code" and the code. **Open details** selects the card (the button then reads "Selected" and is pressed). It is offered only when the operation has 100 jobs or fewer. A larger one shows "<n> jobs: exact detail waits for bounded server-side job paging." instead. A card that is still active (not finished) is counted in "active or needing attention".

The detail panel is "Selected operation detail" (kicker "JOB DETAILS"). Its intro says "Check one job’s status here. You can cancel it only if you own it." Inside a loaded snapshot it shows the label Operation, the operation id and a state chip, then Owner, Source authority, Mode, Lifecycle phase, Jobs in exact snapshot, Event cursor, Updated, and Read state (the read state, or "refresh failed / last validated detail retained"). A failed refresh that keeps the last detail adds "Refresh failed; last validated detail retained." and the error.

While the operation is still active, an "Owner-checked cancellation" section appears with the text "Enter the job ID and review the job before cancelling. Repeating the same cancellation will not duplicate it; Agent Rocko checks that you own the job." and, before any review, "No cancellation has been sent." The id field accepts up to 256 characters and is named "Exact operation ID to cancel <id>". Cancel reviewed operation is drawn as a danger button. When the request returns, the line reads "Cancellation <outcome>; state <state>." (with "completed" and "updated" if the service gave none). A failure shows the error, or "Cancellation failed.", and re-enables Review cancel and the field. After a send starts, the field and both buttons stay disabled until it fails.

Then come three sections. "Canonical lifecycle" lists each step as a state chip (green for completed, red for failed), the phase, and the observation time, "Not observed", or the reason code. "Normalized jobs" lists each job with its id, a state chip ("Waiting for team" for `waiting_children`), and Phase, Attempt, Progress, Timeout truth, Cancellation status, Cleanup status, Outputs, Owner, and Updated; a failed job adds its code and message. With no jobs: "No normalized jobs" / "No task status is available for this job yet." "First bounded event page" says "<n> events loaded after cursor <c>." followed by "More events exist; this panel does not claim a complete history." or "No additional events were reported for this page.", then one row per event with the cursor, event type, phase, and time.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Previous | Moves to the previous task-id page | Disabled on the first page, while loading, or while suspended |
| Next | Moves forward | Disabled when the page reports no further page, while loading, or while suspended |
| First page | Returns to page 1 | Disabled on page 1, while loading, or while suspended |
| Refresh page | Rereads the current page | Disabled while loading or suspended |
| Refresh detail | Rereads the selected operation. The label is "Refreshing..." while that read is in flight | Disabled during the read |
| Retry exact read | Retries after "Operation detail unavailable" | Shown on that error |
| Job IDs and source | Opens or closes the card's ids | A disclosure |
| Exact operation ID | You type the id shown on the snapshot. The placeholder is that id | Shown only while the operation is in an active state |
| Review cancel | Checks that the typed id matches the snapshot | After a match, the notice is "Reviewed exact target …. Nothing has been sent yet." A mismatch says "Type … exactly." Editing the field clears the review: "Confirmation changed. Review cancellation again." |
| Cancel reviewed operation | Sends one cancel through `cancelOperation` | Disabled until the review matches. Stays disabled if the target goes stale: "The reviewed target is stale. Review it again." While sending: "Requesting owner-checked cancellation…" |

Going back works from a stack of up to 128 earlier pages. Moving to a different page clears the selected operation; Refresh page on the same page keeps it. The client calls are `readInventory`, `readOperation`, and `cancelOperation`.

Empty and failure copy:

- No snapshot yet: "Connecting to product state" / "Job summaries will appear when status finishes loading."
- Empty page: "No tasks on this page" / "No items on this page. Older work may appear on other pages."
- Provider unavailable: "Task history is unavailable" / "Task status could not be read. Refresh this page to check again."
- Page error, with the previous page kept: "Could not load the requested page. The previous page is still shown; try again using the page controls."
- Nothing selected: "Choose an operation to inspect" / "Only summaries with at most 100 normalized jobs are opened in this browser tranche."
- Over 100 jobs: "Exact detail held at the browser boundary" / "<n> jobs exceeds this tranche's 100-job detail policy. The page summary remains canonical; bounded server-side job paging is required before this larger snapshot is mounted."
- Reading: "Loading the latest job status…" / "Loading <id> through the canonical Operations service."
- Failed read: "Operation detail unavailable", the error (or "The job status could not be loaded."), and **Retry exact read**. If the service returns no snapshot: "Operation detail unavailable" / "No current status was returned for this item."
- Waiting: "Waiting for work history" until the first page read has a time.

### What happens next

A cancelled operation remains a recorded operation. The conversation that started it stays on that agent's Chat tab. A receipt continues in Chat → Checks or Work → History.

### Requires

The operations service. The page opens on an empty page. The empty line is "No tasks on this page".

### Source read

- `app.js` · the three functions above
- `operations-client.js`, `operations-view-model.js`

## Orchestrators

> **In plain words.** A tree of Rocko and the agents it coordinates (the tab is called Agents). **Use it to:** find an agent and open it. Opening an agent only changes whose work you are looking at; it does not start any model work. **Next:** Chat to talk to the agent you opened.

Route: `#/work/orchestrators`
Section: Start / Work
Renderer: `app.js` · `renderWorkOrchestrators`
Opened from: the Agents tab

### What this page is for

A directory of Rocko and the agents it coordinates, shown as a tree. The tab is labeled "Agents" and the navigation title is "Find an agent". Its description says to browse team leaders and their relationships, and that opening an agent changes whose work you are viewing and does not start model work. The route keeps the old name `#/work/orchestrators`.

### What you see

"Your agents" (kicker "AGENT DIRECTORY"), with the line "See Rocko and the agents it coordinates. Open Chat to talk to an agent; this directory shows their saved relationships.", a line showing when product state was last updated, and two facts: Main agent ("Rocko", or "Starting…") and Other agents on this page. If Rocko is missing from the loaded list, an **Open Rocko’s chat** button sits in this panel. A closed disclosure, **Directory status and IDs**, lists Directory state, Provider health, Coordinator (the master agent id, or "Loading…"), Agent names ("From your authorized agent directory", or "Names unavailable; showing IDs. Reload to try again."), Continuation pages read, More capsules may exist (yes or no), and Safe provider error. Directory state is one of "Refresh failed; last validated directory retained", "Refreshing agents", "Unavailable", "Showing part of the agent directory; more agents are available", "Agent directory loaded", or "Waiting for product state".

Below that, "Agents and their team leaders" (kicker "AGENTS") says "Indented agents belong to the team leader above them. Waiting and recent agents appear first within each group. Search by name or ID." Indentation is the parent relationship, up to eight levels deep. The search box is named and labeled "Find an agent by name or ID" (up to 128 characters) and the remembered text stays while you move between pages. A line under it counts "<n> of <m> agents in this directory view". The list's accessible name is "Agent relationships".

Each card has the label "Coordinator" (Master Rocko) or "Delegated agent", the agent's name, and a state chip. A closed **Agent details** disclosure lists Agent ID, Parent (the parent's name, "Graph root", or "<id> (not loaded)"), Isolation, Projects, Capabilities, Can create children, Revision, and Updated.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Find an agent by name or ID | Hides cards that do not match the name or id. The text is kept | — |
| Open chat | Selects that agent and opens `#/chat/conversation`. Its accessible name is "Open chat with <name>" | One button per card |
| Open Rocko’s chat | Selects Rocko and opens `#/chat/conversation` | Shown only when Rocko is missing from the loaded list |
| Directory status and IDs, Agent details | Open or close the technical rows | Disclosures |

Empty copy: "No agents shown yet" / "Agents appear here after their setup is saved. Start in Chat to ask Rocko for help." Unavailable: "Agent directory unavailable" / "The agent list could not be read. Refresh this page to try again."

### What happens next

**Open chat** is the front door to a particular agent. Chat → Chat and Work → Inbox share the same agent selector. Opening an agent does not start model work.

### Requires

The agent directory. Master Rocko is present on an empty start. The Home figure's "Agents in this directory view" count matches that.

### Source read

- `app.js` · `renderWorkOrchestrators`, `capsuleDirectoryStatusText`
- `agent-picker.js` · `agentPickerRows`
- `orchestrator-client.js`

## Workers & Review

> **In plain words.** The background services Agent Rocko has started, and independent checks of work (the tab is called Workers & reviews). **Use it to:** see which workers are running and open a record to read its result. **Next:** Models → Routes shows which model each worker uses.

Route: `#/work/workers`
Section: Start / Work
Renderer: `work-operations-workspaces.js` · `workers`
Opened from: the Workers & reviews tab

### What this page is for

App workers: the background services Agent Rocko has started. The tab is labeled "Workers & reviews" and the navigation title is "Workers and reviews". Its description says to see worker assignments and independent checks, and to open a record to inspect its result and status. Listener addresses stay off this page.

### What you see

Kicker "WORKER DIRECTORY", heading "App workers". The line under it says "See the background workers managed by Agent Rocko. Open Operations to check their resource use." Beside the heading are the facts Workers on this page and More workers available (Yes or No). The page reads up to 99 workers per page. A closed **Directory details** disclosure lists Provider, Freshness, and Completeness. The page rereads when the product state changes and when you return to a hidden tab. `workflow-directory-panel.js` is not this renderer.

Each card has the kicker "APP WORKER" and a title that is the software's name, for example the display name from the component catalog, "ComfyUI", "Speech engine", or "MiniMax Music 3". When several cards share one software name, the title adds " · " and the last eight characters of the worker id (the full id if those collide). The tooltip is "Worker ID: <id>". The card has a state chip (green for ready or loaded, red when a failure is recorded) and the rows Software, Warm policy, Cleanup verified (Yes or No), and Updated. A closed **Worker IDs and details** disclosure holds Worker ID, Component ID, Capability, Operation, Generation, Warm policy, Cleanup verified, and Updated. It does not show a listener address.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh | Rereads `readSupplemental` for `private-workers`. The label is "Refreshing…" while loading | Disabled while loading |
| Include stopped workers | Shows cards for workers that are stopped, have no failure, and have verified cleanup. Without it those cards are hidden | — |
| First page | Returns to the first page of workers | Disabled while loading, and on the first page |
| Next page | Reads the next page | Disabled while loading, and when no further page exists |
| Worker IDs and details, Directory details | Open or close the technical rows | Disclosures |

Empty and failure copy: "Loading background workers…" while the first read is in flight. "Background workers could not be read. Try Refresh." (with **Try again**) when the read fails. "No workers running on this page" / "Include stopped workers to see past activity. If more pages are available, check those too." when every card on the page is hidden by the filter. "No app workers on this page" / "Workers appear here when Agent Rocko starts a service or background job." when the page is empty.

### What happens next

This read-only worker directory has no evidence or navigation button on its cards. Chat → Team is the view for the selected agent's own team; Work → History searches authorized recorded work.

### Requires

The private-worker provider and the component catalog (for the software names; if it cannot be read, a readable version of the component id is used). The empty line is "No app workers on this page".

### Source read

- `work-operations-workspaces.js`, `workflow-directory-panel.js`

## Schedules

> **In plain words.** Work that runs on a timetable. **Use it to:** see saved schedules, when each runs next, and which agent owns it, and to review changes before they are applied. **Next:** Active shows the jobs a schedule starts.

Route: `#/work/schedules`
Section: Start / Work
Renderer: `work-operations-workspaces.js` · `schedules`
Opened from: the Schedules tab

### What this page is for

Scheduled work, its owners, and the next run. The navigation title is "Schedule work". Its description says to see saved schedules, their next run and assigned agents, and to review changes to a schedule before applying them. The page shows that information inside a bound.

### What you see

The schedule graph projected from the agent directory. `orchestration-workflow-panel.js` is a different panel.

### Controls

Kicker "SCHEDULED WORK", heading "Schedules". The line under it says "See when your agents will run scheduled tasks. Ask Rocko to create or change a schedule." Beside it is the fact Schedules shown. A closed **Schedule data details** disclosure lists Graph revision, More schedules outside this view, and Event hash. Up to 100 schedules are shown, soonest due first, then by schedule id; due times are compared exactly.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh | Rereads the agent directory and projects the schedule graph. The label is "Refreshing…" while loading | Disabled while loading |
| View agent's work | Selects that schedule's agent and opens `#/chat/process` | One button per schedule card |
| Schedule details and timing | Opens or closes the ids and exact interval | A disclosure |

Empty and failure copy: "Reading schedules" while loading. "Schedules unavailable" / "Choose Refresh to try again." on failure. "No schedules" / "No schedules are available for the agents you can access." when the graph is empty. A card has the kicker "REPEATING TASK" or "ONE-TIME TASK" and the goal's objective as its title ("Goal is not present in this bounded graph" when the graph lacks it). Its state chip reads "enabled" or "paused". Rows are Agent (the name), Next due, and Repeat ("One time", or the interval in the two largest units, such as "1 hour 30 minutes", with " …" when something smaller remains). The **Schedule details and timing** disclosure lists Schedule ID, Agent ID, Goal ID, Interval (nanoseconds), and Revision.

### What happens next

A dispatched run appears on Active and, for its owner, on Chat → Process.

### Requires

The work-operations module.

### Source read

- `work-operations-workspaces.js` · the schedules renderer, `formatScheduleInterval`
- `orchestration-workflow-panel.js` is the Workflows section on Chat → Process, including Model recovery. It is not this page.

## Inbox

> **In plain words.** The messages sent to the selected agent. Each agent has its own inbox. **Use it to:** read messages, newest first, and page back to older ones. **Next:** Chat → Team to send a message.

Route: `#/work/inbox`
Section: Start / Work
Renderer: `app.js` · `renderWorkInbox`, `renderWorkInboxSnapshot`
Opened from: the Inbox tab

### What this page is for

The typed mailbox for the selected agent. The navigation title is "Agent messages". Its description says to read the selected agent's inbox, to use the older-message controls to page back, and that messages belong to each agent rather than one shared inbox. Newest page first. Messages stay chronological and permission-scoped. This inbox is separate from Operations → Respond.

### What you see

The agent selector from Chat, then "Selected agent’s messages". Kicker: "AGENT INBOX · READ ONLY". The page says "Read messages sent to this agent. Use the page controls for older messages; other agents have separate inboxes." Once a page is loaded, a line reads "<agent name>'s inbox · <n> messages on this page".

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh page | Rereads the mailbox (`readInbox`, up to 50 messages). The label is "Refreshing..." while loading | Disabled while loading, and while no agent is selected |
| Return to newest | Clears the older-page cursor | Shown only when you have moved off the newest page. Disabled while loading |
| Read older messages | Loads the next older page | Shown only when the page reports older messages. Disabled while loading |

Empty and failure copy:

- No selection yet: "Opening Rocko…" / "Choose an agent to load its inbox."
- Loading: "Reading the selected mailbox" / "Loading the newest messages you have permission to read…".
- Error: "Selected mailbox unavailable", with the error or "The inbox could not be loaded."
- Nothing loaded: "No mailbox page loaded" / "Use Refresh page to load this agent’s information again."
- Newest page with no messages: "No messages on this page" / "No messages on this agent’s newest inbox page."
- Older page with no messages: "No messages on this page" / "No messages on this older page."
- A failed refresh that still has a page says "Refresh failed; last validated mailbox page retained." and the error.

A closed **Inbox status and IDs** disclosure lists Agent ID, Mailbox revision, Next sequence, Messages on this page, Page cursor ("newest" or a sequence), Older messages (yes or no), and Read state (or "refresh failed / last validated page retained").

The list is named "Chronological messages on this mailbox page". Each message is a card labeled "<Type> / sequence <n>" with the message id and a state chip (green for acknowledged, red for rejected or expired, otherwise blue). Rows are From and To (agent names), Visibility, Artifacts (a count), Created, and Deadline ("none" when there is none). A disclosure reads "View message payload" and holds the payload as JSON, cut at 2,048 characters with the title "View message payload (display truncated)" when it is cut. A payload that cannot be written as finite JSON shows "Payload could not be rendered as finite JSON."

### What happens next

A card shows only how many artifact references a message holds. There is no link on the card, so open a file from Media or from Chat → Files & results. A message does not by itself start a recovery. Recovery stays on the page that offers it.

### Requires

A selected agent. The empty mailbox lines are quoted above.

### Source read

- `app.js` · `renderWorkInbox`, `renderWorkInboxSnapshot`

## History

> **In plain words.** A search of older work you are allowed to read. **Use it to:** find something from the past and open its saved content. An empty result does not mean anything was deleted. **Next:** Chat → Checks covers only the selected agent.

Route: `#/work/history`
Section: Start / Work
Renderer: `work-operations-workspaces.js` · `history`
Opened from: the History tab

### What this page is for

Search across the portfolio you are allowed to see, then open the saved content of a match. The navigation title is "Find older work". Its description says to search saved work you have permission to read, then open a match to recall its contents, and that an empty search does not mean the history was deleted. Chat → Checks is the selected agent. This tab is the wider search.

### What you see

The search and the Saved work disclosure below. Both are already quoted in Controls.

### Controls

Kicker "HISTORY", heading "Search past conversations and work". The line under it says "Find saved messages and job records you have permission to read. Open a result to read its saved content."

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| History query | Search box. Placeholder "Search messages, projects or jobs". Max 4,096 characters | A query outside 1–4,096 matching characters sets "Enter 1–4096 characters to search permission-scoped history." |
| Search | Trims the query, rereads archive verification, then runs `/history?action=search` with a limit of 50. Enter in the box does the same. The label is "Searching…" while the search runs | Disabled while searching |
| Refresh archive | Rereads capabilities and archive verification. The label is "Updating search…" while loading | Disabled while that read is loading |
| Open saved content | Loads the canonical document for that hit. The label is "Opening…" on the hit you chose | Disabled while any recall is loading |

A closed **Search index details** disclosure lists Archive verified (Yes, No, or Unavailable), Generation, Streams, Documents, Permission scoped, and Canonical receipts (the last two "Yes" or "Unavailable"). The results panel is headed "<n> matches on this page" and says "More matches exist; refine the search." when truncated, or "All matches for this search are shown." Each hit shows its excerpt and Agent, Stream, Sequence, Event, Occurred, and Receipt. The panel also reads capabilities and verification when the page opens, and again when you return to a hidden tab. An empty page says "No matches" and "Try different words or refresh the archive. Only records you have permission to read are included." Opening a hit shows the "EXACT RECALL" panel, titled "<event type> · sequence <n>" (or "Canonical evidence document" while loading), with "Recall is permission-scoped and cross-checked against the selected search hit's stream, sequence, hashes, and receipt." While loading: "Loading saved evidence…". On failure: the error, or "Exact recall failed." The recalled panel shows agent, stream, sequence, event hash, payload SHA-256, content SHA-256, and receipt, then the content as JSON. A new search clears the recall.

Under that search, the same page appends the disclosure **Saved work** from `execution-history-panel.js`. The same disclosure is also on Chat → Context, scoped to the selected agent. On this Work page it is created without an agent id, so the search is the wider history call. Its line is "Search saved tool inputs, results and agent outputs. Open a result to inspect its verified content."

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Search saved content | Placeholder "Find in saved content". Max 4,096. The accessible name is "Search saved content" | The buttons below stay disabled while a read is in flight |
| Saved work type | All saved work, Tool inputs, Tool result, Tool failure, or Published output | Same |
| Saved work operation ID | Optional. Placeholder "Operation ID (optional)". Max 192 | Same |
| Browse | Searches with `action=search_execution` and a limit of 16. Enter in the form does the same | Disabled while busy |
| Refresh | Runs `refresh_execution` for the operation id, when one is filled, then the same search | Disabled while busy |
| Open | Recalls that hit with `action=recall_execution`, offset 0, limit 4096 | Disabled while busy |
| Next results | Continues with the page cursor | Shown when the page has a next cursor. Disabled while busy |
| First page / Next page | Walks the recalled bytes. A page holds at most 16,000 bytes | First page appears after you have moved forward. Next page appears while more bytes remain |
| Close evidence | Clears the open recall | Disabled while busy |

While a read runs, the status is "Reading and verifying saved work…". Otherwise it is "Coverage is partial. Refresh checks more saved work; enter an operation ID to focus the update." A failed read says "Saved work could not be verified or read. Refresh and try again." A page with no hits says "No matches in this batch. Continue to check more saved work." when another cursor exists, and "No matches in the indexed records checked. Refresh can discover more saved work." when it does not. A card title is the type plus the tool id, or the role id when the tool id is empty. Status `prepared` shows "Inputs saved; outcome listed separately". Status `recorded` shows "Saved". The other statuses are shown as stored: succeeded, failed, or indeterminate. **Source details** lists owner, operation, and attempt. An open recall is headed with the type label and shows the content. **Verification** says Canonical JSON or Saved UTF-8 artifact, the byte range, and the receipt SHA-256. A record the panel accepts is at most 2,097,152 bytes. Switching the Context agent clears this form. Leaving the page suspends the read.

### What happens next

A selected sequence opens its stream, receipt, and evidence.

### Requires

Permission for the range you search. An empty history query and an empty Saved work page use the lines above.

### Source read

- `work-operations-workspaces.js` · `historyRenderer`
- `execution-history-panel.js` · `createExecutionHistoryPanel`

## Figures worth capturing

- Active with one task row and the detail panel open, cancel still on the review step so both "Review cancel" and the detail are understandable. A second frame after review, with "Cancel reviewed operation" visible, if you can stage it on safe data.
- Agents showing Master Rocko at the top of the tree and one delegated agent indented under it, with the **Open chat** buttons and the Find box in frame.
- Inbox for the selected agent, newest message in frame, with an artifact reference if one exists.
- History with the Saved work disclosure open, Browse visible, and no secret or local path in a result card.
- History with a query and one result selected, the recall panel open.

Use sample task names that are obviously fixtures. Leave real customer text out of the crop.
