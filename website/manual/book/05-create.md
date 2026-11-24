# Create

> This chapter describes Create in the development build, read from source on 2026-10-30. The build is under construction, so labels can change. Engine families and their catalog states are indexed in [Libraries, engines, and runtimes](12-libraries.md).

> **In plain words.** Create is where you make things: speech, images and video, music, edited audio, and workflows. Begin with Studio. Each tool tells you which engine it needs, and anything missing is added in Models → Install.

Start at [Studio](#studio), or go directly to [Speech](#speech), [Image & Video](#image--video), [Music & Audio](#music--audio), [Specialist Text](#specialist-text), [Audio Edit & Finish](#audio-edit--finish), or [Workflows](#workflows). A workspace can open before its optional engine is installed; use the readiness and review controls on that page.

Create is the studio group. The eyebrow is "CREATOR STUDIO" and its description is "Speech, text, image, video, music, audio, and advanced workflows by outcome." You start from an outcome: speech, image and video, music and audio, specialist text, a finished audio master, or a Comfy workflow. Studio is the front door. The other tabs are the rooms.

Installing the engine is Models → Install. A page in this chapter still opens when the engine is absent. On Image & Video, Music & Audio → AI Engines, and Specialist Text, an absent engine is labeled "<display name> · Not installed" and the chip says "Setup needed". Whisper sizes say "installed" or "not installed" on the size menu. Finish uses the FFmpeg availability chip instead of that phrase. Catalog confidence is a separate sentence from the button. A deferred Omni engine can still show its button.

## Studio

> **In plain words.** The starting point for making things. **Use it to:** choose what you want to create (speech, an image or video, music, audio editing) and see which engine and model each one needs. **Next:** the tool you pick opens on its own tab. You can also ask Rocko in Chat to do the same work.

Route: `#/create/studio`
Section: Create / Create
Renderer: `app.js` · `renderCreateStudio`
Opened from: the sidebar; the Studio tab

### What this page is for

Studio is the outcome-first entry. The navigation title is "Choose what to create". Its description says to start with speech, an image or video, music, or editing, that each tool shows the engine and model it needs, and that you can ask Rocko to do the same work from Chat. It is the index of this chapter.

### What you see

Kicker "CREATOR STUDIO". Heading "Make something new." The line under it is "Create speech, images, video, and music. Choose a workspace to get started; advanced settings are there when you need them."

Four metric cards: Product state (the value is Ready, Degraded, Paused, Recovering, Connecting, or Unavailable, with "Updated <time>" or "Waiting for the product-state service" under it), Creative work (active operations whose capability id starts with `tts.`, `omni.`, `comfy.`, `media.`, or `vme.`), Shared artifacts, and Public ingress. The ingress card writes the literal text "10190" and "One authenticated Agent Rocko surface". It does not read `instance.ini`, so it can differ from the port a particular install actually uses.

Under Creative work the sub-line is "Running jobs and items that need attention on this page". Shared artifacts counts the artifacts in the current product-state page, and its sub-line is "More are available" when another page exists and "Saved outputs" otherwise.

Six outcome cards follow. Each has a kicker, a title, a description, a small footnote, and an **Open workspace** button. Specialist Text is a tab in this section and is not one of these cards.

| Kicker | Title | Footnote | Opens |
| --- | --- | --- | --- |
| VOICE & LANGUAGE | Speech | Long scripts, voices and captions in one place | `#/create/speech` |
| IMAGE & MOTION | Image & Video | Outputs appear in your Media library | `#/create/visual` |
| MUSIC & SOUND | Music & Audio | Each engine shows only the options it supports | `#/create/audio` |
| EDIT & MASTER | Audio Edit & Finish | The original remains untouched | `#/create/finish` |
| NODE WORK | Comfy Workflows | Review models and GPU settings before running | `#/create/workflows` |
| ALL OUTPUTS | Media and lineage | Your creations, together in one library | `#/media/library` |

The card descriptions are: "Create speech, choose voices, transcribe audio and add captions."; "Create and edit images or video with ComfyUI and other supported engines."; "Make music and sound effects. Each engine shows the options it supports, with advanced settings available when needed."; "Open audio from Media, select a section, apply supported processing, check it and save a new file."; "Open a ComfyUI workflow, check what it needs, then run it and follow its progress."; and "Find generated files in Media, play them and inspect their sources."

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Create speech | Opens `#/create/speech` | — |
| Create image or video | Opens `#/create/visual` | — |
| Create music or audio | Opens `#/create/audio` | — |
| Open Media | Opens `#/media/library` | — |
| Speech card **Open workspace** | Same speech tab | — |
| Image & Video card | `#/create/visual` | — |
| Music & Audio card | `#/create/audio` | — |
| Audio Edit & Finish card | `#/create/finish` | — |
| Comfy Workflows card | `#/create/workflows` | — |
| Media and lineage card | `#/media/library` | — |

`creator-production-panel.js` is named for this area and was not the function that paints these cards. `renderCreateStudio` in `app.js` is the screen.

### What happens next

The chosen studio. Recent outputs continue in Media.

### Requires

Studio itself. Individual outcomes need the engines named on their own pages.

### Source read

- `app.js` · `renderCreateStudio`
- `creator-production-panel.js`

## Speech

> **In plain words.** Make speech from text, or turn speech into text. **Use it to:** choose an engine and voice, type your text, check the request, then generate. **Next:** finished audio goes to Media. If a voice engine is missing, Models → Install adds it.

Route: `#/create/speech`
Section: Create / Create
Renderer: `creative-workspaces.js` · `speech`
Opened from: Studio, or the Speech tab

### What this page is for

One speech studio for every qualified voice engine. The navigation title is "Make or transcribe speech". Its description says to choose an engine and voice, enter text, then review the request, that jobs and results remain available while you work elsewhere, and that additional controls depend on the engine. The page covers text and voice, long form, and transcription. Engine-specific controls stay on the page. They are not flattened into one generic form.

### What you see

Heading "Speech". The line under it is "Convert text to audio and explore voice options." The status chip is Working, Connecting, Idle, Setup needed, Unavailable, or Connected. While the catalog loads: "Loading voices and speech jobs…". A failed load shows the error with **Try again** and the fallback "Speech tools could not be loaded." When speech is idle, the readiness line is the availability reason ("Speech is idle. Load an installed model to start the speech service."), and **Load a model** opens Models & engine. When it is unavailable for another reason: "Install a speech engine to generate audio. You can explore its settings below." **Manage engines** opens `#/models/install`. Six local tabs: Synthesize, Models & engine, Voices, Jobs, Projects, and Jobs & transcription. Leaving Voices stops a preview. A remembered speech operation appears as "Latest speech operation" outside Synthesize, with **Check status** and **Open operation**. Check status is disabled while busy or unavailable; a completed result can be opened to import its audio.

### Controls

The generate form is the front of the page. **Check request** calls `ttsClient.dryRun`. **Generate speech** calls `ttsClient.submit`.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Speech engine | The model whose contract builds the form | Fields disable while a request is busy |
| Text | The words to speak. Required when the contract says so | Busy |
| Reference voice consent | Checkbox: "I confirm I am authorized to use these voices." Shown when the contract accepts reference artifacts | Busy. Required only when reference artifacts are supplied |
| Consent basis | A select filled from `ttsLimits.consentBases` | Busy |
| Check request | Dry-run. The label is "Working…" while busy | Disabled while busy, and when status is `unavailable` |
| Generate speech | Submits the checked request | Disabled while busy, when there is no plan, or when status is `unavailable`. If the form changed after the check, the error is "The request changed. Check it again before generation." If no engine is enabled, the error is "Install and enable a speech engine before generating audio." |

**Synthesize** is kicker "SPEECH REQUEST". The first group of fields is, in order: Text to speak, Voice, Mode (XTTS only: "Clone a reference voice" or "Use a built-in speaker"), Language (only when the engine uses one: "Text language" on XTTS, otherwise "Speech language"; it is "Verification language" when only speech checking uses it), Speaking speed, File format, and Make subtitles (SRT). A field the engine does not accept is not shown. A field that depends on another choice is disabled until that choice is made: Required match and Speech checker size need "Check speech against text", Subtitle timing model and Words per subtitle line need Make subtitles, and the finishing fields (speed, echo, trimming, padding, pauses, blending, loudness and peak limit) are disabled by Skip clean-up. The labels and help come from `creator-field-copy.js` (for example "Variation (temperature)", "Skip clean-up", "Loudness target (LUFS)", "Blend quiet chunk edges (seconds)"), and a field with a default shows it as a placeholder or "Default: <value>". Choosing Make subtitles or Mode redraws the form. The text label is "Text to speak *", the box is six rows, and the placeholder is "What should Rocko say?". The character limit is `global_limits.max_synthesis_text_chars`. Voice is "Reference voice *" when the contract requires it, otherwise "Voice". The menu starts at "Choose a reference voice" or "Use engine default / no voice", then Built-in engine voices and Saved managed voices. A voice that is not in the menu is labeled "<name> (manual)". Saved managed voices are offered only when the engine supports reference voices. A manual voice name goes in a **Custom voice** disclosure (open when the current voice is not in the menu), whose field is named "Reference voice filename" when a reference is required and "Custom voice" otherwise. Its placeholder is "Saved reference voice filename", "Built-in voice name" (when the engine has a fixed list), or "Public voice identifier or supported voice description". **Refresh voice choices** and **Engine capabilities** stay disabled while busy and while status is unavailable. A voice-list failure says "Engine voice choices unavailable: " plus the error. When the engine has style cues, the menu starts at "Choose a style cue". VoxCPM2 uses **Apply voice design**. Other engines use **Insert style**; the panel is headed with the engine's display name and "voice design" or "inline style", and says "These cues use the engine’s supported format and are inserted at the cursor." Some engines add cues: Chatterbox Turbo offers Laugh, Chuckle, Sigh, Cough, Gasp, Clear throat and Whispering; Drama 3 offers Speaker 1, Speaker 2, Laugh and Sigh; Breeze offers Laugh, Sigh, Cough and Clear throat. Engine settings open when a field in that group is required. Audio, output, and reference options start closed. Whether each group is open is remembered while you stay on the page. Reference artifacts add the consent checkbox already in the table. Consent basis is Authorized, Licensed, Public Domain, Self, or Synthetic.

**Models & engine** is "Speech models". The line says "Load an installed model, adjust its workers, or unload it. Review checks GPU headroom even while Speech is idle; Load checks again." Model (a speech or transcription model from the catalog, shown by display name), Action (Load, Scale, or Unload), Device (placeholder "Automatic", max 128, with CPU and the devices from **Refresh status**), "Automatic worker count" 0–16 on Scale (help: "Workers with custom part placement stay loaded; stop those from Workers & diagnostics."), and on Load: Weight precision, **Wait for load** (checkbox "Wait for the model load response"; help "Keep this request open until the model is ready or the timeout is reached."), and Load timeout (s) from 1 to 900. Precision choices come from the catalog for that model. On Load, a checkbox **Choose devices for individual parts** (named "Choose devices for individual model parts") switches from automatic placement to a menu per model part: Main model, Audio codec, Vocoder, Speech aligner, Audio decoder, or Text encoder, each "Choose device" plus the detected GPUs and, when the part can run on a CPU, "CPU (slower)". The help says automatic placement keeps the model together when it fits and splits supported parts when needed, and that the Device field with automatic placement does a whole-CPU load. Reviewing a custom load needs a device for every part ("Choose a device for every model part before reviewing the load."). While the speech service is idle, the tab offers **Connect to find devices** ("Start the speech service, then Refresh status to choose GPUs for individual model parts. This does not load model weights."); when no GPU list is available it says "Refresh status to find available GPUs." If the service is not running, a status error reads "Speech is not running yet. Choose an installed model, then select Review action and Load model. After loading, Refresh status shows its devices and workers." Labels the page can show are Auto (engine default), FP16 (16-bit), BF16 (16-bit), and FP32 (32-bit). The menu is disabled when only one choice exists. Unload asks you to type `unload:` plus the model name before **Review action** or **Unload model** can run. **Refresh status** says "Checking model status…" and is disabled while that read runs. **Review action** says "Reviewing action...". A load review uses the preflight reason, or "Request checked. GPU capacity is confirmed during load." Other actions say "Action reviewed. Apply when ready." The apply button reads **Load model**, **Set workers**, or **Unload model**. It stays disabled while busy, until a review exists, until unload confirmation matches, and when the capacity preflight status is `blocked`. Changing a field clears that review. The review, the status snapshot and the last result are kept in closed disclosures named Review details, Devices and workers, and Technical result.

The same tab mounts **Workers & diagnostics**. The line says "Choose the workers to unload, stop or restart. Cancel their active jobs first. Actions run in order and stop if a result cannot be confirmed." The idle line is "Refresh to inspect owned Speech workers." **Refresh workers** then says "<N> registered workers." **Gateway log** and **Worker log** read 200 lines. An empty log says "No log lines are available." A cut log adds " (bounded tail)". **Select idle** takes workers whose status is ready, idle, dead, or maintenance_failed, up to 64. **Clear selection** needs a selection. Cards page 16 at a time and name the model by its display name. A worker with custom or automatic part placement adds a line such as "Custom placement · codec: GPU 1 · vocoder: CPU". A checkbox disables once 64 are selected. **Use in speech** stays disabled unless that worker is ready and its model is not whisper. It fills the Synthesize worker and device and opens Synthesize. The action menu is Stop processes, Unload weights, or Restart workers. **Review workers** needs a selection. A review that is allowed says "Reviewed <N> exact workers. Ready to apply." Otherwise: "Some workers are busy, changing state or missing. Refresh and adjust the selection." **Apply to selected** stays disabled until that review is allowed. While it runs, **Stop remaining** says "Stopping after the current request; no further worker actions will start." A stop in the batch says "Stopped at <worker>: <error>. Inspect the operation and refresh workers before another action." The log filter is All lines, Info, Success, Warnings, or Errors, plus **Scroll to latest** and **Clear log view**. A filter with no hit says "No matching lines in this tail."

**Whisper sizes** sits under the workers. The opening line is "Load a Whisper worker in Models & engine, then refresh sizes to see which transcription models are installed and loaded. Add other sizes from Models > Install." **Refresh sizes** says "Size observations refreshed. Unknown means the worker did not answer." or "No Whisper workers. Load one above first." The worker menu is "<n>: <device> / <status> / <last 8 of the id>". Size options come from the worker's available models and are marked installed or not installed. Size action is Load size or Unload size. The page says a change uses this worker only and never downloads weights, and that up to two sizes are cached per worker. **Review size** and **Apply size** stay disabled until the worker is ready, its observation is observed, and a load targets an installed size. A review says "Reviewed <size> on <device>. No download or worker startup." or "Worker or installed content changed. Refresh sizes." Apply says "Applying <size>..." and then "<size> loaded." or "<size> unloaded." A failed apply says the action was not confirmed and names the operation to inspect.

**Voices** is "Import voices". Choose **Audio files** or **Audio from Media**, not both: "Choose files or Media IDs for this batch." Files are WAV, MP3, FLAC, OGG, or M4A, up to 50 MiB each and 200 MiB per batch. The file picker stays disabled when there is no application client. Artifact ids must be unique `sha256:` ids, one per line. A batch is 1 to 32 voices. Consent confirmation is required: "I am authorized to use all selected voices." **Import voices** stays disabled until that box is checked. Imports run one at a time. **Select all** takes the first 32 saved voices. **Review deletion** lists them and says original Media artifacts are retained. **Delete N voices** is the danger button. While a batch runs, **Stop remaining** is available. An unconfirmed row stops the batch: "Batch stopped on an unconfirmed result. Inspect the recorded operation before retrying." An empty library says "No saved voices are currently reported." Each card has **Play**, **Stop**, **Inspect**, **Manage**, **Import audio artifact**, and **Transcribe**. Stop says "Preview stopped." Manage opens New voice name and Delete confirmation. **Rename voice** sends the new portable name; **Delete voice** stays disabled until the field is exactly `delete-voice:` plus the filename.

**Jobs** filters by Engine filter (blank means every engine), Status (All statuses, Running, Completed, Failed, Cancelled), Since, and Until. **Apply filters** restarts at the first page. An empty page says "No speech jobs are currently reported." Each card has **Details**, **Manifest**, **Verification**, **Output info**, and **Manage**. Manage opens Chunk index from 0 to 100,000, **Import chunk**, **Import job archive**, **Recover job**, and **Delete job**. Delete stays disabled until the field is exactly `delete-job:` plus the job id. **Previous 50** is disabled on the first page. **Next 50** is disabled when the page reaches the reported total. The count reads "<first>-<last> of <total>".

**Projects** is "Speech compatibility projects". The line says these are path-free groupings owned by the TTS compatibility service, and that AR operations and Media artifacts remain authoritative. Empty: "No TTS compatibility projects are currently reported." Each card has **Details**, **Import ZIP to Media**, and **Manage**. **Delete compatibility project** stays disabled until the field is exactly `delete-project:` plus the name.

**Jobs & transcription** is "Speech operation" (kicker "SAVED WORK"). The line says "Use the ID from your speech request or Work. Actions apply only to that operation." When speech is idle: "Speech is idle. Connect the gateway to inspect saved work without loading a model." and **Connect for status**. When it is unavailable: "Speech is unavailable. Manage engines before checking or continuing an operation." Operation ID allows 160 characters. Once the runtime is available, the buttons are **Status**, **Verification**, **Import output**, **Import captions**, **Import timing**, and **Cancel operation**. Chunk index is 0 to 100,000. Replacement text allows 100,000 characters. **Edit chunk** and **Rerun chunk** stay disabled while busy and while the runtime is unavailable. Caption generation controls: Words per line 1–20, Whisper size Tiny, Base, Small, Medium, or Large (as the catalog lists them), and **Source guided** (checkbox "Guide alignment from synthesis source"; help "Use source timing when available."). **Generate SRT** uses those fields. Transcribe audio says the transcript is saved to Media. Input audio artifact takes an artifact id, and starts as the last one you transcribed in this browser. Whisper size ("Uses installed content and starts a worker if needed. Choose its device in Models & engine."; the sizes come from the speech catalog, and `asr-choices.js` describes Tiny, Base, Small, Medium, Large, Turbo, and Underdog), Task (Transcribe or Translate; translating is removed for a recognizer that cannot translate, and the help then says "This recognizer transcribes only."), Language (optional, max 32, blank means detection; for an English-only recognizer the help says "English only (en). Use Whisper for other languages."), and "Include word timestamps". **Start transcription** says "Transcribing audio…" while it runs, then "Transcription complete." A timed-out or server-failed transcription adds "The original request may still finish. Check transcription, then recover its saved transcript before starting again." A closed disclosure **Transcription status & recovery** holds the Transcription request ID (remembered in this browser, with the help "The last request is remembered in this browser. Check or recover it without running speech recognition again."), **Check transcription**, and **Recover saved transcript**. A check reports "Speech service: <state>." plus "A saved result is available to recover." or "No retained result is currently available." A recovery says "The original request did not run. You can start a new transcription.", "The original transcription is still running or awaiting a worker. Check again later; recovery did not run inference.", or "No completed transcript is available yet. Check again later; recovery did not run inference." A result headed "Transcript ready" shows the text, or "No speech detected." A finished result is headed "Audio ready in Media" (**Open audio**), "Captions ready in Media" (**Open captions**), "Timing file ready in Media" (**Open timing file**), "Transcript ready in Media" (**Open transcript**), or "File ready in Media" (**Open file**), and the button opens the player. Captions that need review say so: "Captions need review: no speech timing was available.", or, when the script match is under 80%, "Captions need review: the speech check reported a <n>% script match. Review the audio and timing; a larger transcription model may help." If captions failed: "Audio completed, but captions could not be generated. Open the operation details for the error." A generation that times out says "Captions may still finish. Refresh this operation before generating again." A failure that mentions too few resources reads "This speech model cannot fit alongside the work already loaded. Open Models & engine, review the idle workers under Workers & diagnostics, and stop the ones you no longer need before loading again. Busy workers must finish or be cancelled first." Progress, when the operation reports it, is "<current> of <total> completed".

`tts.core` is installed by default. Voice packs are not. `tts.vits` is `pending_ar_qualification`. Whisper (`tts.whisper`) is transcription. Voxtral (`tts.voxtral`) is the other speech-model pack. Keep those statuses next to the names when the row shows the engine.

### What happens next

A spoken artifact opens in Media → Player. Timeline speech inside the video editor is a different panel. Link to chapter 07 and leave its buttons there.

### Requires

`tts.core` for the studio shell. A voice pack for a specific voice. Qualification and a successful take are different facts.

### Source read

- `creative-workspaces.js` · `createSpeechRenderer`, `renderSynthesis`, `renderVoices`, `renderJobs`, `renderProjects`, `renderRuntime`, `renderOperations`
- `tts-client.js` · whisper sizes, tasks, job statuses, and consent bases
- `tts-voice-batch.js` · `MAX_VOICE_BATCH`, `voiceFiles`
- `tts-whisper-panel.js` · `createWhisperPanel`
- `creator-field-copy.js` · `speechFieldCopy`, `speechFieldState`; `asr-choices.js`, `asr-validation.js`
- `tts-worker-panel.js` · `createSpeechWorkerPanel`
- Catalog rows in chapter 12, from `inventory/optional-components.json` and `inventory/tts-engine-locks.json`

## Image & Video

> **In plain words.** Image and video creation with the installed engines. **Use it to:** pick an engine, fill in its inputs, check the request, and run it. **Next:** results open in Media. Missing engines are added in Models → Install.

Route: `#/create/visual`
Section: Create / Create
Renderer: `creative-workspaces.js` · `visual`
Opened from: Studio, or the Image & Video tab

### What this page is for

Omni visual engines, organized by operation schema, readiness, preflight, execution, and output. The family filter keeps engines whose modalities include image or video.

### What you see

Heading "Image & Video Studio". The line under it: "Choose a visual engine, then check its supported operation and inputs." The count chip is "<n> engine" or "<n> engines". While the catalog loads: "Loading creative engines…" A failed catalog shows the error with **Try again** and the fallback "Image and specialist tools could not be loaded." (on Specialist Text and Music & Audio the shared loader uses its own page name). When the runtime is down, the heading is "Omni generation runtime is unavailable." and the page says no catalog, schema, model-load, or generation action was requested.

The navigation title is "Make images and video". Its description says to choose an engine and its supported action, check model placement and available GPU memory before loading, and that reference inputs and settings depend on the selected engine. The engine menu labels each row "<display name> · Not installed" when the component is absent, and uses the status word otherwise. The count chip on this page reads "<n> tools · <m> ready image engines". The chip is "Worker ready", "No worker running", or "Setup needed". Setup needed links to `#/models/install` with the words "Set up in Models". Fields are Engine and Operation. A generic engine also shows Worker, or "No worker running" when none is loaded; with more than one worker each entry is "<display name> · worker <n> · <state>". When no installed engine can generate images, the page opens with a panel "Choose how to create an image or video": "For ComfyUI, open Workflows to choose models and run an image or video workflow. Other visual tools are available below; none is selected as a ready image generator." Its buttons are **Open Comfy workflows** (to Create → Workflows) and **Set up an image engine** (to Models → Install), and the other tools sit in a closed disclosure. Request fields come from that engine's schema. Text, prompt, and query stay in the main form. The rest sit under "Advanced model settings". MiniCPM-o adds: "MiniCPM-o currently offers image and audio input in Chat, plus Speech output. Video input is unavailable."

Before a check: "Set the request fields, then check them before running the engine." A planned check that is not ready to run says "Load this engine, then check the request again." The current catalog modalities are audio, text, and image. No engine lists `video` as its own modality. Image engines land on this page.

### Controls

Shared by Image & Video, Music & Audio → AI Engines, and Specialist Text. `createOmniRenderer` is one function. The family argument changes the primary verb.

**Check request** calls `omniClient.dryRun`. It is disabled while busy, when the engine schema has not loaded, and on a generic engine with no worker selected. The label is "Working…" while busy.

The primary button stays disabled until the dry-run plan has status `planned`, the worker is loaded or the runtime is ready, the scorer is not explicitly unloaded, and no earlier generation is still unsettled. If you run too early the error is "Load the engine and check this request again before running it." If another request is still open: "Settle or cancel the saved request before starting another." While the contract is loading, the form says "Loading this engine's request contract…". If the runtime is down, the heading is "Omni generation runtime is unavailable."

The primary button is one control whose label changes (`creative-workspaces.js`):

| Condition | Label |
| --- | --- |
| mode `chat` | Chat |
| mode `speech` | Create speech |
| audio family and the operation is text-only | Run analysis / planning |
| mode `vae_encode` | Encode audio |
| family `text` | Run text |
| visual family | Create media |
| otherwise | Create audio |

On this page the visual-family label is **Create media**. Shared actions include Check request, worker controls, and Startup LoRA where that engine offers it.

#### Engine runtime and workers

These controls are shared with Music & Audio → AI Engines and Specialist Text, but the available fields depend on the selected engine. Opening the disclosure does not start a worker.

For a generic engine, **Check worker start** reviews the chosen instance, variant and placement. **Start worker** is enabled only when the checked plan is ready and any required remote-code confirmation matches. Changing a start field clears the review. Starting a worker and loading its model are separate actions. A missing model file or unavailable worker supervision is reported on the page.

| Setting | Purpose |
| --- | --- |
| Instance ID, Variant, Private port, Precision | Identify the private worker and its engine variant. Leaving the optional port blank lets Rocko allocate one. Precision choices are auto, fp16, bf16, and fp32 |
| Worker placement | Optionally override the default with a supported placement mode, primary device, eligible GPU identities, GPU headroom, and bounded CPU memory. Manual maps use expert JSON. The page explains the selected engine's supported modes |
| Remote model code | Off by default. Enabling it requires the exact `trust-remote-code:<engine>:<instance>` confirmation shown by the form |
| Startup LoRA | Available for the listed Qwen and MiniCPM workers. A registered `custom:<name>` is applied on load; changing it requires stopping and restarting that worker |

The labels, limits and help in that block, as the development source writes them:

| Field | Input and limit | Help or note |
| --- | --- | --- |
| Instance ID | Text | "Stable path-free identity for this private worker." |
| Variant | Menu of the engine's catalog variants; a variant whose content is missing says so in its label | "Exact engine variant from the catalog." |
| Private port | Number, optional | "Optional; blank delegates safe port allocation to Agent Rocko." |
| Precision | auto, fp16, bf16, fp32 | "Exact worker-start precision." |
| Override the engine's default placement | Checkbox that reveals the guided placement fields below | When the engine lists no guided mode, only the expert box is offered |
| Placement mode | Menu of the engine's guided modes (every mode except manual) | "Manual module/component maps remain in Expert JSON." |
| Primary device | A menu (Automatic, CPU, then each detected GPU by name) when GPU names could be read, otherwise a text box | "Automatic lets Agent Rocko choose. Detected GPU names are shown here; device IDs are available below." |
| GPUs allowed for this worker | A checkbox per detected GPU, up to 16 (one for ACE-Step and YuE2) | "Leave all unchecked for automatic selection. Up to 16 devices; ACE-Step currently supports one GPU per worker." A note appears when more are checked than the engine allows, when a saved ID matches no detected GPU, or when GPU names are unavailable |
| Device IDs (advanced) | A closed disclosure with Eligible GPU identities, a text box, comma or space separated, at most 16 | "Optional comma/space-separated exact GPU IDs. Use this if discovery is unavailable, or for saved cuda:N aliases." |
| GPU headroom (MiB) | Number from 0 to 1,048,576 | "VRAM kept free on each selected GPU. The remaining budget is reserved for the worker." |
| CPU placement/offload | Checkbox "Allow bounded CPU memory" | "Set a system RAM limit." |
| CPU memory budget (MiB) | Number from 0 to 1,048,576; YuE2 requires at least 16,384 | "Must be positive when CPU is selected or allowed." |
| Auto placement policy | Checkbox "Require all eligible GPUs" | "Use every eligible GPU instead of stopping when the estimate fits." |
| Expert placement JSON | Disclosure with a text box | The manual alternative to the guided fields |
| Remote model code | Off by default | "Allows code from the model repository to run. Type the confirmation shown below to enable it for this start." The confirmation box is named "Remote model code confirmation" |
| Worker confirmation | Text, shown once a worker is selected | "Type load:<worker>, unload:<worker>, or stop:<worker> for that exact action." |
| Worker load options | Guided fields for ACE-Step, Audio Lab and YuE2; for any other engine the page says "This worker uses the default load settings." | Guided fields include VAE variant and, for ACE-Step, Use BF16, CPU offload, INT8, Torch compile, Load language model, LM variant, LM device and LM backend; for Audio Lab, Load CLAP and CLAP variant ("Audio Lab has VAE settings and optional CLAP audio guidance."); for YuE2, a Composition adapter and Sound adapter (see below) and "Keep model stages cached" |
| LM backend | Menu: pt or vllm | "The worker contract accepts pt or vllm." (ACE-Step) |
| Expert load request JSON | Disclosure with the checkbox "Use expert JSON instead of guided controls" and a five-row box | Replaces the guided load fields while the box is checked |

Before a worker runs, the engine card shows a chip: "Worker ready", "No worker running", or "Setup needed". When the component is installed and worker supervision is available but no worker is running, **Open worker controls** opens and scrolls to this disclosure. Otherwise **Set up in Models** goes to `#/models/install`. A generic worker request also has a **Streaming and request timeout** disclosure. **Streaming response** has the checkbox "Enable streaming"; it is disabled, with "This engine contract does not support streaming.", when the schema does not offer it. **Timeout seconds** is an optional number from 1 to 7200, described as the generic-worker execution timeout. When a request fails the inspector says "Request failed. View status for details." and offers **View status**.

The Audio Lab scoring field shown on the request form is **CLAP scoring worker** (marked required). It lists Audio Lab workers that are loaded or busy and have CLAP loaded, starts at "Choose scoring worker", and says "Load an Audio Lab scorer first" when none exists. Its help says Stable Audio is not required for scoring.

In the LoRA and asset panels the exact labels are: **Installed LoRA name** ("A named installed pack entry, optionally prefixed custom:."), **Multiplier** ("Finite value from -2 through 2."), **Adapter safetensors** ("If the installed LoRA has multiple adapters, enter the adapter’s filename."), **Attach confirmation** (type `attach-lora:<worker>:<name>`), **Attached LoRA** (only names returned by this exact worker), **Detach confirmation** (type `detach-lora:<worker>:<name>`), **Invocation ID** ("The backend rejects a stale or non-active identity."), **Asset type**, and **Downloaded snapshot files** ("Choose the configuration, weights and tokenizer from the same repository version. Missing files can prevent loading. Adding a model does not mean it has passed compatibility checks.").

For a selected worker, **Refresh worker status** reads its state. **Load worker**, **Unload worker**, and **Stop worker** require a supported action and the exact `load:<worker>`, `unload:<worker>`, or `stop:<worker>` confirmation respectively. The worker load form offers engine-specific options; ACE-Step and Audio Lab expose their own VAE and related controls, while standard workers may use an empty load request. Expert JSON is an alternative to guided load fields.

When the engine supports cancellation, a **Cancel this request** group appears ("Refresh to find the worker’s current request, or enter its request ID. Cancelling a request does not stop the worker itself."), with **Abort exact invocation** targeting one active invocation ID. Refresh worker status can fill the current ID; the backend rejects a stale or inactive ID. After a refresh, a line says "Worker variant: <name>. Last checked: Loaded, Not loaded, or Load status unavailable. This is separate from the new-worker settings below."

For ACE-Step, **Refresh attached LoRAs** reads the selected loaded worker's adapter stack. **Attach installed LoRA** takes an installed name, multiplier from −2 to 2, optional adapter filename, and the exact attach confirmation. **Detach exact LoRA** selects an attached name and requires its exact detach confirmation. The group says "These controls use this loaded worker and installed LoRA adapters. They do not find or install new adapters." and the attached-LoRA menu says "Only adapters reported by this worker are listed."

MiniMax Music 3 uses a separate runtime panel: **GPU selection** is Automatic (the GPU with the most free VRAM), CUDA index, or GPU UUID. **GPU index** is a whole number from 0 to 63 ("0 is the first CUDA GPU; 1 is the second. Availability is checked when loading."), and **GPU UUID** is a stable NVIDIA identifier beginning `GPU-`. A device outside those forms says "Select a CUDA index or a GPU UUID. MiniMax requires NVIDIA CUDA." Set the offered precision, CPU-offload and memory estimates, then choose **Review load** and **Load runtime**. Editing the settings clears the review. **Runtime status** reads the state; **Unload runtime** requires `unload:minimax_music3`. The panel says MiniMax requires an NVIDIA GPU, uses one model at a time, and that CPU offload is not CPU-only operation.

#### Custom models and adapters

On supported worker types, **Custom models and adapters** shares files already downloaded in Models → Library. **Refresh assets** reads the inventory. Choose an asset type and name, optional repository subfolder, and the configuration, weights, and tokenizer files belonging to one exact revision; models also need a VRAM estimate. **Review registration** checks the selection, then **Register asset** registers the reviewed selection. Changing it clears the review. Registration does not load weights or qualify the model, and the page says to stop the engine's workers before registering or removing an asset. **Remove registration** requires a second **Confirm removal** click.

If a saved generation is waiting for resources or its outcome is not confirmed, the inspector may offer **Retry saved request**. It reuses the checked settings and request identity, and may start the original request if it was never accepted. Refresh status or recover the operation as the page directs before treating it as finished.

`minicpm_o` is audio, image, and text, so it matches both this page and Music & Audio → AI Engines.

**YuE2 worker settings.** For the YuE2 engine the worker panel adds: Precision is fixed to "From selected GGUF model", with the note "This initial YuE2 profile uses one CUDA GPU and reserves at least 16 GiB of VRAM and system RAM (20 GiB VRAM for BF16). Smaller GPU profiles and CPU execution are not yet qualified." Load options are **Composition adapter** ("Original composition model" or "Mothersuperior instrumental") with a strength field, **Sound adapter** ("Original sound model" or "Mothersuperior real-audio v9") with a strength field, and the checkbox **Keep model stages cached** ("Faster repeated requests, with more memory held until unload. Turn off to release stage memory after each request."). Each adapter says "Install the optional adapter pack first. Changing adapters requires unload and reload." Adapter strength runs from 0 to 2 in steps of 0.05; 0 disables the adapter, and for the sound adapter "Full projection replacements stay unscaled at any nonzero strength." The group note says "Choose composition and sound adapters, and whether to keep model stages cached between requests. Changes take effect after unload and reload." A request refused for a strength outside 0 to 2 says "Choose a YuE2 adapter and a strength between 0 and 2." After a cancelled YuE2 request the page rechecks the worker's status.

**Media inputs.** A request field that takes a Media item uses the Media picker (search saved media by name, **Newest items**, **Next items**) with "Choose a saved item from Media. You can also enter its ID under Advanced." A closed **Advanced: enter a Media ID** disclosure keeps the ID box; typing there shows "Using an entered Media ID". **Guidance interval** is two number fields, **Guidance start** and **Guidance end**, each 0 to 1 ("Fraction of the generation schedule that uses guidance. Leave both blank for the engine default."; "0 to 1; start must not exceed end."). Each field shows its description and a "Default: <value>" hint where the contract gives one, and option names use plain labels (the mode menu uses names such as "Create music or sound" or "Restyle audio").

**Device names and units.** Wherever a page asks you to choose a GPU it lists the card names read from the hardware report (a GPU checkbox shows the exact id as its tooltip). Option labels read "Balanced", "Keep models on GPU", "Low VRAM (more offload)", "Minimum VRAM (heavy offload)", "FP16 (16-bit)", "BF16 (16-bit)", "FP32 (32-bit)", "Fast latent preview" and "TAESD decoder preview".

### What happens next

The right-hand inspector has the kicker "REQUEST & STATUS". While something runs it says "<action> in progress..." (busy). An error is printed above a "Technical details" disclosure that lists Error code, Request ID, Operation ID, Outcome code, Status error, and Status request when the service gave them.

What the inspector shows for a result depends on what came back:

- **A check (dry run).** A chip: "Ready to run", "Engine not loaded" (the plan is `planned` but the engine is not ready), or the plan status in words. When it is not ready the page says "Load this engine, then check the request again." The plan itself sits under a "Check details" disclosure.
- **Several audio candidates (audio family only).** The chip is "Saved audio candidates". If scoring failed: "Scoring incomplete. Listen to the saved candidates before choosing." If the run was cancelled: "Cancelled; these candidates were saved before cancellation." The page adds "Similarity scores help compare candidates; they are not a quality review." Each candidate is titled "Candidate <n>" (with " - Top score" on the best scored one), then "Similarity <score>" or "Unscored" and its length in seconds, then the artifact id and **Open candidate <n>**, which appears for audio artifacts and opens `#/media/player` with that id in memory. The raw reply is under "Result details".
- **One audio artifact (audio family).** The chip is "Audio created" (or "Output saved" when the type is not audio), then length and media type, the artifact id, and **Open audio**, which opens the player the same way. The raw reply is under "Result details".
- **Anything else (visual and text results included).** The reply is printed as JSON in the inspector. When the result is a saved file and the page can navigate, a button opens it in Media → Player: **Open score** (ABC music), **Open saved music tokens** (JSON), or **Open saved output**. Warnings in the reply (up to eight) print as notices above it.

Once an operation id exists, a status line reads "Checking status", "Waiting for system resources; nothing started", "Running" (state `reserved`), "Result not confirmed. Recover before retrying." (`indeterminate`), the state in words, "Request failed; status not confirmed", or "Status not yet checked", followed by the failure code when there is one. The three buttons follow. **Refresh status** appears once an operation id exists and is disabled while a status read runs. **Recover** appears with it and stays disabled unless the state is `indeterminate`. **Cancel** stays disabled unless the state is `reserved` or the generation request is still in flight.

### Requires

An installed visual pack. `omni.core` is marked installed by default; model packs such as the Qwen Omni and MiniCPM-o packs are not. The image engines in the dated catalog are `deferred` / `source_transferred`. MiniMax Music 3 is marked `verified` in that catalog and is an audio engine.

### Source read

- `creative-workspaces.js` · visual renderer and `filterOmniEngines`
- `omni-client.js`, `hosted-media-panel.js`
- `inventory/omni-engines.json`

## Music & Audio

> **In plain words.** Music and sound creation (for example ACE-Step, MiniMax Music, MOSS, Audio Lab and YuE2). **Use it to:** pick an engine or recipe, fill in its inputs, check the request, and run it. **Next:** open the finished result in Media or add it to a project.

Route: `#/create/audio`
Section: Create / Create
Renderer: `creative-workspaces.js` · `createAudioSuiteRenderer`
Opened from: Studio, or the Music & Audio tab

### What this page is for

One route, four local tabs (the tab group's accessible name is "Music and audio tools"). The navigation title is "Make music and sounds". Its description says to choose an engine or recipe, set its inputs and review the request, then open the finished result in Media or add it to a project. The page names ACE-Step, MiniMax Music, MOSS, Audio Lab, and VME audio generation. Those names split across the local tabs below. They are not four sidebar items.

| Local tab | What it is |
| --- | --- |
| AI Engines | Omni audio family. Modalities include audio, music, or speech |
| Soundtrack Composer | Audiogen, through capability `vme.audio` |
| Beat Analysis | `createBeatRenderer` |
| Project Transcription | `createTranscriptionRenderer` |

The page opens on AI Engines. Choosing another local tab remounts the page, so a form you were filling in on the previous tab is not kept. AI Engines is Omni. Soundtrack Composer is the in-process audiogen path. Audiogen is not imported by a UI file. The path is Soundtrack Composer → `vmeClient` audio methods → `vme.audio` → `vme_audio_generation.py` → `import audiogen`. The producer stamp on a generated artifact is `agent-rocko.vme.audiogen`.

### What you see

**AI Engines.** The Omni form for the audio family. Primary verb from the table above: **Create audio**, or **Run analysis / planning** when the operation is text-only, or **Encode audio** in `vae_encode` mode.

**Soundtrack Composer.** Heading "Soundtrack Composer". Subtitle "Compose music and sound effects, then listen in Media." Style list comes from the service. Two chips sit by the heading: "<n> styles" and "CPU". The kicker is "AUDIO RECIPES". Loading copy: "Loading audio recipes…". A failure shows the error with **Try again** and the fallback "Audio recipes could not be loaded." The form is headed "COMPOSITION REQUEST". It starts with Duration 30, Mood, Energy, and Brightness 0.5, Mix preset balanced, Bass presence 0.62, Lead focus 0.44, Drum punch 0.56, Pad space 0.52, and Master gain −1 dB. Under the finish fields is the subheading "Mix finishing". A chosen style adds its description and "Tempo <low>–<high> BPM." The right-hand inspector starts with "Choose a style, then check the composition." (or "Working…" while busy) and always ends with "Generated audio is saved in Media." After a check it begins with "Selected: <name>. Seed <n>; render seed <n>. Matched: <tags, or nearest available style>."

**Beat Analysis.** Heading "Beat Analysis", subtitle "Find beats and tempo for video edits.", chips "Available" or "Blocked" and "CPU". Heading "Open saved analysis" is a disclosure (closed at first) with **Open analysis**; its field is Analysis ID (placeholder `vme-beat-operation-...`, help "Enter the operation ID of a saved beat analysis."), and a bad id says "Enter a valid analysis ID." The form is headed "ANALYSIS REQUEST" with **Check analysis** and **Analyze beats**. Fields: Audio source (prefilled with the artifact selected in Media; help "Select audio in Media or paste its ID."; placeholder `sha256:…`), Frequency focus (full, low, mid, high), Sensitivity (starts at 0.65), Beat spacing (s) (starts at 0.18), Maximum beats (starts at 20000), and Duration limit (s) (starts at 1800). While loading: "Loading beat analysis…"; a failure shows the error with **Try again** and the fallback "Beat analysis could not be loaded." If the capability is blocked the page prints "Unavailable: <blockers>". Calls `beatCapabilities`, `previewBeats`, `beatAction`, `beatEvents`. The inspector starts with "Choose an audio file and review the analysis settings before running." and ends with "Check settings, analyze, results are kept in Media." Finishing an analysis posts "Beat analysis complete.", "Beat analysis failed. See the result for details.", "Beat analysis cancelled.", or "Beat analysis submitted." A changed request says "The analysis request changed. Check it again before execution." **Events** reads the first 200 events.

**Project Transcription.** Heading "Transcribe into Project". The subtitle says "Transcribe the audio and add subtitles to the current video project. Agent Rocko checks for concurrent edits before saving." and the chips read "Shared transcription", "Revision checked", and "Artifact-native". The page uses the shared TTS transcription service, then writes subtitle clips into one VME project revision. The kicker is "SUBTITLE COMPOSITION". **Input media artifact** takes an exact audio or video `sha256:` id (placeholder `sha256:…`). Whisper size is one of tiny, base, small, medium, large, turbo, or underdog (from `asr-choices.js`). Task is Transcribe or Translate (help "Keep source language or translate speech to English."); choosing a size that cannot translate (turbo or underdog) removes Translate from the menu and switches the task to Transcribe. A request with an unsupported size, task or language is refused with a message that names the problem (`asr-validation.js`). **Language hint** is optional ("Optional language code or name."; placeholder "Automatic detection"). Project is Current project (needs Expected change token, placeholder `current:…`; help "Use the project version token shown in Projects (starts with current:).") or Named project (name plus Expected revision of at least 1). Project name is the exact portable name, and Expected revision starts at 1. Subtitle track is 0–200 and starts at 2. Start offset (seconds) starts at 0, may be negative, and stays within one day (±86,400) in steps of 0.01. Whisper size starts at base and Task at Transcribe. The input artifact field is prefilled with the artifact selected in Media. Existing subtitles are Keep existing clips or Replace existing clips. Text style JSON defaults to `{}` (help "Optional video text-style settings (JSON). Use {} to keep the project defaults."). The primary button is **Transcribe and add subtitles**. While busy it reads "Transcribing…" and is disabled. Success notice: "Transcription was committed to the project timeline." The inspector starts with "Choose the audio file and current project version. Transcription and subtitle insertion are saved together, so concurrent edits cannot be overwritten." and adds "No path is accepted. The result preserves the shared transcription operation, subtitle timing, timeline command, and composition receipt."

### Controls

**AI Engines** uses the shared Omni request, worker, and asset controls described under [Image & Video](#image--video). The primary button's label follows the selected operation.

Soundtrack Composer, confirmed:

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Choose music | Pick a style, or Match a mood. The select's accessible name is "Choose music" | — |
| Style | A recipe from the service, each option read "<name> · Music" or "<name> · Sound effect" | Hidden in Match a mood. While recipes are loading, or when the failure line is showing |
| Duration (seconds) | 1–600 seconds, step 0.1 | — |
| Musical key | Optional text. The help says "Optional: C, Cm (C minor), F# or Bbm." Placeholder "Optional". It is not a closed menu | — |
| New seed | Fills Seed with a random value from 0 through 4294967295 | — |
| Tempo (BPM) | Optional, 20–320 BPM in steps of 0.1, placeholder "Recipe default" | — |
| Seed | Blank means 0 (help: "Blank uses 0. Keep the seed and settings to repeat a composition."). New seed fills a random uint32 | — |
| Mix preset | `balanced`, `bass_forward`, `melody_forward`, `soft_bed`, `punchy`. The menu shows the underscores as spaces | — |
| Family (accessible name "Recipe family"), Mood, Energy, Brightness | Shown for Match a mood. Family is All families, electronic, ambient, cinematic, acoustic, world, jazz, or classical. Mood is 0 dark to 1 uplifting. Energy is 0 calm to 1 intense. Brightness is 0 warm to 1 crisp. Step 0.05 | Hidden while Pick a style is selected |
| Bass presence, Lead focus, Drum punch, Pad space | Mix finish, 0–1 in steps of 0.01, always shown | — |
| Master gain (dB) | −6 to 3 in steps of 0.1 | — |
| Check composition | Preflight of the current form | Disabled while busy |
| Generate audio | Runs generation after the check matches this form | Disabled until the check matches. If the form changes, the error is "The composition changed. Check it again before generation." |
| Refresh status | Rereads the VME audio operation once an operation id exists. The label is "Checking…" while it reads | Disabled while that status read runs |
| Recover | Recovery | Enabled only when the operation state is `indeterminate` and nothing else is running |
| Open audio | Opens `#/media/player` with the artifact id. A successful generation also posts the notice "VME audio artifact generated." | After an artifact exists |

Numpy styles run without FluidSynth. Fluidsynth styles raise `vme.audio.backend_not_qualified` ("FluidSynth generation awaits the qualified shared binary and SoundFont") until the qualified binary and soundfont exist. A listed MIDI style is not a promise that it will play. Components: `vme.audio.fluidsynth`, `vme.audio.soundfont`.

The static recipe file has 38 `Recipe(...)` rows. Thirteen extra numpy Thumpr styles are registered from a genre list. Their ids look like `thumpr_hip_hop`. Display names look like "Thumpr Hip-Hop". Chapter 12 lists them. The dropdown is the service list, not a hand-copied subset.

**Beat Analysis** takes an audio artifact ID, frequency focus (full, low, mid, high), sensitivity from 0 to 1, beat spacing from 0.05 to 2 seconds, at most 20,000 beats, and a duration limit from 0.1 to 1,800 seconds. **Check analysis** reviews the request; **Analyze beats** is enabled after a check and is rejected if the request no longer matches. Both are unavailable if the capability is blocked. **Open saved analysis** accepts a saved operation ID. Once an operation is selected, **Status** and **Events** read it; **Recover** requires an indeterminate state, and **Cancel** requires a known nonterminal operation. Results are kept in Media.

**Project Transcription** takes an audio or video artifact ID, a transcription size and task, and an optional language hint. For Current project enter its exact change token; for Named project enter its name and expected revision. Choose a subtitle track, start offset, whether to keep or replace existing clips on that track, and optional text-style JSON. **Transcribe and add subtitles** performs transcription and commits subtitle clips to the specified project revision as one action; it is disabled while busy. This form accepts artifact identity rather than a file path. Inspect the result and project revision before repeating an unconfirmed action.

### What happens next

Open audio lands in the Media player, with the artifact id in memory. Beat Analysis does not open the video editor. The editor's beat tools are a separate panel in chapter 07. This tab's own next buttons are Status, Events, Recover, and Cancel on the saved analysis.

### Requires

AI Engines: the Omni audio pack you select. MiniMax Music 3 is `verified` in the catalog. The other audio engines in the current table are `deferred` / `source_transferred`.

Soundtrack Composer: capability `vme.audio` and the shared media graph for numpy. FluidSynth and the soundfont are optional and extra.

### Source read

- `creative-workspaces.js` · `createAudioSuiteRenderer`, `filterOmniEngines`
- `vme-creator-workspaces.js` · `createAudioComposerRenderer`, `createBeatRenderer`, `createTranscriptionRenderer`
- `asr-choices.js`, `asr-validation.js`, `ui-states.js`
- `vme_audio_generation.py`
- [WRITER-FACTS.md](../WRITER-FACTS.md), Music & Audio
- `controls/04-create.md`

## Specialist Text

> **In plain words.** A specialist text-only chat with the AnyGPT engine. **Use it to:** try that engine directly. For everyday chatting use the Chat section instead. **Next:** Models → Install if the engine is missing.

Route: `#/create/text`
Section: Create / Create
Renderer: `creative-workspaces.js` · `text`
Opened from: Studio, or the Specialist Text tab

### What this page is for

AnyGPT's text-chat contract, with worker controls and operation status. The filter keeps engines whose modalities are exactly `["text"]` and whose operation modes include `chat`. Audio, image, and video inputs stay unavailable on this tab. Chat with a multimodal model is the Chat section, not this one.

### What you see

The navigation title is "Use a specialist text model". Its description says to choose an available text engine, manage its worker and send a text request, and that this workspace does not accept image, audio or video inputs. Heading "Specialist Text". The line under it: "Choose an Omni text engine, then use its request settings." The count chip reads "<n> engine" or "<n> engines". While the catalog loads: "Loading creative engines…". If Omni is unavailable the page shows an "OMNI READINESS" panel titled "Omni generation runtime is unavailable." with the reason, "No Omni catalog, schema, model-load, or generation action was requested.", and the discovery reason. The engine menu uses the same "Not installed" suffix as Image & Video. AnyGPT adds: "AnyGPT currently accepts text chat only. Audio, image, and video inputs are unavailable."

The initial operation depends on the engine's advertised modes. The button reads **Chat** for chat mode and **Run text** for the other modes on this page. (Analysis-type modes read **Run analysis / planning**, and the audio-only modes keep their own labels; a text-only engine normally offers only chat.)

### Controls

The check-then-run gate described under Image & Video applies here too. The primary button is **Run text**, or **Chat** when the mode is chat. Worker, LoRA, and asset controls appear when supported by the selected engine. AnyGPT does not gain audio, image, or video inputs here.

### What happens next

The inspector shows the result JSON. This page does not add an Open in Media button for a text result. An audio artifact on the audio family is the case that gets **Open audio**.

### Requires

The AnyGPT pack, `omni.anygpt`. It is not installed by default. Catalog confidence for the AnyGPT engine is `deferred` / `source_transferred`.

### Source read

- `creative-workspaces.js` · text renderer
- `omni-client.js`

## Audio Edit & Finish

> **In plain words.** Edit and polish saved audio. **Use it to:** open a recording, select a stretch of it, check the processing, and save the result as a new file. Your original is never overwritten. **Next:** the new file appears in Media.

Route: `#/create/finish`
Section: Create / Create
Renderer: `finish-workspace.js` · `createFinishWorkspaceRenderer`, plus `createFinishEditor`, `createAudioEditor`, `createTypedTransforms`, `createExpertTransforms`, `createCompositionEditor`
Opened from: the Audio Edit & Finish tab

### What this page is for

Waveform edits and finishing chains on saved media. The navigation title is "Edit and finish audio". Its description says to open saved audio, select a range and review the processing settings, and that saving creates a new output and preserves the original. You render, verify, and save a new file. The source remains.

### What you see

The shell heading is "Audio Edit & Finish". The line under it is "Edit and finish saved audio. Processing saves new versions and keeps your originals." The chips read "Built-in processing", "Uses CPU", and "Uses saved media". If capabilities fail to load, the shell button is **Try again**. It reads `audioCapabilities` and `finishCapabilities`.

### Controls

Four editors mount on this route.

| Editor | Controls |
| --- | --- |
| Finish (`createFinishEditor`) | Mode, Primary media, Additional audio, Pixel format, Replacement duration policy. The two media fields use the Media picker (see below); the older ID boxes sit under **Advanced: enter a Media ID**. The panel kicker is "FINISH & CONVERT". The blank-field hint is "Blank keeps the source/default." **Refresh status**, **Read events**, **Recover**, **Cancel**. Headings: Output, Execution limits, Loudness report, Operation details. Calls `analyzeFinish`, `submitFinish`, `readFinishStatus`, `readFinishEvents`, `recoverFinish`, `cancelFinish` |
| Waveform (`createAudioEditor`) | Source audio, Output format ("Choose an available file format."). **Load waveform**, **Add effect**, **Clear**, **↑**, **↓**, **Remove**, **Render new file**, **Refresh operation**, **Recover**. Heading "Add an effect". Calls `readAudioPeaks`, `dryRunAudio`, `renderAudio`, `readAudioOperation`, `recoverAudio` |
| Composition (`createCompositionEditor`) | Title. **Add segment**, **Remove** |
| Typed EQ (`createTypedTransforms`) | Fit. **Add EQ band**, **Remove band** |
| Expert (`createExpertTransforms`) | Heading "Expert JSON fallback" |

The waveform editor checks, then renders. **Check edit** reads `dryRunAudio`. Its label is "Working…" while the page is busy, and it stays disabled while busy. **Render new file** calls `renderAudio` and stays disabled while busy or until that check has a plan. If the source, the effect chain, or the output format changes after the check, the click stops with "The edit chain changed. Check it again before rendering." A finished render notifies "Audio render completed and was saved in your Media library." The inspector (kicker "CURRENT EDIT", result kicker "SAVED RESULT") says under an empty result "Edits run in order and save a new file. Your original is preserved."

**Source audio** uses the Media picker: "Choose audio from Media. Edits stay when you choose another file; check them again." with a closed **Advanced: enter a Media ID** disclosure. Choosing another source clears the loaded waveform ("Source changed. Load its waveform to preview it."; with no source, "Choose source audio first.") and the checked plan, and **Check edit** and **Render new file** are disabled until a source exists. Each segment of a composition has an **Audio clip** field that uses the same picker. **Load waveform** stays disabled while busy or while no source audio is chosen. **Add effect** stays disabled while busy or when the chain is already at the page's maximum edit count. **Clear** stays disabled while busy or when the chain is empty. **↑** is disabled on the first effect, **↓** on the last. Moving or removing an effect clears the checked plan. Zoom out is disabled at 1×. Zoom in stops at 8×. **Play** and **Stop** stay disabled until a waveform is loaded. **Play** reads **Pause** while audio is playing.

The finish pipeline is a separate check. For modes `measure_loudness` and `extract_frame` the check button reads **Check request**. Other modes read **Analyze finish**, or "Working…" while busy. The primary button reads **Measure loudness**, **Save frame**, or **Finish media** from the mode, and stays disabled while busy or until the analysis exists. If the plan changes after that analysis: "The finish plan changed. Analyze it again before execution." **Refresh status**, **Read events**, **Recover**, and **Cancel** stay disabled while busy. **Recover** and **Cancel** also stay disabled once the operation is terminal.

The modes shown come from the current capability matrix. The selected mode determines which inputs and transforms are accepted:

| Part of the finish form | What it does |
| --- | --- |
| Primary media | Selects the source audio or video from Media; composition uses its segment list instead |
| Additional audio | Selects the replacement or added audio from Media in the corresponding mode |
| Measure loudness | Measures the first audio stream over the selected start and optional duration and saves a report. The source stays unchanged |
| Extract frame | Saves one JPEG at the requested time and maximum width, retaining aspect ratio. The source stays unchanged |
| Trim | Sets an optional start and duration for supported transformations |
| Audio processing | Offers bounded fades, gain, loudness, true peak, limiter, filters, denoise, tempo, compressor, and equalizer settings. Add Audio keeps the added track unchanged and does not accept these shared audio transforms |
| Video processing | Offers bounded resize, fit, frame rate, sharpen, denoise, brightness, contrast, and saturation where the selected mode supports video. Audio-only modes do not accept video transforms |
| Output | Chooses a supported container and audio/video codec, optional sample rate and channels, and pixel format. Blank sample rate or channels keeps the source or default. Mode and codec choices can restrict the fields |
| Execution limits | Sets CPU threads from 1–32, timeout from 1–86,395 seconds, and whether replacement audio stops at the shortest stream or preserves video duration |

The finish form starts in mode `audio_finish` with output container `wav`, codec `pcm_s16le`, 1 CPU thread, a 3,600 second timeout, and the policy "shortest" for replacement audio. Changing the mode resets the output to that mode's defaults:

| Mode | Starting output and settings |
| --- | --- |
| `audio_finish`, `extract_audio` | wav, pcm_s16le, no video |
| `audio_compose` | wav, pcm_s16le, a composition titled "Audio composition" with a 4 second crossfade and two segments (the primary artifact first, the second blank) |
| `measure_loudness` | json report, trim start 0 |
| `extract_frame` | jpg, mjpeg, trim start 0, maximum width 640 pixels (64 to 4,096, in steps of 2) |
| `remux` | mkv, audio and video codec `copy`, no trim or transforms |
| Other video modes (including `replace_audio` and `add_audio`) | mp4, aac, libx264, pixel format yuv420p |

`replace_audio` and `add_audio` keep the Additional audio field; every other mode clears it. Results from the finish pipeline are printed as JSON, cut at 32,768 characters with "… bounded display" when longer.

Remux is stream copy and does not accept trim, audio, or video transforms. **Expert JSON fallback** accepts the documented settings object for trim, audio, and video, subject to the same mode restrictions. It says "Use the documented settings object. Custom FFmpeg arguments and filter expressions are not accepted." Ordinary audio finishing says "These finishing controls use the shared media tools." and the video controls say "Use the provided resize and image controls. Custom filter expressions are not accepted." In the waveform editor, each effect can be enabled or bypassed, reordered, or removed. Even an empty chain renders a new normalized copy in the selected output format; it does not modify the source.

Typed EQ allows at most 16 bands (the heading reads "Equalizer bands (<n>/16)"; "Each band controls center frequency, width, and gain."). Other audio fields: Target loudness (LUFS) −36 to −5, Limiter ceiling (dB) −24 to 0, and Low-pass (Hz) 20 to 48,000. A band needs frequency 10–48000 Hz, width (Q) 0.1–20, and gain −24 to 24 dB. Composition title is at most 120 characters. Segments stay between 2 and 64. Crossfade is 0–30 seconds. Loudness target is −36 to −5 LUFS; leave it blank to skip normalization. The finish inspector reads `finishCapabilities.availability`. The chip says "FFmpeg pipeline ready" when that object says available, and "Pipeline blocked" otherwise. The runtime's blocker codes are `media.ffmpeg_unavailable`, `media.ffprobe_unavailable`, and `media.global_resource_broker_unavailable`. The page joins whatever blockers it received into one error line. The effect menu is named "Audio effect". The audio inspector, when audio capabilities are unavailable, says "Audio editing is blocked: " plus the missing dependency ids, or "required shared dependencies are unavailable" when that list is empty. When they are available, the chip says "Audio processing ready". `system.media-core` and `python.media-core` remain catalog component ids. This renderer does not read either id.

### What happens next

The saved artifact opens in Media. Projects and the video editor consume artifacts. They do not replace this page.

### Requires

`finishCapabilities` and `audioCapabilities`. The page shows the availability chip and the blocker or missing-dependency line. It does not ask for a catalog component id.

### Source read

- `finish-workspace.js`
- `media-process-client.js`, `media-operation-inputs.js`
- `src/tts_audio_core/audio_editor.py` · non-destructive ordered audio edits

## Workflows

> **In plain words.** Run ComfyUI workflows (node graphs for image and video generation). **Use it to:** load or paste a graph, check what it needs, and run it. **Next:** results go to Media. Comfy and its models are added in Models → Install.

Route: `#/create/workflows`
Section: Create / Create
Renderer: `creative-workspaces.js` · `workflows`
Opened from: the Workflows tab

### What this page is for

Comfy graphs: the graph, requirements, queue, history, and outputs. This page is Agent Rocko's workflow workspace. It is not a manual of upstream Comfy nodes.

### What you see

The page heading is "Workflows" with the line "Open or paste a Comfy workflow, check its graph, then run it." and two chips, "<n> saved workflow(s)" and "<n> Comfy instance(s)" (or "Comfy not running"). The navigation title is "Build a Comfy workflow". Its description says to choose a Comfy instance and workflow, fill in its inputs, then validate before running, and that advanced controls expose node settings, required models and extension management. The first panel is "Saved workflows", with the search box "Search workflows" (placeholder "Name, node, or model"), a Tags box (placeholder "Comma separated"), **Search**, and **Refresh**. All of them are disabled while a request is busy.

The right-hand panel is headed "RESULTS". Before anything has run it says "Choose a catalog workflow or paste a graph, then analyze it before running." While busy it says "Working…". After an analysis it reads "Last analysis: ready to run.", "Last analysis: graph checked. Start or select a ready runtime, then analyze again.", or "Last analysis: graph needs attention before it can run.", followed by up to 20 blocker and warning lines and any live-runtime error. A node search reads "<n> of <m> matching nodes." with "Narrow the query to see the remaining matches." when more exist and a "Matching nodes" disclosure listing each class and display name. A save or fetch reads "<name> · revision <n>", or "Workflow deleted." The full reply is under "Result details" (or "Previous result details" after an error or while busy).

`createWorkflowsRenderer` headings start with "Save & manage" and "Comfy runtime". Extensions, placement, requirements, saved runs, and Live preview are written below. Model recovery is not on this page. It is on Chat → Process.

### Controls

These gates decide whether a graph can be saved or run. The controls below describe the Agent Rocko workspace; individual Comfy nodes have their own inputs.

**Save workflow** stays disabled while busy, or while Workflow ID or Name is blank. The disclosure says "Save the graph with a name and ID, or select a saved workflow to update it." **History** stays disabled until a saved revision is selected. **Delete workflow** stays disabled until that same revision is selected and the confirmation field matches `delete:` plus the workflow id plus the revision.

**Run workflow** stays disabled while busy, and until **Analyze graph** returns an execution-ready, valid analysis. When a placement policy is set, that placement must be valid too. Changing the graph, the instance, or the placement clears the analysis and disables **Run workflow** again. A click after that change stops with "The workflow or instance changed. Analyze it again before running." **Check requirements** and **Compile plan** stay disabled only while busy. **Run workflow** still waits on **Analyze graph**. If the graph changes after a requirements check: "Graph changed. Check requirements again."

**Start Comfy** stays disabled while busy, while a supervisor action is busy, or until **Check start** has a launch plan. The launch form (headed "Launch settings": "Choose CPU mode or add GPUs below. Review the launch plan before starting ComfyUI.") starts on CPU: VRAM mode `cpu` until at least one GPU is added (the help says "Add a GPU below to use it; until then Comfy runs on the CPU."), precision `auto`, preview method `auto`, and a RAM budget in MiB filled from the draft ("1024 MiB = 1 GiB. Include model weights and any CPU offload."). The instance name and port sit in a closed **Advanced: instance name and port** disclosure. Private port is a dedicated loopback value from 18388 to 18399. The field help says it is never exposed as another public Agent Rocko port. Instance ID allows letters, numbers, dots, underscores, and hyphens, at most 128 characters. Precision says "Keep Auto unless your installed ComfyUI version supports the format you want." and Preview method says "How Comfy shows progress previews while generating." Option labels read "Balanced", "Keep models on GPU", "Low VRAM (more offload)", "Minimum VRAM (heavy offload)", "FP16 (16-bit)", "Fast latent preview" and "TAESD decoder preview". Each added GPU is a card titled "GPU <n> *" with a menu of detected card names ("Choose a GPU"; "Choose a detected card. Agent Rocko uses its stable ID for the reservation.") or, when names are unavailable, a text box for the stable `GPU-` or `MIG-` device ID. Its memory budget is "<GPU name> memory budget (MiB) *" ("1024 MiB = 1 GiB. Reserve weights, cache and working memory for this card."). With CPU mode and no GPU the card list says "CPU mode is selected. Add a GPU to use it for this ComfyUI instance." and the group note says "Select each card and reserve memory for its models, cache and working space. Device IDs stay available when hardware discovery is unavailable." A pinned-memory option notes "Can reduce pressure on system RAM, but transfers to the GPU may be slower." The raw settings sit in a closed **Advanced launch settings (JSON)** disclosure ("The form includes the supported start settings. Use JSON for advanced editing or transferring a configuration. Unsupported fields are rejected."), whose field is "Launch configuration JSON" ("Use ports 18388–18399. CPU placement requires vram_mode cpu; GPU UUIDs must be stable exact identities."). VRAM choices are cpu, normal, highvram, lowvram, and novram. The non-CPU choices stay disabled until a GPU is added. **Add GPU** stops at 16 reservations. **Stop all Comfy** stays disabled until the confirmation field is exactly `stop-all-comfy` ("Type stop-all-comfy to stop every Agent Rocko-owned Comfy supervisor."). With nothing selected, the status line is "No Comfy instance selected."

**Installed templates** browses bundled blueprints and installed template packages. Enter a search of up to 160 characters (the box's accessible name is "Search installed templates") and choose **Browse templates**; select an installed template and **Inspect template**. **Next templates** appears when there are more. An empty page says "No matching installed templates"; skipped unsafe or unavailable files are counted. Inspection runs no workflow and downloads nothing. For an API template, **Use API graph** copies the graph into the draft. For a native template, **Export native template** uses the selected runtime's frontend to create an API graph. Both clear the analysis, so **Run workflow** waits on **Analyze graph** again. Declared model sources can be reviewed in Models → Library, but a template with no supported declarations is not necessarily model-free. A model-page selector (accessible name "Template model page", options "Models 1–50" and so on) appears when more than 50 model declarations are listed.

| Group | Controls |
| --- | --- |
| Graph | Save workflow, History, Delete workflow (Delete confirmation), Search workflows, Load more, Analyze graph, Run workflow, Check requirements, Compile plan, Refresh, Cancel |
| Identity | Workflow ID, Name, Description, Tags, Workflow JSON, Symbolic plan |
| Runtime | Add GPU, Remove GPU, Show startup options, Supervisor status, Check start, Start Comfy, Stop selected, Stop all Comfy (Stop-all confirmation), Unload models, Inspect instance. Fields: Instance ID, Private port, CPU memory budget (MB), VRAM mode, Precision, Preview method, VRAM budget (MB), Launch configuration JSON, Comfy instance |
| Templates | Browse templates, Inspect template, Next templates, Use API graph, Export native template |
| Models and nodes | Review model source, Refresh model files, Check model file, Add to Comfy, Remove binding, Find nodes, Find models, Materialize selected workflow, Browse runs, Check queue, Next page, Read events. Fields: Downloaded file, Model category, Workflow model name, Node query, Node result detail, Model folder, Model query, Catalog bindings JSON, Refresh inputs |

Installing Comfy is Models → Install, components `omni.comfyui` and `comfy.libraries`.

**Find extensions** searches the public ComfyUI-Manager catalog. The help says catalog claims identify candidates and do not prove compatibility or install code. The field is "Extension or node name", at most 256 characters. **Search catalog** and Enter run the search. **Refresh catalog** runs it again and asks for a fresh snapshot. A blank query says "Enter an extension or node name." While it runs: "Searching extension catalog…" The status then counts matches. If more exist: "first 20 shown; narrow your search". A stale snapshot says "Cached snapshot" plus the warning, or "refresh unavailable". Unsupported or duplicate catalog entries are counted as omitted. Each row is the catalog title, description, and repository. A node match says "The catalog declares this node. Verify it in the selected instance after installation." Otherwise the row counts declared nodes and lists up to 20. **Review source options** fills Prepare extension source with that repository. **Find extension** on a missing workflow node opens this search with that node name.

**Prepare extension source** says it downloads an exact public GitHub revision for review, does not install packages, and does not execute extension code. Up to 16 preparations are retained. Fields: GitHub repository (placeholder `https://github.com/owner/repository`), Revision (optional; blank uses the default branch), Optional features, and Package name (optional; blank uses the repository name). **Expected nodes (optional)** takes exact node classes, one per line. A repository that is not a public `https://github.com/owner/repository` URL says "Enter a public GitHub repository URL." **Prepare source** starts the job. **Refresh preparations** rereads the list. Opening the disclosure does that read too. While it checks: "Checking preparations…" The count line is "<n> of <limit> preparations retained." An active job offers **Cancel preparation**. A prepared job offers **Inspect source**. The receipt is the commit, file count, and size. Requirements either "are satisfied" and "have not been installed or runtime-verified", or "need attention" and "The shared Python environment was not changed." **Discard preparation** first becomes **Confirm discard** and says it deletes only this preparation and its staged source. Installed extensions stay unchanged.

A prepared job that is not in use also shows **Install or replace**. Stop Comfy before applying. An existing package is retained for rollback. **Enable at next start** starts unchecked. The help says leave it unchecked to install disabled, and that an enabled extension runs third-party code when Comfy starts. **Review installation** checks source, dependencies, and any existing package. If it cannot apply: "Dependencies require a qualified environment update. Installation is blocked." Otherwise **Apply installation** appears after "Review complete. Apply when ready." Success: "Installed <name>." It then says either "Start Comfy to verify its nodes." or "Enable it when ready to verify its nodes."

**Check installed nodes** says to enable the package and start Comfy first, and that the check observes node registration. It does not run a workflow or load weights. Choose an installed update and a running instance, then list expected node classes. **Refresh instances** loads those menus. **Check nodes** needs all three. Success: "Expected nodes are registered by this extension in generation <n>. Workflow execution still needs its own check." Otherwise: "Some expected nodes are missing or belong to a different extension."

**Updates & recovery** says rollback restores the previous package, including its enabled state, and that deleting a snapshot does not remove the installed extension. **Refresh updates** reads the list. An interrupted update says "An interrupted update needs recovery. Comfy changes may be blocked until it is resolved." **Recover interrupted update** becomes **Confirm recovery** before it runs. A completed update offers **Review rollback**, then **Apply rollback**. The review either names the package to restore and says the displaced copy is retained, or says the new installation will be removed from Comfy while its files stay in the snapshot. **Review snapshot deletion** then **Delete snapshot** deletes the retained files and says installed extensions stay unchanged.

**Find catalog models** is the separate disclosure. It says to review the source in Models before downloading, then return here to bind the file. Catalog names and size hints are not verified installation evidence. The field is "Model name". **Search models** and **Refresh catalog** are the buttons. A blank name says "Enter a model name." While it searches: "Searching model catalog…" Each row shows the name, filename, save path, and a size hint marked "(catalog hint)". **Review model source** opens Models → Library with that source in memory. Chapter 01 describes those in-memory keys. A source this page cannot hand off says "Open Models to review this source." Pages are **Previous models** and **More models**, 20 at a time. **Find in catalog** on a workflow requirement opens this search with that model name and category.

### Extensions, placement, and requirements

**Extensions** is a disclosure. It says to stop all Comfy instances before changing extensions, and that removed extensions stay available to restore until their files are deleted. Bundled nodes stay under component ownership. **Inspect extensions** reads the inventory. While it reads: "Reading extension inventory…" Afterward: "<n> installed · <n> removed." Each row is Enabled or Disabled, and Bundled or State directory.

A change is reviewed, then confirmed. **Review disable** or **Review enable** checks the files, then **Disable extension** or **Enable extension** applies it. The review says enabling an extension allows its code to run when Comfy starts. After a toggle: "Extension updated. Start Comfy to use the new state." **Review removal** then **Remove extension** keeps the files: "Files stay available to restore; no storage is reclaimed yet." Success: "Extension removed. You can restore it below." **Removed extensions** holds those rows. **Review restore** then **Restore extension** says the previous enabled or disabled state will be restored. Success: "Extension restored. Start Comfy when ready." **Review deletion** then **Delete files** says "These files will be deleted permanently." Success: "Extension files deleted." An interrupted deletion says "Deletion interrupted. Review the remaining files to finish; this partial copy cannot be restored." Shared dependencies and models stay unchanged. **Check requirements** on a row says either "Declared requirements are satisfied. Extension execution still needs verification." or "Requirements need attention. The Python environment was not changed." It finishes with "Requirements checked. No packages installed."

**Workflow GPU placement** says it places model components across the worker's GPUs and does not split one model across GPUs. Placement choices are "Use the workflow's own GPU choices", Single GPU, Automatic, and Manual. The first stores no policy. GPU targets show the card name, with the last eight characters of the id added when two cards share a name (the id is the headroom box's tooltip, "GPU ID: <id>"). Headroom per GPU is 0 to 262,144 MiB. The default in a new policy is 1024. "Use every eligible GPU" and "Allow running parts on the CPU" are checkboxes. Eligible GPUs start unchecked, which means the worker's full pool. The policy refuses more than 16 distinct GPUs. With no worker: "Start or select a worker, then refresh its status to choose GPUs." After a change: "Settings changed. Analyze again to refresh the plan." A fitting plan says "Placement fits the observed budgets. Rechecked at submission." A blocked plan says "Placement blocked. Adjust targets, headroom, or the worker budget." Manual placement requires a target for every component. **Analyze graph** is what refreshes that plan.

**Workflow requirements** says availability comes from the selected runtime, and that same-named files are suggestions. If the graph changed: "Graph or runtime changed. Check requirements again before using these suggestions." The filter is "Filter models and nodes". The count is "<n> of <m> requirements · up to 50 per page". A missing node says "This node is missing from the selected instance. Review its extension and restart the instance before checking again." An unverified node says "Start or select a ready Comfy instance to verify this node." An unclassified weight says "Choose the correct loader category; Agent Rocko will not guess." **Find extension**, **Find model**, **Find in catalog**, **Use this binding**, and **Review binding** are the row actions. If the downloaded inventory is missing: "Downloaded model inventory is unavailable."

### Saved runs and live preview

**Saved runs** says it browses saved workflow runs without starting or polling Comfy. **Browse runs** loads the page. An empty page says "No saved runs on this page." Opening a row shows that run in the inspector. A finished run cannot be selected. **Check queue** uses the selected runs, or the runs on this page that are not completed, failed, or cancelled. Its title says only listed runs can be affected. After that observation, **Clear pending** removes only the listed pending runs. Running jobs and newly arriving jobs stay. **Cancel listed** cancels the queued or running runs in that observation. **Cancel selected** cancels the checked rows. **Forget upstream history** removes ComfyUI's own history for the finished runs on this page. Agent Rocko keeps its saved runs and outputs. **Next page** appears when the read has another page.

**Live preview** sits on an open run. The note says "Shows this run only. Preview frames are temporary; final outputs are saved separately. Close to stop watching." The picture's alt text is "Sampling preview, not the saved final output." With no active run, or after the run is completed, failed, cancelled, or indeterminate: "Open an active run to watch its sampling progress." Closing the disclosure, or leaving the window hidden, pauses it: "Preview paused." While it watches, the status names the node and the percent when the run reports them. No frame yet adds "No sampling image yet. The runtime preview method must be enabled." Another viewer says "Another viewer is reading this run. Waiting…" A dropped connection says "Preview connection closed. Reconnecting while this panel is open…" When sampling ends: "Sampling ended. Refresh status to collect the final outputs." Three failed reads say "Preview unavailable. Close and reopen to retry; the run continues." Fewer failures retry on their own and say the run continues. Changing runs closes the preview.

### What happens next

**Save workflow** is inside the "Save & manage" disclosure. It writes the current graph under Workflow ID and Name. A new id is saved as revision 0. Selecting a saved card loads that revision into the draft, and the next save updates it. With nothing saved: "No saved workflows yet. Paste a graph and use Save & manage to keep it here." A search with no hit: "No matching workflows. Try another name, node, model, or tag." While the catalog loads: "Loading Comfy workflows and running instances…" A failed read shows the error with **Try again** and the fallback "Comfy workflows could not be loaded."

A run's audio output uses **Open output** and opens `#/media/player` with the artifact id in memory. The graph itself stays in this workspace's saved-workflow list.

### Requires

`omni.comfyui` and the Comfy library bundle. Neither is installed by default. `omni.core` is.

### Source read

- `creative-workspaces.js` · `createWorkflowsRenderer`
- `comfy-extensions-panel.js` · `createComfyExtensionsPanel`
- `comfy-extension-search.js` · `createComfyExtensionSearch`
- `comfy-extension-preparations.js` · `createComfyExtensionPreparations`
- `comfy-extension-publications.js` · `createExtensionInstallControls`, `createExtensionPublicationHistory`
- `comfy-model-search.js` · `createComfyModelSearch`
- `comfy-preview-panel.js` · `createComfyPreviewPanel`
- `comfy-placement.js` · `renderComfyPlacement`
- `comfy-requirements-panel.js` · `renderComfyRequirements`
- `comfy_application_services.py` only to name the action a button calls

## Figures worth capturing

- Studio at 1440×900 with every outcome choice visible and one recent output, or the empty recent-output state labeled as empty.
- Speech with one installed engine and one row that reads not installed, so the book can show both.
- Image & Video with the primary button reading Create media, preflight still unchecked.
- Music & Audio showing the four local tabs. Then one frame of Soundtrack Composer with Pick a style, duration, and Generate audio disabled before the check.
- Specialist Text with the input area and the sentence that audio, image, and video inputs are unavailable. Crop the sentence.
- Audio Edit & Finish with a waveform and a bounded selection.
- Workflows with a small graph and the requirements panel. Leave upstream node documentation out of the shot.

MiniMax Music 3 deserves a caption that says the catalog marks it verified, if the engine row shows that word. Do not add the word in a caption if the screen does not show it.
