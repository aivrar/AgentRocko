# Projects and the video editor

> This chapter describes Projects and the video editor in the development build as of 2026-10-30, read from the source. Nothing was run. The packaged Tester copy differs in places (chapter 15 lists the differences), and the app is under construction, so labels can change. Source details appear under each page.

> **In plain words.** Projects holds your video projects. Make a project, edit it on the timeline, render it, and find the finished video in Deliverables.

Projects holds saved video work. The eyebrow in navigation is "CREATE". All Projects is the shelf. Video Editor is the room. Deliverables is the shelf of finished outputs. Creating a still image or a speech file happens in Create. Those files become clips when you place them here.

Use [All Projects](#all-projects) to create or open a project, the [Video Editor](#video-editor) to arrange and render it, and [Deliverables](#deliverables) to inspect project outputs.

FluidSynth and the soundfont are optional components. Opening the editor does not require them. The video render runtime uses an FFmpeg plan; `system.media-core` is the catalog component for the pinned Linux media tools, including the FFmpeg lock. Render availability still depends on the current runtime and the preflight result.

An existing frame of the empty timeline is `figures/07-projects-timeline-add-menu.png`. The Add menu in that shot lists text clip, video layer, audio layer, and text layer. Those four labels are the **+ Add** menu in `project-workspaces.js`: "+ Text clip", "+ Video layer", "+ Audio layer", and "+ Text layer".

## All Projects

> **In plain words.** Your saved video projects. **Use it to:** create a project or open one to keep working. **Next:** Video Editor to edit it, Deliverables for finished renders.

Route: `#/projects/all`
Section: Create / Projects
Renderer: `project-workspaces.js` · `all`
Opened from: the sidebar; the All Projects tab

### What this page is for

Saved projects, revisions, and save and recovery status. Open a project to continue, or create a new one. The navigation title is "Your projects". Its description says to open an existing project or create one, then add media and edit its timeline, and that saved renders and source files remain distinct.

### What you see

While the directory is loading, the page is "Reading the project directory…". A failed read shows the error, or "Projects are unavailable.", and **Try again**. A ready page counts "N project" or "N projects". Zero is that count over an empty grid. There is no second empty slogan.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Project name | The name for **Create project**. Max 96 characters. Placeholder "Documentary cut" | Disabled while a create, open, or delete is busy. A blank name says "Enter a project name." |
| Create project | Calls `projectAction` with `create`. Busy label "Working…". Success notice: "Project <name> created." | Disabled while busy |
| Open editor | Sets the project and opens `#/projects/video` | Disabled while busy, and when the card is Unreadable |
| Delete… / Remove from list… | Opens a confirmation that asks you to type the project name. The button then reads **Delete named project** or **Move to quarantine** | Named projects only. Remove from list stays disabled when an unreadable project has no change token |
| Cancel | Closes that confirmation | Shown after Delete… or Remove from list… |
| Try again | Reloads `projectCapabilities` and `listProjects` | Shown after a failed directory read |

The card heading is the project name, or "Current project" for the unnamed current project, with a Saved, Recovered, or Unreadable chip (the last two in the warning style). A saved card says "Saved" and "Updated <local date and time>". Its **Details** disclosure holds "Revision <n>", the change token (or "No safe removal identity is available."), and the size in B, KiB, MiB or GiB (for example "2.41 KiB"; "Size unknown" when the size is missing). The card of the project you last opened is marked selected. Errors from create, open, or delete appear inside the create panel. The delete confirmation field is labelled "Type “<name>” to delete" (or "to remove" for an unreadable project). For an unreadable project its help says "Move this unreadable project to quarantine. Its files and media are preserved; restoring it requires repair."; for a readable one, "Deletion removes the named project document; its immutable media artifacts remain governed separately." After a delete or removal, if that project was the selected one the selection returns to the current project. A recovered card says "Recovered" and "Recovered from <source>." An unreadable card says "Unreadable" and "The project and its backups could not be opened." Its details say "Saved files have been retained." Deletion of a readable project notifies "Project <name> deleted." Quarantine notifies "Project <name> removed from the list. Its files are preserved in quarantine." The confirm help for a real delete says the named project document is removed and immutable media artifacts stay governed separately. Typing anything other than the exact name, then confirming, says "Type <name> exactly before deletion."

When capabilities include `import_donor`, this page also shows a disclosure titled **Import a project file (JSON)**. The help says "Choose the JSON file from an existing project folder. The original JSON is preserved. Import media separately, then relink missing clips in the editor." **Project JSON** (accessible name "Project file (JSON)") accepts a `.json` file and is disabled while busy. A file over 4 MiB says "Choose a project JSON file smaller than 4 MiB." The chosen name is filled from the file name, with characters outside letters, numbers, dot, underscore, space, and hyphen replaced, then cut to 90 characters, or "Imported project" when nothing remains. **New project name** allows 96 characters. It stays disabled while busy and while an import is pending. **Review import** stays disabled while busy and until a file has been read. After a review the line is "N clips; M missing media sources. Nothing is overwritten." Up to 30 missing sources are listed as "<label> - N clips". Beyond that: "The editor lists the remaining missing sources after import." Review warnings are shown as the service returned them. **Import project** then runs. While a start is pending the button reads **Retry import**. **Edit import** clears that pending start and the review. A finished import opens `#/projects/video`. If a step fails, the page reports it under the step names "Read project file", "Review project import", or "Import project".

On the editor, pending donor clips open **Missing media (N)**. The help says "Import replacement files into this project's media list, then link them here. Each link updates all matching clips in one undo step." Each source shows "<label> - N clips", a replacement menu named "Replacement for <label>" that starts at "Choose media", and **Link clips**. Link stays disabled while busy and until a file is chosen. When a clip needs a duration, the field is "Duration required (seconds)", from 0.001 to 86400. Refusals: "Choose compatible media for these missing clips." and "Enter a valid clip duration before relinking." The panel lists the first 50 sources, then "Showing the first 50 missing sources. Remaining sources appear as these are resolved." The panel is omitted when nothing is pending.

Calls: `projectCapabilities`, `listProjects`, `projectAction`, `inspectDonorProject`, `navigate`.

### What happens next

Open lands on `#/projects/video` for that project. A donor import that succeeds does the same.

### Requires

The project module. The list opens at zero projects. Create is on this page.

### Source read

- `project-workspaces.js`
- `vme-client.js`, `vme-project-import.js`

## Video Editor

> **In plain words.** The video editor: media bin, preview, and a timeline. **Use it to:** put clips on tracks, preview, and render a finished video. The live preview is for editing; the render is the real output. **Next:** Deliverables shows the finished renders.

Route: `#/projects/video`
Section: Create / Projects
Renderer: `project-workspaces.js` · `createVideoEditorRenderer`
Opened from: All Projects; the Video Editor tab

### What this page is for

Arrange media on a timeline, preview, and render. The navigation title is "Edit a video". Its description says to add media to tracks, move the playhead and review a render, that **Focus editor** gives the timeline more space, and that Live preview is an editing view while the saved render is the exported result. The navigation promise is a bin, a preview, tracks, clips, transitions, markers, and a render queue. Inspectors and tool panels open inside this route. They are not extra tabs in the sidebar.

### What you see

While the project loads the page says "Loading project…". A failed load shows the error, or "The video editor is unavailable.", with **Try again**.

An open editor starts with a header. It shows the project name (or "Current project"), the output size and rate ("<width>×<height> · <fps> fps"), "Revision <n>", the counts "<n> media · <n> clips · <n> transitions", and a **Project details** disclosure holding the change token. Its buttons are **All projects** (opens `#/projects/all`), **Refresh** (disabled while busy), **Focus editor**, and **Detach editor**. **Focus editor** hides the app navigation and the page heading to give the editor more room, with the title "Hide app navigation and the page heading to give the editor more room". The button then reads **Exit focus** (title "Show app navigation and the page heading again (Esc)"). Escape also exits, unless focus is inside a field, a dialog is open, or something else already used the key. Focus ends when you leave the editor. **Detach editor** opens the same project in a pop-up window of 1500 by 950 pixels named `agent-rocko-video-editor`. The new window's address carries the project as `?vme_project=<name>` (or `current`) before `#/projects/video`; chapter 01 notes this as the one place the query string is used. If the browser blocks it the page says "The browser blocked the detached editor window. Allow pop-ups for this local Agent Rocko origin and try again."

Banners can appear under the header:

- "Live updates delayed: <reason>. Refresh remains available." when the revision watch cannot read the project. The watch applies an external change to the project on its own, but only when the editor is idle and focus is not inside a field.
- "<n> imported clips need media or duration information." with **Relink media**, while donor clips are pending and the Import tab is not open.
- "Rendering is unavailable. Editing is still available." (or "Rendering is unavailable because the resource manager is unavailable. Editing is still available.") with a **Details** disclosure holding the reason.
- A media handoff panel, when a Media Library selection is not yet in this project. Its heading is the item's title (or "Selected media"), and the line under it is the plain type and size (or "Reading the selected library item…" while the details load). It has an **Artifact ID** disclosure and four buttons. **Review media import** builds a `register_artifact` command for the item (it keeps a draft you already prepared for the same item) and previews it at once; it is disabled until the details are read and while busy. **Add to project** applies that command and stays disabled until the preview is current. **Edit import settings** opens the Command tab, scrolls to it and focuses its first field, and is also disabled until a review exists. **Not now** hides the panel for that item. If the project or the command changes after the review, the panel says "The project or import settings changed. Review this import again before adding it." A failed details read shows the error (or "Could not read the selected media.") with **Retry media details**.
- Any error from the last action, as an inline error.

The open editor is three regions, then the inspector for the tool you picked.

**Project media** is the bin. Empty: "Import a file or choose an item from Media Library to start editing." **Library** opens `#/media/library`. **Import** opens the file inspector and stays disabled until media ingress is available. Sort is Import order, Name, Type, Largest first, or Custom order. **Add to timeline** appends the selection after the end. **At playhead** places it in the next free gap on each layer. The help under a selection is "Ctrl/Shift-click to select several", or "<n> items selected". The bin shows 120 items at a time. With more, **Previous** and **Next** appear with "Page <n> of <m>". With Sort set to Custom order and one item selected, **Move media up** and **Move media down** swap it with its neighbour.

The preview title is "Timeline preview", "Rendered preview", or "Source preview". Beside it is a small help disclosure labelled "Live edit preview", "Saved render", or "Original media". Its text is "Use Rendered to verify the final layered composition and effects.", "Includes effects, layers and audio. Playback follows the timeline.", or "Complete a render, then choose Rendered to see the edited video." For a render older than the project, the disclosure is replaced by the notice "Earlier revision. Current edits are not shown; playback is separate from the current timeline." **Rendered** is disabled, with the title "Complete a render or refresh a saved render's status first.", until a render exists. **Render controls** opens the Render tab and scrolls to the Render ID field. When a saved artifact is being previewed, its name and an **Open in Media** button (opens `#/media/player`) appear on the heading. The mode group is Timeline, Source, and Rendered. Timeline is the live preview from `mountLivePreview`. Its transport is under Live preview below. A failed live preview says "Timeline preview is unavailable."

**Timeline** is the third region. **Timeline history**, the playhead, and **Timeline zoom** sit on that heading. Fit shows the complete timeline. Zoom adds horizontal precision (1 to 8). Inspectors open beside these three regions. They are not extra sidebar tabs.

### Controls

Shell buttons from `createVideoEditorRenderer`. Two of them wait on a preview.

**Preview command** then **Apply command**. Apply is disabled while the editor is busy and until a command preview exists. Changing the command or the guided fields clears that preview and disables Apply again. The expert JSON hint says "Preview is required before apply; stale revisions are rejected by the one project authority." When an apply is retried after a lost reply with the same command, it reuses its original idempotency key, so the edit is not applied twice; changing the command starts a new key.

**Preflight render** then **Render project**. Preflight is disabled while busy, and when render planning is unavailable. The unavailable line is the reason on the availability record, or "VME render planning is unavailable." Render stays disabled until that preflight has produced an analysis. If the project changes afterward, submit says "The project changed. Run render preflight again." A submitted render notifies "Video render submitted. Closing this view will not cancel it." **Check encoders** appears when the render contract includes `probe_encoders`. While it runs, the label is "Checking encoders..." and **Stop check** is available. Before a check, the help says "Encoders have not been checked. Auto uses CPU."

#### Output settings and render status

The Render inspector shows the current output filename, dimensions, and frame rate. **Edit output** prepares a `set_output` command; use **Preview command** and **Apply command** to save the reviewed change. Its guided fields include width and height (16–16,384), frames per second (0.1–240), output filename, fit mode, scale quality, frame interpolation, acceleration, video encoder, encoding GPU, CPU fallback, and threads. An unsupported saved value stays visible as unsupported rather than being silently changed.

**Check encoders** reports the available CPU and GPU choices. The page says the check expires after five minutes and Auto uses CPU without a recent check. GPU acceleration applies to video encoding; effects and motion interpolation still use CPU. If CPU fallback is allowed, a GPU encoding failure may get one CPU retry. Select a supported encoder and GPU only after checking the current runtime.

After submission, **Render ID** can hold the current or a saved render's ID. **Refresh render** reads its status; **Read render events** reads its events. Both need an ID and are disabled while busy. **Recover** is enabled only for an indeterminate operation; **Cancel** requires a known nonterminal operation. A failure can expose a **Failure code** disclosure. **Open video** appears only when a completed operation has an output artifact and opens it in Media → Player. **Preview in editor** appears when a rendered preview is available for the current project and switches the preview to that output. A submitted render continues when you leave the editor, so check its saved status before submitting another.

| Group | Controls |
| --- | --- |
| Project | Try again, All projects, Refresh, Detach editor, Create editable project, Edit output |
| Media | Relink media, Review media import, Add to project, Edit import settings, Not now, Retry media details, Library, Import, Previous, Next, Add to timeline, At playhead, Stop upload, Discard upload |
| Timeline | Render controls, Timeline history, Fit, Prepare clip changes, Seek to clip, Review clip removal, Apply command, Clear saved record. Fields: Playhead, Timeline zoom, Track, Blend mode, Command, Exact command JSON |
| Speech and titles | Import saved SRT, Prepare Speech clip, Remove. Fields: SRT text, Text track, Start offset (seconds), Existing text clips, Saved SRT artifact ID, Audio track, Production title, New named project, Duration (seconds), Narration (optional) |
| Render | Stop check, Render project, Refresh render, Read render events, Recover, Cancel, Open video, Preview in editor, Open in Media. Field: Render ID |

Headings include Project details, Selected media (or the selected item's title), Artifact ID, Project media, and Timeline.

#### Build an editable production

The production builder assembles a **new named project** from existing image and video artifacts. Enter a Production title and New named project, select image or video media in the project bin, and add it as a shot. Each shot has a duration from 1 to 600 seconds, optional narration, and **Remove**. The page displays the maximum number of shots permitted by the current capability. **Preview production** checks the draft without creating a project; **Create editable project** needs a preview and a nonblank project name. Editing a shot or title clears the preview. The create action does not overwrite an existing project.

**Narration and render workflow** offers two sources. **New narrated project** uses the shots above; **Load Speech options** reads models and devices. Select a Narrator and either the existing Speech pool or one extra worker. An extra worker can use an automatic, CPU, or reported CUDA device and a model-supported precision. Voice settings follow the selected model, with advanced JSON for additional Speech and consent fields. Options include captions, narration normalization, a time limit, and whether to render after approval. The panel says the model must be installed in Speech first and that only the workflow's extra worker is stopped afterward.

**Saved editor project** instead loads an exact named project revision and can refer to an existing render ID. This path does not synthesize or edit the project. For either source, **Review workflow** checks the current plan; **Start production** requires that unchanged review. A pending start can be recovered with **Recover start**, rather than starting a second production. **Saved productions** and **Next saved productions** browse records. Once a record is open, **Refresh status** and **Open project** inspect it, and **Stop production** is offered while active.

At an awaiting-review stage, listen to narration and inspect captions and shot timing before **Approve and render** or **Approve production**. Project edits require **Refresh review**. Depending on the saved state, the panel may offer **Resume production**, **Retry failed Speech**, **Stop saved work**, or **Forget record**. Forgetting the record preserves saved media and projects. When the workflow observes an existing render, stopping production stops its continuation; the original render must be stopped separately if needed.

`vme-layers.js` builds the layer commands. The buttons on the timeline are `timelineView` in `project-workspaces.js`. The visible timeline draws at most 2000 clips.

Each layer row is named "<layer name> layer controls". Every layer button is disabled while the editor is busy. The short label is what the button shows. The accessible name is the title.

| Button | Accessible name | When it is also unavailable |
| --- | --- | --- |
| ▾ or ▸ | Collapse layer, or Expand layer | — |
| Lock, or Locked | Lock layer, or Unlock layer | — |
| M | Mute layer on audio, Mute embedded audio on video and image, or Unmute layer when already muted | Hidden on a text layer |
| S | Solo layer, or Unsolo layer | Hidden on a text layer |
| A dB value, or a percent | Layer settings. Audio shows the level without the " dB" suffix. Other layers show opacity as a percent | — |
| ↑ | Move layer up | Disabled when `layerMoveCommand` returns nothing: the top layer, a text layer, or a move that would swap with a text layer |
| ↓ | Move layer down | The same rule toward the bottom |
| Dup | Duplicate layer and its clips | Hidden on a text layer |
| Del | Delete layer and its clips | Disabled on the last video layer. The command's own refusal is "Keep at least one video layer." |

Clicking empty track space seeks. Dropping a timeline clip moves it. Holding Alt places that clip without snap. Otherwise the drop snaps to a neighbour or the playhead, with an 8-pixel tolerance (`SNAP_PIXELS`). `snapMoveStart` lives in `vme-timeline-edits.js`. Dropping media copies it onto an unlocked layer while the editor is idle. A locked layer accepts neither drop.

The layer settings panel is named "<layer name> settings". Every control in it is disabled while the editor is busy, and each change is saved at once under its own history label.

| Field | Shown on | Choices and bounds | History label |
| --- | --- | --- | --- |
| Name | Every layer | Up to 120 characters. Blank clears the custom name | Rename layer |
| Volume (audio layers) or Embedded audio volume (video and image layers) | Video, image, audio | Slider 0–200 in steps of 1, read out as dB ("+0.0 dB", "Silent" at 0) | Layer volume |
| Opacity | Video, image, text | Slider 0–100 percent in steps of 1 | Layer opacity |
| Blend | Video layers only | Normal, Multiply, Screen, Overlay, Darken, Lighten. Help: "Applies to every clip on this layer." | Layer blend |
| Normalize loudness | Video, image, audio | Checkbox | Layer loudness |
| Target loudness | Same | Slider −24 to −8 in steps of 1, shown as "<n> LUFS". A layer with no saved target shows −16 | Layer loudness target |
| Audio character | Same | Neutral, Voice, Music | Layer audio character |

Layer settings end with **Done**, disabled while busy. The audio character menu commits "Layer audio character". Its help says "Voice trims rumble and hiss; music adds a limiter." Layer effects say "Applied to every clip on this layer, before each clip's own effects."

The toolbar is named "Timeline editing". **Fit** is disabled while busy and when zoom is already 1. **Undo** is titled "Undo <label> (Ctrl+Z)" or "Nothing to undo". **Redo** is "Redo <label> (Ctrl+Shift+Z)" or "Nothing to redo". Both stay disabled while busy and when there is nothing to undo or redo. **Split** is "Split the selected clip at the playhead (S)". **Delete** is "Delete the selected clip (Delete)". Both need a selected clip and stay disabled while busy.

The edit-mode group is "Timeline edit mode". The buttons are Overwrite, Insert, and Free. The stored default is overwrite. The pressed mode uses the primary style. Their titles are "Moved clips replace what they cover on the layer", "Moved clips push later clips on the layer to the right", and "Moved clips slide to the next free gap". `vme-edit-modes.js` builds an insert by shifting later clips (`rippleCommands`), and a multi-clip move goes through `editModeGroupMoveCommand`. The toolbar still shows only Overwrite, Insert, and Free.

**Clear** is titled "Remove every clip on unlocked layers (undoable)". It stays disabled while busy and when the timeline has no clips. If every remaining clip is on a locked layer, the page says "Every clip is on a locked layer." Otherwise it asks "Remove N clip(s) from the timeline? You can undo this." The history label is "Clear timeline".

Editing tips, under the Timeline heading, say: "Drag media onto a layer to place it. Ctrl/Shift-click selects clips to move or delete together. Drag a selected clip to move the group (the edit mode decides what happens to clips underneath) and edges to trim (Alt: no snapping). S splits at the playhead, Delete removes, arrows nudge, Ctrl+Z undoes." The playhead tip says "Playhead: click a rail, set an exact value with the slider, or scrub the native preview." The zoom tip says "Timeline zoom: Fit shows the complete timeline; zoom adds horizontal editing precision."

The timeline panel listens for keys when focus is on it and not inside a text field. The listed shortcuts are Ctrl+Z, Ctrl+Shift+Z, Delete, S, ArrowLeft, and ArrowRight. The same handler also treats Ctrl+Y as redo and Backspace as delete. Arrow keys nudge by one frame, using the project frame rate, or 30 when that rate is missing. Shift plus an arrow nudges by one second. A nudge is the history label "Nudge clip". The start is kept between 0 and 86,400 seconds. With no clip selected, the page says "Select a clip on the timeline first." On a locked layer it says "That clip's layer is locked. Unlock the layer to edit it." Those lines are the inline error on the editor.

Trim handles appear on an unlocked layer, one at each end of a clip. The accessible name is "Trim start of <name>" or "Trim end of <name>". The titles are "Drag to trim start" and "Drag to trim end". A trim moves that one edge. Neighbouring clips stay where they are. Alt skips snap. Otherwise the edge snaps to time zero, the playhead, or another clip's edge, within 8 pixels. The shortest clip is 0.04 seconds. A start trim cannot pass the beginning of the source. An end trim stops at 86,400 seconds, and at the known source length when that length is known. A trim that does not move the edge sends no command. The history labels are "Trim start" and "Trim end".

**Split** and the S key run "Split clip". The playhead has to sit at least 0.04 seconds inside the clip. Otherwise: "Place the playhead inside the clip to split it." A clip that still has a transition says "Remove this clip's transitions before splitting it." Both halves keep the same source. One undo step restores both.

**Delete** and the Delete key remove the selected clip, history label "Delete clip". A multi-selection uses "Delete N clips". If every selected clip is on a locked layer: "Every selected clip is on a locked layer." Deleting a layer that still has clips asks "Delete <layer name> and its N clip(s)? You can undo this." Undo and redo keep at most 100 steps, and each step is the inverse the server returned.

An empty bin says "Import a file or choose an item from Media Library to start editing." With media in the bin, the line is "Ctrl/Shift-click to select several", or "N items selected". **Add to timeline** is titled "Append the selected media after the end of the timeline". **At playhead** is titled "Place the selected media at the playhead, in the next free gap on each layer." Both stay disabled while busy and when nothing selected can be placed. Add to timeline lays items into free gaps after the current end. At playhead passes the current edit mode: Free takes the next gap that fits, Insert shifts later clips right, and Overwrite carves what the new clips cover. Each item goes to the dropped layer when that layer matches and is unlocked, otherwise to the first unlocked layer of its kind, or to a new layer. Images use 4 seconds. Audio and video wait until their length is known. Up to 200 items can be placed at once. The page can say "Select media to add to the timeline.", "Add at most 200 items at once.", "<name> cannot go on the timeline.", "The length of <name> is not known yet.", or "The timeline cannot be longer than 24 hours." The history label is "Add clip" or "Add N clips". The bin pages 120 items. **Previous** and **Next** move that page. In custom order, **Move media up** and **Move media down** change the view order for this editor session.

**+ Add** is a menu titled "Add a text clip or a layer". The group inside it is "Add to timeline". Escape closes the menu and returns focus to **+ Add**. Each item is disabled while busy.

| Item | Title |
| --- | --- |
| + Text clip | Add a text clip at the playhead |
| + Video layer | Add a video/image layer |
| + Audio layer | Add an audio layer |
| + Text layer | Add a text layer |

### The lower inspector

Beside the inspector is a "PROJECT" panel: the project name, "Saved revision <n>.", "Renders continue when you leave. Use Cancel to stop a render.", "Recovered from <source>." when the project was recovered, and a **Technical details** disclosure with the change token and, once read, a "Timeline Events" disclosure. Unless the Command tab is open, a "Latest Editor Result" disclosure shows the raw reply of the last editor action.

Below the timeline is one panel with six tabs: **Selection**, **Command**, **Import**, **Production**, **JSON Studio**, and **Render**. The chosen tab is marked selected. Opening **Import** reads the upload limits once if they are not loaded yet, then scrolls to and focuses the file field. Everything under these tabs, and the "Inspectors" below, appears here.

**Selection** (kicker "SELECTED CLIP"). With nothing selected it says "Select a clip on the timeline." With a clip selected the fields are Track (each option "<track> · <type> · <name or Unnamed>"; help "Changing track and time prepares one atomic compound edit."), Timeline start (seconds) (0 and up), Source in (seconds) (0 and up), Duration / trim out (seconds) (0.001 and up), Opacity (0–1, step 0.01), and Volume (0–4, step 0.01). A video or image clip also has Blend mode (Normal, Multiply, Screen, Overlay, Darken, Lighten; help "Combine this clip with layers below. Color-keyed areas stay transparent."). A saved mode outside that list is shown as "Unsupported saved mode: <mode>" and **Prepare clip changes** stays disabled until you choose a supported one. **Prepare clip changes** builds one compound command (a move, then an update of the source in point, the duration or out point, opacity, volume, and blend), **Seek to clip** moves the playhead to the clip start, and **Review clip removal** (danger) prepares a `remove_clip` command. None of them changes the project until you preview and apply on the Command tab. The panel then stacks, in order: Motion presets (video and image), Text style (text clips), and for clips that are not audio or text: Clip transform, Clip fades, the effect clipboard row ("Effect stack: N effects · clipboard N"), Visual effects, Light flash, Color key, Effect animation. For video, image, and text clips it adds Beat effects and Track beat events, and every clip ends with the animation curve editor and a "Clip Data" disclosure with the clip's raw record. If the clip is on a locked layer, effect and text edits say "That clip's layer is locked. Unlock the layer to edit it."

**Command** (kicker "TIMELINE EDIT"). The Command menu lists every command type the project service offers; the help says all of them have guided controls and that advanced dictionaries remain below without truncation. Choosing a type replaces the draft with that type's template, filled from the selected media, clip, and library artifact, and clears any earlier preview. An unreadable draft falls back to `set_output`. Under the guided fields is the "Expert command JSON" disclosure (16 rows, no spell check, field "Exact command JSON"). **Preview command** (label "Working…" while busy) and **Apply command** follow, and a preview appears in a "Command Preview" disclosure.

**Import** (kicker "IMPORT", notice "Add a media file or subtitles to this project."). It starts with the Missing media panel when donor clips are pending, then "Import a media file" and the subtitle and Speech sections described below.

**Production** (kicker "ARTIFACT-BASED PRODUCTION BUILDER", notice "Compose an editable named project from existing immutable Agent Rocko artifacts. Preview is effect-free; Create requires the unchanged reviewed production."). Production title allows 160 characters, and New named project allows 96 (placeholder "Documentary assembly"). The shots heading is "Shots (<n>/<max>)". The add button reads "Add <media name>" for a selected image or video, otherwise "Select image or video media", and is disabled when the shot limit is reached. A new shot lasts 5 seconds; its Duration (seconds) is 1 to 600 in steps of 0.1, and its narration box (accessible name "Shot <n> narration") holds up to 600 characters. With no shots: "Select an image or video in Project media, then add it as a shot." **Preview production** (label "Working…" while busy) needs at least one shot. The preview appears in a "Production Preview" disclosure.

**JSON Studio** (kicker "EXPERT PROJECT JSON"). It edits the whole project document and starts from the project schema's example. You review the change first, tick "Apply only the reviewed changes to this saved revision", and then **Replace project document** becomes available. Editing the draft clears the review and the tick, and a stale review is refused with "Review and confirm the current draft again."

**Render** (kicker "RENDER & DELIVER"). It begins with the output facts: filename, "<width>×<height>", and "<fps> fps", then **Edit output**, **Check encoders**, and the preflight and render controls described above.

### Inspectors

These open inside the same route. Reload and Prepare stay disabled while `busy` is set. **Add point** also stops at 64 points. **Prepare animation** stays disabled while a key notice is showing. **Prepare remove animation** stays disabled when there is no animation group. **Prepare track events** stays disabled while busy or while the panel marks the track unavailable. Prepare writes a timeline command. Preview command and Apply command, above, still have to accept it.

| Inspector | Heading | Buttons and fields |
| --- | --- | --- |
| Subtitles | Create subtitles from audio | Stop waiting, Edit settings. Audio source, Whisper size, Language, Task |
| Light flash | Light flash | Reload effects, Prepare flash. Flash instance, Mode, Color |
| Texture | Visual effects | Reload effects, Prepare effect. Effect |
| Color key | Color key | Reload color keys, Prepare color key, Prepare key removal. Color-key instance, Mode, Key color |
| Clip fades | Clip fades | Reload fades, Prepare fades |
| Transform | Clip transform, and Size, anchor and crop | Reload transform, Prepare transform. Clip fit |
| Effect animation | Effect animation | Reload animation, Add point, Prepare animation, Prepare remove animation. Effect, Animate, Easing |
| Background | Background, and Opacity animation | Reload background, Prepare background. Easing |
| Beat | Timing and response | Reload beat data, Prepare binding removal |
| Track beat | Track beat events | Reload track events, Prepare track events |

**Create subtitles from audio** uses an audio item in the project bin and the subtitle track, offset, and replacement settings above the inspector. Select an installed and loaded Whisper size (Tiny, Base, Small, Medium, Large, Turbo, or Underdog), optionally enter a language, and choose whether to keep the spoken language or translate to English. Turbo and Underdog cannot translate: choosing one removes "Translate to English" from the Task menu and switches the task to "Keep spoken language", and Underdog is English only (its Language box then has the placeholder "English only (en)"). A request with an unsupported size, task or language is refused before it is sent (`asr-validation.js`). The panel help still says "Uses shared Whisper and the text track, offset and replacement settings above. Install and load Whisper in Speech / Runtime first." (the Speech page's model controls are on its Models & engine tab). **Create subtitles** needs an audio selection. While a request is pending, **Stop waiting** stops waiting for its response; it does not establish that the request was cancelled. An uncertain request can be retried with its original audio, settings, and project revision. **Edit settings** starts a separate request, so inspect the saved outcome first.

**Import SRT subtitles** offers two ways to add existing captions. Paste SRT text and choose **Import subtitle clips**, or enter the saved captions artifact ID and choose **Import saved SRT**. Both use the selected text track, start offset, and replacement choice. Replacement affects existing clips on the target track; inspect that checkbox before importing. The saved-ID button requires a full `sha256:` artifact ID.

**Place Speech audio** prepares a timeline clip from an existing audio artifact. Enter its audio artifact ID and, optionally, captions and timing sidecar IDs; select an audio track and enter the start and duration. **Prepare Speech clip** requires an audio track and checks the IDs and timing. It opens the command panel with an `insert_artifact_clip` draft. Preview and apply that command to place the clip; preparing it does not place it. Captions can also be imported as text clips using the subtitle controls above.

**Light flash** applies to a visual clip. Select an existing flash or New light flash, enable it, and choose White, Black, Color, or Invert. Strength, flashes per second, pulse width, phase, decay, brightness, color mix, and flash color define the effect. **Prepare flash** validates these values and prepares the change. If the clip's effects changed while you were editing, reload before preparing another change.

**Visual effects** lets you select an existing supported effect or add one. The fields and ranges change with the effect; the enabled checkbox controls whether that effect participates. **Prepare effect** checks the fields and prepares the revised stack. For **Color key**, choose an existing key or a new one, then set mode, key color, tolerance, edge softness, spill suppression, and whether it is enabled. Remove color makes matching pixels transparent; Keep color retains them; the matte modes show the mask. Only one enabled color key is allowed, as the final effect. The page also checks compatible animation before **Prepare color key**; render preflight checks the resulting composition.

`createManualBeatInspector` and `createBackgroundBeatInspector` are the same `createBeatInspector`. On a clip the disclosure is "Beat effects". On the background it is "Background pulses". The clip help says "Sync this effect to a tempo or audio track. Prepare the change, then preview and apply it." The background help says pulses change brightness or color and do not change transparency. A keyed clip says it can pulse opacity or position, and that other beat effects are preserved but cannot be prepared here. **Reload beat data** and **Prepare beat effect** (background: **Prepare background pulse**) stay disabled while busy. **Prepare binding removal** is the danger button, also disabled while busy. If the saved beat data changes under a draft: "Beat data changed. Your draft is retained; reload it before preparing another edit." Legacy data says "This scope has legacy beat data. It is preserved; use JSON Studio to inspect it." A beat effect needs a video, image, or text clip. The function throws "Beat effects need a visual or text clip" otherwise, so the panel is not drawn for audio.

### Text

The text inspector is named "Text clip" and headed "Text". A sample is named "Text style preview". Every field is disabled while the editor is busy.

| Field | Choices and bounds |
| --- | --- |
| Text | Up to 2,000 characters |
| Font | DejaVu Sans (the default), DejaVu Serif, DejaVu Sans Mono, Arial, Segoe UI, Calibri, Times New Roman, Georgia, Verdana, Tahoma, Trebuchet MS, Courier New, Impact. A saved family outside that list is added at the top |
| Size | 12–240. Default 72 |
| Color | Default `#ffffff` |
| Align | Left, Center, Right. Default Center |
| Position | Top, Middle, Bottom. Default Middle |
| Background box | On by default. Box color defaults to `#000000`. Box opacity is 0–1 in steps of 0.05, default 0.35 |
| Outline | Off by default. Outline color `#000000`. Outline width 1–16, default 2 |
| Shadow | Off by default |

**Apply text** stays disabled while busy. The history label is "Edit text". Empty text is refused with "Text clips need some text." A new text clip from **+ Text clip** lasts 3 seconds and starts with the word "Text". If the project cannot take another layer: "The project already has the maximum number of layers." If the clip would pass 24 hours: "The timeline cannot be longer than 24 hours."

Animation is a second heading on the same inspector. Presets are Pop in (default), Lyric bounce, Fade drift, and Card push. Direction is Bottom (default), Top, Left, or Right. Duration is 0.12–10 seconds in steps of 0.05, default 0.6. Ease is Ease out (default), Ease in, Ease in/out, Linear, or Hold. The last animation choice stays across redraws. **Apply animation** stays disabled while busy. Its history label is "Animate text". **Clear animation** stays disabled while busy and while the summary is "No text animation". Its history label is "Clear text animation". A failure in this panel shows the error message under the buttons.

### Generate timeline Speech

The disclosure is "Generate timeline Speech". The help says "Generate text clips, then place the saved audio in one undo step. Install and load the chosen model in Speech first. Closing this view keeps the batch running." Leaving the editor does not cancel the batch. Speech models are installed and loaded on Create → Speech, then chosen here.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Text clips | Selected text clips (the start), One text layer, or All text clips. Changing it clears the review | Disabled while a request is in flight |
| Text layer | Shown only for One text layer. Options are the text tracks | Same |
| Speech model | Use project / clip settings, then each catalog name. Changing it clears voice overrides and the review | Same |
| Load model options | Reads the speech catalog | Disabled while a request is in flight |
| Voice and generation settings | Fields from the chosen model's accepted fields, skipping text. A boolean is Use saved / model default, On, or Off. Blank inherits project, then clip. This batch's explicit values win | Same |
| Additional overrides (JSON) | Starts as `{}`. Help: "Optional model, request and reference consent values. Blank fields inherit project then clip settings; this batch's explicit values take precedence." | Same |
| Save as project defaults | Stores the speech object from the current form | Disabled while a request is in flight |
| Audio layer / Caption layer | Automatic, or a matching track | Disabled while a request is in flight |
| Generate captions | Places captions with the audio | Same |
| Replace source text with captions | Replaces the source text | Same |
| Replace existing captions | Keep existing, For these text clips (the start), or On the caption layer | Same |
| Batch time limit (seconds) | Starts at 1800. The field has no min or max in this panel | Same |
| Continue after a failed item | Keeps going after one item fails | Same |
| Review batch | Previews how many text clips the batch will cover | Disabled while a request is in flight |
| Start batch | Starts generation for the reviewed request | Shown after a review. Disabled while a batch is active |
| Saved batches | Lists `<batch id> (<state>)` for this project | Disabled while a request is in flight |

After a review the line is "N text clips reviewed. Generation starts only when you choose Start batch." If the form no longer matches that review, Start says "Settings or project changed. Review the batch again." Changing Text clips or Speech model clears the review immediately. If a different start is still pending: "A previous start is pending. Recover it or open Saved batches before starting another batch." **Recover start** appears when a start is pending and no result is showing.

A result line reads "<state>: N/M audio results saved". **Item results** lists each clip id, state, and attempt. **Refresh status** rereads it. While the batch is active, **Stop batch** is available. When it is not completed and not active: **Resume batch**, **Retry failed**, and **Stop saved job**. When it is not active, **Forget batch record** asks "Forget this batch record? Saved media and timeline clips are kept." The confirmation is `forget:` plus the batch id. A completed batch offers **New batch**. When the batch completes, the editor reloads the project. If the returned change token still matches, it records one undo step named "Generate timeline Speech". If the token does not match, it clears that undo history. The callback does not write its own sentence on the page. The panel's own line remains "Generate text clips, then place the saved audio in one undo step."

### Beat tools

The disclosure is "Beat tools". The help says "Cut, snap, split and montage using a BPM grid or an analyzed audio source. Analyzed beats follow the audio clip's trim, timeline position and beat offset. Strength runs from 0 to 1; positive timing shifts place cuts later." A fresh visit starts from the project's saved BPM when one exists, otherwise 120 BPM, offset 0, and 4 beats per bar. The other starting values are All beats, Every Beat, minimum strength 0, timing shift 0, a limit of 16, and a montage clip of 0.75 seconds.

| Field | Bounds |
| --- | --- |
| Beat source | BPM grid, or `<id> (audio track)` / `<id> (audio clip)` |
| BPM | 20–320, step 0.1. Disabled while an analyzed source is selected |
| Offset (s) | Step 0.01. The stored grid keeps it between −3600 and 86400. Disabled with BPM while an analyzed source is selected |
| Beats per bar | 1–32. Disabled with BPM while an analyzed source is selected |
| Beats | All beats, Strong beats, Downbeats |
| Every | Beat, 2 beats, Bar, Half beat |
| Min. strength | 0–1, step 0.05 |
| Timing shift (s) | −8 to 8, step 0.01. A positive shift places cuts later |
| Limit | 1–500. Starts at 16 |
| Montage clip (s) | 0.05–30, step 0.05. Starts at 0.75 |
| Layer | `<track> · <name or type>`, or "No visual layers" |

While an analyzed source is selected and not yet verified, the status is "Verifying analyzed beats..." during the read, otherwise "Load beats for the current project revision." After a verified load with no newer status: "N verified beats loaded." **Load beats** appears only for an analyzed source. Its title is "Verify the saved audio analysis for this project revision". Every action button stays disabled while the editor is busy. The four edit buttons also stay disabled until their own ready check passes.

| Button | Title | Also unavailable until |
| --- | --- | --- |
| Suggest cuts | Move the playhead to the next beat cut | Beats are ready. Empty result: "No beat cut points found." Otherwise "N cut(s), next <t>s" and the playhead moves |
| Snap clip starts | Move each clip on the layer to its nearest beat | Beats are ready and a visual layer exists. No movement: "Clip starts already match beats." History "Snap clips to beats". Success "Snapped N clip(s)." |
| Split on beats | Cut the selected clip at every beat inside it | Beats are ready and the selected clip is not audio. History "Split clip on beats". Success "Split into N pieces." |
| Beat montage | Place the selected image/video media one per beat on the layer | Beats are ready, the layer list contains a video layer, and image or video media is selected. Success "Placed N clip(s)", plus ", M skipped" when some slots were skipped |

Refusals shown in the panel: "Load verified beats for this project revision first." Snap: "Choose a video or text layer.", "That layer is locked.", "No beat grid is available.", "That layer has no clips to snap." Split: "Select a video, image or text clip first.", "The selected clip's layer is locked.", "No usable beats fall inside the selected clip.", "No split points were usable." Montage: "Select image or video media first.", "No beat markers are available for a montage.", "Choose a video layer for the montage.", "That layer is locked.", "The length of <name> is not known yet.", "That video is shorter than the minimum clip length.", "Montage clips must fit within the 24-hour timeline.", "No open beat slots on that layer.", "No montage clips were added."

### Animation curves

The disclosure is "Animation curves". If the clip changes under a retained draft, the panel says "The clip changed. Reload before applying your retained draft." and offers **Reload curves**, disabled while busy. A clip with no finite duration says "The clip needs a finite duration." A saved curve that is not a list of at most 64 points says "This saved curve needs review in JSON Studio. Its data is preserved."

The property menu is named "Animated property". An audio clip offers Audio volume. An image or video clip offers Clip opacity, the transform fields below, and, for video, Audio volume. A text clip offers Clip opacity and the text fields. Volume is 0–4. The help for volume adds "Linear volume: 0 silent, 1 unchanged, 4 maximum." Other properties say easing controls movement toward the next point. Volume points do not keep an ease.

| Property | Bounds |
| --- | --- |
| Clip opacity | 0–1 |
| Horizontal position, Vertical position | −2 to 3 |
| Size, Width, Height | 0.01–8 |
| Rotation | −720 to 720 |
| Transform opacity | 0–1 |
| Horizontal anchor, Vertical anchor | 0–1 |
| Text position X, Text position Y | −2 to 3 |
| Text size | 0.25–3 |
| Text rotation | −720 to 720 |
| Text opacity | 0–1 |
| Audio volume | 0–4 |

Time for each point is 0 through the clip length, step 0.001. Volume presets fill the draft only: **Fade in**, **Fade out**, **Duck middle**, and **Reset volume**. **Add point** stays disabled at 64 points. **Prepare curve** sends the draft. **Prepare remove curve** stays disabled when the clip has no saved curve for that property. Fields and buttons stay disabled while busy.

Refusals from the command: "Choose a supported clip property." "Saved curves need review in JSON Studio." "Duplicate property curves need review in JSON Studio." "Conflicting volume curves need review in JSON Studio." "Use 2–64 volume points." "Use 1–64 points." "Time must be between 0 and <duration>." "<label> must be between <low> and <high>." "Times must be distinct to the millisecond." "Choose a supported easing." "A clip can have at most 64 curves." The ease menu shows the stored names with spaces instead of underscores, starting from linear.

### Motion

The panel is named "Motion presets" and headed "Motion". It applies to a video or image clip. Anything else is refused with "Motion presets need a video or image clip."

| Field | Choices |
| --- | --- |
| Preset | Slide in (the start), Slide out, Ken Burns in, Ken Burns out, Punch zoom, Float, Bounce, Rotate in, Fade move, Center reset |
| Direction | Left (the start), Right, Top, Bottom, Near, Far |
| Duration (s) | 0.1–60, step 0.05. The field starts at 1.2. The command then keeps it inside the clip: at least 0.1 seconds and no longer than the clip. A blank or non-positive request uses the shorter of 1.2 seconds and the clip |
| Ease | The same ease list as text animation. The stored start is ease out |

The summary is "No motion keyframes", or "N motion keyframe group(s): <properties>". **Apply motion** stays disabled while busy. Its history label is "Motion preset". Center reset writes the default transform and removes motion keyframes. **Clear motion** stays disabled while busy and while the summary is "No motion keyframes". Its history label is "Clear motion".

**Transform to selected** is titled "Copy this clip's position, size and rotation to the other selected clips". It stays disabled while busy and when fewer than two clips are selected. Its history label is "Apply transform to selected". **Transform to layer** is titled "Copy this clip's position, size and rotation to every video/image clip on its layer". It stays disabled while busy. Its history label is "Apply transform to layer". Clips that already match, and clips on locked layers, are left as they are. The last preset choice stays across redraws.

### Effect stack

A clip or a video layer can show "Effect stack: N effect(s)". When a stack is on the clipboard, the line adds "· clipboard N". **Copy effects** stays disabled while busy and when the stack is empty. **Paste effects** stays disabled while busy and when the clipboard is empty. Paste onto anything other than a video or image clip says "Effects paste onto a video or image clip." Paste onto anything other than a video layer says "Effects paste onto a video layer." An empty clipboard says "Copy an effect stack first." A paste that matches the current stack sends no command. Pasting onto a clip also drops keyframes that animated the old effect stack. Opacity, transform, and text keyframes stay.

### JSON studio

The studio edits the project document as JSON. The opening help says "Applied timeline edits are already saved as project revisions. JSON changes remain a draft until reviewed and applied. Recovery copies are limited to eight projects and 2 MiB total." The draft box is named "Project JSON draft". While the editor is busy, the inputs and buttons are disabled.

| Control | What it changes |
| --- | --- |
| Restore draft | Puts the recovery copy back into the box. Missing copy: "No recovery draft for this project." Same revision: "Draft restored. Review changes before replacing the saved revision." Older revision: "Draft belongs to an older revision. Compare with the current project before applying." |
| Save draft | Writes the recovery copy. Success: "Recovery draft saved in this app's browser storage." |
| Use saved project | Reloads the saved project into the box. "Showing the saved project. Any recovery copy is retained until you discard it." |
| Discard recovery copy | Removes the stored copy. "Recovery copy removed. The current editor text is retained." |
| Snippet library | Category starts at all. Search snippets filters titles. The list is named Snippet |
| Insert at cursor | Inserts the selected snippet. Disabled until one is selected |
| Use project template | Replaces the draft. Enabled only for a project template: Blank 1080p (1920×1080) or Blank vertical (1080×1920) |
| Review changes | Parses the draft and lists changed paths |
| Apply only the reviewed changes to this saved revision | The checkbox. It starts unchecked |
| Replace project document | Applies the reviewed draft. It stays disabled until the checkbox is checked and the review still matches this text and this revision |

A recovery copy that is waiting, before you edit, says "Recovery draft available from <time>. Saved project revision is unchanged." Review says "N changed paths; final semantics are checked again by the server." or, when the difference is too wide, "Review capped. Narrow the changes before applying." Each row is "added", "removed", or "changed", with Before and After when those sides exist. Compared with an older recovery base, the notice says "Compared the recovered draft with the current saved revision. Confirm only after reviewing these differences." Replace without a current confirmation says "Review and confirm the current draft again."

Other refusals: "Select a snippet." "Only a complete project template can replace the draft." "Project draft is too large." "Project exceeds the diff size limit." "Project exceeds the diff depth limit." "Draft exceeds its 2 MiB recovery limit. Export or shorten it before leaving." "Draft storage is full. Discard an unneeded draft first; existing drafts were retained." "Saved draft collection exceeds its limit." The snippet picker includes individual effects, effect stacks, and beat targets; inspect the selected snippet before applying it.

### Accessible names in the editor

Several editor controls have a screen-reader name that differs from the visible text beside them. The names, as the development source sets them, are:

| Accessible name | Control it names |
| --- | --- |
| Sort project media | The bin's sort menu: Import order, Name, Type, Largest first, Custom order |
| Preview mode | The group of three buttons Timeline, Source, and Rendered, each with a pressed state |
| Transcription audio source | The **Audio source** menu in Create subtitles from audio. Its first entry is "Choose audio", and the help says it transcribes the whole audio item |
| Subtitle Whisper size | The **Whisper size** menu in the same panel: Tiny, Base, Small, Medium, Large, Turbo, Underdog |
| Subtitle language | The **Language** box. Placeholder "Automatic", at most 32 characters. Help: "Leave blank to detect. Use a language code, such as en or es." |
| Subtitle transcription task | The **Task** menu: "Keep spoken language" or "Translate to English" |
| Enable light flash, Flash mode | The Light flash checkbox, and its Mode menu: White, Black, Color, Invert |
| Enable texture effect | The Texture checkbox (the visible label is "Enabled") |
| Enable color key, Key mode | The Key color checkbox, and its **Mode** menu |
| Animated effect | The menu that picks an existing animatable effect (listed as "<type> <number>", with "(track effect)" where it applies) or "New <type>" |
| Animation parameter | The parameter menu, shown only when the chosen effect has more than one animatable parameter |
| Enable beat binding | The beat-binding checkbox (visible text is also "Enable beat binding") |
| Snippet category | The JSON studio's snippet filter, starting at "all". A companion search box is named "Search snippets" |
| Media file | The file field in "Import a media file". Its help reads "Audio, image, or video · up to <n> MiB" |
| New project name | The name field in Import a project file (JSON), next to **Project JSON** (the JSON file from an existing project folder). The accessible names of those two are "Imported project name" and "Project file (JSON)" |
| Duration required (seconds) | The duration box in the relink step for clips that need a duration. Accessible name "Missing clip duration (seconds)", 0.001 to 86,400 |

### Live preview

An empty timeline says "Add media or text to preview the timeline." Preview images are named "Timeline preview". The frame follows the project's output size, or 16:9 when that size is missing. The transport buttons are **Start**, **Play**, **End**, and **Loop**. While playback is running, Play reads **Pause**. Its title is "Play (Space)" or "Pause (Space)". This player file records that title. The key listener that would answer Space was not in the same function. **Start** seeks to the beginning and does not by itself change play or pause. **End** seeks to 0.05 seconds before the end when there is a duration, and does nothing when the duration is zero. **Loop** is pressed while looping. Off, its title is "Loop playback — replay from the start when playback ends". On, its title is "Loop on — playback restarts at the end (click to disable)". The choice is stored in this browser as `vme.loopMode`. The scrubber is named "Live preview position". The time line is minutes and seconds, current over total. For text clips the preview draws the outline in proportion to the preview's text size (never thinner than a quarter of a pixel) and paints it behind the letters so it cannot cover them; the saved Outline width is unchanged.

A preview that is not a saved artifact is refused with "Preview requires a saved media artifact." A missing render contract says "The live preview render contract is unavailable." An empty background preview is labeled "Background preview" and "<duration> s · drop a clip to replace". That empty duration in the player is 10 seconds.

### What happens next

A finished render is a deliverable and an artifact. Deliverables lists the project output. Media holds the artifact id. Soundtrack Composer and Beat Analysis on Create → Music & Audio can feed this timeline. A donor project that still has missing files continues on Missing media, on this same editor.

### Requires

The editor opens as a project surface. Render uses the shared media tools. FluidSynth is optional and is not required to open the page. Timeline Speech uses a model you install and load on Create → Speech. This panel does not install it.

### Source read

- `project-workspaces.js` · the project list, `createVideoEditorRenderer`, `timelineView`, the edit toolbar, and the + Add menu
- `vme-project-import.js` · `createDonorProjectImport`, `createDonorRelinkPanel`
- `asr-choices.js`, `asr-validation.js`, `ui-presentation.js`, `media-thumbnails.js`
- `vme-layers.js` · `canDeleteLayer`, `layerMoveCommand`
- `vme-edit-modes.js` · `EDIT_MODES`
- `vme-timeline-edits.js` · `trimCommand`, `splitCommand`, `nudgeCommand`, `deleteCommand`, `snapTime`, `TimelineEditHistory`
- `vme-media-placement.js` · `mediaPlacementCommand`
- `vme-text-style.js` · `createTextStyleInspector`
- `vme-speech-panel.js` · `createTimelineSpeechPanel`
- `creator-production-panel.js` · `createCreatorProductionPanel`, narration and render workflow
- `vme-beat-tools.js` · `createBeatToolsPanel`, `DEFAULT_BEAT_LIMIT` (16), `DEFAULT_MONTAGE_SECONDS` (0.75)
- `vme-curve-editor.js` · `createClipCurveEditor`
- `vme-motion-presets.js` · `createMotionPresetPanel`
- `vme-effect-clipboard.js` · `createEffectClipboardRow`
- `vme-json-studio.js` · `createProjectJsonStudio`
- `vme-live-preview.js` · `mountLivePreview`, and `vme-live-player.js` · transport buttons, loop titles, `goToStart`, `goToEnd`

- `controls/06-projects.md`
- [WRITER-FACTS.md](../WRITER-FACTS.md), Video editor
- The panel and command files in the tables above

## Deliverables

> **In plain words.** The shelf of finished project outputs. **Use it to:** find rendered videos and generated project media. **Next:** playable files open in Media.

Route: `#/projects/deliverables`
Section: Create / Projects
Renderer: `project-workspaces.js` · `deliverables`
Opened from: the Deliverables tab

### What this page is for

Finished VME renders and generated project media, shown as ordinary artifacts. The page does not draw a separate delivery ledger. The navigation title is "Finished project outputs". Its description says to open saved renders and project media, that reports contain technical confirmation, and that playable media opens in Media.

### What you see

Heading "Deliverables". The line under it reads "Project videos, audio and images. Open an item in Media to play, inspect or download it." Two status chips follow: "<n> media outputs on this page" and "<n> technical reports".

The read asks for 48 artifacts. A card is kept when the producer name includes `vme`, compared without regard to case. The navigation list of output versions, technical verification, and export records is wider than this grid. Verification stays on Media → Sources.

While loading: "Loading saved files…". A failed read shows the error, or "Deliverables are unavailable.", with **Try again**. When no image, audio or video output was found: "No playable project outputs on this page. Open Media to browse the full library."

Image, audio and video artifacts are shown as cards. Each card has a heading with a type icon and a plain type label, a preview tile (images and videos try a small thumbnail, with the rules in chapter 15 under "Media thumbnails"; audio keeps its icon), the title (a readable name, or a type and date when none is saved), and the size as "<n> bytes". A **File details** disclosure lists Artifact ID, File type (the full media type), and "Created by" (the producer name). **Open in Media** (accessible name "Open in Media: <title>") stores that id as the selected artifact and then opens `#/media/player`. The hash itself does not carry the id. Chapter 01 describes that split. Artifacts of any other type go into a closed **Technical reports (<n>)** disclosure under the grid, with the note "Render receipts and supporting files. Artifact inventory revision <revision>." and the same card layout without a preview tile.

### Controls

The page keeps artifacts whose producer name includes `vme`.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Try again | Reloads after a failed read | Shown with "Deliverables are unavailable." |
| Refresh | Rereads the artifact page | — |
| Open all Media | Opens `#/media/library` | — |
| Open in Media | Stores the selected artifact id, then opens `#/media/player` | One button per card |

### What happens next

A deliverable that is an artifact opens in Media → Player and Media → Sources. Verification facts that belong to the manifest stay on Sources.

### Requires

An artifact page. The empty line is "No playable project outputs on this page. Open Media to browse the full library." A project that has not rendered can still open this tab.

### Source read

- `project-workspaces.js` · deliverables renderer, `createProjectDeliverableCard`
- `vme-client.js`

## Figures worth capturing

- All Projects with one saved project and the revision line readable. The evidence set mentioned a project named "Documentary cut". Use it only if that project is still a clean fixture.
- The empty editor at 1440×900: bin, preview, and timeline in one frame. The Add menu candidate `figures/07-projects-timeline-add-menu.png` matches the four labels confirmed above. A second crop of one layer row, with Lock, M, S, the Overwrite / Insert / Free modes, and one trim handle readable.
- The Text inspector open beside a selected text clip, sample and Apply text readable, timeline still in frame.
- Generate timeline Speech open before Review batch, with no secret and no batch id that belongs to a real account.
- Beat tools open on an empty timeline, heading "Beat tools", BPM grid selected, Suggest cuts visible.
- Animation curves open on one clip, with Prepare curve visible and JSON studio closed.
- JSON studio with the draft and Review changes visible, and no project path that belongs on a private machine.
- The live preview transport: Start, Play, End, Loop, and the time line, with the placeholder or one clip in frame.
- Deliverables with one finished render and the link that opens Media.

Skip frames that show a failed render log full of local paths, unless the chapter is specifically about that error and the path has been trimmed.
