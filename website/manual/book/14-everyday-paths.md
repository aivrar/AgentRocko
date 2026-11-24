# Everyday paths

> Walkthroughs for the development build as of 2026-10-30, based on the page chapters and their source reads. The app was not started. The app is under construction, so available controls, labels and component status can change; the packaged Tester copy has a few older labels (chapter 15).

The page chapters are a reference for individual controls. These examples put a few pages in the order a person might use them. They do not assume that a model, provider account, voice pack, or media file is already present.

## Connect an AI and send a first message

1. Open **Welcome → Start Here**, or **Models → Connect AI**. On Welcome, choose one of the four connection paths: an AI account, an API, LM Studio, or a local model. The form explains the requirements for the path you choose.
2. Complete and save the connection using that form. A saved connection is not necessarily ready to answer yet. Follow the status on the form: some choices require a restart, a separately running LM Studio server, or a reviewed local model load. For a local setup, saving the primary does not load its model or reserve a GPU.
3. Return to Welcome. When the primary is loaded and the page offers **Open Chat**, choose it. You can also open **Chat** from the sidebar. If Welcome says the saved setup needs attention or a restart is required, follow that status before expecting a reply.
4. In **Chat → Chat**, check the selected agent, enter a message, and choose **Send**. The default execution mode is **Ask before actions** (Full auto is the other choice, for one message at a time). If a request needs your permission, open **Review request**, inspect it, and approve only if you want that request to proceed. A request can expire; the approval covers that request rather than a blanket permission.
5. Read the response and any saved activity. If a result is unconfirmed, refresh and inspect the retained work before retrying. A stopped response can still have completed actions or background work.

