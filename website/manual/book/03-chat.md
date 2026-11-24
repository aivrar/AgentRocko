# Chat

> This chapter describes Chat in the development build, read from source on 2026-10-30. Source details appear under each page. The build is under construction, so labels can change.

> **In plain words.** Chat is where you talk to one agent. The tabs next to it show that agent's plans (Process), helpers (Team), memory (Context), files (Files & results), checks, and settings (Manage). Start with the first tab and ignore the rest until you need them.

Chat is where you talk to the agent you have selected, and where you follow that agent's work. The section eyebrow is "YOUR AGENT". Master Rocko is the top-level agent, shown as "Coordinator" in the Agents directory. Each other agent has its own saved space (the source calls it a capsule). That space owns the transcript, the Canvas, the team, the context, the files and results, and the checks.

Start with [Chat](#chat) for messages and approvals. Use [Canvas](#canvas) for visual work, [Process](#process) for plans and running work, [Team](#team) for who is doing the work, and [Context](#context), [Files & results](#artifacts), or [Checks](#evidence) to inspect saved work. [Manage](#manage) holds the selected agent's settings: model connection, status and permissions.

The eight tabs are views of that agent. Opening Canvas, Process, Team, Context, Files & results, Checks, or Manage does not create a new agent and does not switch the transcript. To talk to someone else, use the agent selector on the Chat tab. Master Rocko and each other agent keep separate transcripts across navigation and restart.

Work, in the next chapter, looks across all agents. Chat → Process and Chat → Team stay on the one agent you selected.

The conversation shell, before the handle mounts, can show "Opening conversation…", "Connecting to Rocko…", and **Retry conversation**. The transcript itself appears once that handle (`mountConversationHandle`) has mounted. Module failure uses the window line "Workspace could not open" from chapter 01.

## Chat

> **In plain words.** Where you talk to your agent. **Use it to:** pick an agent, type a message, watch the reply arrive, and approve or refuse anything it asks permission for. **Next:** the other Chat tabs show that same agent's plans, helpers, memory and results.

Route: `#/chat/conversation`
Section: Start / Chat
Renderer: `app.js` · `renderConversationFoundation`, `mountConversationHandle`, `orchestratorSelector`
Opened from: Home → Open Chat; Welcome → Open Chat; the sidebar

### What this page is for

You send a message to the selected agent and watch the stream. The navigation promise is a retained transcript, with pauses and results that survive leaving the page. Approvals stay on this conversation. Artifact chips that the reply produces open in Media.

### What you see

From top to bottom, once the handle has mounted:

1. Agent bar. The label is "Agent" and the hint is "Choose whose work to view." The select's accessible name is "Selected agent", and its tooltip is "Choose an agent. To open an unlisted agent by ID, use Chat > Manage." While the directory is empty the only option is "Resolving Rocko..." and the select is disabled. When the directory has more than ten agents, a filter box (placeholder "Find an agent", accessible name "Filter available agents") narrows the list. On the Chat route the bar also has **New agent**. The **Open by ID** disclosure is shown only on Chat → Manage.
2. Conversation header. Kicker "CONVERSATION", the agent name, and "Messages and work stay with this agent." A status chip starts as "Loading". The count sits beside the name and reads "0 retained messages" on an empty transcript. The buttons are the status chip, **Refresh**, **Stop response** and **Change model**, plus the side-canvas toggle described below.
3. A team-workflow strip, hidden until there is delegated work. It has a "Team workflow" select and **View work**.
4. An approval panel, hidden until a turn needs approval. The banner is "Approval needed".
5. The transcript, a log named for the capsule.
6. The composer. The label is "Message" plus the capsule name. The placeholder is "What would you like to do?"

The status chip shows one of these phase labels: Not loaded, Loading, Ready, Working, Stopping, Checking activity, Activity unavailable, Responding, Checking result, Waiting for approval, Result unconfirmed, Unavailable. (They come from `conversationPhaseLabel`.) A routing notice can appear under the header with **Review routing**, which opens Chat → Manage; see [Routing notice](#routing-notice). Two failures use their own words: "Update model routing" and "Session policy blocked".

Assistant replies render as markdown after the stream finishes. Your own turns stay plain. Artifact actions under an assistant message open `#/media/player` with that artifact id. The destination label passed in is "Media".

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Selected agent | Switches the page to that agent's transcript (it sets `selectedCapsuleId`) | Disabled while the directory is empty ("Resolving Rocko...") |
| New agent | Opens the New agent dialog (see [Finding and creating agents](#finding-and-creating-agents) below) | Shown on the Chat route only |
| Change model | Opens the Change model dialog for this agent (see below) | — |
| Open by ID / Agent ID / Open agent | Resolves a capsule id through `orchestratorClient.resolveCapsule` and selects it. Placeholder "Agent ID". Shown on Chat → Manage | Disabled while the lookup is in flight ("Opening agent..."). A bad id shows "Enter a valid agent ID." A failed resolve shows the error, or "Agent could not be opened." |
| Refresh | Rereads the conversation | Disabled while the conversation is loading, streaming, cancelling, or reconciling |
| Stop response | Cancels the active response | Disabled unless the page is allowed to stop (`stopAllowed`) |
| View work | Opens `#/chat/process` with the selected team workflow | Does nothing if that workflow is no longer in the list |
| Review request | Opens the exact tool-approval inspector | Hidden after the review is open. Becomes "Review request status" when authorization is already saved |
| I approve the request shown. | Confirms the exact request now on screen | Hidden until you open the review. Disabled when the turn has expired |
| Approve and continue | Calls `approve` for this request only | Hidden until the review is open. Disabled until the checkbox is set. The label becomes "Continue approved request" when authorization is already saved, and that button starts enabled |
| Load earlier | Loads older retained turns | Hidden when no older turns are reported. Disabled when the current view cannot load more; if older turns remain but the view has reached its limit, the label changes to "Search older messages" and the tooltip says "Older messages are saved. Search them in Work > History." Otherwise the tooltip is "Load the previous messages in this conversation" |
| Add setup request | Appends a pending setup draft from Welcome or Connect and keeps your text. The notice says "Your draft is preserved. Add the setup request when ready." | Disabled when appending the pending request to your current text (with a blank line between) would pass 49,152 bytes. The notice stays until you shorten the draft or dismiss the request |
| Dismiss setup request | Drops the pending setup draft | — |
| Message box | Holds your draft. Enter sends. Shift+Enter inserts a line. The help line says "Enter to send · Shift+Enter for a new line" | Disabled when the transcript is not retained |
| Send | Submits the trimmed draft | Disabled when the connection notice is showing, when sending is not allowed (`sendAllowed` is false), when the draft is empty, when it is over 49,152 bytes, or when the local-preview field is invalid |
| Execution mode | `approval_guided` ("Ask before actions", the default) or `full_auto` ("Full auto") | — |
| Automatic action limit | 1, 4, 8, 16, 32, 64, or 128 automatic actions. Default 32 | Hidden unless the mode is Full auto |
| Allow public web research for this message | Lets queries and public page requests leave this device. They share the action limit | Hidden unless the mode is Full auto. Cleared when you return to Ask before actions |
| Local preview origins | Comma-separated origins, placeholder `http://127.0.0.1:8000`. The hint says these control only those previews, with read-only network requests, and that origins must already be configured | Hidden with the automatic limit. An invalid value disables Send and reports the validator message |
| How modes work | Opens this text: "Full auto runs permitted creative actions, bounded work in projects created by Agent Rocko from this conversation, explicitly granted coding work and additive AI connection setup. It may save one private inactive skill proposal from this agent's finished work, retaining up to 32 KiB of source output even if that work is later archived. Skill publication, activation and added permissions still require their separate reviews. Up to four small connection checks may use provider credit. Existing connections and primary AI choices still need approval to change. A producer checkpoint is not independent review." The line that stays visible reads "This message only. Downloads, installs, paid media, destructive actions and stopping runtimes still ask. Connection checks may use credit." | — |
| Allow isolated builds | Shows the code-version limit, the help line, and Review saved work. It sits in the "Code changes and testing" disclosure | Disabled when sending is not allowed |
| Maximum code versions for this request | 0 ("Review saved changes only") through 8, each option reading "Up to N code version(s)". Default 3. The help says "Allows code versions, tests and independent review for this message. Installation still needs separate approval." | Hidden until isolated builds are allowed. Disabled when sending is not allowed |
| Review saved work | A list of candidate ids, one per line, up to 8 (placeholder "Candidate IDs from an earlier task, one per line (up to 8)"). The help says "Allows independent review of these candidates. It does not allow rebuilding or installation." | Hidden until isolated builds are allowed |
| Allow qualification of saved candidates | Also runs fixed qualification and baseline checks for those ids. The help says no rebuilding or installation | Same gate as the saved-work list |

The byte counter stays hidden until the draft reaches 80 percent of 49,152 bytes. That limit is 48 KiB (`MAX_PROMPT_BYTES` in `conversation-client.js`). A setup handoff is refused before it is staged when the prompt is empty or longer than 4,096 bytes, and also when it is longer than that prompt limit. **Dismiss setup request** drops it.

**Saved automatic permissions** starts "Open to inspect or revoke automatic permissions." **Refresh automatic permissions** reads them, and the line is "Reading automatic permissions...". Each row shows the state, the automatic attempts used, and the request id. Public research adds "Includes public web research within the same action limit." Local previews add "Local preview controls: " and the origins. **Revoke automatic permission** is offered for an active or exhausted grant. While it runs: "Revoking automatic permission...". After a read: "Revocation stops future automatic actions. It does not undo completed work or cancel a job already running." A failed read says "Automatic permissions unavailable: " plus the error. A failed revoke says "Revocation unconfirmed: " plus the error. **Earlier automatic permissions** appears when another page exists. The buttons stay disabled while a read runs.

**Workspace permissions** says "For the next message only. Work stays in this copy. No promotion or installation." The idle line is "Open to inspect this conversation’s workspace and saved permissions." The checkbox is "Allow edits and tests for the next message". It stays disabled until a saved-permission read has finished, a workspace copy exists, send is allowed, and no isolated-build draft is set. With no copy, the line is "Create a workspace copy and open its conversation to allow edits." With a copy, it is "Copy: " plus that id. Editable files use the placeholder `src/module.py` and `tests/test_module.py`, and the help says paths are relative to the copy, one per line, and an empty list means no file edits. **Files allowed for deletion (optional)** (placeholder "Only named Editable files; leave blank to disallow deletion", at most 32 paths and 16 KiB) must list only files that are also under Editable files, or the page reports "Files allowed for deletion must also be listed under Editable files." Write attempts and Test attempts run from 0 to 32 and start at 2 and 1. **Add test command** adds Python arguments, one per line, starting as `-m`, `unittest`, and `discover`, plus Timeout (seconds) from 1 to 30, starting at 20. The help says Python runs offline with 256 MiB memory and 16 processes, that each line is one exact argument, and that failed attempts count toward the limits. The button is disabled at 8 commands. **Remove command** drops one row. **Refresh permissions** says "Reading saved permissions…". An empty page says "No saved permissions on this page." With rows: "Saved permissions shown below. Revocation stops future effects; it does not undo completed work." A grant waiting on a message is labeled "Waiting for message" and says its message was never received. **Use remaining permission for next message** continues that grant. **Use new permission instead** clears the continuation, and the notice says the files, commands, attempt counts, and expiry stay shared and nothing is renewed. **Revoke permission** is offered for an active grant and for one waiting on a message. **Earlier permissions** appears when another page exists. A failed read says "Permission status unavailable: " plus the error. A corrected draft says "Permission draft corrected." Turning the checkbox off says "Permission disabled for the next message."

A finished assistant message is drawn as a small Markdown subset: bold, inline code, fenced code, bullet lists, numbered lists, and an `http` or `https` link. A link opens in a new tab, carries no referrer, and its accessible name is the label plus the address. Images are left as text. A reply longer than 65,536 characters, or longer than 512 lines, stays literal text. Formatting stops after 512 inline pieces.

The activity strip stays hidden until a turn has activity. Its status starts at "Ready", then shows "Working", "Turn complete", "Approval needed", "Request failed", "Request stopped", or "Result unconfirmed". A saved turn times itself as "Saved turn". Otherwise the time line counts elapsed time, tool count, and issue count, and adds "Last activity <time> ago" when a running step has been quiet for more than 15 seconds. **Details** opens a dialog titled "Turn activity".

| Control | What it changes |
| --- | --- |
| Turn activity history | Latest turn, then earlier turns. Hidden until there are two |
| Issues only | Hides steps that are not failed, unconfirmed, or waiting. Pressed while that filter is on. An empty filter says "No issues reported in this turn." |
| Saved evidence | Opens `#/chat/evidence` |
| Copy debug report | Copies a report. While it runs: "Collecting report...". Success: "Report copied" |
| Download debug report | Downloads `agent-rocko-debug-<time>.json`. Success: "Report downloaded". A failed copy says "Could not copy; use Download debug report" |

The list is named "Model and tool activity". A step with no extra text says "No additional details for this stage." The note says "Recent activity stays here while this conversation is open. Expand a step for arguments and result references." When older steps were left out: "<N> earlier activity entries omitted from this view. Full receipts remain in Operations." A saved turn says "Open Saved records to inspect this turn after a restart."

**Saved records** says "Recorded model and tool events. Preparation alone does not prove completion. CLI-internal steps may not have individual Agent Rocko receipts." **Reload saved records** and **Next records** stay disabled while a read runs. The status is "Reading saved records…". With no tool records: "Saved turn summary. No Agent Rocko tool-operation records are available for this turn." Otherwise: "Read records <start>–<end> of <total>." plus "More records available." or "End of saved records." A failed read says "Saved activity could not be verified or read. Reload to try again." **Summary details** holds the raw summary. The first summary line is Response complete, Request failed, Request stopped, Approval needed, Outcome unconfirmed, Request accepted, or Saved turn. A final model line can add the observed model, a duration, input tokens, output tokens, and "Metrics cover the final model call."

While the agent is still working, the waiting line can be "Review the request to continue.", "Stopping; waiting for the saved result…", "Checking saved activity…", "Opening the conversation…", "The agent is working; waiting for recorded activity…", "Waiting for model response · <label>", "Running · <label>", "Preparing the next step… Last activity: <label>", or "Preparing your request…".

A turn that has no finished assistant message names its own state. Waiting for exact approval. Durable outcome unresolved, with "Refresh the retained transcript before deciding what to do next. This prompt will not be replayed automatically." Team result queued, or Accepted without terminal evidence. A failed turn uses Step limit reached, Time limit reached, Response limit reached, Context limit reached, Response format error, No model response, Model run failed, Connection rejected (or "Provider request limit" for an HTTP 413 and "Provider rate limit" for an HTTP 429), Task timed out, Model capacity unavailable, Agent run failed, or Turn failed. The matching explanation is the one in `requestFailureExplanation`. When that function has no sentence, the line is "This turn stopped before completion. Review saved activity for completed work and failure details before retrying." A failed turn that still has an accepted team result says "The team's accepted result is saved. Rocko could not finish reporting it here. You can view the saved result without running the work again." and offers **View saved result**. A cancelled turn says "Turn cancelled" and "This request is recorded as cancelled in the saved conversation." A failed or cancelled turn can also show **Copy message to draft**. It copies the text only; it does not send it or reuse an approval, and it refuses with "Your draft is not empty. Keep it or clear it before copying an earlier message." when the box has text (a failed copy says "Could not copy this message to the draft. Your existing draft is unchanged."). The note beside it says "Review earlier actions before sending again: some may have completed or have an unknown outcome." and that sending uses your current execution settings. **Saved work from this turn** says completed actions are recorded and background jobs may still need a status check. A background runtime card says "Background runtime request finished" or "Background runtime request needs attention", and **View runtime updates** opens Settings → System. When cleanup is required: "Installation recovery needs inspection before retrying." Otherwise: "Open Runtime updates for the saved result. This notice grants no additional permissions."

The team strip, when delegated work is available and has workflows, joins Queued, Team working, Returning results, Finishing, and Cleanup needed. When the helpers cannot be read and some work is known, it says "Could not check helpers; use Refresh to try again".

If the draft contains an explicit key line, Send runs `endpoints.chat_keys` before the model sees the text. `endpoint-key-intake.js` matches a line that begins with "API key:" or "API keys file:", a short set of named provider key phrases, and an assignment named `HF_TOKEN`, `CLOUDFLARE_API_TOKEN`, `GITHUB_MODELS_TOKEN`, or ending in `_API_KEY`. Ordinary chat makes no extra request. The call allows 15 seconds. The turn on screen is masked first, replacing the secret text with "[saving API key]". On a confirmed intake of 1 to 12 credentials, with `secret_included` false, the text that is sent is the prompt the service returns. Anything else stops the send with "API key intake was not confirmed. Inspect Connections before sending again." This manual does not include a key, a token, or a sample line with a secret filled in.

Approval copy starts as "Approval allows only this request and expires after 15 minutes." While the review is open the line counts down: "This turn has N seconds left. Approving allows only this exact request." At zero: "This turn expired. No new approval can be saved. Stop this response, then send a new request to continue from saved work." When the service has closed the expired turn, the message is "This turn expired and is closed. Send a new request to continue from saved work."; when closing waits for active work in the same session it is "This approval expired. Closure is waiting for active work in this session; refresh after it finishes. Nothing was approved or executed." A request that reaches Send without a saved approval reads "This request needs approval before it can continue." A Stop that arrives while the conversation is busy says "Conversation is busy. Try Stop response again." The inspector shows Tool, Invocation, Operation, Role, Skills, and three SHA-256 lines under "Exact arguments".

A setup notice, when Welcome or Connect has parked a request, says "Your draft is preserved. Add the setup request when ready."

**Side canvas** sits in the conversation header with Refresh and Stop response. The pane is named "Chat Canvas" and is headed "Canvas". Opening it shows "Opening Canvas...". A failure shows the error, or "Canvas could not open.", and **Retry**. **Close** is named "Close chat Canvas". Escape closes the pane. **Open full workspace** opens `#/chat/canvas`. The pane loads the same Canvas renderer with compact mode on.

Compact mode draws the companion, not the full plane. The item menu is named "Canvas item". Its options are the node titles. With no items the only option is "No items yet" and the menu is disabled. **Refresh** is disabled while the canvas is busy. The status line is "Live updates · Revision N", or the sync error when one is set. When the lifecycle is anything other than active, a notice says "This Canvas is read-only. Open the full workspace to manage it." The selected item's title is its node title. An artifact uses the artifact preview and starts that preview when the selected id changes. A web page uses the browser panel described under Canvas. Any other kind uses the node body. That body hides **Open externally** only when it is called in compact mode. The companion calls it without that flag, and web pages do not go through it. With nothing selected, the empty heading is "Room for your work" and the line is "Canvas items appear here as they are saved. Add a page or note to get started."

**Add page or note** is a disclosure. Type is Web page or Note. Title allows 120 characters. URL or note allows 4,096 characters and is required. **Add to Canvas** stays disabled while busy and while the canvas is not active. A successful add notifies "Added to Canvas." A web page that fails validation says "URL nodes require a valid public HTTP(S) reference". The companion also appends **Add workspace file**. When a workspace-copy id is already filled, the disclosure reads **Add file from workspace copy**. The full workspace opens that disclosure only when a file was handed in from outside compact mode. **Workspace file** allows 1,024 characters. The placeholder is "reports/result.md". The help says "One nonempty file, up to 16 MiB. The original stays unchanged." **Workspace copy ID (optional)** allows 256 characters. Its help says "Leave empty for Rocko's managed workspace. A copy requires permission to read its current saved files." **Label (optional)** allows 120 characters. **Inspect file** stays disabled while busy or while the canvas is not active. While it runs, the notice is "Inspecting workspace file...". A ready file says "Current file ready to add. Its hash identifies these bytes, not an earlier review approval." The review line is the path, the byte count, the media type, and the SHA-256. A copy adds "Copy <id>. Current bytes; no earlier approval is claimed." Editing the path or the copy id clears that review. **Add file to Canvas** stays disabled until a review exists. While it runs, the notice is "Adding verified file...". Success is "File added to Canvas." Changing the path after review says "Inspect the selected file before adding it." Other refusals: "Inspect the file before adding it.", "The file changed since it was opened. Open the current copy file again before adding it.", "The inspected file does not match the selected path.", "Workspace copy identity changed.", "Workspace file review is invalid.", and "Canvas file receipt is invalid." A conflict says "The file or Canvas changed. Inspect the file again before adding it." A canvas save, including an added page or note, says "Saving Canvas..." while it is in flight. A paused live update on the companion says "Updates paused. Retrying connection..."

The split appears when the stage is at least 850 pixels wide. The pane starts at 440 pixels, stays between 340 and 800, and leaves at least 490 pixels for the transcript. The width is stored as `ar.chatCanvas.width`. The separator is named "Resize chat Canvas". Arrow keys move it 20 pixels, Shift plus an arrow moves it 50, Home goes to the minimum, and End goes to the maximum. Below 850 pixels the two sides take turns. **Show chat** appears in that focused view, and the header button reads **Back to Canvas** until the canvas is showing again. Closing returns the button to **Side canvas**.

The execution mode, research, preview-address and code options, the execution grants and the workspace permissions sit together in a closed **Message options** disclosure under the box. It opens by itself when one of them is already in use.

#### Finding and creating agents

When the directory has more than ten agents, **Find agent** offers a name-or-ID search and **Show all agents**. Rocko and the current selection stay in their own group; the other groups can include agents waiting, recently failed, or recently viewed or updated. The list holds saved agents, not just running ones.

**New agent** opens a short creation form. Choose an agent profile or a custom agent, supply a name and an optional purpose, select an available model, then choose **Create and open chat**. The dialog describes the new agent's inherited or profile-based access. Workspace edits still require the permission offered in Chat. Creating the agent opens its fresh conversation; the dialog says it does not begin work until you send a message. If creation is unconfirmed, the retry continues the same request rather than intentionally creating a second agent.

#### Change model

**Change model** (here and on Chat → Manage) reads the configured connections and lets you select a model for future work with **Use for next request**. It states that already-started chat requests and currently running workflow rounds keep their model; later rounds and new work use the new selection. No restart is required for this selection. Availability and capacity are checked when work starts, and independent review still needs an independent reviewer.

#### Routing notice

The page asks the service for a read-only routing snapshot for the selected agent's conversation when it opens, when you press Refresh, and when the window becomes visible again (`conversation-routing-preflight.js`). The result is advisory, and the page says Send still checks the current policy on the server. A notice with **Review routing**, which opens Chat → Manage, appears in three cases:

- The conversation needs its routing updated: it asks you to open Manage to review the update and refresh Chat, and says your draft and options are preserved.
- The update is blocked by unfinished work or by a system change: it asks you to review unfinished work in Manage, or to use a new conversation after a system change.
- The conversation uses older system instructions and cannot continue: it asks you to copy your draft and use **New agent** to start another conversation, and says this agent's history stays saved.

If the snapshot cannot be read or does not match this conversation, the notice says it could not check the agent's instructions, and still offers **Review routing**. No notice appears when the status is current or uninitialized.

### What happens next

A finished reply stays in this transcript. A file the agent produces is an artifact. On a finished assistant message, the group "Artifacts mentioned in this response" lists up to four ids found in the first 65,536 characters. Each button is labeled "Open in Media" (with " · Item <n>" added when there is more than one), its tooltip is the full id, and its accessible name is "Open referenced item <n> in Media". An id counts only when `sha256:` (or `sha256%3A`) is followed by 64 hex characters and is not glued to other letters, digits, or underscores. A button opens the matching artifact in Media → Player. Where the same list is drawn for a workflow result the buttons read "View workflow result" instead. Team-result, creative-job, and render cards can link to their saved work; their status does not certify the quality of the output. An approval shown here covers the exact request on screen and expires. Full auto has its own limits and permissions, described above.

### Requires

A connected model if you expect a generated reply. The page still opens so you can see the empty transcript and the connection path. Connect from Welcome or from `#/models/connect`.

Browser research is a Canvas tool and needs the optional component `tools.browser-control`. It is not installed by default.

### Source read

- `app.js` · `renderConversationFoundation`, `mountConversationHandle`, `orchestratorSelector`, `conversationPhaseLabel`
- `conversation-client.js` · `MAX_PROMPT_BYTES`, and the send path that calls `prepareEndpointKeyPrompt`
- `endpoint-key-intake.js`
- `chat-canvas.js` · `mountChatCanvas`
- `canvas-workspace.js` · `renderCompanion` for the compact pane
- `chat-artifact-actions.js` · `renderChatArtifactActions`
- `chat-markdown.js` · `renderChatMarkdown`
- `saved-chat-activity.js` · `createSavedActivityPanel`, `conversationWaitState`, `requestFailureTitle`
- `setup-chat-bridge.js` · `createSetupChatBridge`
- `agent-picker.js`, `new-agent-dialog.js`, `model-switch-dialog.js` · the agent selector filter, New agent, and Change model
- `conversation-routing-preflight.js` · the routing notice
- `ui-states.js`, `page-guides.js` · the loading and error panels and the page titles
- `debug-report.js` · the copy and download buttons. The report body is not copied into this chapter
- `execution-grant-panel.js` · `createExecutionGrantPanel`
- `workspace-task-permissions.js` · `createWorkspaceTaskPermissions`
- Backend to cite, not to narrate line by line: `orchestrator_fabric.py`, `conversation_authority.py`, `conversation_branches.py`, `model_harness_runtime.py`, `mediated_tool_registry.py`

## Canvas

> **In plain words.** The agent's visual workspace, for layouts, versions and app previews. **Use it to:** arrange and keep work you are developing with this agent. Each agent has its own Canvas. **Next:** saved files from it show up under Files & results.

Route: `#/chat/canvas`
Section: Start / Chat
Renderer: `canvas-workspace.js` · `createCanvasWorkspaceRenderer`
Opened from: the Canvas tab; **Open full workspace** on the side canvas

### What this page is for

Canvas is this agent's visual workspace: layout, versions, selections, and saved-file references. It is keyed to the selected agent. It is not a single board shared by every agent. The navigation title is "Organize and try your work".

### What you see

Opening says "Resolving the selected workspace..." and "Opening this agent’s saved Canvas…". If the agent id is still null, the error is "Rocko is still starting. Wait a moment, then refresh." A failed open says "This Canvas could not be opened." with a plain-language reason, and **Retry**. With no snapshot: "No Canvas is selected." and "No saved Canvas was found for this agent and session."

Once a snapshot exists, the kicker is "CANVAS", the heading is the canvas name, and the line is "Organize notes, pages and saved outputs for this agent." A chip shows the lifecycle. Counts are Items, Links, Groups, and Version. **Refresh** is disabled while busy or while the view is suspended. A **Fit content** button centers and scales the view without moving any item (tooltip: "Center and scale the Canvas view. Item positions stay unchanged; very distant items may still require panning."); success says "Canvas view fitted. Item positions are unchanged.", a conflict says "Canvas changed. The view was refreshed; try Fit content again.", and a view without edit access says "Changing this Canvas view requires edit access. You can still inspect its contents." An archived canvas says "This Canvas is archived and read-only. To edit it again, open Canvas settings and choose Reactivate Canvas." A deleted canvas says "This Canvas was deleted and is shown only for its saved history." The plane is named "<name> visual workspace". Dragging a node notifies "Node position saved."

### Workspace controls

The name-and-view editor and the lifecycle editor sit in a closed **Canvas settings** disclosure.

**Reset view** sets the viewport to x 24, y 24, zoom 1, and notifies "Canvas viewport reset." It stays disabled while busy and while the canvas is not active. **Refresh** while running says "Refreshing Canvas...". On success the notice is "Canvas is up to date."

**Canvas name and viewport** holds Name (max 256), Viewport X, Viewport Y, and Zoom from 0.01 to 64 in steps of 0.05. **Save view** stays disabled while busy and while the canvas is not active. Success notifies "Canvas name and viewport saved."

**Canvas lifecycle** is the archive and delete control. A deleted canvas says "This Canvas was deleted. Its history is kept, but it can no longer be edited." An archived canvas offers **Reactivate Canvas** (busy label "Working..."), disabled while busy or suspended. Its note says "Reactivation restores revision-checked editing without creating a replacement Canvas." Success notifies "Canvas restored for editing." On an active canvas, the checkbox is "Archive this Canvas and make it read-only". **Archive Canvas** stays disabled until that box is checked, and while busy or suspended. Success notifies "Canvas archived and made read-only." Delete asks you to type `delete:` plus the canvas id. The field is labeled "Type delete:<canvas id> to delete" and its help says "Type this Canvas ID to confirm you are deleting the right Canvas. A record of the deletion is kept." **Delete Canvas** stays disabled until the field matches, and while busy or suspended. Success notifies "Canvas deleted after confirmation."

The inspector tabs are Selection, Add, and Graph. With no item selected, Selection is headed "Your Canvas" and says "Choose a saved item above or select one on the Canvas to preview or edit it." An item picker named "Canvas item" (first option "Choose an item to preview") lists items by title; an item without a label is shown as "Untitled app", "Untitled file", "Untitled page", "Untitled link" or "Untitled note". The facts are Canvas, Agent, Session, Revision, and Lifecycle, inside a closed "Canvas technical details" disclosure. A selected node shows its body, then the same form used to edit it. A document node says "This item links to the saved document version. Inline document viewing is not available here." A URL node on the full inspector also gets the browser panel below. The node body shows **Open externally** for a web page on this full inspector, because that call uses compact mode off. The link opens the address in a new tab.

Add is headed "Add to Canvas". The kind menu is Node kind, and its help says "The backend supports note, artifact, document, and URL nodes." The choices are note, artifact, document, and url. A new node starts as a note, or as an artifact when an artifact is already selected elsewhere. Editing a node shows the kind as read-only.

| Field | What it holds |
| --- | --- |
| Label | Up to 256 characters |
| Artifact identity, Web address, or Document identity | Shown for every kind except a note. Up to 2,048 characters. A new artifact node fills the selected artifact id. A web address says "HTTP(S) only. Controlled browsing uses the selected navigation policy." The others say "The saved item’s ID. Adding it to Canvas does not duplicate the file." |
| Reference revision | Shown for a document or a web address. Up to 256 characters. Help: "Leave empty only when the referenced authority permits a current revision." |
| Text, or Annotation | Text on a note. Annotation on the other kinds. Up to 4,096 characters |
| X, Y | The start for a new node is 24 and 24. Step 0.1. The field minimum is −1,000,000,000 |
| Width, Height | A new node starts at 320 by 180. The minimum is 1. Step 0.1 |
| Layer | A new node starts at the current node count. The minimum is 0. Step 1 |
| Provenance labels | Up to 1,024 characters. Help: "Comma-separated presentation labels; not authorization." |
| Permission labels | Up to 1,024 characters. Help: "Visible labels only; they never grant access." |

**Add node**, and **Save node** on an existing node, stay disabled while busy and while the canvas is not active. Success is "Node added." or "Node saved." **Remove node** uses the same disabled gate. It asks "Remove <title>? N incident edge(s) and membership in N group(s) will also be removed by the Canvas authority." Success is "Node and its incident relationships removed." Adding an artifact also shows the workspace-file handoff under the form. A bad reference uses the same sentences as Add page or note, including "URL nodes require a valid public HTTP(S) reference".

Graph lists **Edges (N)**, then **Groups (N)**. Each edge shows its two nodes, with an arrow when it is directed and a dash when it is not. Its label allows 256 characters. **Directed** is a checkbox. **Save** and **Remove** stay disabled while busy and while the canvas is not active. Success is "Edge saved." or "Edge removed." **Add edge** appears once the canvas has at least two nodes. From and To list the node titles, To starts on the second node, Directed starts checked, and the label allows 256 characters. Choosing the same node twice says "An edge must connect two distinct nodes." Success is "Edge added."

Each group shows its id, a label of up to 256 characters, a **Collapsed** checkbox, "N node(s)", and a checkbox for every node. **Save group** and **Remove** use the same disabled gate. Remove says "Group removed; member nodes retained." Save says "Group saved." **Add group** appears once the canvas has a node. Its field is Group label. Submitting with no node checked says "Choose at least one node for the group." A new group starts expanded. Success is "Group added."

The browser panel is headed "Browser". Before a session, the policy menu is "Browser navigation policy", with Public network and Configured private origin. The private choice is disabled when no private origins are configured. Choosing it shows the checkbox "Allow this private site" and the help "The exact origin must be in AR_BROWSER_PRIVATE_ORIGINS when Rocko starts." **Open browser** stays disabled unless browser status is idle, ready, or error, the view is not suspended, and the runtime is available. Page size starts as "Page size · <width> × <height>". Device includes Custom page size plus the saved device names. Width is 320–1920. Height is 240–1080. The help says "Use a narrower width for a readable side preview." With no private origins configured, a note says "Private sites: set AR_BROWSER_PRIVATE_ORIGINS before launch." After a session exists, the buttons are **Update view** (disabled unless status is ready or error), **Screenshot** (disabled unless ready), and **Close browser** (disabled while status is closing).

### App previews

**Add a playable app from a workspace copy** is a disclosure that sits with the workspace-file handoff on the Canvas. It has four fields: App name (optional, up to 120 characters), App workspace copy ID (up to 256), App files (one relative path per line, up to 8,192 characters in all), and HTML entrypoint (up to 256). The help says "Choose all required HTML, JS, CSS and media files. The preview can use only these files; outside network access is blocked. Limit: 32 files, 2 MiB each and 8 MiB total." Editing any field except the name clears the earlier inspection.

**Inspect app files** checks the files. Afterward the form says "<n> files inspected. Publication rechecks every hash." **Add app preview to Canvas** stays disabled until an inspection is current, and while busy. It rechecks every file identity and saves the preview on the Canvas. This is a Canvas item, not a public website deployment.

An app item selected on the Canvas shows a preview panel. Before it is running, the status line says "Waiting for Rocko’s live preview. You can also open the saved app below." **Open app preview** looks for an existing preview and reuses it, or starts one; progress reads "Starting the preview browser…", "Opening the saved app…" or "Preparing the app controls…" with the elapsed seconds and "First use can take longer on slower drives." If none is found the panel says "No running preview found. Open the saved app below to try it here." While it is live the status reads "Live · You and Rocko share this app. Focus the preview to use page hotkeys." The picture of the app is a focusable image; with it focused, letters, digits, Space, Enter, the arrow keys, Home, End, PageUp and PageDown are sent to the app as key presses. Working shows "Working in the shared preview…". A failure says "The preview action could not be completed." (or "Live preview refresh failed."), with a technical-details disclosure when the service reports one. If startup is unconfirmed, check the existing preview rather than assuming that opening another one is safe.

Once live, **Open app preview** becomes **Refresh controls** and **Close app preview** appears. Closing shows "Preview closed. Open the saved app to try it here." The **Buttons, fields and hotkeys** disclosure lists the page's controls. Each row has the control name, an action menu (Click, Enter text, Choose option, Keyboard shortcut, Check, Uncheck, whichever the control supports), a value box for the actions that need one (placeholders "Text to enter", "Option value", and "Key, e.g. Space, Enter or ArrowRight"), and a button named for the action (Click, Enter text, Choose, Press key, Check, Uncheck). The page itself appears as "Page keyboard shortcuts". If the page changes and a control reference goes stale, the controls refresh and you review again before acting. The preview can use only the files you chose.

### Browser on a page

When the browser runtime is still being checked, the panel says "Checking browser availability...". When it is not available, the heading is "Browser unavailable" and the line is "Open Browser setup to check the optional package and its requirements." The details line is the runtime reason, or "The browser runtime is not ready." **Check again** rereads availability. **Browser setup** opens the setup hook when the page has one. A standing line says "View the page and use Page controls to interact. The preview refreshes after each action."

Search & news is available once the runtime is available and the session is idle, ready, or in error. The hint says search reads up to three results from different hosts, temporary sessions close when finished, and page content is untrusted. **Run search** is disabled until the runtime is ready. While running, the label beside it is **Cancel research** and the status is "Searching and reading sources...".

Enter a Search query of up to 500 characters, choose DuckDuckGo, Google, Bing, or Brave, and optionally choose a different fallback provider. Research mode selects Links or Read articles. Search freshness offers Any time, Past day, Past week, Past month, or Past year; the page notes that freshness is supported by DuckDuckGo and Google. Domains can contain up to five names. Fallback runs only if the primary provider fails. Results and article excerpts can be truncated to fit the capture limit.

Browser tools appear after a session exists. Every action button is disabled until the session status is ready or error. Groups:

| Group | What you can do |
| --- | --- |
| Image analysis | Refresh vision models, Describe / read text, Locate on page, Click located point. The hint says analysis never clicks automatically. Click stays disabled until a target was located. Points expire after two minutes |
| Files | Upload files (1–4 artifact ids, 32 MiB total), Download file (1–32 MiB) |
| Recording & export | Start HAR, Save HAR, Start trace, Save trace, Export actions. Exports omit headers, cookies, bodies, and entered values. "Exported scripts are saved for review; Rocko does not run them automatically." |
| Saved page observations | Save observation, Browse observations, Open observation. "Opening an observation does not restore or change the live page." Empty page: "No observations on this page." |
| Saved web recipes | Save recipe, Browse recipes, Preview request. Empty page: "No recipes on this page." A request that needs credentials says "This request requires credentials. Use a separately authorized browser workflow." |
| Diagnostics & request blocking | **Read journal**, **Clear journal**, **Inspect layout**, and **Apply blocks**. Layout selectors accepts up to 12 CSS selectors; blocked hosts accepts up to 32 hostnames. An empty host list removes these blocks, while navigation policy still applies |
| Plan validation | Choose Browser actions or Canvas manifest, enter Plan JSON and Schema JSON, and optionally a previous plan. **Validate plan** checks it; **Compare plan** compares the draft. These checks do not navigate, click, publish, or grant approval |

Image analysis takes a loaded vision model and a question or target, with an optional image artifact for description. Files uses a selected page element and artifact IDs for upload, or a download size limit. Recording exports can retain URL paths even though headers, cookies, bodies, and entered values are omitted. Observations save page text and structure without input values, URL queries, or click references. Recipes use a saved HAR artifact, name and origin; select a request and fill its parameters before previewing its reviewed URL.

Field reference for Search & news and Browser tools, as the development source writes it. Every field is disabled until the runtime is ready.

| Field | Default and limit | Note |
| --- | --- | --- |
| Search query | Empty. Up to 500 characters | A blank or longer query says "Enter a search query of up to 500 characters." |
| Search provider | DuckDuckGo. Also Google, Bing, Brave | |
| Fallback provider | None | Choosing the same provider as the primary says "Choose a different fallback provider." |
| Research mode | Links (search) or Read articles (news) | |
| Search freshness | Any time | Past day, week, month, or year |
| Domains (optional) | Empty. Placeholder "example.org, example.com". Separated by spaces or commas | More than five says "Choose up to five domains." The request asks for at most 12 results and a 90-second timeout |
| Vision model | "Choose a loaded vision model", then each loaded route as "<model> · <n> context" | **Refresh vision models** fills the list. Changing it clears the last result |
| Visual question or target | Up to 2,048 characters | Needed with a model, otherwise "Choose a vision model and enter a visual question or target." |
| Image artifact (optional) | Placeholder "Leave empty to analyse the live page" | Used only by **Describe / read text**. A value that is not `sha256:` plus 64 hex characters says "Choose a valid image artifact ID." |
| Page element | "Choose a file input or download link", then each enabled interactive element as "<name or role or Unnamed> · <ref>" | Missing: "Choose a current page element first." The choice resets when that element is gone |
| Artifact IDs to upload | Placeholder "sha256:… (up to 4, separated by spaces)" | 1 to 4 distinct ids, or "Enter 1–4 distinct artifact IDs from Media or Canvas." Maximum 32 MiB in total |
| Download limit (MiB) | 8. Whole number from 1 to 32 | Otherwise "Download limit must be 1–32 MiB." |
| Script format | Playwright · Python, Playwright · JavaScript, or Gherkin | Used by **Export actions** |
| Observation label | Up to 96 characters | **Save observation** includes page text |
| Observation artifact | Placeholder `sha256:…` | **Open observation** loads it. Saved observations also appear as one button each, with **More observations** when a further page exists |
| HAR artifact | Placeholder "Save HAR above, or enter its sha256:… ID" | Source for **Save recipe** |
| Recipe name | Up to 96 characters | |
| Site origin | Placeholder `https://example.com` | |
| Request | A menu of the recipe's requests as "<METHOD> <path>" | A recipe longer than 64 requests says how many were omitted at the 64-operation limit |
| Parameter · <name> | One box per query parameter, up to 512 characters | Editing one removes the earlier **Reviewed request URL** |
| Reviewed request URL | Read-only, three rows | Appears after **Preview request**, with the preview's own note |
| Layout selectors | Starts as `main; header; nav`; placeholder `main; header; .panel` | Up to 12 CSS selectors separated by semicolons or new lines; up to four matches are returned for each |
| Blocked hosts | Placeholder `ads.example.com, *.tracker.example.com` | Up to 32 names, separated by commas or spaces |
| Plan kind | Browser actions or Canvas manifest | Changing it clears the last result. Validate plan and Compare plan use `plan` or `manifest` accordingly |
| Plan JSON | `{}` | Up to 131,072 characters |
| Schema JSON | A closed empty object schema | Up to 131,072 characters |
| Previous plan JSON (optional) | Empty | Used only by Compare plan. Up to 131,072 characters |

Exported HAR, trace and script files appear below the groups as a download link plus **Add to Canvas**, which is disabled when the page cannot save to Canvas.

The component is `tools.browser-control`. It is not installed by default. Effect actions, including research, navigate, screenshot, and session open, require approval when the agent calls them. The split is in [WRITER-FACTS.md](../WRITER-FACTS.md).

### What happens next

A node that points at an artifact opens the same id in Media. Files placed here can return to the conversation.

### Requires

The canvas module. Browser tools additionally require `tools.browser-control`, which is qualified in the catalog and not installed by default. The qualified browser path in the catalog description is Playwright and the Chromium headless shell. Camoufox is described there as an unqualified fallback. This Canvas page does not install that package. **Browser setup** appears on the unavailable panel only when the page was given a setup hook, and it opens that hook.

### Source read

- `canvas-workspace.js` · `draw`, `renderCompanion`, `renderPlane`, `renderViewportEditor`, `renderLifecycleEditor`, `renderBrowserPanel`, `renderInspector`
- `canvas-client.js`, `canvas-browser-tools.js`, `workspace-registry.js`
- `canvas-managed-preview.js` · the app preview card and its Open, Stop, Refresh buttons
- `canvas-workspace.js` · `renderCanvasFileHandoff`, `nodeForm`, `renderEdges`, `renderGroups`

## Process

> **In plain words.** Shows what this agent plans to do and what it is doing now. **Use it to:** follow a plan, see what is blocking it, and approve or stop steps. **Next:** Work → Active shows the same kind of information across all agents.

Route: `#/chat/process`
Section: Start / Chat
Renderer: `orchestrator-workspaces.js` · `process`
Opened from: the Process tab

### What this page is for

Process shows plans, runs, limits, blockers, and next actions for this agent. The activity stays attached to the agent that owns it. The navigation title is "Plans and running work".

### What you see

With no selected agent, the same pair as Team: "Choose an agent first." / "Choose Rocko or a team coordinator to open this workspace."

While the agent is loading, the page shows a loading panel that says "Loading this agent's plans and runs…". A failed load shows the error (fallback "This agent’s information could not be loaded.") with **Try again**. Every agent page has the kicker "SELECTED AGENT"; its live-state chip is hidden while the state is ready and fresh. A refresh that keeps the last page says "Refresh failed. Showing saved details." with **Retry refresh**.

The heading is the agent name plus "Process". The line under it: "Plan work, run tasks, and follow this agent's progress." Four counts: Goals ("Belongs to this agent"), Reminders ("Inbox reminders only"), Runs on this page ("Owned plans and linked work", or "More runs available"), and Canvases ("All available canvases", or "More canvases available"). A count that is still loading says "Not confirmed".

**Saved goals** (kicker OBJECTIVES) with none: "This agent has no saved goals." **Inbox reminders** with none: "No schedules are assigned to this orchestrator." **Runs** says "Choose a run to see its tasks, status and results." With both reads finished and nothing to list: "No runs for this agent on this page." While those reads run: "Reading runs..." and "Reading canvas links...". A failed secondary read says "Runs unavailable." or "Canvas links unavailable.", then the error message (or "Read failed."), then "Previously loaded entries may be shown." The notice carries a **Retry runs** or **Retry canvas links** button that reads again. **Inspect run** is labeled "Reading..." while the detail loads. An operation that does not belong to this capsule is withheld: "The operation does not report this capsule as its owner; its detail was withheld." A loaded operation with no jobs says "This operation reports no jobs."

The navigation list is wider than this page. Lifecycle buttons live in the review disclosures under Controls, not in a separate stream.

Below the runs, the same page mounts a section headed "Workflows". If this client cannot list workflows, read one, or manage an orchestrator, that section says "Workflows are unavailable in this client." This is not Work → Schedules, and it is not Create → Workflows.

**Model recovery** is a disclosure on that section. The legend is "Safe retries and backup agents". **Enable model recovery** starts unchecked. While it is unchecked, the section does not send a recovery policy. **Retry a transient failure once per model** starts checked. **Recovery minimum context (tokens)** starts at 16384 and accepts 512 through 2,097,152. **Recovery model access** starts at "Local models only". The other choice is "Allow hosted and CLI models". **Choose backup agents** builds one group per workload. Each group offers four backups. A backup menu lists other capsules: reviewers for a reviewer workload, and workers or sub-orchestrators otherwise. The empty choice is "No backup". A saved capsule that is no longer in the graph is shown as "Unavailable: <id>". After the list is built: "Backups are tried in order. Create the agents first; permissions, workspace and model suitability are checked before use." If the assignments are not ready, the notice is the error, or "Finish the assignments first." The standing line says recovery uses the same follow-up round budget and time limit as review repairs, completed work is retained, and mutating or uncertain tool calls stop automatic recovery. If the assignments change after the backup list was built, saving says "Assignments changed. Refresh backup choices before saving."

The same section opens a saved workflow and can save a new one. **Workflow ID** plus **Open** reads that id. A bad id says "Use 1–128 ASCII letters, digits, dots, underscores, colons or hyphens; start with a letter or digit." The menu is "Workflow to view", with **View**, **Next page**, and **First page**. Each option shows the workflow's title (or goal or name, otherwise a title-cased version of its id), and the id and agent id are its tooltip. The directory has **Refresh workflows**, and the **Workflow ID** box and **Open** button sit in a closed **Open by ID** disclosure. While the list loads: "Loading workflows…" Otherwise: "Page <n> · <n> workflow" or "workflows". An empty page says "No workflows on this page." If more pages exist, it adds "More pages are available." Unreadable records say "<n> workflow records could not be read." A workflow that left the page stays in the menu as "<id> · viewed (not on this page)". If the previous choice is gone: "<id> is no longer on this page." The notice names the menu's new choice and says the viewed workflow has not changed. Recent views keeps up to eight ids. With nothing selected: "Select a workflow to view its status." While a read runs: "Reading workflow…"

**New workflow** is the save form. The legend is "Save a workflow; run it separately." **Workflow ID** starts as a fresh id, at most 128 characters. **Add worker** and **Add reviewer** add assignments, up to 64. Each card is Agent and Assignment. **Options** holds Task ID, Phase, Output limit, and Dependencies. A worker prompt starts as "Complete this assigned task." A reviewer prompt starts as "Review the worker output against the acceptance criteria." Each card also has **Local model thinking** (Engine default, Off, Low, Medium, High), which applies only to Rocko-owned local HTTP models; leave it on Engine default for CLI, hosted and LM Studio connections. Output limit starts at 8192 for a worker and 4096 for a reviewer, from 1 to 49,152 tokens. The help says that limit is tokens per model call, including reasoning and tool requests. Dependencies are optional for a worker. A reviewer starts depending on the current workers, and the help says every worker must be covered by an independent reviewer. The agent menu lists active or waiting descendants: workers and sub-orchestrators for a worker card, reviewers for a reviewer card. With none: "No agent available." A missing saved agent reads "Unavailable - <id>". Phase is that role's specialty list. Named examples include Plan risks, Compare arguments, Combine findings, General review, and Video critique. `operation.reasoning.worker` is labeled "Reasoning · No tools". **Coordinate a team** stays disabled unless the chosen agent is a sub-orchestrator that can create children, still has descendant depth, and holds `orchestrators.manage`. The disabled label is "Coordinate a team (choose a coordinator)". A worker can check **Run granted tests without a model**. That uses the original chat test permission, makes no model call, and still needs independent review. **Test timeout (seconds)** is 1–30. **Remove** drops the card. Reusing an id that this view already saved says "This immutable plan requires a fresh workflow ID before saving again."

**Policy** starts at 2 repair rounds (0–4), 4 parallel workers (1–16), and a time limit of 1800 seconds (30–7200). **Show task list** starts off. **Return results to agent** starts on. A bad policy says "Check Policy: repair rounds must be 0–4, parallel workers 1–16, and time limit 30–7200 seconds. Use whole numbers." A bad assignment says "Check the highlighted assignment field before saving."

**Continuing campaign** holds **Continue the same plan**, which starts off, and **Version limit**, which starts at 8 and accepts 1–16. The help says updated versions reuse completed work and receive fresh review, and that the original time and task budgets cover the whole campaign. A campaign cannot also repeat or process inbox messages. That attempt says "Campaigns cannot also repeat or process inbox messages." Starting a campaign while a separate revision link is loaded says "Remove the separate revision link before starting a campaign."

**Repeat** starts at 1 run (1–8) and a delay of 60 seconds (1–21,600). The help says 1 runs once, later runs wait for the previous review and release resources between runs, and the same task budget and time limit cover the series. Pause or cancel stops further dispatch. More than one run, or inbox processing, requires **Return results to agent**. Otherwise: "Repeated workflows need Return results to agent to retain the task budget." If the delays do not fit the time limit: "The delays must fit within the series time limit. Reduce the runs or delay." **Process inbox messages** starts off. Its filters are an inbox sender, **After sequence** from 0 to 1,000,000, and Accept assignment, question, status, artifact, evidence, blocker, proposal, and completion. Assignment starts checked. The note says 0 includes queued messages, the sender needs permission to message this agent, and each match becomes one reviewed run. With none checked: "Choose at least one inbox message type."

**Save workflow** sends `create_workflow`. While that send runs the button reads "Saving…". The form is disabled during any send. **Revise selected workflow** is disabled until a workflow is selected. It loads the current draft, or the campaign when one exists, into a new workflow id. If the workflow cannot be revised: "Finish or cancel this workflow and release its resources before revising." On success: "Revision loaded as a new draft. Edit assignments and policy, select suggestions if useful, then save. Nothing has run." The notice names the old id and recorded revision, and says prior work and approvals are unchanged. **Revision scope** is required. Saving without it says "Describe the revision scope before saving." Each suggestion has **Accept** and **Assign suggestion to task**. For a campaign, checked suggestions are accepted and unchecked ones are declined with that same scope text. **Finish campaign** refuses while any suggestion is still accepted, or while the scope is blank: "Explain completion and decline remaining suggestions. Accepted work needs a new reviewed version first." During a campaign revision, repair rounds, workers, the time limit, the task list, return-results, the campaign controls, and model recovery are locked. **Remove revision link** clears that draft link.

A workflow that is ready, has no rounds, has not been run, and has clear resources shows **Start**: Run now, Start later, or On inbox message. Start later asks for a local date and time and says the app must be running when the work is due. A time that is not in the future says "Choose a valid future start time." On inbox message asks for Message ID and Sender agent ID, each at most 128 characters, and says no model is held while waiting. The button is **Run**, **Schedule**, or **Wait for message**. **Pause** says it pauses after the current round. The page also says pause stops new tasks and running tasks finish. **Resume** returns a paused run. **Cancel** says it requests stopping and cleanup may take time. After a cleanup failure, **Verify cleanup** says it does not rerun the workflow.

**Refresh**, **Retry request**, and **Set aside request** sit above the form. A send says "Sending request…", then "Request received. Reading status…". If the result is not confirmed: "Result not confirmed. Refresh status before trying again." Setting a request aside says "Request set aside. Nothing was cancelled or retried. Use a fresh workflow ID for another plan." Those rows live under **Unconfirmed requests**. Each has **Resolve request**, which says "Read status, or explicitly retry the retained request." Sixteen aside rows is the limit. The next attempt says "Resolve an existing unconfirmed request first; 16 are retained."

**Build permission** is hidden until a workflow is loaded and the client can read build permission. The notice says isolated code changes, fixed tests, and independent review can be allowed for this workflow and its children, the candidate limit is shared, and installed updates need separate approval. **Candidate limit** is 0–8 and starts at 1. **Check permission** reads the state. Before that read: "Check permission before enabling builds." When available: "Set a candidate limit, then allow builds before Run." When granted, the message counts reserved candidates. When expired: "Permission expired. Save a new workflow to authorize new work." Otherwise it says permission is available before the first run of a new manual workflow saved with Return results to agent enabled. **Allow builds** appears only in the available state. **Review saved work** takes candidate ids, one per line, up to 8. **Allow qualification of saved candidates** runs fixed qualification and baseline tests. The note says review only unless checks are enabled, a limit of 0 is saved work only, and saved candidates are not rebuilt or installed. Qualification with no ids says "Enter the saved candidate IDs before allowing qualification."

A loaded workflow shows a status chip. Its accessible name is "Status: " plus the word on the chip. Beside it, the facts line says "Resources" and the resource word, then the round count. While the status is waiting for the team, that facts line says "Parent resources" instead. A failed read shows the error. One exact mismatch says "Workflow projection did not match this agent or schema."

The chip starts from the workflow status. Known words are Ready, Running, Waiting for capacity, Paused, Reviewed, Needs attention, Cancelled, Stopping, Cleanup needed, Complete, Failed, Waiting for team, and Waiting for parent. Any other status is shown with underscores turned into spaces, or "Not reported" when the status is missing. Several situations replace that word. Cleanup, or a dispatch that needs recovery, shows "Cleanup needed". A stop that has not finished shows "Stopping". A pause that has not settled shows "Pausing"; a settled pause shows "Paused". A requested run that is not yet active shows "Queued" when dispatch is running, queued, scheduled, or waiting on a message, and "Awaiting restart" otherwise. A future start time changes Queued to "Scheduled". A message that has not arrived changes it to "Waiting for message". A repeating series that is active shows "Between runs" until the next time, then "Running series". An inbox series that is waiting for the next matching message shows "Waiting for inbox".

A future start with no rounds yet says "Starts at or after <local time>. Pause and cancel remain available. The original task deadline is unchanged." A message trigger says "Waiting for" or "Received", then the message id and the sender, and "Saved tasks and limits remain unchanged." A campaign line names the campaign id and version. While the campaign is still open it says "A reviewed version is not the end of the campaign. Use Revise selected workflow to decide suggestions and continue or finish." When the campaign read says completed, it says "Campaign completed after independent review." It also lists reused tasks, or "none". A follow-up names the original workflow and the revision scope, and **View original workflow** opens that id. A series says "<done> of <count> runs reviewed. Delay: <seconds>s." Each finished run is a button, "Run <n> · <status>", and opens that run. An inbox series names the sender, the accepted message types, and the sequence it started after. Each received input names the run index, message id, and sequence, and says "See the run for its review result." The next time says "Next run at or after <local time>", and adds "(paused)" when the series is paused. A run that belongs to a series says "Pause or resume the series to control all its runs." **Back to series** opens the parent.

A recorded reason uses a short sentence when the code is known. A reason that begins `review_or_output_invalid:` says "The work or review response could not be verified. Saved work is kept. Inspect the round before asking for another review." with a **Technical reason** disclosure holding the stored text. `reviews_accepted` says "All required reviews passed." `user_cancelled` says "Cancelled by you." A task timeout names the task and says to inspect its saved activity and results before starting new work. `steering_requires_review` says "The latest direction has not been reviewed. Create a revised plan to continue." Any other reason is shown as stored. "Awaiting restart" adds "Run requested; waiting for the dispatch service to restart." Waiting for the team says "Waiting for the child team to return its reviewed result. Child resources are tracked separately." Reviewing says "Checking the saved work and review evidence." A finished workflow with clear resources and no completion receipt yet says "Result saved; completion confirmation pending."

When the policy saved file scopes, **Editing file boundaries** lists each assignment id and its paths. Revising copies those scopes onto the next **Save workflow**. This section has no path fields of its own.

When a delivery record exists, one sentence describes it:

| Delivery state | Sentence |
| --- | --- |
| waiting_workflow | "Results will return to the agent." |
| waiting_parent | "Result saved; waiting for the parent task." |
| pending | "Result queued for the agent." |
| delivering | "Agent is reviewing the team result…" |
| delivered | "Agent response saved in Chat." |
| deferred | "Result saved; waiting for the agent or capacity." |
| waiting_approval | "Agent needs your approval in Chat." |
| resume_requested | "Agent resume requested." |
| failed | "Agent response timed out." when the reason is a provider timeout. Otherwise "Agent response failed." Both add that saved workflow results remain available, that Chat can summarize them without rerunning the workflow, and that this failed reply cannot be replayed |
| cancelled | "Agent response cancelled." |
| indeterminate | If the host was interrupted: Rocko stopped while reporting the team result, saved results remain available, the interrupted reply was not retried, and Chat can ask for a summary without rerunning the workflow. Otherwise "Agent outcome needs inspection; no automatic retry." |
| blocked | "Automatic continuation stopped. A decision is needed." |
| cleanup_required | "Agent result is saved; resource cleanup needs attention." |

A failed or blocked delivery whose reason is the workflow deadline or the application deadline replaces that sentence with "Time limit reached. Saved results remain available." A cancelled delivery whose reason is an unused manual workflow says "Unused plan cancelled. No agent response needed." If delivery service is waiting and its own state is failed: "Result delivery stopped. Resolve the error below, then restart Rocko. Saved results are retained." If it is retrying: "Retrying result delivery (<n> of 3)…". Those two also name the delivery reason and, when present, the error type. Records that need attention say "<n> result record(s) or background check(s) need attention. Other results continue to arrive. Saved results are retained; inspect the details below." **Result check details** lists each kind, id, and error type. Any other delivery reason is shown under the sentence, with underscores turned into spaces.

**Rounds and reviews** stays hidden when there are no rounds and no output references. A failed round that a later round follows is labeled "Follow-up required". Any other round uses the status word above. **Inspect** opens that round's operation. A recovery decision names the assignment, the decision code, and either "Retrying" or "Backup agent", then the capsule ids. A backup also names the destination capsule. The line ends "Uses the shared round budget." When outputs exist, the disclosure adds "<n> output references. Inspect rounds for review evidence."

**Advisory suggestions** stays hidden when there are none. Each line is the suggestion title, and the reason after an em dash when one was stored. **Task list** appears when the workflow has one. Each task shows its id, role, status, and "Depends on" when it has dependencies. A prompt longer than 160 characters is previewed as its first 159 characters and an ellipsis; a shorter one is shown whole. A host test adds "Host test: exact granted command, no model call. The result still needs independent review." **Full instructions** holds the whole prompt. Open task disclosures are remembered for that workflow, up to 256 tasks, and the page remembers that open state for up to 16 workflows. The evidence block itself stays hidden when rounds, suggestions, and the task list are all absent.

Under **Unconfirmed requests**, sixteen retained rows add "16 requests retained. Resolve an existing outcome before setting another aside."

Below the evidence, the same section mounts proposed skills. Saving a candidate does not activate a skill. **Find skills** and **Saved proposed skills** stay on the page. **Save a proposed skill** appears only when this agent owns the workflow, resources are clear, the status is reviewed, needs attention, or cancelled, and at least one worker output qualifies. A qualifying output is a worker receipt whose SHA-256 is 64 hex characters and whose size is at most 32,768 bytes. The help says "Keep a reusable procedure with this saved work. It stays inactive until qualification and independent review. Saving is not evidence that it improves performance." **Saved task** lists those outputs. The provenance line names the workflow id, the task id, and the output SHA-256. Reviewed source work adds "Source work reviewed; procedure not qualified." Any other eligible status names that status and adds "(not accepted); procedure not qualified." **Skill name** allows 64 characters and starts with the placeholder "check-saved-results". **When it helps** allows 512 characters. **Proposed steps** allows 4,096 characters. A name must be lowercase letters, digits, and hyphens, or the form says "Use a skill name with lowercase letters, digits and hyphens." A blank description or procedure says "Add a short description and proposed steps." No selected receipt says "Choose a saved worker output." **Save candidate** sends `capture_skill_candidate`. While it sends, the button reads "Saving..." and the notice says "Saving proposed procedure and exact evidence...". If the result is not the expected candidate, the error is "Candidate result was not confirmed. Retry the exact save." and the button reads "Retry exact save". **New draft** clears that unconfirmed save. A confirmed save says "Saved" or, when the same package was already stored, "Already saved". If that exact package already has a qualified publication, the notice names the package id and says existing routes are unchanged. Otherwise it says the save does not qualify or activate the candidate, and that held-out qualification, failure replay, canary, and publication review are required before use. Leaving the page during a save says "Save not confirmed. Retry the exact save when ready."

**Find skills** says "Search compact descriptions across built-in skills, qualified publications, donor references and your proposals. References and proposals stay inactive; finding a skill does not enable it." **Search skills by name or purpose** allows 512 characters. The placeholder is "video render, speech, music...". **Skill source** is All sources, Built-in, Qualified publications, Donor references, or Saved proposals. **Skill status** is All statuses, Available, Disabled, Published, Reference only, Inactive proposal, or Archived proposal. **Skill role (optional)** allows 128 characters. **Search skills** says "Searching skill metadata...". A page with rows says "<n> skills on this page. Full instructions load only when needed." An empty page that can continue says "No matches in this bounded scan. Continue with Next skills." A finished empty search says "No matching skills." Unavailable sources are appended as "Unavailable sources: " plus their names. Each row shows the skill id, source and status, the description, and, when present, Roles, Tools, and "Selected in". A truncated role or tool list adds "(more in exact definition)". Changing a filter says "Filters changed. Search to refresh." **Next skills** continues the same search.

**Saved proposed skills** has **Search saved proposals** (512 characters, placeholder "Name or purpose"), **Include archived candidates**, **Refresh candidates**, and **Next candidates**. While reading: "Reading saved candidates...". The count line is "<retained> retained / <limit>. Archive retains evidence. Delete an archived proposal to reclaim storage; qualified or published evidence is protected." If older packages were not indexed, it adds "Some older packages were not indexed; recapture their saved work to include them." Changing the search says "Search changed. Refresh candidates to apply." Each row shows the name, and "(archived)" when it is archived, plus the description. **Inspect <name>** shows the saved instructions, "This proposal was explicitly deleted.", or "Cleanup is pending; retry the exact deletion." **Archive <name>** sends `archive_skill_candidate`. If the archive is not confirmed, including that activation did not change, the notice says "Archive was not confirmed. Refresh before retrying." An archived row adds **Confirm deletion of <name>**. **Delete archived <name>** stays disabled until that box is checked. It sends `delete_skill_candidate`. If deletion is not confirmed, the notice says "Deletion was not confirmed. Refresh before retrying."

### Controls

From `createProcessRenderer`: **Retry refresh**, **Next page**, **First page**. The jobs region is headed "Jobs". The run select is named "Run to inspect". Reads: `readExecution`, `readOperation`, `readExecutionOutput`, `readExecutionEvidence`, `listOperations`.

`buildProcessGovernanceControls` posts through `manageOrchestrator`. Every group below uses the same two buttons: **Review request**, then **Run reviewed request**. **Run reviewed request** starts disabled. Before a review, the preview says "Review the request before running it." and the notice says "No request has been sent." A review that the form accepts shows the exact JSON and "Reviewed locally. Nothing has been sent yet." A review the form refuses puts the error in the notice and leaves the run button disabled. Editing a field clears the review and says "Settings changed. Review them again before continuing." A stale review says "The reviewed request is stale. Review it again." While the request is sending, both buttons are disabled and the notice says "Applying the settings you reviewed…". On completion the preview shows the result, cut at 16,000 characters, and the notice says "The reviewed request completed. Durable state is refreshing." A steer is the exception: "Direction saved for the next dispatch. Work already running may finish on earlier instructions. Final review must use the latest direction." A failed send puts the error in the notice and enables Review again. Each group is a disclosure. Four of them use a shorter label on the disclosure: New goal, Plan tasks, Run tasks, and Manage a run. The heading inside keeps the longer title in the table.

| Group | What the review sends | Notes |
| --- | --- | --- |
| Create a durable goal | `create_goal`. Fields: Goal ID, Objective, Parent goal, Acceptance check IDs, Goal deadline | "The selected agent owns this goal." |
| Change this goal’s status | `goal_transition`. Goal, Next state | Shown when this agent already has goals. "Only actions available in the current state are shown." **Run reviewed request** is the danger style when the next state is `cancelled` |
| Create a reviewed operation plan | `create_operation`. Operation ID, Attached client IDs, Typed workloads | "Plan tasks and assign independent reviewers. Saving the plan does not run it. Each task needs an independent reviewer." |
| Run an existing operation | `run_operation`. Operation ID, Run ID, Maximum concurrent workers 1–16 | "Run the saved plan for this job. Workers can continue after you leave this page; closing the view does not cancel them." |
| Control one exact operation | `control_operation`. Operation ID, Control (Pause, Resume, Steer, Cancel), Steering ID, Steering instruction | The run button is danger-styled. "Steering updates the next dispatch; it does not interrupt running work." |
| Dispatch due schedules | `dispatch_schedules`. Observed at (epoch ns, inside a "Scheduled time" disclosure), Maximum dispatches 1–32 | "Choose when to check and how many tasks may start. Only schedules due at the reviewed time are included." |
| New reminder | `create_schedule`. Schedule ID, Goal, Frequency (Once or Repeat), Interval (seconds), First due, State | "Reminders place a goal in this agent's inbox when due. They do not start a workflow." |
| Edit reminder | `update_schedule`. Reminder, Next due, Repeat interval (seconds), Reminder state. The interval field is hidden when the chosen reminder is a one-time reminder, and its help says "Positive seconds, up to 9 decimal places." | Shown when reminders already exist. Owner, goal, and kind stay attached |

Team, Manage, and the memory panel are separate functions, each with its own buttons.

### What happens next

An operation you need to cancel across the whole portfolio is reviewed on Work → Active. This tab stays on the selected capsule.

### Requires

The agent workspace module. The page opens for the selected agent even when that agent has no current operation. The empty run line is "No runs for this agent on this page."

### Source read

- `orchestrator-workspaces.js` · `createProcessRenderer`
- `governance-workspaces.js` · `workloadEditor` and the reviewed forms on this page
- `governance-client.js` · `manageOrchestrator`
- `orchestration-workflow-panel.js` · the Workflows section on this page, including status, delivery, rounds, suggestions, and the task list
- `workflow-recovery-controls.js` · `createWorkflowRecoveryControls`
- `skill-candidate-panel.js` · `createSkillCandidatePanel`

## Team

> **In plain words.** Shows who is helping this agent: helpers, team leaders, messages and assignments. **Use it to:** add a new agent, set up a team, or send an agent a message. **Next:** Work → Agents shows all agents in one tree.

Route: `#/chat/team`
Section: Start / Chat
Renderer: `orchestrator-workspaces.js` · `team`
Opened from: the Team tab

### What this page is for

Team shows who is doing the work: workers, delegated leaders, inbox messages, assignments, and review for this agent. Transient workers do not become new sidebar sections. The navigation title is "Who is doing the work".

### What you see

While the page loads: "Loading this agent’s team and inbox…". With no selected agent: "Choose an agent first." and "Choose Rocko or a team coordinator to open this workspace." The heading is the agent's name plus "Team". The line under it says "Agents this agent manages, its teams and messages it has received." Three counts follow: Managed agents ("Includes stopped and archived agents"), Team memberships ("Saved team members") and Inbox messages. The Inbox count says "Most recent messages" when older mail exists, and "All messages on this page" otherwise. (Tester also showed a Mailbox revision card; it is gone.) The ownership panel (kicker OWNERSHIP) is headed "Direct reports".

### Controls

From `createTeamRenderer`: **Find agent**, **Memory**, **Previous agents**, **Next agents**. Search is named "Search team", placeholder "Find an agent by name or ID", at most 192 characters. A message's details sit in a disclosure headed "Message details". The inbox read is `readInbox`, newest page, limit 50. Managed agents are paged 12 at a time. The count line is "<start>–<end> of <N> agents", or "0 agents". Previous is disabled on the first page. Next is disabled on the last. Both stay hidden until the list is longer than one page. An empty list says "This agent has no direct reports." A search with no hit says "No direct reports match this search." **Memory** opens that child's memory panel. If another child's note or policy is still dirty: "Finish or discard the current note or policy change before opening another agent’s memory." Teams with no membership say "This agent has not joined a team." The inbox copy says "These are this agent’s most recent messages. Other agents have separate inboxes." An empty page says "The selected capsule's newest Inbox page is empty." When older mail exists: "Older messages are available in Work > Inbox."

`buildTeamGovernanceControls` adds **Read conversation origin**. While it runs the line is "Reading saved origin…". A missing copy says "Original conversation — no copied context." A failure says "Conversation origin could not be read." The origin result is the saved conversation JSON.

When this orchestrator can create children and still has descendant depth left, the same builder adds **Refresh models** and the disclosure **Choose from preferred models**. Before a refresh, the note is "Refresh to include API routes and loaded LM Studio models." **Refresh models** says "Reading available models…" and then "N configured routes available." A failure says "Model routes could not be read." The model menu starts as Configured default, Configured worker, and Configured reviewer. After a refresh it is Configured default plus one row per route, labeled "<model> · <provider>".

The disclosure says "Refresh models, then check the models you allow in preference order. This selects a model for the new agent; it does not switch existing work." **Minimum context (tokens)** runs from 512 to 2,097,152, step 512, and starts at 16384. **Model access** is Local models only (the start) or Allow hosted and CLI models. Each row is a checkbox plus **Up** and **Down**. Up is disabled on the first row. Down is disabled on the last. The idle line is "No preferences selected." Changing a check, the context, the access, or the order says "Preferences changed. Choose again to check availability." **Choose model** requires 1 to 16 checked models and a context in that range. Otherwise: "Choose 1–16 models and a context between 512 and 2,097,152 tokens." While it checks, the button is disabled and the line is "Checking preferred models…". If the form changes during the check: "Preferences changed. Choose again." A selection says "Selected <model>. Availability is rechecked when work starts." None eligible: "No preferred model currently meets these settings." Skipped rows are appended as "Skipped — <model>: <reason>." Reasons the panel prints are excluded, no longer configured, remote access not allowed, privacy unknown, role unavailable, context unknown, context too small, availability unknown, not ready, unhealthy, capacity unknown, and busy. A failed check uses the error message, or "Model selection could not be checked." The role sent with the check follows the new agent's kind: a sub-orchestrator is sent as orchestrator, a verifier as verification, and a worker or reviewer under that same name. Choosing a row fills the Model route field.

Every durable write on this tab uses the same **Review request** / **Run reviewed request** pair as Process. The disclosures use a shorter label where one is defined. The heading inside keeps the longer title.

**Agent profiles** sits above the child form, and only when this orchestrator can create children and still has descendant depth left. The note says a saved profile copies form values, never grants permissions, and never starts work, and that applying a profile fills the form for review. The select is "Saved agent profile", with "New profile" plus each saved name and id. A default is marked " · Default". Profile ID placeholder is "research-lead". Description is at most 1,024 characters. **Default profile** is a checkbox. **Refresh profiles** says "<N> profiles · revision <N>." An invalid response says "Invalid saved profile response." **Apply profile** says "Choose a saved profile first." until one is selected, then "Profile applied to the form. Review it before creating the agent." A profile the parent cannot hold says "Saved profile is invalid." or "This profile needs more delegation depth than the selected parent allows." A saved route missing from the menu is appended as "<route> · Saved route". **Save form as profile** and **Delete profile** ask for a refresh first: "Refresh profiles first." The id must start with a letter or digit and then stay within 255 characters of letters, digits, and `.`, `_`, `:`, `/`, `-`. Otherwise: "Enter a valid profile ID." Delete asks "Delete profile <id>? Existing agents are unchanged." and, with nothing selected, "Choose a saved profile to delete." Success is "Profile saved · revision <N>." or "Profile deleted. Existing agents are unchanged." A failed request says "Profile request failed; refresh before retrying." If the client has no profile read, every profile button is disabled and the line is "Profiles require the updated application client." Buttons stay disabled while a profile request runs.

**Add an agent** is the disclosure. Inside, the heading is "Create a child capsule". The copy says child project and capability authority must be equal to or narrower than this parent, and that the exact request is reviewed before creation. The same form is omitted when this orchestrator cannot create children or its maximum descendant depth is 0. Fields: Capsule ID (placeholder "research-lead"), Display name (placeholder "Research lead", at most 4,096 bytes), Role kind (Sub-orchestrator, Worker, Verifier, Reviewer), Model route, Objective, Project IDs and Capability IDs (prefilled from the parent), Maximum descendant depth (0 through one less than the parent's depth, starting at 0), May create children, and Share with parent and operator (starts checked). The share help says "Share inspection and messages. To chat with this agent, grant Chat and publish content in Manage > Share access. Uncheck for a private agent." Depth is sent as 0 unless May create children is checked. Model route is omitted from the request when it is Configured default. An id that fails the same shape as a profile id says "<field> must be a bounded opaque identifier". Empty required text says "<field> must be bounded nonempty text".

**Conversation options** is a disclosure on that form. Starting context is Default, Fresh chat, Fresh, no automatic memory, Fork conversation, Resume from summary, or Fork with workspace. The help says "Start fresh or copy earlier context. Permissions and approvals stay separate." Starting context is disabled unless the role is Sub-orchestrator. Default sends no conversation object. Source agent, History point, and Copy budget appear for Fork conversation, Resume from summary, and Fork with workspace. Source agent starts as this orchestrator, help "An existing conversation you can read." History point is optional, minimum 1, placeholder "Latest", help "Optional event sequence. Leave blank for the latest history." Copy budget is 2 KiB — compact, 8 KiB — standard (the start), or 16 KiB — more history. Help: "Older history may be excerpted. The source archive is preserved." Summary checkpoint appears only for Resume from summary, placeholder "Latest verified summary", help "Leave blank for the latest committed summary." Workspace copy appears only for Fork with workspace, placeholder "Restored experiment ID", help "Use a restored experiment ID from Workspace checkpoints. Changes stay in this copy; Agent Rocko’s installed source is kept separate."

**New team** is always shown. Inside, the heading is "Create a durable team". The copy says the selected capsule is the coordinator and must remain among the exact member IDs. Fields: Team ID (placeholder "research-team"), Team name (placeholder "Research team", at most 4,096 bytes), Team member IDs (prefilled with this agent and its direct reports), and Project IDs (prefilled). Leaving the coordinator out says "Member IDs must include the selected coordinator". An empty member list says "Member IDs needs at least one identifier". Duplicates or more than 256 ids say "Member IDs must contain unique bounded identifiers".

**Update one current team** appears only when this agent already belongs to a team. The copy says the selected capsule remains coordinator, and that the backend rechecks the current team revision and rejects crossed membership or project authority. Changing Team refills the name, members, and projects. The same coordinator refusal applies.

**Send a message** is always shown. Inside, the heading is "Send a durable message". The copy says "Send a text prompt using the current limits and permissions." Recipient is the parent, this agent, and its direct reports. Message ID placeholder is "assignment-brief". Type is assignment, status, question, artifact, evidence, blocker, proposal, completion, or control. Message placeholder is "What this capsule should receive". Visibility is private. Deadline is empty.

**Transition one Inbox message** appears when the loaded page has a message whose state still has a legal next step. Queued can move to delivered, rejected, expired, or cancelled. Delivered can move to acknowledged, rejected, expired, or cancelled. Acknowledged, rejected, expired, and cancelled have no next step. The copy says "Only available actions for this message are shown. Other agents’ inboxes stay unchanged." **Run reviewed request** uses the danger style when the next state is rejected, expired, or cancelled. With nothing to move, the panel says "No message transition is currently available" and "Only queued or delivered messages have legal next states. Terminal Inbox records remain immutable."

A completed request reloads this page. Client methods: `conversation`, `modelRoutes`, `manageOrchestrator`, `selectModelRoute`, `agentProfiles`.

### What happens next

Review evidence can continue on Evidence. A view of workers across all agents is Work → Workers & reviews.

### Requires

The selected agent. The empty lines are the ones quoted above.

### Source read

- `orchestrator-workspaces.js` · `createTeamRenderer`
- `governance-workspaces.js` · `buildTeamGovernanceControls`, `reviewedForm`, `compactControls`
- `model-route-selection-panel.js`, `agent-profile-panel.js`

## Context

> **In plain words.** Shows what this agent remembers and can see. **Use it to:** check its memory, summaries and saved history, and which sources it can read. **Next:** Manage changes what it is allowed to access.

Route: `#/chat/context`
Section: Start / Chat
Renderer: `orchestrator-workspaces.js` · `context`
Opened from: the Context tab

### What this page is for

Context shows what the agent can remember: current context, summaries, saved history, inherited sources and access. Memory scope is visible here. The navigation title is "What the agent can remember".

### What you see

With no selected agent, the same pair as Team. While the page loads: "Loading this agent’s saved conversation, model settings and Canvas access…".

The heading is the agent name plus "Context". The line under it: "See what this agent knows and search its saved conversations." Four counts: Projects, Capabilities, Canvases, and Conversation. Conversation is "Unknown" / "Not exposed" until the transcript summary opens.

**Current conversation** says "The model receives a limited selection of conversation history and saved context. Older messages stay in the searchable archive. The count below is messages shown in Chat, not tokens sent to the model." If that summary cannot be opened: "The retained transcript summary could not be opened. Chat remains the content authority."

When the service reports it, a list follows with these rows: Next message model (with the reasoning level when one is set; "CLI default · exact model not reported" for a CLI default), Running request model ("None" when idle), Context limit (tokens and where the limit came from), Model maximum ("Not independently confirmed" until confirmed), Last chat input (tokens and model, or "No chat measurement yet"), Last call cached input (tokens and a percentage, or "Not reported"), Last history selection (bytes and events, or "Not measured yet"), Last history allowance, Last answer reserve (tokens), Earlier context ("Checkpoint saved · full archive remains searchable" or "Saved messages remain searchable"), and Provider session ("Fresh call using current AR context"). A note under it says "Token and cache measurements describe the last completed chat call. Task results are in Execution history. AR keeps this agent’s history when you switch models; the whole archive is not sent on every call." Missing measurements stay unknown, and a configured limit is not automatically a verified model maximum.

**This agent’s reference canvases** (kicker CANVAS CONTEXT) with none: "No Canvas currently exists for this capsule and canonical session." **This conversation’s connection** (kicker ROUTING POLICY), when the policy is missing: "The optional harness route policy is not currently available."

The memory panel and Saved work sit on this page. Their buttons are under Controls. **Search conversations** says opening a result does not add it to the model's context, and that search uses matching words, not semantic similarity. Before the first search, the form is the only history content. A search with no hits says "No matching messages. Try fewer or different words." A failed search says "History could not be read. Try Search again." A blank query does not run.

### Controls

**Open message**, **Next results**, **Close message**. Search is named "Search conversation history". Headings: Projects, Capabilities, Source verification, Identity, scope, and routing. Client methods on the renderer: `invoke`, `open`, `state`, `subscribe`.

The same page mounts **Saved work**, the execution-history disclosure written in chapter 04. Here it is limited to this capsule. Switching agents clears that form.

The memory panel is `capsule-memory-panel.js`, mounted for this agent. Its opening line is "Reusable notes, knowledge and outcomes for this agent. Automatic recall is off unless you enable it for a note. Recalled notes are context data; they grant no new permissions." The idle line is "Search or create a note. Scheduled archival runs only when enabled." A search with no rows says "No matching notes." Buttons stay disabled while a read or a save is in flight.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Search memory | Query, max 512 characters | Disabled during a request |
| Memory type | All types, or note, knowledge, shared, episode, block | Same |
| Memory status | Active or Archived | Same |
| Search notes | Runs the search. Enter in the form does the same | Same |
| New note | Opens an unsaved note. The status becomes "New note · Not saved" | Disabled while a draft is already open |
| Search options | Order (paged, most relevant, or recently saved), category (fact, preference, pattern, warning, tip, tool insight), minimum confidence 0–1, valid-at time, and a review filter (None, Expired, Invalidated, Low confidence) | The valid-at field is read-only while a review filter is set |
| Preview policy cleanup | Previews archival for this agent's whole memory using the review filter. Search text, type, and category do not limit it | Disabled until a review filter is set, and while a note draft is open |
| Load policy / Reload policy | Reads automatic archival | Disabled while a policy save is pending |
| Enable scheduled archival | Turns the policy on for this agent | Shown after the policy loads. Read-only while a save is pending |
| Archive notes that are | Expired, Invalidated, or Low confidence | Same |
| Interval (seconds) | 60 to 86,400 | Same |
| Notes per pass | 1 to 8 | Same |
| Save policy / Retry same policy | Saves that policy. A note draft blocks it | Disabled while a note editor is open |
| Open note | Opens one search hit | Disabled while the editor is dirty or a past revision is open |
| Archive | Archives one unlocked hit from a review filter | Disabled while a draft is open. A locked hit says "Locked · Open the note to review it." |
| Save note | Writes the note. Title is at most 256 bytes. Content is at most 16 KiB (16,384 bytes). Memory ID max 192 | Disabled while the note is locked |
| Archive note / Restore note | Archives or restores. The page says archiving preserves history and does not free storage | Disabled until a saved note is open, and while the editor is dirty or the note is locked |
| Reload latest | Replaces the draft with the saved note. While dirty: "Unsaved edits. Reload latest replaces this draft with the saved version." | Shown on a saved note |
| Discard edits / Close note | Closes the editor. The status becomes "Editor closed." | The label is Discard edits while the draft is dirty |
| Previous revision / Back to current | Walks older revisions. A past revision is read-only | Previous revision is disabled while dirty |
| Use in context | Off, Always include, or When relevant. An inherited block offers Off and Always include | Read-only on a past revision or a locked note |
| Check usage / Refresh usage | Counts accepted inputs that captured this note. The page says accepted input does not prove inference success | Shown on a saved current note |

Recall help says only active, valid notes are eligible, and recall is bounded to 8 candidates and 4 KiB. Existing turns keep the snapshot they already accepted. Categories, confidence, valid-from, and valid-until live under "Details & revisions". Confidence is an author estimate from 0 to 1, or blank. **Locked** is the read-only flag. The unlock hint is "Locked. Open Details & revisions and uncheck Locked to edit." Storage, when the page can read it, is a disclosure "Memory storage · N% used" and says archiving does not free that storage.

### What happens next

A recalled item that is an artifact continues in Media. A recalled turn stays in this agent's transcript.

### Requires

The selected agent. History stays on the search form until a query runs. An empty result page says "No matching messages. Try fewer or different words."

### Source read

- `orchestrator-workspaces.js` · `createContextRenderer`, `capsule-memory-panel.js`, `execution-history-panel.js`
- `session-context-status.js` · `sessionContextRows`

## Artifacts

> **In plain words.** The files and results linked to this agent. **Use it to:** find what the agent produced and open it. **Next:** Media holds every saved file, including ones not linked to any agent.

Route: `#/chat/artifacts`
Section: Start / Chat
Renderer: `orchestrator-workspaces.js` · `artifacts`
Opened from: the Files & results tab

### What this page is for

This list is the files linked to the selected agent's Canvas or inbox. The navigation title is "Files and results". Its description says to open files linked to this agent's Canvas or inbox, and that Media also lists outputs that have not been linked to this agent.

### What you see

With no selected agent, the same pair as Team. While the page loads: "Loading this agent's saved files and Canvas…". A failed load shows the error with **Try again**.

The heading is "Files used by <agent name>". The line under it says "Files referenced by this agent’s canvases and messages. Open Media to find other saved files." Four counts: References ("Repeated file references counted once"), Saved files ("Stored in Agent Rocko"), Canvases ("This agent’s canvases", or "More canvases available"), and Messages checked ("Latest messages", or "All messages" when no older page exists).

**Show files from** (kicker FILE SOURCES) holds the source menu "Canvas source". Its first option is "Inbox references only". Canvases are listed newest first by name; two canvases with the same name show the canvas id after the name. While a canvas snapshot loads: "Loading the selected Canvas..."

**Files used by this agent** (kicker REFERENCES) shows one card per file. The card title is the file's name when it is known, otherwise "Saved file" or "External file". The card shows Identity ("Saved in Agent Rocko" or "External file reference") and Sources (each as "kind: identity", plus "+N more bounded sources" when there are many). A closed **File ID** disclosure holds the id, which is also the card tooltip. When the list is longer than the view, a note says how many additional artifact references remain outside the bounded view.

An empty list says "No artifact references appear in the selected Canvas or newest authorized Inbox page." An id that is not a native Agent Rocko artifact id (`sha256:` plus 64 hex characters) is refused with "This donor artifact reference is not a native immutable Agent Rocko artifact identity." Chapter 06 defines the native id once.

**View sources** reads a native reference and opens a **File details** panel: Media type, Bytes, Producer, Operation, Job, Parents, Pinned, and Curation revision, with a closed **Sources and file details** disclosure holding the provenance, metadata and parent ids as JSON. **Open in Media** sits under the details.

Under the list, a standing panel (kicker NOT EXPOSED) says "This page lists files linked to this agent’s Canvas or inbox." and "Other job outputs are available in Media. They are not automatically linked to this agent." This page does not add a Create or Projects button.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh | Reloads the page | — |
| Canvas source | Loads that canvas, or Inbox references only | Disabled while the canvas snapshot is loading |
| View sources | Reads that reference. The label is "Reading..." during the read | Disabled during that read |
| File ID | Opens or closes the id | A disclosure |
| Open in Media | Opens `#/media/library` and passes the artifact id in memory | Shown after a successful read. Disabled when the page has no navigator. Chapter 01 describes that in-memory id |

### What happens next

Open in Media opens the library with that artifact selected. It does not open the player by itself. Sources is a separate Media tab.

### Requires

The selected agent. An empty agent shows the empty line above.

### Source read

- `orchestrator-workspaces.js`, `artifact-client.js`, `ui-presentation.js` · `artifactTitle`, `artifactReferenceTitle`

## Evidence

> **In plain words.** The checks and records behind this agent's results. **Use it to:** see what was verified, what was saved, and what the logs say before you trust a result. **Next:** Operations → Investigate has the wider activity log.

Route: `#/chat/evidence`
Section: Start / Chat
Renderer: `orchestrator-workspaces.js` · `evidence`
Opened from: the Checks tab

### What this page is for

Checks holds recorded checks, completion messages, saved files and related log summaries for this agent. The navigation title is "Checks and activity". Its description says to inspect saved checks, decisions and logs behind a result, and that technical details help trace a problem without treating an unverified result as complete.

### What you see

With no selected agent, the same pair as Team. While the page loads: "Loading checks and activity logs…". A failed load shows the error with **Try again**.

The heading is "<agent name> checks". The line under it says "Recorded checks, completion messages, saved files and related log summaries for this agent." Four counts: Check and result messages ("On the latest Inbox page"), Related activity ("Sensitive values hidden"), Linked jobs ("Referenced in this agent’s Canvas"), and Saved agent state ("Recorded" or "Not recorded", with the note "Verification details below").

The panels, in order:

- **Recent check and result messages** (kicker CHECKS & RESULTS). Each card is titled "<type> message" (evidence, completion, blocker or proposal) with its state. A closed **Message details** disclosure lists Message, Sender, Visibility and Artifacts (a count). A short summary sentence of up to 300 characters is shown when the message carries one, and a closed **View request details** disclosure holds the payload as JSON. At most 50 are shown, newest first. Empty: "No checks, completion messages, blockers or proposals appear on the latest Inbox page."
- **Recorded job checks** (kicker JOB RESULTS). One card per linked job, titled "Linked job <n>", state "Saved", with the job id as its tooltip and a **View job details** button. Empty: "No jobs are linked through this agent’s Canvas summaries."
- **Files linked in messages** (kicker SAVED FILES). One card per file, titled "Saved file <n>", with **View sources**. Empty: "No artifact reference appears in the newest evidence-bearing Inbox page."
- **Saved state and technical details**, a closed disclosure described below.
- **Sanitized logs** (kicker CORRELATED TRACE). Each card shows the event type and outcome, with Event, Component, Level, Occurred, Operation ("None"), Redactions, and Content ("Included" or "Not included"). When the scan met unreadable entries, a warning says "This scan encountered <n> unreadable entry/entries. Counts may be incomplete. The original log is unchanged." Empty: "No recent activity logs match this agent." When the log read is unavailable: "Activity logs are unavailable."

**View job details** opens a panel (kicker OPERATION EVIDENCE) with Owner, State, Phase, Source, Revision, Receipt ("Present" or "No final receipt"), Failure ("None" when there is no code), and Event cursor. A closed disclosure, **Receipt, failure, and donor provenance**, holds that JSON. Below it, **Events** lists up to the visible limit, each as its type and phase with Event, Cursor, Job, Observed and Source; with none the panel says "No events on this page." An operation that does not belong to this agent is withheld: "The operation does not report this capsule as owner; evidence detail was withheld." A non-native file id is refused: "This evidence reference is not a native immutable Agent Rocko artifact identity." Each list that exceeds its limit ends with a note that N additional items remain outside the bounded view.

**Saved state and technical details** lists Graph, Graph revision, Last event hash ("No committed event hash" when none), Agent version, and Checkpoint ("No checkpoint identity" when none). When the service reports a graph checkpoint it adds Graph restore ("Checkpoint and verified journal" or "Verified journal"), Graph checkpoint (state and revision), and Startup replay (graph changes and journal events checked). **Save graph** says "Save all agents’ graph data locally. Requires access to every agent. Conversation archives remain separate." Without that access: "Full graph save is unavailable for this account. Access to every agent’s content is required." While it saves: "Saving the plan…". Success: "Saved revision <n> · <n> agents. Restoring this data does not restart work." The saved body sits under "Archive reference".

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh | Reloads the page | — |
| Save graph | Posts `archive_graph` | Disabled unless full content is visible, and while the save runs. The label is "Saving…" during the save |
| View job details | Reads that operation | Disabled while a job read runs |
| View sources | Reads that file reference | Disabled while a file read runs |
| Message details, View request details | Open the message ids and the payload JSON on the card | Disclosures, not routes |

### What happens next

Reads stay on this page. A portfolio-wide history search is Work → History. Media → Sources is a separate tab. This page does not build that link. Saved work from `execution-history-panel.js` is on Context, not here.

### Requires

The selected agent.

### Source read

- `orchestrator-workspaces.js`, `artifact-client.js`, `operations-client.js`

## Manage

> **In plain words.** The agent's own settings. **Use it to:** change which model it uses, pause or resume it, and decide what it is allowed to do. Running work keeps its current model until it reaches a safe switch point. **Next:** Models → Connect AI if you need a different connection first.

Route: `#/chat/manage`
Section: Start / Chat
Renderer: `orchestrator-workspaces.js` · `manage`
Opened from: the Manage tab

### What this page is for

Manage changes this agent's model connection, status and permissions, and reviews its details. The navigation title is "Agent settings". Its description says to change this agent's model connection, status or permissions, that detailed ids and access records are under Agent details, and that running work keeps its current model until its next supported switch point. Writes use the same review pair as Process. Clone and Export stay on screen and stay disabled.

### What you see

While the page loads: "Loading this agent's settings…", then "The first read after a restart can take longer. You can choose a model while these details load." with **Change model**. With no selected agent, the same empty lines as Team. A failed load shows the error with **Try again**.

The heading is "<agent name> settings". The line under it says "Change this agent’s status or permissions and review its model connection." The panels, in order:

1. **Model connection and instructions** (kicker MODEL CONNECTION). A routing line, then any blockers, a closed **Technical details** disclosure, **Change model**, and the note "Choose a model for future work. Running requests and workflow rounds keep their model; later rounds use the new selection. This page refreshes after a successful change." The routing line, when a routing read is available, says one of: "Agent instructions are up to date.", "This agent will use the current instructions when it first starts.", "This agent uses older system instructions. Use New agent to start another conversation; this agent's history stays saved.", "Update blocked · Resolve the conditions below before updating this agent.", "Update available · Use Update model routing below to apply the installed instructions.", or "Routing status is not confirmed. Refresh or inspect the technical details." "Update blocked" also shows when the read says an update is not allowed, even with no blocker listed. Each blocker is printed under that line as readable words, or as bounded JSON when it is not plain text. When the routing read is missing, the card says the reason it reported, else the error message, else "The optional harness route policy is unavailable."
2. The lifecycle forms, each a closed disclosure (below).
3. **Agent details, tools and access permissions**, a closed disclosure whose open state is remembered while the window stays open. It holds four counts, then three panels.
4. **Controls unavailable in the current contract** with the disabled **Clone** and **Export** buttons.

The four counts inside the disclosure are Status ("Current agent status"), Capabilities ("Assigned tools"), Access permissions ("Access rules for this agent"), and Delegation depth ("How many levels of agents it can create"). Delegation depth is the maximum descendant depth when this agent can create children, and 0 otherwise.

**Agent information** (kicker IDENTITY) lists Agent, Session, Name, Kind, Origin, Parent ("Graph root" when there is none), Isolation, Revision, Created, Updated, Checkpoint ("None" when empty), and Model route ("Unbound" when empty). Isolation reads "Separate session (not a full OS sandbox)" for a logical agent, and "Requested: <level>; enforcement not verified" otherwise. A note under it says "Conversations, memory and account permissions are separate. Workers can share an assigned project. Offline test commands use a Linux sandbox; native CLI tools follow their provider’s restrictions."

**Capabilities and projects** (kicker AUTHORITY) shows chips. An empty capability list is the chip "No explicit capability assignments". An empty project list is "No project associations".

**Current and previous access permissions** (kicker VISIBILITY) with no row says "No access permissions are listed for this agent." Each grant card is titled with the grant id, is marked active or revoked, and lists Subject, Grantee (kind:id), Scope (kind:id), Permissions, and Expires ("Never" when there is no expiry). A long list ends with a note about additional visibility grants outside the bounded view.

### Controls

The write disclosures use the Process review pair and post through `manageOrchestrator`. A completed request reloads this page. In the source each form is headed by the long title shown below; the disclosure label is the short name in bold.

**Change this agent’s status** is shown when the current status still has a legal next state. From active the next states are waiting, paused, passivated, completed, failed, and cancelled. From waiting they are active, paused, passivated, completed, failed, and cancelled. From paused they are active, passivated, and cancelled. From passivated they are active, cancelled, and archived. From completed, failed, or cancelled the only next state is archived. Archived has none. The copy says only legal next states are offered, and that terminal transitions require typing the capsule ID. Checkpoint ID placeholder is "Required for passivation when applicable", help "Optional unless the backend requires one for this transition". Terminal confirmation placeholder is "Type <capsule id> for terminal states". When the chosen next state is completed, failed, cancelled, or archived, a review whose confirmation (trimmed) does not match the capsule id exactly says "Type <capsule id> to review a terminal transition". The run button takes the danger style only if the form was drawn with a terminal state already selected, which in practice means an agent that is completed, failed, or cancelled, where archived is the only choice. Changing the menu afterward does not restyle the button. With no legal move, the panel says "No legal transition remains" and "The <status> capsule is terminal under the durable state machine."

**Save context checkpoint** is the disclosure for "Commit a verified context checkpoint". The copy says "The recovery point is saved with the conversation. This page shows fingerprints and counts rather than private conversation content." Checkpoint ID placeholder is "checkpoint-manual-1". Trigger is manual, high_watermark, provider_switch, passivation, handoff, or recovery. Summary placeholder is "Summarize the saved context and what was left out." and the text must be nonempty and at most 32 KiB. Maximum projected bytes runs from 1,024 to 262,144 and starts at 131,072. Observed at (epoch ns) starts as the current time in nanoseconds.

**Update model routing** is the disclosure for "Rebind this idle session to installed routing". It is not offered when the routing status is uninitialized or the agent uses older system instructions that cannot continue. It opens by itself when the routing read says an update is ready, required and allowed. When the policy already matches, the copy says "This agent uses the current role and skill instructions. No update is needed." When a persisted policy exists and does not match, it says to update this idle agent, that conversation history is preserved, that technical details are filled in automatically, and that active work and conflicting updates block the change. When no persisted policy is known, it says "Routing status is unavailable. Technical details are not filled in: provide this session's exact persisted policy SHA-256 before reviewing an update. Active work and conflicting updates still block the change." The field "Expected previous policy SHA-256" sits under **Technical details** with "Observed at (epoch ns)". It is filled in when a persisted policy is known and has the placeholder "Current persisted policy SHA-256". The value is trimmed and lowercased, then must be 64 hex characters, or the review says "Previous policy must be SHA-256 hex".

**Share access** is the disclosure for "Grant explicit scoped authority". The copy says a grant names this capsule or one exact direct child as subject, plus one grantee, scope, permission set, and optional exact expiry, and that it never changes capability assignments or grants across an unrelated subtree. Subject capsule lists this agent and its direct reports. Grant ID placeholder is "grant-research-read". Grantee kind is Agent or User. Grantee ID placeholder is "Exact capsule or user ID". Scope kind is Agent, Project, Operation, or Artifact. Subject options read "<name> · <capsule id>". Scope ID has the placeholder "Exact scope identity". Choosing Agent copies the subject id into Scope ID, and changing the subject repeats that while Scope kind is Agent. Expires at (epoch ns) has the placeholder "Optional exact epoch ns" and the help "Leave blank for no expiry"; a value must be a positive decimal of at most 19 digits. Identifiers (Grant ID, Grantee ID, Scope ID, Checkpoint ID) must start with a letter or digit and may then use letters, digits, and `. _ : / -`, up to 256 characters in all, or the review says "<field> must be a bounded opaque identifier". The permission checkboxes are discover, view_resource_metadata, receive_summary, read_content, send_messages, Chat and publish content, delegate_objective, adjust_budget, control_lifecycle, change_authority, and archive_export. Discover and receive_summary start checked.

**Revoke one active grant** appears only when a grant on this page has not been revoked. Its menu is "Active grant", and each option reads "<grant id> · <grantee kind>:<grantee id>". The copy says "Remove this access permission. Its history is kept." **Run reviewed request** uses the danger style.

**Check and repair saved agent state** asks for Reason, placeholder "Bounded reconciliation reason", starting as "ui-reviewed", at most 256 bytes. The copy says "Check and repair existing saved records. This does not start AI work or recreate missing data." (The Tester called this form "Reconcile durable orchestrator state".)

**Open agent API documentation** opens API → Documentation for `orchestrators.manage`. It is disabled when the page has no navigator. Under the forms, **Clone** and **Export** stay disabled. Their heading is "Controls unavailable in the current contract", and both the panel and the button title say "Copying or exporting an agent is not available here yet."

Saved automatic permissions and Workspace permissions are on the Chat composer, written above. Agent profiles are on Team. The self-awareness workbench and Agent Rocko source checkpoints are on Operations → Govern.

### What happens next

A tool approval returns to the conversation that asked for it. Governance across the product is Operations → Govern.

### Requires

The selected agent. Write actions require the authority the panel names.

### Source read

- `orchestrator-workspaces.js` · `createManageRenderer`, `disabledActions`
- `governance-workspaces.js` · `buildManageGovernanceControls`, `compactControls`
- `model-switch-dialog.js` · mounted from Change model
- `execution-grant-panel.js`, `workspace-task-permissions.js` · mounted on the Chat composer

## Figures worth capturing

- Chat at 1440×900, Master Rocko selected, empty transcript, composer visible, mode control readable. Candidate: `figures/03-chat-conversation-ready.png`.
- The same conversation with the side canvas open at 1440×900, so the split is visible. Candidate: `figures/03-chat-side-canvas.png`. Crop so Side canvas, the Canvas item menu, Add page or note, Close, and Open full workspace are readable. A second crop under 850 pixels wide, with Show chat in frame. An empty companion should show "Room for your work".
- The full Canvas with Reset view, the four counts, and Canvas lifecycle closed, so the plane is the subject. A second frame of the lifecycle disclosure with the archive checkbox unchecked.
- The mode-help popover. Candidate: `figures/03-chat-execution-mode-help.png`.
- The agent selector open, with Master Rocko and one other agent both named, so the book can show separate transcripts. Use a fixture that contains no private prompt text.
- Canvas with two nodes and one revision selected. If the only available canvas is empty, shoot the empty state and label it as empty.
- Manage with the Model connection panel, Change model, and Clone and Export disabled with the sentence in frame. A second frame of Share access, with Discover and Receive summary already checked.
- Process → Workflows with a loaded workflow: the status chip, the round count, Rounds and reviews, and Task list. Crop so Inspect and Full instructions are readable. A second frame of Save a proposed skill only when a reviewed, blocked, or cancelled workflow has a worker output of at most 32,768 bytes. Leave package ids and SHA-256 values out of a published crop.

Avoid shots that include approval text containing secrets, file paths outside the project, or the contents of a tool result you would not publish.