For the form fields and connection-specific states, see [Welcome and Home](02-welcome-home.md) and [Models → Connect AI](08-models.md#connect). For approvals, stopping, and activity, see [Chat](03-chat.md#chat).

## Review an optional component

1. Open **Models → Install**, or follow the setup link from a studio or the Engines page. Find and select the component you need. Its details describe its purpose, dependencies, licensing, hardware, cost, and installability.
2. If the component offers **Review installation**, choose it. Read the readiness, required licenses, download, and disk estimates. A blocked review is a reason to resolve the listed conditions, not an invitation to assume that the component is ready.
3. When the review is ready, accept the required license notices and approve the step only if you intend to proceed. Follow the buttons the package offers: some provide a separate **Download files** and **Install**; others offer a background setup. A native package has its own reviewed background-install path.
4. Check the progress and final receipt on the indicated page. If the result is unconfirmed or a job is still active, inspect its status before trying another install. Verified files may be retained for a retry.
5. Return to the studio or **Models → Engines** to check its state. Installing a component does not load a model. If the task requires a loaded model, use the appropriate load or runtime page and review that action separately.

See [Models → Install](08-models.md#install) for package-specific controls, [Models → Load local](08-models.md#load) for local inference, and [Create → Speech](05-create.md#speech) for speech-model loading.

## Make a speech take and find it again

1. Open **Create → Speech**. If the page says setup is needed, use **Manage engines** to review the relevant speech component in Models → Install. Installing a pack and loading a model are separate steps. The available packs and their qualification can differ from the catalog snapshot in this book.
2. If the model needs loading, use Speech's **Models & engine** tab. Select the model and load action, choose the applicable options, and use **Review action** before **Load model**. A blocked capacity review prevents the load.
3. Return to **Synthesize**. Select the speech engine, enter the text, and choose an available voice or the engine default as the form permits. If you supply reference voice artifacts, confirm that you are authorized to use them and provide the consent basis required by the form.
4. Choose **Check request**, inspect the result, and then **Generate speech**. Editing the form after the check requires a new check. Watch the operation rather than assuming that submission means the audio is finished.
5. Follow the finished operation's **Import output** control if the audio still needs importing to Media. When the page offers **Open audio**, open it in Media → Player. Later, use Media → Library to search or filter for the artifact. Select an item to inspect it; a preview loads only when you choose it (**Load preview** or **Show contents** in the Player). Media → Sources shows the parent relationships recorded for an artifact.

If Speech is unavailable or a load is blocked, read the page's reason and return to the relevant setup or resource review. The complete forms, voice management, operations, and transcription are in [Create → Speech](05-create.md#speech); the library and player are in [Media](06-media.md).

## Prepare and run a workflow

1. Open **Create → Workflows**. If Comfy or its libraries are absent, review them in **Models → Install**. Return to Workflows after setup; the installed files and a running Comfy instance are separate states.
2. Paste a supported workflow graph, open a saved workflow, or use **Installed templates** to browse and inspect a template. An API graph can be placed into the draft; a native template can be exported through the selected runtime. Inspecting a template does not run it or download its models.
3. Select a suitable Comfy instance. If one needs to be started, review its startup options and use **Check start** before **Start Comfy**. Use **Check requirements** to inspect the graph's models and nodes. Review missing files and extensions through their own setup controls; catalog suggestions are not proof they are installed or compatible.
4. Choose placement if needed and use **Analyze graph**. **Run workflow** becomes available only when the graph is valid, the analysis is execution-ready, and any selected placement is valid. Changing the graph, instance, or placement requires another analysis.
5. Follow the operation and saved-run status. Live preview is temporary and is not the finished output. Once the run is complete, inspect its saved output in Media where the page offers it.

The [Workflows reference](05-create.md#workflows) covers templates, extensions, placement, saved runs, and cancellation in detail.

## Put media on a video timeline and render

1. Open **Projects → All Projects**, enter a name, and choose **Create project**. Open the saved project in **Video Editor**. An unreadable project is not opened by this control; its saved files are retained.
2. Add media to the project using the editor's **Import** control when media ingress is available, or choose an existing item from Media Library. Select media in the project bin and use **Add to timeline** to append it, or **At playhead** to place it at the playhead according to the current edit mode.
3. Preview and adjust the timeline. The toolbar's Overwrite, Insert, and Free modes affect how moved clips interact with other clips. Locked layers cannot be edited. Undo is available for supported timeline edits.
4. Open render controls and choose **Preflight render**. Review the analysis, then choose **Render project** when it is enabled. If the project changes after preflight, run preflight again. A submitted render continues if you leave the view; check its status instead of immediately submitting another one.
5. When the output is ready, use the offered video or Media controls to inspect it. **Projects → Deliverables** is the project output shelf; Media contains the resulting artifact as well.

The full editor, its import and placement rules, render status, and Deliverables are in [Projects and the video editor](07-projects-video.md). The pinned media tools and optional audio components are described in [Libraries, engines, and runtimes](12-libraries.md).

## Find and organize a saved artifact

1. Open **Media → Library**. Search by name, source, type, or other available filters; use **Apply filters** for the fields inside the Filters disclosure. If nothing matches, clear or broaden the filters. A full artifact ID can be opened directly from the search box.
2. Select an item to see its details. **Load preview** (or **Show contents** for text) loads a supported preview; the Player offers playback or image controls appropriate to the file. To inspect recorded sources, open **Sources** for that item.
3. To organize one item, edit its available tags, collections, notes, or pin and choose **Review changes**. Inspect the result, then **Save changes**. Changing the draft after review requires another review.
4. To organize several items, select them, fill the batch fields, and use **Review exact batch** before **Apply reviewed batch**. The batch replaces tags, collections, notes, and pin settings on the selected items, so inspect the proposed values carefully. Export and deletion are separate controls; reviewing organization does not delete a file.

The [Media chapter](06-media.md#library) describes the filters, preview limits, batch controls, and cleanup review.

## Generate an image or video with a hosted provider

1. Save an OpenAI or xAI API key in **Models → Saved connections**. The panel lists only keys whose provider name is `openai` or `xai`, and its own message names the base URL to use (`https://api.openai.com/v1` or `https://api.x.ai/v1`). A CLI subscription does not work here, and provider charges are separate from it.
2. Open **Media → Library** and open the **Hosted image & video** disclosure. It reads the provider list and jobs when it opens. If it says to save a key, do that and choose **Refresh keys & jobs**.
3. Choose Provider, Media type, Model, Mode and API key, then enter a prompt. For an edit or extend mode, select an image or video in the library and choose **Use selected media**, or paste its artifact ID.
4. Tick **Allow provider charges for this request** and choose **Generate**. Unchanged retries reuse one request key, so a lost reply is not billed twice.
5. Watch the job card. **Cancel waiting** only stops local waiting; the provider may still finish and charge. Finished outputs are saved in the Library. **Remove job** removes working files and history but keeps saved media.

The fields, models and limits are in [Media → Library](06-media.md#library).

## Inspect an operation before retrying or cancelling

1. Return to the page that submitted the job and read its current status. If it offers an operation ID, retain it so you can inspect the exact work. Leaving a page does not necessarily cancel a background job.
2. For the broader list, open **Work → Active**, find the task on the current page, and open its detail. The list is bounded and pages by task ID; an empty page does not establish that no older work exists.
3. Refresh the detail or use the originating page's supported status and recovery controls. A result marked unconfirmed needs inspection before a new submission; a retry of the same saved request can have different behavior from creating a new one.
4. If you intend to cancel an active operation from Work → Active, type the exact operation ID, choose **Review cancel**, and then **Cancel reviewed operation**. The service checks ownership. A cancellation request is not by itself proof that every piece of work has already stopped.

See [Work → Active](04-work.md#active) and the originating studio or install page for the available controls and state-specific limits.

## If a page or operation needs attention

- A workspace that cannot load offers **Try again** (or **Retry**). That retries opening the interface; it is not evidence that a job succeeded or failed. See [The window](01-window.md#when-a-page-is-still-loading).
- A component can be qualified in the catalog and still be absent from this copy. Check **Models → Engines**, then review the component on **Install** if needed. See [Models](08-models.md#engines).
- For an operation that may still be running or whose outcome is unconfirmed, inspect its status on the page that started it. **Work → Active** provides a broader operations view; its cancellation is a separate reviewed action. See [Work](04-work.md#active).
- A generated artifact and a project are different things. Inspect the artifact in Media; continue editing the project in Projects. Deleting or cleaning media is a separate action with its own review and confirmation.

## Figures worth capturing

- A four-frame connection path: Welcome's four choices, one connection form with all secrets empty, the ready status, and the Chat composer. Caption the example path and show restart or load steps separately when that path requires them.
- A speech take in four frames: Runtime review, the checked Synthesize form, the submitted operation, and its finished audio in Media. Use sample text and a voice whose use is authorized; avoid private voice files and paths.
- A project with one sample clip in the bin and timeline, followed by render preflight and the finished item in Deliverables. Keep project names and media free of private information.
- An optional package's requirements and review, before confirmation; a separate completed receipt if a suitable safe example exists.
- A Library item with its organization review, and an operation detail with cancellation still at the review step. Use sample data and keep destructive actions unsubmitted.

## Sources

- [Welcome and Home](02-welcome-home.md), [Chat](03-chat.md), and [Models](08-models.md): connection and conversation controls and source citations.
- [Create](05-create.md) and [Media](06-media.md): speech, operation, player, and library controls and source citations.
- [Projects and the video editor](07-projects-video.md) and [Work](04-work.md): timeline, render, and operation controls and source citations.
