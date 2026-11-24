# Models

> This chapter describes Models in the development build as of 2026-10-30, read from the source. Nothing was run. The packaged Tester copy differs in places (chapter 15 lists the differences), and the app is under construction, so labels can change. Engine families are indexed in [Libraries, engines, and runtimes](12-libraries.md).

> **In plain words.** Models decides what can run. A simple order: Connect AI (first connection), then Install (extra tools), then Load local (start a model on your GPU). The other tabs help you check and manage what you have.

Use [Connect](#connect) for a first AI connection; [Library](#library) to find model files; [Install](#install) to review optional components; and [Load](#load) or [LM Studio](#lm-studio) to work with local models. [Loaded](#loaded), [Routes](#routes), [Connections](#connections), [Capacity](#capacity), and [Engines](#engines) show different parts of the setup. [Playground](#playground) tests a model without creating a Chat conversation.

Models is where you decide what can run. The eyebrow is "MODELS & ENGINES". Welcome sends you to Connect. Home's "AI connections" card does the same. The section description is "Find models, manage downloads, and choose how they run." Install is the only place a large download or build starts, and it starts after a review screen. Playground tests a model directly. Chat is the durable conversation.

Opening any of these tabs does not download a catalog entry.

Tab names in the development build: **Connect AI** (this chapter's Connect), Library, Install, **Load local** (Load), Loaded, LM Studio, Routes, **Saved connections** (Connections), Capacity, Engines, and Playground. The tab order changed too: Loaded now comes before LM Studio. A tab rail group title marks the first five tabs "Setup & use" and the rest "Manage & inspect". The headings below keep the short names so that links stay stable.

## Connect

> **In plain words.** Connect your first AI, or manage the connections you have. **Use it to:** choose an AI account, an API key, LM Studio or a local model, then save and test it. **Next:** Chat once the connection is ready.

Route: `#/models/connect`
Section: System / Models
Renderer: `model-workspaces.js` · `connect`
Opened from: the Connect AI tab; Welcome → Choose a connection; Home → AI connections

### What this page is for

The first connection, the primary chat model, and the guided next steps. The navigation title is "Connect your first AI". Its description says to choose a CLI login, hosted API or local model, save and test the connection, then use it for Rocko or another role, and that existing connections can be managed without repeating first-time setup.

### What you see

The heading depends on what is saved: "Connect your first model" when nothing is, "Choose a chat model" when connections exist but no primary is chosen, "Manage model connections" once a primary (API route, local route, or account) is saved, and "Model connections" when settings are unavailable. The intro says: "Choose an AI for Chat. Once it works, Rocko can help you set up the rest of your workspace." A summary line follows (for an account primary: "Your chat account: <Codex, Grok or Claude>. You can open Chat now, or choose another model below."; when a startup selection is loaded: "Send a message in Chat to check the connection."). Status starts as "Reading saved connections...". **Open current Chat** sits under the summary and is hidden until a primary is loaded.

The first choice is Connection path: "API (hosted or local server)", "AI account (Codex, Grok, Claude)", "LM Studio", or "Local models / GPU". When the page opens without a requested path it starts on the local path if a local primary is saved, on the account path if an account primary is saved or loaded, and on the API path otherwise. The API form is below. The other three mount `createSetupOptions`. The status line on those paths starts as "Choose a setup path. Nothing is installed or contacted automatically." Every setup button stays disabled until the saved-connection snapshot is available, and while a save or a check is in flight. A save that has not been confirmed changes the button to **Check model save**, **Check LM Studio save**, or **Check local setup save**. That repeat sends the same request and does not start a model.

On the API path, Connection to use is "Add a connection" or a saved route. A new connection asks for type, model, context, and key. Context starts at 16384 as an unverified value: a hosted API's advertised limit replaces it when the endpoint reports one, a smaller value you typed is kept, and if discovery or a check finds no advertised limit the page says "This endpoint did not advertise a context limit. Enter the usable context explicitly before saving; the starting value is not a detected capacity." and will not save until you confirm a value. Built-in types are OpenRouter, DeepSeek, Local server / LM Studio, and Other OpenAI-compatible API. OpenRouter and DeepSeek fill their official base URLs and hide the URL field. Local server starts at `http://127.0.0.1:1234/v1` and shows an optional Windows Python path for a WSL bridge. Other OpenAI-compatible API shows Provider name and an empty base URL. A later provider directory can add presets. This pass did not see Cloudflare in the initial type list. The account-id field exists and stays hidden unless the type is `cloudflare`.

The key line under the actions says changes apply after you restart Rocko when active work has finished. Selecting an existing connection does not recheck access. A prompt you can paste into Chat is on the page: "Check my available connections and hardware, then help me set up models and roles."

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Connection path | API (hosted or local server), AI account (Codex, Grok, Claude), LM Studio, or Local models / GPU. API shows the form below. The other three show setup options | Disabled while the snapshot is unread, a save or check is busy, a plan is in progress, or a refresh is required |
| Connection to use | A saved route, or Add a connection | Same gate. The new-connection fields hide when a saved route is selected |
| Connection type | OpenRouter, DeepSeek, Local server / LM Studio, or Other OpenAI-compatible API | Same gate |
| Provider name | A short lowercase budget name. Max 64 | Shown for Other OpenAI-compatible API |
| API base URL | The endpoint, including a path such as `/v1`. Max 2048 | Hidden for OpenRouter and DeepSeek, which use their preset URLs |
| Cloudflare account ID | Text, max 32. Help: "Required only for Cloudflare Workers AI." Typing it fills the base URL from the Cloudflare address preset | Hidden, and shown only when the connection type value is `cloudflare`. The type menu in this renderer offers only OpenRouter, DeepSeek, Local server / LM Studio, and Other OpenAI-compatible API, so a person does not reach this field from the menu |
| API Windows Python path | Optional WSL path to Windows `python.exe`. Max 4096. Blank means the server is directly reachable | Shown for Local server / LM Studio |
| Account usage | Your declaration: Unknown, Free tier, Limited trial, or Metered / paid. The help says it is not a verified balance; explicitly configured free backups may be used on rate limits | Part of the new-connection form |
| Model ID | Hosted: blank to find an available model, or the model id. Local: the id of a loaded model. Help: "For a hosted service, leave this blank to find an available model, or enter its model ID. Local servers need the ID of a loaded model." Max 512 | Same edit gate |
| Context size | 512 to 2,097,152. Help: "Hosted APIs use the advertised limit when available. Enter a smaller value to keep your own cap. Local servers require their actual loaded context; 16384 is an unverified starting value." | Same edit gate |
| API key choice | No API key, Enter a new API key, or a saved credential ref that matches this provider and base URL | Same edit gate |
| New API key | Password field, at most 16 KiB (16,384 bytes) with no null characters; otherwise "Enter an API key of at most 16 KiB without null characters." The hint says it is saved in Rocko's encrypted vault and is never included in chat or browser storage | Shown only for a new key. Also disabled while a setup plan is on a step that is not the key step, and while the plan says the key is uncertain |
| Save API key | Stores the new key before discovery | Hidden unless the choice is a new key. Disabled while the form is not editable or a saved connection is selected. Unlike Find available models, it stays available while the choice is "enter a new key" |
| Find available models | Asks only this endpoint for advertised models. The help says to save a new key first, or choose No API key to request a public catalog | Disabled until the form is editable, and while the key choice is still "enter a new key" (save the key first) |
| Check connection | A hosted check. The page says a new hosted save checks a real reply, sends up to three small requests, takes at most 45 seconds, and may use provider credit. It does not verify full context or tool competence | Disabled when Find available models is disabled, and for the Local server type |
| Advertised model | Fills Model ID from the discovery list, and context from an advertised ceiling when the endpoint sent one | Hidden until discovery returns rows |
| Save and use for chat | Saves the primary chat connection through `/models/fleet`. The label becomes "Continue setup" during a plan, and "Check save" when the plan step is unconfirmed | Hidden off the API path. Disabled while busy, while the snapshot is unavailable, while a refresh is required, while the selected route is already the saved primary with enough budget, and while the key is uncertain |
| Refresh saved status | Rereads saved connections | Disabled while a read or a setup option is busy |
| Open current Chat | Opens `#/chat/conversation`. Placed under the summary | Hidden until a primary is loaded. Disabled while busy |
| Advanced connections and role settings | Opens `#/models/connections` (the Saved connections tab) | Disabled while busy |

Saving can raise the selected provider's request budget to at least one plus the configured background slots. The page says other provider budgets stay unchanged, and that each new API connection allows one Rocko request at a time. That limit is not a measurement of the server.

AI account, from `setup-options.js`. The heading is "Use your AI account" and the steps line reads "1. Choose an account and model. 2. Sign in if needed. 3. Use this model, then open Chat. No model download or GPU is needed." The accounts are named Codex, Grok, and Claude (`codex_cli`, `grok_cli`, `claude_agent_sdk`).

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| AI account | Codex, Grok, or Claude. Help: "Uses Agent Rocko's account sign-in. Optional account software can be installed below." | Disabled with the rest of the setup form |
| Model | The first entry is "Use account default" (for Claude, "Agent Rocko default (Sonnet)"). Then come the models found in the installed account software (at most 64), and "Enter another model ID…" (shown as "Custom model: <id>" once a custom ID is set). Help: "Choose a model from the installed account software. Your plan determines access; a chat reply confirms it." Choosing the custom entry opens the Advanced disclosure and focuses its model box | Same |
| Reasoning level | "Default (…)" naming the reported default (Claude: "Default (Medium)"; none reported: "Default (provider decides)"), then the levels the model supports. Codex may list minimal, low, medium, high, xhigh, max, ultra; Claude low, medium, high, xhigh, max; Grok low, medium, high, xhigh. Labels read Minimal, "Low (faster)", "Medium (balanced)", "High (thorough)", Extra high, Maximum, Ultra. Help: "Default is a good starting point. Higher levels can take longer; support depends on the model." A model that reports no adjustable level says "This model does not offer an adjustable reasoning level." | Same edit gate |
| Custom model ID | Inside **Advanced: custom model and context**. Exact model id, or `configured-default`. Max 512. Help: "Choose a model above or enter its ID here. Use configured-default to keep the existing CLI default." | Same |
| Context budget (tokens) | Inside the same disclosure. 512 to 2,097,152, starting at 32768. Help: "Agent Rocko request budget. The CLI adds its own instructions; keep headroom within the model limit." | Same |
| Sign-in profile | Inside the same disclosure. Primary or Review. The stored roles are worker and reviewer. Help: "Primary is for your chat account. Review is a separate sign-in profile where supported." Changing it clears the sign-in check | Same |
| Use this model for chat | Saves the account as the primary chat route. Success: "Saved. Restart Rocko after active work finishes to apply this configuration. No account or model was contacted." While a save is pending the button reads **Check model save** | Disabled while the snapshot is unavailable or another save is pending |
| Install account software | Opens `#/models/install` | Same setup gate |
| Sign in | Starts `cli.auth.start` with `confirmed: true` | Disabled while a sign-in is already running, while a refresh is required, or when that account's software is not installed |
| Refresh sign-in | Reads `cli.auth.status` | Same setup gate |
| Open official sign-in | A link to the URL from this attempt | Hidden until a running attempt has a sign-in URL |
| Sign-in authorization code | Password field, max 4096. The hint says to paste only a code from this attempt | Hidden until the attempt asks for a code |
| Submit authorization code | Completes that attempt and clears the field | Hidden until a code is required. Empty paste: "Paste the code from this attempt before submitting." |
| Cancel sign-in | Cancels the running attempt | Hidden until an attempt is running |

A line under the model menu reads "<Account> <version>: N model choices from the installed version. Account access is checked when you chat." (with " (earlier list; refresh failed)" when the list is stale), or "The model list is unavailable. Use the default now, enter an ID in Advanced, or use the software and model-list update below." The sign-in note reads "Already signed in? Keep that login. Otherwise, sign in below. Your first chat reply checks model access." and, after a status read, "Sign in only if this account is not connected yet. Your existing login is kept; the first chat reply checks model access." The **Ask Rocko about CLIs** button is gone.

**Update account software and model list** checks the selected account's software and model list and may download an update ("It may download an update; download size is unknown until checked. Your sign-in, chosen model and running chat are kept."). It sits in the Advanced disclosure, and moves out beside the model menu when the model list is missing or stale. While a request is unconfirmed the button reads "Check <account> update request" and the same request is reused. If an update for that account is already running, the note says "<Account> is already updating. No second update was started. You can keep using your current chat." The page polls about every five seconds for up to 210 seconds, then says "The account update continues in the background. Check Settings > System > Runtime updates for its result." **Cancel account update** requests cancellation ("Cancellation is unconfirmed. Check the saved account update before starting another." if that cannot be confirmed). Other outcomes: "Another runtime update is running. Keep using your current setup and try again when it finishes.", "Update history is full. Clear finished update records in Settings > System > Runtime updates, then try again. Installed software is kept.", and "Update request outcome is unknown. Check the saved update request to confirm it; the same request is reused without starting a second update. You can keep editing your setup."

Codex and Grok use separate Primary and Review profiles. Claude’s line is "Claude's portable Primary and Review profiles share one login. A second sign-in is normally unnecessary." If the account software is missing: "The portable CLI is not installed. Use Install optional CLI, then refresh sign-in." (the source line still names the old button; the button is **Install account software**). A failed status read says "Sign-in status could not be confirmed. Refresh sign-in before starting another attempt. Authorization codes are never retried automatically." Do not copy a code or a device code into the book.

LM Studio. Heading "Connect LM Studio". The help says the SDK support manages loading and unloading, inference uses the server API, and LM Studio itself must be installed with its server running.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| LM Studio server URL | Address without `/v1`. The field starts at `http://127.0.0.1:1234`. Max 2048 | Same setup gate. A bad address says "Enter the LM Studio server address." or "Use the server address without credentials, /v1, query or fragment." |
| Windows Python path | Optional WSL path ending in `.exe`, with a loopback server. Max 4096. Blank means the server is directly reachable | Same |
| Save LM Studio connection | Saves the SDK connection. The success line is the same restart sentence as the CLI save. It does not select a primary model | Same setup gate |
| Open LM Studio controls | Opens `#/models/lmstudio` | Same |
| Use its API for chat | Connects the API path to a model you manage in LM Studio. The help says to enter the loaded context, and that Rocko does not load or unload it | Same. A bad URL is written into the status line |
| Ask Rocko about LM Studio | Puts an LM Studio setup prompt into Chat | Ignored while busy |

Local models. Heading "Run models locally". Before a check, the line is "Hardware has not been checked. An unavailable GPU observation does not mean no GPU exists."

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Check hardware | Reads `/resources?action=hardware`. Success: "Hardware snapshot read. No CUDA context, model load or download was started." | Same setup gate |
| Load models | Opens `#/models/load` (the Load local tab) | Same |
| Engines | Opens `#/models/engines` | Same |
| Find models | Opens `#/models/library` | Same |
| Capacity | Opens `#/models/capacity` | Same |
| Show saved local setups | Reads saved load presets, at most 64 names | Same |
| Local primary setup | One saved load setup. Help: "Choose a saved load setup. Saving it does not start a model." | The menu starts as "Choose a saved load setup" |
| Use local setup for chat | Saves that setup as the local primary. Success: "Local default saved. After active work finishes, restart Agent Rocko, then open Models > Load local > Saved load setups to review and load it. Saving did not start a model." With no setup chosen: "Choose a saved local model setup first." | Disabled until a listed setup is selected |
| Ask Rocko to plan local models | Puts a hardware-and-runtime prompt into Chat | Ignored while busy |
| Ask Rocko to guide setup | Puts the general setup prompt into Chat. The prompt says to keep keys in the connection form | Ignored while busy |

After **Show saved local setups**, a filled list says "Choose a setup to save for Chat. Review its resource needs in Models > Load before loading it." (the tab is labelled Load local) An empty list says "No saved local setups. In Models > Load, configure your model and save the load setup first." A hardware miss says "Hardware could not be checked. No CPU or GPU capacity has been assumed." When NVIDIA devices are reported, each line is free VRAM of total VRAM, then "Observed NVIDIA capacity now; active workloads can change it. These values are not a reserved model budget. Other GPU vendors were not inspected." No NVIDIA devices: "No visible NVIDIA GPUs were reported. This does not rule out other GPUs." A refused save says "This settings save was refused. Refresh and review the current settings before trying again." An unconfirmed save says "The save result is unknown. Check save safely checks the same request without starting a model." On the API path a save whose outcome needs checking says "The save result needs checking. Check save uses the same request; completed steps will not run again."

Do not put a key in a figure or in this book. The field stores a vault reference. Saved connections is where saved routes are edited later. In the development build a new hosted connection can become available at once, while edits to an existing connection or its limits wait for a restart (see Connections below).

### What happens next

A connected primary model is what Chat uses for a reply. Playground can target a route you name. Further models and packs go through Install.

### Requires

The models module. The page is the path for a machine that has no model yet.

### Source read

- `model-workspaces.js` · connect
- `first-connection.js`, `setup-options.js`, `setup-chat-bridge.js`, `runtime-update-client.js`

## Library

> **In plain words.** Find models to use and see what each needs. **Use it to:** search model sources, check size and requirements before you confirm a download, and look over ready-made model teams. **Next:** Install for optional tools, Load local to run a downloaded model.

Route: `#/models/library`
Section: System / Models
Renderer: `model-workspaces.js` · `library`
Opened from: the Library tab

### What this page is for

Definitions, revisions, formats, capabilities, licenses, storage, and readiness. A definition is not a loaded instance. Loaded instances are the Loaded tab. The navigation title is "Find a model". Its description says to search model repositories or review a direct download link, choose compatible files and inspect size and requirements before confirming a download, and that downloading does not load the model.

Fleet preset cards render inside `createLibraryRenderer`. They belong on this page. Each card shows a display name, a description, qualification, installation, and "Starts a model: No". There are 20 presets in the development catalog. Chapter 12 lists the ids. This page documents the cards.

### What you see

The page title is "Model library". The line under it is "Use a configured model, or find and download another." Library status says "Downloaded files become usable after loading a model. Manage LM Studio models in the LM Studio tab." While the catalog and the preset list are still missing, the page says "Reading model authorities" and "Loading models and saved team setups…". If the catalog runtime is unavailable, the heading is "Model catalog runtime is unavailable" and the body is the reason followed by "Library will not invoke the unavailable capability or start model work." An empty list says "No models connected yet" and "Open Connect AI to use an AI account or hosted service, or Load local to run a downloaded model on this computer."

**Your models** filters the cards already on the page (it also matches the display name). The placeholder is "Search models". The count line is "N models available through Rocko" and, while a search is active, "N of M models shown". The grid is named "Models available through Rocko". Each card shows the model's display name (or its served model name), a chip with a plain connection label (Default connection, Local model, or Saved connection), and a line "Uses the default model connection", "Uses a local model connection", or "Uses a saved AI connection". A closed **Technical details** disclosure lists Public model ID, Served model, Route ("Current agent settings" when none), and Provider ("Connection default" when none).

The hub kicker is "LIVE MODEL HUB". The heading is "Hugging Face". The line is "Find models, choose files, and review downloads."

### Controls

**Hugging Face access** is a disclosure. Opening it while the check is still idle asks whether a token is saved. The status line is "Token status: Not checked", "Token status: Saved", or "Token status: Not set". A check in flight says "Loading…". A failed check says "The credential request failed. Retry to check the saved status." and offers **Retry**, which stays disabled while that check is pending. After a save the feedback is "Saved". After a removal it is "Removed". The saved value is cleared from the field and is not shown again.

**HF token** is a password field, max 512 characters, with autocomplete off. **Save token** stays disabled until the text is `hf_` followed by 1 to 509 letters or digits and nothing else. A save that fails that check says "Enter a valid HF token." **Remove token** stays disabled unless the status says a token is configured, and while a request is pending. The help says "Some models also require access approval on Hugging Face." **Manage tokens** opens `https://huggingface.co/settings/tokens` in a new tab. This manual does not include an example token.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Search | Model name or repository. Max 256. The field starts as "Qwen3.8 27B" unless a pending search of at most 256 characters, with no control characters, replaces it and sets the format to All model formats | — |
| Model format | GGUF / llama.cpp (the starting choice), Safetensors / vLLM / SGLang, GPTQ, AWQ, or All model formats | — |
| Sort | Most downloaded (the starting choice), Trending, Most liked, Recently updated, or Recently created | — |
| Search Hugging Face | Runs the search. The label is "Searching…" while it runs | Disabled unless the hub is idle |
| Refresh activity | Rereads download activity. The label is "Refreshing…" while it runs | Disabled unless the hub is idle |
| Refresh | Rereads the catalog. The label is "Reading..." while that read runs | Disabled during that read, and unless the hub is idle |

The activity line, once a download list exists, is "N active · queue depth/queue max queued capacity · worker count workers". Before that list it is "Download activity is loading."

When a workflow handed this page a required file, **Model required by a workflow** shows the repository, filename, and revision. The help says "Review the model’s repository version, file and size before downloading. When it finishes, return to Workflows to select it." **Review required file** is disabled unless the hub is idle.

**Download from a link** says "Use a public HTTPS file link. Downloads stay in managed storage. A SHA-256 from the publisher enables verified resume; without it, retries restart the file. Loading and installation are separate steps."

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Download URL | The file link. Max 8192. Help: "Signed links are kept only for this download." | Disabled unless the hub is idle |
| Save as | The filename. Max 255. Help: "For example: model-Q4_K_M.gguf" | Same |
| Size limit (MiB) | 1 to 262144. The field starts at 16384. Help: "Download stops at this limit. Temporary disk use can reach twice this amount." | Same |
| Publisher SHA-256 (optional) | Max 64. Help: "64 hexadecimal characters." | Same |
| Time limit (seconds) | 1 to 86400. The field starts at 3600. Help: "1-86400 seconds; default 1 hour." | Same |
| Review link | Reviews that URL as a download plan | Disabled unless the hub is idle |

Editing any of those fields after a plan exists clears the plan and the confirmation checkbox.

Search results are named "Live Hugging Face search results". An empty search says "No Hub results" and "Try a broader model name or another format filter." A card is marked GATED or CHECK ACCESS and lists downloads, likes, the pipeline or "Not declared", and search source "Live Hugging Face". **Browse exact files** is disabled unless the hub is idle.

An open repository is marked "MODEL FILE VERSION". The rows are Commit, Files, Downloads, Gated (Yes or No), Architecture or "Not declared", and Variant: "MoE (declared)", "Dense (declared)", or "Not declared". **Revision (optional)** has the placeholder "main, a quantization branch, or a commit" and a max of 128. The help says "Browse the repository to select a version before reviewing the download." **Browse revision** and **Read model card** stay disabled unless the hub is idle. While the card is loading the button reads "Reading model card...". A missing card says "No README.md is present at this revision." A long card adds "Model card preview is limited to 256 KiB."

**File name** has the placeholder "e.g. Q4_K_M or mmproj" and a max of 256. **Filter files**, and Enter in that field, return to the first page of matches. **Show supporting and other files** includes metadata files. Pages hold 50 files. The line is "Files start–end of total", or "No matching weight files". **Previous files** is disabled on the first page. **Next files** is disabled on the last page. **Review download** is disabled unless the hub is idle, and when the file size is unknown. A metadata card is marked "SUPPORTING / OTHER FILE". Other cards use the file kind in capitals. Rows are Size ("Unknown" when the size is missing), Exact LFS SHA-256 or "Computed during download", and Automatic load "No". An empty file list says "No matching weight files" and "Try another filename filter or show supporting and other files for additional model formats." When the repository lists 512 files or fewer, **Review full snapshot (N files)** is shown and stays disabled unless the hub is idle.

The review is marked "NO-EFFECT DOWNLOAD REVIEW". The heading is "N exact file" or "N exact files". Rows are Source, Commit / content identity, Known transfer, Unknown sizes, Storage "One shared cache copy", Automatic load / install "No / No", and Plan digest. A link plan also lists Maximum download, Maximum temporary disk use, and Time limit. The checkbox is "Download the files in this reviewed plan". A review that cannot complete says "The download review could not be completed. Check the error below and try Review download again." **Start reviewed download** reads "Starting…" while it starts, and stays disabled until that box is checked and the hub is idle.

**Download activity (N)** opens while something is active. Each card lists Source, Progress (with a percent when the size is known), Digest or "Pending", and Private path "Not exposed". **Cancel** appears for a queued or downloading file and is disabled unless the hub is idle; it notifies "Download cancelled. The partial file is kept in the cache so it can resume." **Use in Load local** appears when the download is complete, has a binding, and is a GGUF or a name ending in `.ninfer`. It opens `#/models/load` and notifies "Selected the downloaded model for Load local. Loading remains a separate reviewed effect." **Use as projector** is added for a completed GGUF and opens the same Load page with that file as the vision projector. A downloaded local model whose name ends in `.gguf` gets both buttons. A `.ninfer` local file gets **Use in Load local**.

Client methods: `hubCredentialSave`, `hubCredentialClear`, `hubCredentialStatus`, `hubSearch`, `hubInfo`, `hubModelCard`, `hubUrlReview`, `hubDownloadReview`, `hubDownloadStart`, `hubDownloadCancel`, `hubDownloads`, `hubInventory`, `catalog`, `presets`.

Fleet preset cards render in this same function. A card that says "Starts a model: No" stays described that way. There are 20 presets (`local.strata-qwen36` is the one added since the Tester). Chapter 12 lists the ids.

### What happens next

Install for a component that is not on the machine. Load for an explicit placement. Routes for how work reaches an endpoint.

### Requires

The catalog snapshot. The page opens before any optional engine is installed.

### Source read

- `model-workspaces.js` · `createLibraryRenderer`
- `inventory/inference-presets.json` · preset catalog snapshot

## Install

> **In plain words.** Add optional engines and tools. **Use it to:** pick a component, read what it needs (disk, licenses, hardware), then confirm. Nothing downloads until you confirm. **Next:** Engines to check its state; installing a tool does not load a model.

Route: `#/models/install`
Section: System / Models
Renderer: `app.js` · `renderModelsInstall`, `renderModelsInstallSnapshot`, `renderComponentManagement`, `renderComponentOfferDetail`
Opened from: the Install tab; links from engines and from studios when a component is absent

### What this page is for

Review dependency, license, disk, and qualification, then confirm, and only then download or build. The navigation title is "Install optional tools". Its description says to choose an engine or capability pack, inspect its requirements and confirm installation, and that models and large downloads remain separate where shown. The headings include "Add engines and libraries", "Find a package", "Available packages", "Background package setup", "Removal details", "Use local files", "Review details", and "Package details and requirements".

The verbs below were read from `renderComponentManagement` in `app.js` on 2026-10-30. Which ones appear depends on the component's lifecycle and the actions the catalog advertises.

### What you see

From the snapshot headings, top to bottom as named: "Add engines and libraries", "Find a package", "Available packages" (accessible name "Optional packages"), and "Background package setup". The offer detail adds "Package details and requirements", "License, hardware & cost", and "Dependencies and disk use". Management adds "Removal details", "Use local files", "Review details", and "View last exact receipt". The file field is named "Package file".

### Controls

A component that is absent, failed, or has an update starts with **Review installation**. After a review exists the same button reads **Refresh review**. It is disabled while busy, and for a pack it is also disabled unless installability is `ready`.

An installed pack can show **Review repair**, or **Review update or repair** when a current Python build is available and the release target is not the bundled one. **Verify files** checks the installed files. **Disable** and **Enable** appear for the matching installed state, and both stay disabled until you check **Allow package changes**. **Remove** appears after verification, is styled as danger, and uses the same confirmation. Its details disclosure is "Removal details".

A native archive can show **Review update**, **Review native removal** (later **Refresh removal plan**), and, after that plan, **Remove component**. Removal stays disabled while the plan action is `blocked`, and it asks you to check "I explicitly authorize this exact reviewed native removal".

**Recover** appears for a pack when recovery is advertised. It is disabled while busy.

When nothing is advertised, the page says either "Installation is blocked. Resolve the listed requirements before continuing." or "No qualified lifecycle action is advertised for this component state."

After **Review installation** for a pack, the review shows Ready to install (Yes or Blocked), whether a download is needed, and additional disk space as a best-case to worst-case range. Licenses are checkboxes labeled "Accept" plus the license id. **Approve this step** is required before a download or install. **Download files** (later **Download verified**) stays disabled until the review is ready, the step is approved, and every license is accepted. **Download and install in background** has the same gate plus `execution_ready`. The notice says background setup keeps working when you leave the page, has a one-hour limit, and does not load a model. **Install** stays disabled until execution is ready, the step is approved, licenses are accepted, and, when a download is required, the files have been acquired. Download timeout accepts 1 through 1795 seconds.

**Use local files** says: "Already downloaded? Import the exact package file below. Size and SHA-256 must match. Then check remaining files and approve installation." **Import file** stays disabled until a file is chosen and the same approval gates are open.

A native install review asks you to check **Approve this installation**, then **Install in background**. The notice says the package installs and verifies in the background, existing routes must be released before replacement, other work can continue, and progress and cancellation are under Settings → System → Runtime updates. The time-limit field is "Background installation time limit (seconds)". The development build sets that limit from the kind of preparation the review reports (`native-install-limits.js`). A source build (a Strata native build, a `tqllm-cmake` or `llama-cmake` compile) allows up to two hours, and three hours for the BeeLlama compile; a prepared asset, a wheel install or a release-component install allows 30 minutes; any other install keeps 895 seconds. When the limit is above 895 seconds the field starts at that limit. At 895 it starts at five minutes, except the ninfer asset, which starts at 895 seconds. When the limit reaches two hours the review adds a notice: "This version needs a source build. Large CUDA builds can take hours on smaller PCs; this build can run for up to <n> hours. Follow progress or cancel in Settings > System > Runtime updates." A pack install review is capped at 1,795 seconds. The BeeLlama package is accepted only as the official CUDA 12.4 Linux release archive for a stable version, with no compile step, at most 1.5 GiB to download and 4 GiB expanded. A Strata review that includes a native build has larger bounds (download up to the asset plus the control archive plus 640 MiB, expanded up to 12 GiB, instead of 128 MiB and 8 GiB), and a tqLLM review carries a tool-call patch checksum.

While a download runs, the status says "Downloading and checking package files. Verified files are kept for a retry; you can cancel." Live lines include "Checking already saved files before downloading.", "All files are already saved; verifying the package.", and a waiting-for-network line. If progress cannot be read: "Live file progress is unavailable; the download is still running." Elsewhere on the page: **Check download status**, **Cancel download** (label "Sending cancellation..." while it sends), **Recover interrupted installation**, **Check installation status** ("Checking installation..." while busy), **Select all shown**, **Clear selection**, **Refresh setup jobs**, **Cancel setup**, and **Remove setup record**.

**View last exact receipt** opens the last receipt JSON. A verification line reports how many files were verified.

The progress and result lines in the development build read: "Reviewing this add-on pack…", "Reviewing this component…", "Installing the reviewed add-on pack…", "Checking the removal plan…", "Removing the checked add-on pack…", "Removing the reviewed component…", "Installed files passed integrity checks.", "Loading installed components…" and "Checking the latest status…". Refusals and interruptions read "Review this add-on pack first.", "Cancellation requested. Refresh the status before trying again.", "The request ended. Refresh its status before trying again." and "The request stopped when you left this page. Refresh its status before trying again." An empty search says "Try a different search or filter. The full list has not changed." A load failure uses the shared error panel with **Try again** and "Could not read installed software. Use Refresh to try again."

The review and confirmation on this page are separate from the links that bring you here from other workspaces.

### What happens next

An installed component becomes available to Engines and to the studio that runs it. Install does not load a model into memory. Load does that. A receipt for the install stays with the package detail.

### Requires

The component catalog. `omni.core` and `tts.core` are already `default_installed`. Everything else in the optional catalog defaults to not installed. `tts.vits` is `pending_ar_qualification`. The other 86 optional components in the development catalog (87 in all) are `qualified`. Qualified in the catalog still means you choose to install.

### Source read

- `app.js` · the four install functions
- `components-client.js`, `pack-acquisition.js`, `native-install-limits.js`, `ui-states.js`
- `controls/07-models.md`

## Load

> **In plain words.** Start a model on this computer's GPU. **Use it to:** choose an engine, a model and GPUs, review the memory estimate, then load. An unsafe setup is refused before anything starts. **Next:** Loaded shows what is running now.

Route: `#/models/load`
Section: System / Models
Renderer: `model-workspaces.js` · `load`
Opened from: the Load local tab; Library's **Use in Load local**; Capacity's **Open Load local**

### What this page is for

An explicit load. The resource broker shows eligible devices, memory, placement, and the control-plane reserve before the load. The navigation title is "Load a local model". Its description says to choose an engine, model, GPUs, context and parallel requests, to review the resource estimate before loading, and that an estimate can refuse an unsafe setup without starting a model. The page title is "Load local models" and the line under it is "Choose a model on this computer, review its memory and GPU placement, then load it." A help panel above the form says "Using Codex, Grok, Claude or a hosted API? Choose your chat model in Connect AI. This page loads local model files into memory." and offers **Connect an account or API**, which opens `#/models/connect`.

### What you see

Headings from `createLoadRenderer`: Saved load setups, Load when needed, Vision projector, Eligible orchestration roles, "Resources and GPU placement", GPU placement, "Manual GPU reservations (advanced)", "Advanced: model identity and internal port", "Advanced resource reservations", "Engine technical notes", "Choose the runtime, model and effects before loading." (kicker LOAD REVIEW), Memory and concurrency planning, Confirmed effect sequence, Review before loading, "Choose a model, its role and resources" (kicker LOAD SETTINGS), Qualification blockers. The status panel's kicker is AVAILABLE RESOURCES (CURRENT AUTHORITY in the Tester) and it lists "Engine checks" and "Resource manager" where Tester said Qualification and Broker. Empty and loading panels use the kicker CURRENT STATUS (CURRENT TRUTH in the Tester). The two advanced disclosures stay open or closed as you left them while the form redraws.

### Controls

The page groups the settings by model identity, resources, GPU placement, and engine. Fields shown depend on the selected preset. Changing a setting clears the reviewed plan and confirmation.

| Control or group | What it changes |
| --- | --- |
| Saved load setups | The help reads "Save the model, context, GPU and cache settings. Applying a setup fills the form without starting the model. Model files are managed separately." **Show saved setups** reads the list. Select one and **Apply setup** to fill the form without loading; **Delete saved setup** removes the saved configuration without unloading models. Enter a setup name and **Save current setup** to retain the configuration. Loading an applied setup still requires a fresh review |
| Load when needed | A disclosure that saves the settings above as a model choice for any agent. The first message loads it; restarting keeps the choice without loading it; an idle unload frees its memory; other active models are not evicted. Fields: "On-demand setup name" (64 characters; placeholder "For example, Coding — two requests") and "Unload after idle seconds" (0 to 604,800, starting at 600; 0 keeps the model loaded until you unload it or close Agent Rocko, otherwise at least 60). **Review on-demand setup** checks the configuration without loading ("Checking this configuration without loading…", then a running count of seconds while a first review reads the model from disk). The checkbox "Allow this exact setup to load automatically when an agent uses it, including after restarting." must be ticked before **Enable loading when needed** is enabled. Success: "Enabled. Choose this setup in New agent or Change model. Nothing has been loaded." **Show on-demand setups** lists them with a state (Loaded, Loading, Waiting before retry, Needs attention, Unloading, or Loads when needed) and a **Remove** button ("Future automatic loads disabled. A loaded model keeps its existing unload settings."). Changing anything after the review says "Settings changed. Review the setup again." or "Load settings changed. Review the setup again." |
| Engine preset | Selects the runtime. The menu shows its qualification and installation state. Only qualified, installed runtimes can produce a review-ready plan |
| Instance ID / Served model ID / Private worker port | Inside the closed disclosure "Advanced: model identity and internal port". The instance ID creates `local.<instance>`; the served ID is the model name exposed to clients and is filled from Model Library when available. The worker port is internal and distinct from the app's public ingress |
| Requests at once / context | Sets bounded simultaneous slots ("Requests at once"; formerly Concurrent capacity) and context. For llama.cpp and tqLLM, context is shared across the slots; other listed engines use a per-request context. Instructions, tools, and replies count toward context |
| Model source | Identifies already-local content. Depending on the engine, select an immutable artifact or an exact repository, commit, filename and verified SHA-256; a moving branch, path, or URL is not a replacement for the required identity. Some engines offer a second shard |
| Vision projector | Optionally identifies a projector using an artifact or an exact downloaded repository file. It is a separate binding from the model |
| Eligible orchestration roles | Selects the roles the route can serve |
| CPU cores reserved / RAM MiB | Requests the CPU and memory budget. CPU is shown in logical cores (fractions allowed in steps of 0.001; 0.5 reserves half a core in the scheduler) where Tester showed millicores. RAM help: "1024 MiB = 1 GiB. Include model working memory and any CPU offload." |
| Process slots, Disk read and write, Network receive and send | In the closed **Advanced resource reservations** disclosure ("Reserve child processes and transfer capacity so other work cannot starve this model. The load plan checks these against current capacity."). Disk and network rates are in MiB/s |
| Use tested resource profile / Use starting resource profile / Use minimum startup slots | Buttons under the resources, shown for Strata, tqLLM and Magnitude. They fill known values (see Other engines below); they do not load anything |
| GPU placement / Manual GPU reservations (advanced) | Selects the eligible stable devices and memory reservations. GPU choices use the card names from the hardware read. These are Agent Rocko's budget, not a live free-VRAM measurement |

The engine-controls disclosure changes with the preset. For llama.cpp, it can include key and value cache formats, threads, batch and physical batch, Flash Attention, memory mapping and page locking, GPU offload and layers, split mode, main GPU, tensor split, and tool-template and reasoning settings. Some variants add an exact KV tail, speculative decoding, expert cache, or VBR controls. The CPU-only preset fixes GPU layers at zero. The form explains which combinations are qualified; lower cache precision or an experimental path does not prove answer quality.

SGLang and vLLM expose weight precision, weight quantization, cache precision, parser and GPU utilization options. SGLang adds chunked prefill, watchdog and token-pool limits. vLLM offers media limits and processor options, and may offer a downloaded DFlash draft. Remote-code use requires its exact review evidence when enabled. ExLlamaV3, NInfer, Strata, tqLLM, Magnitude and HyperQwen show their own bounded fields and hardware notes. **Use tested Strata model recipe** or **Use tested Qwen draft identities**, when offered, fills known identities; it does not download the files. Read the selected engine's on-screen restrictions and plan rather than treating a preset name as a guarantee for other hardware.

Some settings have important conditions that are easy to miss:

| Setting | How to read it |
| --- | --- |
| GPU utilization in basis points | 9,000 means 90% of each whole GPU, not 90% of the reservation. The review checks it against the reserved VRAM. SGLang's example is 8,000 for 80% |
| SGLang chunked prefill / watchdog / token pool | Prefill is 128–131,072 in multiples of 128; smaller chunks can reduce temporary memory. The optional watchdog is 30–1,800 seconds. A token-pool cap is shared and does not guarantee that every slot can fill its context |
| vLLM media limits | Images, audio inputs, and videos per prompt allow 0–64. Blank uses the engine default and 0 disables that input. Model support is still required. Media processor options are model-specific JSON, up to 8 KiB |
| vLLM experimental DFlash | Uses a compatible draft already downloaded through Library and its exact revision. The draft token count is 1–16. WSL pinned-memory opt-in and compatible CUDA/UVA support are required by this path; reserve memory for both models and working space |
| llama.cpp cache and batches | Value cache can follow the key cache or be set separately. Physical batch must not exceed Batch size. Flash Attention cannot be Off for a quantized cache. The page names the builds and GPU counts qualified for each special cache |
| llama.cpp memory mapping / locking | Mapping is enabled by default. Disabling it or locking model pages requires RAM above the full model size plus working memory; locking also needs sufficient operating-system allowance |
| llama.cpp GPU split | Layer spreads layers and KV cache. Row places KV and intermediate buffers on the Main GPU. None uses one selected GPU. Tensor split values are relative shares, not VRAM limits. The CPU-only preset forbids GPU placement |
| VBR cache | Available on the supported Buun path. Codec, entry tier, cache memory, quality floor, reclaim threshold, and prefix reuse threshold control the cache; its memory field is not a cap on total GPU use. Lower precision can affect output quality |
| Reasoning mode / budget / effort | The budget is a thinking-token cap: −1 is unrestricted and 0 ends thinking immediately. Native effort is a model-template level, not a token limit; unsupported choices can fail |
| ExLlamaV3 / NInfer | ExLlamaV3 exposes chunk size and free-GPU reserve. NInfer exposes prefill chunk and host KV memory. Their on-screen proof and hardware limits are specific to the tested configurations, not promises for other hardware |

#### Field reference

The tables below list every field label that `createLoadRenderer` writes, in the order the form shows them, with the limits and help the source gives. They describe the development build (the fields that changed from the Tester copy are noted). A field that depends on the preset appears only for that preset, and a blank optional field keeps the engine default. Changing any field clears the reviewed plan.

**Core fields**

| Field | Input and limit | Help or note |
| --- | --- | --- |
| Engine preset | Menu. Each entry reads "<preset name> - <qualification> / <installation>" | "Install and check an engine before reviewing a model load." Selecting `local.strata-qwen36` also sets MTP tokens to Off, reasoning to Off and its budget to 0 |
| Instance ID | Text, placeholder `model-1`. In the "Advanced: model identity and internal port" disclosure | "Unique name for this load; Agent Rocko creates its model route from this value." |
| Served model ID | Text, placeholder `org/model-or-alias`. Same disclosure | "Model name exposed to clients. Filled from Model Library when available." |
| Private worker port | Number from 18,500 to 18,563. Same disclosure | "Internal only, 18500–18563. Other apps connect through Agent Rocko's gateway." |
| Requests at once | Number from 1 to 64; 1 to 2 for NInfer and Magnitude | "Each extra request needs context memory. Requests beyond the loaded capacity are refused rather than queued here." |
| Shared context tokens (llama.cpp, tqLLM) or Context tokens per request (other engines) | Number from 512 to 2,097,152; NInfer allows 2,048 to 16,384 | Shared: "Shared across concurrent slots", for example 16,384 tokens with 4 slots gives each request 4,096. Allow at least 512 tokens per slot. Per request: includes instructions, tools and replies, and more slots need more memory |

**Model source.** The section heading depends on the engine: "Already-local Hugging Face snapshot" for vLLM, SGLang and ExLlamaV3, "Already-local NInfer model" for NInfer, and "Already-local GGUF artifact" otherwise.

| Field | Shown for | Input and note |
| --- | --- | --- |
| Repository ID | vLLM, SGLang, ExLlamaV3 (placeholder `Organization/Model`, "Must resolve from the managed local snapshot cache."), and any GGUF engine whose source is a Hub file (placeholder `Organization/Model-GGUF`) | Text |
| Exact commit revision | The same | Text, placeholder "40 lowercase hex characters". "Branches and moving tags are intentionally rejected." A Strata mismatch reads "Strata needs both model shards from the same repository version, in the correct order." |
| GGUF source (NInfer: NInfer source) | llama.cpp builds, Strata, tqLLM, Magnitude, NInfer | Menu: "Agent Rocko product artifact" (not offered for NInfer, Strata, tqLLM or Magnitude) or "Downloaded shared Hub file". Help: "Both sources are immutable and already local; neither causes a download during load." |
| GGUF artifact identity | When the source is a product artifact | Text, placeholder `sha256:` plus 64 zeros. "Immutable Agent Rocko artifact; paths and URLs are not accepted." |
| Repository filename | When the source is a Hub file | Text, placeholder `model.ninfer` for NInfer and `Model-Q4_K_M.gguf` otherwise |
| Verified file SHA-256 | When the source is a Hub file | Text, placeholder "64 lowercase hex characters". "Filled automatically when selected from Model Library." |
| Second shard filename, Second shard SHA-256 | Strata (not the Qwen3.6 preset) | Text. The tested recipe uses a two-shard model |
| MTP draft repository, MTP draft commit, MTP draft filename, MTP draft SHA-256 | Strata, when MTP speculation tokens is above 0 | Text |

For the Strata Qwen3.6 preset (`local.strata-qwen36`) the source section says "Choose one complete Qwen3.6-35B-A3B GGUF from an MTP repository. The draft is embedded in that file. No second shard, weight conversion or additional model copy is needed. Download from Model Library first; loading is offline." A shard or a separate draft is refused: "Strata Qwen3.6 needs one complete MTP GGUF, with no second shard or separate draft."

Strata also shows **Use tested Strata model recipe**, **Find Strata shard 1**, **Find Strata shard 2** and **Find Strata MTP draft**. The recipe fills identities for the official Qwen3.8 Flash-Next GSQ/RCO IQ2_XS model (two shards, about 68 GB) and an optional 889 MB MTP draft and keeps your resource limits. The Find buttons carry that file to Models → Library with your draft form saved. The help says to download all selected files from Model Library first, that Load never downloads, to use an SSD for disk-backed experts, and that USB hard disks can be extremely slow.

**Vision projector (llama.cpp only)**, a disclosure that opens when a projector is already chosen. The help says to choose the projector published for your model, download it from Model Library first, that Agent Rocko verifies both files and requires the loaded runtime to report vision support, and to reserve memory for the projector.

| Field | Shown when | Input and note |
| --- | --- | --- |
| Projector source | Always | Menu: "None (text only)", "Agent Rocko artifact", or "Downloaded Hub file" |
| Projector artifact identity | Source is an Agent Rocko artifact | Text, placeholder `sha256:...` |
| Projector repository, Projector commit, Projector filename, Projector SHA-256 | Source is a Hub file | Text. Placeholders: `Organization/Model-GGUF`, "40-character commit SHA", `mmproj-F16.gguf`, "64-character verified digest" |

**Eligible orchestration roles** has one checkbox per role: orchestrator, planner, worker, coder, researcher, reviewer, browser, media, auxiliary, and verification. At least one is required. The page says choosing roles does not create an agent or team.

**Resources and GPU placement** (open by default)

| Field | Input and note |
| --- | --- |
| CPU cores reserved | Number from 0.001 in steps of 0.001. "One core means one logical CPU. Fractional cores are allowed; 0.5 reserves half a core in Agent Rocko's scheduler." |
| RAM MiB | Number, at least 1. "1024 MiB = 1 GiB. Include model working memory and any CPU offload." |
| Process slots, Disk read MiB/s, Disk write MiB/s, Network receive MiB/s, Network send MiB/s | In **Advanced resource reservations**. Process slots at least 1; the rates at least 0 |
| Use tested resource profile, Use starting resource profile, Use minimum startup slots | Strata: the tested profile sets 4 CPU cores, 28 GiB RAM, 4 process slots, one request, 16K context and a 22 GiB reservation on a GPU that has at least 22 GiB (one you already chose if it qualifies, otherwise the largest); the button is disabled when no GPU has that much. The Qwen3.6 preset's starting profile sets 5 CPU cores, 48 GiB RAM, 4 process slots, one request, 16K context and a 22 GiB reservation, and notes it may exceed Agent Rocko's budget (the review then refuses); it is disabled under the same GPU condition. tqLLM and Magnitude: raises process slots to at least 2 |
| <GPU name> memory (MiB) | One card per observed GPU, titled with the card name and size (the name comes from the hardware read; "GPU *n*" when no name is known), with a tooltip "Agent Rocko GPU ID: <id>" and the note "Memory budget for this card.". A **Use GPU *n*** checkbox chooses the device and the number is its reservation, from 1 up to the device's size in MiB. It starts at 4,096 MiB or the device size if smaller. The help shows how much is already reserved by Agent Rocko and says to include weights, KV cache and working memory. The initial value is not a model-size estimate. Choosing a card also clears the tensor split |
| Stable GPU reservations (one GPU-ID=MiB per line) | Text box, four lines, placeholder `GPU-...=6144`. A line needs a GPU id and a positive whole number of MiB, otherwise "Correct the GPU reservations below. Each line needs a GPU ID and a positive whole number of MiB, for example GPU-ID=4096." The disclosure "Manual GPU reservations (advanced)" opens by itself when the lines are invalid, no GPU was observed, or the runtime forbids GPU use. A CPU-only runtime disables the box |

**llama.cpp engine controls**

| Field | Input and limit | Help or note |
| --- | --- | --- |
| Cache precision (KV cache dtype) | Menu. Standard builds offer engine default, F16, Q8_0, Q4_0 and IQ4_NL. Buun adds TurboQuant 8, 4, 3 and 2, TCQ 3, 2 and 1, and VBR (adaptive). Rotor adds turbo4, turbo3, turbo2, planar3, planar4, iso3 and iso4. llamAmpere adds sjkvarn4; BeeLlama adds kvarn4 and kvarn5 | "Sets both keys and values unless Value cache is overridden." Qualified Buun TurboQuant 4 supports two GPUs in Layer mode; other TurboQuant, TCQ and VBR paths need one GPU |
| Value cache | Menu, same choices, default "Same as keys" | |
| Threads | Number 1 to 4,096, placeholder "Auto" | Blank follows the reviewed CPU reservation for both generation and prefill |
| Batch size | Menu: 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536, 2048, 3072, 4096, 8192. It follows an automatic default (256 for a CPU-only preset or when GPU layers are 0, otherwise 2048) until you pick a value | On a GPU build: "Prompt-evaluation batch size. Larger batches can improve throughput; smaller values reduce peak memory." On CPU: "CPU recommended: 256. Your selected value is kept. Smaller batches provide more frequent progress and cancellation checks; large batches can delay stopping." |
| Physical batch size | Number from 1 to the Batch size, placeholder "Engine default (512)" | Must not exceed Batch size |
| Flash Attention | Auto, On, Off | Quantized cache cannot use Off |
| Memory map model, Lock model pages in RAM | Checkboxes | See the table above for the RAM they require |
| GPU offload | Menu: CPU only, All layers on GPU, Choose layer count | The CPU-only preset shows **GPU layers** fixed at 0 instead |
| GPU layers | Text | Shown after "Choose layer count"; the number of layers placed on the selected GPUs |
| Enable tool template | Checkbox | Turning it off resets Reasoning mode to Auto and clears the budget and effort |
| GPU split mode | Menu: Layer (default), Row, None (one GPU) | "Experimental tensor mode is unavailable." |
| Main GPU | Menu: "First selected GPU (default)" or a selected GPU id | Shown for Row and None. Reserve enough VRAM for that device's KV cache and buffers |
| Exact KV tail (tokens) | Number 128 to 131,072 in steps of 128 | Shown when either cache is sjkvarn4, kvarn4 or kvarn5. The tested value is 1,024 and it must fit inside each slot |
| Speculative decoding | Menu: Off, "MTP (model must contain an MTP head)", Prompt lookup | Shown for the llama.cpp "stock next" preset. MTP uses up to 3 draft tokens and extra VRAM. Prompt lookup uses 8-token matches and up to 32 drafts |
| GPU expert cache slots per layer | Number 1 to 256 | Expert-cache build only. Slots, not GiB. The tested value is 8. Experts stay in host RAM. The help calls it an unmerged proposal that saves VRAM and was slow on a two-core allowance |
| Reasoning mode | Auto, Off, On | Shown when the tool template is on |
| Reasoning budget | Number −1 to 2,097,152, placeholder "Optional" | Hard thinking-token cap. −1 is unrestricted, 0 ends thinking immediately. The overall reply limit still applies |
| Native reasoning effort | Model default, Minimal, Low, Medium, High, Extra high, Maximum | Only for the "stock next" preset, with the tool template on and Reasoning mode not Off. A template-defined level, not a token cap. On other llama builds, with the tool template on and Reasoning mode not Off, the page notes "Native reasoning levels are currently qualified only on the stock-next build. Reasoning mode and token budget remain available here." |
| Tensor split | Text, placeholder `50,50` | Multi-GPU only; one positive integer per selected GPU. Disabled for the CPU runtime |

When Buun's cache is VBR, six more fields appear: **VBR codec** (Engine default, Auto, Turbo, or "Classic (supported models only)"), **VBR entry tier** (F16 default, turbo8, turbo4, turbo3_tcq, turbo2_tcq, turbo1_tcq, q8_0, q4_0; Q8 and Q4 need Classic), **VBR memory (MiB)** (64 to 1,048,576; the KV budget on the selected GPU, not a cap on total GPU use), **VBR quality floor** (1.25 to 16; 4.125 is the Turbo 4 floor), **VBR reclaim threshold** (0 to 16; 8.125 is the runtime default, 0 disables reclaim), and **VBR prefix reuse threshold** (0 to 1; 0.25 means 25%, 0 disables reset; context shifting is disabled for VBR). Llama.cpp builds llamAmpere, BeeLlama, ik and expert-cache show a note that evidence is limited to one RTX 3090, and Rotor warns that a successful load does not establish answer quality. The disclosure ends with "Only the supported llama.cpp settings shown here can be used. Raw flags and file paths are unavailable."

**vLLM engine controls**

| Field | Input and limit | Help or note |
| --- | --- | --- |
| Weight precision (Dtype) | Labels: Detect automatically, "FP16 (half alias)", "FP16 (16-bit)", "BF16 (16-bit)", "FP32 (float alias)", "FP32 (32-bit)" (values auto, half, float16, bfloat16, float, float32) | |
| Weight quantization | "Detect from model (recommended)", then aqlm, awq, awq_marlin, bitsandbytes, compressed-tensors, deepspeedfp, experts_int8, fp8, fp8_e4m3, fp8_e5m2, gptq, gptq_marlin, gptq_marlin_24, hqq, modelopt, modelopt_fp4 | |
| Cache precision (KV cache dtype) | None / engine default, auto, float16, bfloat16, fp8, fp8_ds_mla, fp8_e4m3, fp8_e5m2, fp8_inc, fp8_per_token_head, int8_per_token_head, nvfp4, and four TurboQuant forms (turboquant_k8v4, turboquant_4bit_nc, turboquant_k3v4_nc, turboquant_3bit_nc) | TurboQuant is experimental and not qualified for tool-answer quality or with prefix caching. Hybrid/recurrent models are not qualified. FP8 and NVFP4 need compatible kernels, and NVFP4 is not supported on Ampere GPUs. Use auto or float16 for the proven path |
| Tool parser | Text, placeholder "Optional safe parser name" | |
| Reasoning parser | Text, placeholder "For example, qwen3" | Blank preserves the engine default |
| Images per prompt, Audio inputs per prompt, Videos per prompt | Number 0 to 64, placeholder "Engine default" | Blank: engine default. 0: disabled |
| Media processor options | Text box, JSON, up to 8 KiB, placeholder `{"max_pixels":200704}` | Model-specific; unsupported fields are rejected by vLLM |
| GPU memory utilization (basis points) | Number 1 to 9,500 | 9000 = 90% of each whole GPU |
| Enforce eager execution, Enable prefix caching, Trust reviewed remote code | Checkboxes | Remote code needs **Remote-code review SHA-256** (64 lowercase hex characters), proof of one exact review that is not a repository revision |
| Enable experimental DFlash | Checkbox | Shows **Draft repository ID** (placeholder `owner/compatible-draft`), **Selected commit** (formerly Draft exact commit revision), **DFlash tokens** (1 to 16), and **Allow WSL pinned memory for DFlash**. The help says the load plan verifies both snapshots and their combined size and cannot prove arbitrary pairs compatible |

**SGLang engine controls**

| Field | Input and limit | Help or note |
| --- | --- | --- |
| Weight precision | Same choices as vLLM, with the same plain labels | |
| Weight quantization | "Detect from model (recommended)", then awq, fp8, mxfp8, gptq, gptq_marlin, awq_marlin, bitsandbytes, modelopt, modelopt_fp8, modelopt_fp4, nvfp4_online, modelopt_mixed, petit_nvfp4, w8a8_int8, w8a8_fp8, moe_wna16, w4afp8, mxfp4, auto-round, auto-round-int8, compressed-tensors, modelslim, mxfp_w4a8, quark, quark_int4fp8_moe, quark_mxfp4, unquant, humming | |
| Cache precision | auto, fp8_e5m2, fp8_e4m3, mxfp8, bf16, bfloat16, nvfp4, fp4_mx_block16 (plain labels such as "FP8 E5M2" and "BF16 (16-bit)") | "Cache formats need compatible GPU kernels and model attention. A listed format may not work on every model or GPU." |
| Tool parser, Reasoning parser, Attention backend, Linear attention backend | Text, placeholder "Engine default" | |
| Chunked prefill size | Number 128 to 131,072 in steps of 128 | Smaller chunks reduce temporary memory |
| SGLang watchdog seconds | Number 30 to 1,800, placeholder "Engine default" | "Optional scheduler and warmup time limit. The first load may take several minutes to compile GPU code. Cancellation and resource limits still apply. Leave blank for the engine default." |
| Shared token pool limit | Number 512 to 134,217,728, placeholder "Automatic" | Does not multiply memory or guarantee that every slot fills its context |
| GPU utilization basis points | Number 1 to 9,500 | 8000 means 80% of each whole GPU. The review refuses values above your reservations |
| Reuse cached prefixes, Disable CUDA graphs | Checkboxes | |

The disclosures for vLLM and SGLang end with "Only the supported … settings shown here can be used" and say raw flags and unknown load settings are unavailable (SGLang also lists remote code and arbitrary paths).

**Other engines**

| Engine | Fields | Note shown |
| --- | --- | --- |
| tqLLM | Persistent prompt cache (one slot only), Thinking (Off or On), Reasoning token budget (0 to 32,768), Engine reply ceiling (1 to 32,768), and "Use a downloaded DFlash2 draft and vocabulary". The last shows Draft and Vocabulary repository, exact commit, filename and SHA-256 fields and **Use tested Qwen draft identities** | Qwen GGUF on one NVIDIA RTX 30-series GPU. Persistent prompt caching is single-slot only. Reserve at least two process slots. The identities apply to the tested Qwen3.8-27B pair, and files must be downloaded through Model Library first |
| Magnitude | Model load deadline (seconds), 30 to 1,800 | Released native engine, without its desktop or background updater. One verified GGUF Hub file, one GPU, at least two process slots, up to two concurrent requests. Initial inventory may read the whole file |
| Strata Qwen3.6 (`local.strata-qwen36`) | GPU free reserve MiB (512 to 131,072), Prefill tokens (0 = auto, 0 to 4,096 in multiples of 128), Embedded MTP tokens (Off, 1 to 4), Reasoning effort (Off, Low, Medium, High), Reasoning token budget (0 to 32,768), Table reading (Direct reads, or "System cache (try for slow storage)") | One complete MTP GGUF, one GPU, one request, context up to 131,072. The form refuses anything else, and requires the full model size plus 8 GiB of working RAM, 4 process slots and 8 GiB of reserved VRAM (the load review checks the real file size). It describes a single-file hybrid CPU/GPU load with the installed Strata engine on Linux AVX2, an NVIDIA RTX 30 series card and driver 580+, with a conservative first reservation of twice the file size plus 4 GiB |
| Strata | GPU free reserve MiB (512 to 131,072), Prefill tokens (0 = auto), 0 to 8,192 in steps of 128, Table reading (Direct reads or System cache), MTP speculation tokens (0 to 4), Strata reasoning effort (Off, Low, Medium, High), Reasoning token budget (0 to 32,768) | Linux x86_64 AVX2, NVIDIA sm86, driver 580+, one sequence, int8 KV. The tested profile is 16K context, 28 GiB RAM, 22 GiB VRAM, 4 logical CPUs and at least 4 process slots. Preparation needs 7 GiB free on the model volume |
| ExLlamaV3 | Chunk size (128 to 8,192 in steps of 128), GPU free reserve MiB (256 to 32,768) | ExL3 weights only, Q8 cache, one GPU. The passing trial used two 16K slots. The reserve is separate from Agent Rocko's allocation reservation |
| NInfer | Prefill chunk (128 to 256 in steps of 128), Host KV MiB (64 to 4,096) | Qualified Qwen3.8-27B RTX 3090 NInfer file only, int8 cache, greedy output. At most two 16K slots, at least 20 GiB reserved VRAM plus 8 GiB working RAM and host cache. With 256 MiB host cache, reserve at least 8,448 MiB RAM |
| HyperQwen | GPU memory utilization (basis points), 1 to 9,500 | Tested eager/BF16 cache profile with one GPU and native Qwen parsers. Loading prepares a private derived copy of Qwen W4A16 weights, so allow extra disk and RAM. Graph and FP8 modes are not qualified |

Each of these ends with "Only the supported settings shown here can be used. The model format and memory reservation are checked before loading. Raw flags are unavailable."

Where multiple GPUs are selected, **Split evenly** and **Split by reserved memory** fill relative tensor-split shares. They do not make a reservation or establish that an unsupported cache configuration is qualified. A model or preset can show further specific requirements in its own card and review.

The tqLLM fields read "GPU memory left free (MiB)" ("Headroom kept free by the engine, separately from Agent Rocko's GPU reservation."), "Prompt chunk (tokens)" ("Prompt tokens processed at once. Use a multiple of 128; smaller chunks reduce peak memory."), "Matrix batch rows" ("Advanced: rows per matrix batch, in multiples of 128.") and "Cached GPU graphs" ("Maximum graph-cache entries; 0 disables the cache."). The Engine notes for the selected preset (its catalog description) sit in a closed **Engine technical notes** disclosure.

**Refresh load status** (formerly Refresh placement truth) rereads presets and fleet status, and the GPU card names. It is disabled while that read runs or while a load action is in flight. While the first snapshot is missing: "Reading load authorities" / "Waiting for one preset catalog and one no-effect fleet/resource snapshot." If the status goes stale in the background: "The load status may have changed while this page was hidden."

**Review load** is the preflight. Its heading is "Review before loading" and the line is "Review checks the model and available resources. Nothing downloads or starts until you confirm the load." Before a plan exists: "Review first. Nothing is downloaded, reserved or started until you confirm." During the check: "Checking the installed runtime and local model. The first check reads the full model and may take several minutes; the model has not started." The button label then is "Verifying runtime and model...". Review is disabled unless the read is ready and no action is running.

After a plan, the checkbox is "I reviewed this exact plan and want to load the model route". **Load reviewed route** stays disabled until that box is checked. While loading, the label is "Loading reviewed route...". The plan lists runtime, model size, and whether automatic download, automatic install, or a shell command appeared. Any of those three showing up is labeled "Unsafe plan rejected". Qualification blockers, when the preset has them, are a list under "Qualification blockers". The inspector also says "Private endpoint in UI: No".

If the load request does not return a receipt: "The load result is not confirmed. Refresh load status before reviewing or submitting another load." A failed request adds its message first: "<message> The load result is unknown. Refresh load status before reviewing or submitting another load."

Library's **Use in Load local** and Capacity's **Open Load local** both lead here; neither button starts a load.

### What happens next

A loaded instance appears on Loaded and can be selected on Routes. Unload is on Loaded.

### Requires

An installed model definition. When the resource budget lists no GPU identity, the placement help says "No GPU identities were present in the current resource budget. vLLM requires an explicit stable GPU reservation." A qualified CPU-only runtime instead says "Unavailable for this qualified CPU-only runtime. A separately qualified GPU build will appear as its own engine preset." Observed devices are listed as "Observed budget devices" with each total size. The cards say reservations share Agent Rocko's budget and do not measure live free VRAM.

### Source read

- `model-workspaces.js` · load
- `on-demand-setup.js`, `setup-hardware.js`

## LM Studio

> **In plain words.** Connect to models you already run in LM Studio. **Use it to:** link to its server, list its models, and review load settings. Other apps may use the same models. **Next:** Loaded, then Chat.

Route: `#/models/lmstudio`
Section: System / Models
Renderer: `model-workspaces.js` · `lmstudio`, and `lm-studio-workspace.js`
Opened from: the LM Studio tab

### What this page is for

LM Studio load settings and instances this app owns. Inference uses the endpoint API. The navigation title is "Connect to LM Studio". Its description says to connect to its running server, list models and review load settings, that Agent Rocko shows the options supported by the installed SDK and server, and that other apps may also be using those models.

### What you see

Headings: LM Studio, LM Studio GPU selectors (a disclosure in the header, drawn once the SDK reports its hardware), Resource reservations, Advanced load settings, Expert: raw engine overrides, Load a model, Load when needed, Active models, Original failure, Release after remote stop. Progress is named "Model load progress".

### Controls

The opening line is "Reading LM Studio configuration…", then "Checking LM Studio's connection and load settings…" while the options and the hardware are read. The heading is "LM Studio". The header also holds a **LM Studio GPU selectors** disclosure listing each engine ("<name> <version> (<platform>)") and its devices as "SDK GPU <id>: <name> (<size> GiB)", plus "Runtime reorders visible devices: <ids>. Confirm this mapping before loading." where that applies. If the mapping is unavailable it says "GPU mapping is unavailable. Do not guess a GPU index."; if it differs between engines, "The GPU map is incomplete or differs between engines. Use your engine's GPU IDs; Agent Rocko has not guessed a common numbering." **Find models** and **Refresh** sit in the header. **Find models** stays disabled while a request is busy, and while management is unavailable. The downloaded-model menu starts as "Choose Find models first". After a search it starts as "Choose a model". Each option is the display name, or the model key, plus the variant after `@` when the key has one, then Chat or Embedding.

If management is unavailable, the status line is the reason the snapshot sent. When that reason is empty, the line is "LM Studio management is not configured in this build." The load form is left off the page in that case. There is no separate hardcoded "not running" sentence. The page prints the reason it was given.

A successful search says "Found N downloaded models. Choose a model and review its settings." An empty search says "No downloaded models found. Download a model in LM Studio, then try Find models." A list past the supported size says "Model inventory exceeded its supported size." While the search runs the line is "Finding downloaded models…". Choosing a model reloads the option schema ("Reading load settings for the selected model…", then "Review this model's load settings and resource reservations, then confirm to load.") and caps context at that model's maximum. The context field then starts at 8192 or at that maximum, whichever is smaller.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Automatic unload | After idle, or No automatic unload. Help: "No automatic unload keeps the model resident while Agent Rocko runs. Manual unload and Agent Rocko shutdown still release it." | Disabled while busy |
| Unload after idle (seconds) | 1 to 604800. The field starts at 600 | Hidden when No automatic unload is selected. Disabled while busy |
| RAM reservation (MiB) | Starts at 16384. Range 1 to 1048576. The disclosure is "Resource reservations". The help says reservations are estimates for Agent Rocko's scheduler, LM Studio's load settings control actual memory use, GPU IDs in load settings belong to LM Studio, and reservations use stable GPU UUIDs | Disabled while busy |
| Per-GPU reservation | "<GPU name> memory budget (MiB)" (the name comes from the hardware read, with the last six characters of the id added when two cards share a name; "GPU <n>" when no name is known), from 0 through the budget for that GPU in MiB. The tooltip is "Agent Rocko resource ID: <uuid>" | Shown when the snapshot lists GPU budgets. Disabled while busy |
| Use these settings and resource reservations | The confirmation for this exact load. Any other field change clears it | Disabled while busy |
| Fit context to memory | Checks your RAM and GPU budgets up to the context entered above, then fills in a suggested context, the KV-cache, keep-in-RAM and memory-mapping choices, the allowed and main GPUs, and the reservations. Note: "Fit checks your RAM and GPU budgets up to the context entered above. It supports CPU-only or one verified GPU; use manual context for multiple GPUs. It does not load a model." While it works: "Estimating context within available memory… No model is being loaded." It allows 45 seconds, clears the confirmation box, and ends with "Suggested context: <n> tokens. Reservations use the estimate plus <p>% and host overhead (<confidence> confidence). Review before Load model. Other work can change available memory." | Disabled while busy, while an outcome is unknown, when the SDK reports no fit support, and until a model is chosen |
| Load model | Sends `lmstudio.load` with confirmation, and allows up to 15 minutes. The line becomes "Loading model… Progress and applied settings appear below." Success is "Model <state>." If GPU memory is reserved but GPU offload is still CPU only, a warning above the button says "GPU memory is reserved, but GPU offload is still CPU only. Choose Automatic, Full GPU or a custom percentage to use the cards." | Disabled while busy, while the last outcome is unknown, while management is unavailable, while no model is chosen, and until the checkbox is checked |

**Advanced load settings** come from the SDK schema, and the fields shown depend on the model's format. GGUF models hide the MLX and engine-file fields. Safetensors models show only Automatic resource fitting, Context length, Seed, Concurrent predictions, MLX disk cache and MLX KV quantization. Torch safetensors models show those engine-file fields, prompt template, the drafting fields and the GPU choices of disabled GPUs, main GPU and split. Yuzu models show Automatic resource fitting, Context length, Concurrent predictions and the memory cap, and for yuzu Concurrent predictions allows at most 4. A format the page does not know gets "LM Studio has not identified a supported model format. Advanced settings are shown without assuming which engine will use them." and a setting the page does not recognise is labelled with a readable name and the suffix "(new LM Studio setting)". Fields that this renderer always seeds are Context length 8192, Concurrent predictions 1, and GPU offload "CPU only"; Automatic resource fitting is fixed off (its help says "LM Studio's automatic setting conflicts with managed context and GPU settings. Use Fit context to memory instead; it checks Agent Rocko reservations before suggesting explicit settings."). GPU offload choices are CPU only, Full GPU, Automatic, and Custom. Custom shows **GPU layers (%)** from 0 to 100. Its help says "0% keeps all layers on the CPU; 100% requests all layers on the GPU. This is not a VRAM limit." The GPU offload help says "Starts on CPU until you choose GPU offload. Set GPU memory in Resource reservations, then choose Automatic, Full GPU or a custom percentage. This is separate from Agent Rocko's reservation." CPU expert offload choices are No forced CPU experts, All expert layers on CPU, Default, and Custom, and Custom shows **CPU expert layers (%)**. A blank custom percent says "Enter a GPU layer percentage from 0 to 100." A bad idle value says "Enter idle seconds or choose No automatic unload." A failed request says "LM Studio could not complete the request." When the outcome is anything other than an invalid request, a busy engine, or a cancellation, the line is "Load outcome needs checking. Refresh the instance status before starting another load." The button does not retry on its own. If the SDK omits parallel sessions, unified KV cache, or physical batch size, the note is "SDK <version> does not expose parallel sessions, unified KV cache, or physical batch size."

The labels on those advanced fields are: Context length, Concurrent predictions, Shared KV cache, Physical batch, Automatic resource fitting, Context checkpoints, "Use built-in drafts (MTP)", "Use a separate draft model", Draft model, Maximum draft tokens, Minimum draft tokens, Draft continuation probability, CPU expert offload, Direct disk I/O, On-demand weight loading, MLX disk cache, MLX KV quantization, Prompt template, Jinja template settings, Engine configuration file contents, Engine working directory, Engine argument overrides, Reasoning budget message, RoPE base, RoPE scale, Keep in RAM, Memory mapping, GPU offload, Main GPU (LM Studio ID), GPU split, "GPUs allowed for this load" (or Disabled GPU IDs when no SDK devices are known), Strict VRAM limit, KV cache on GPU, Evaluation batch, Flash Attention, Seed, FP16 KV cache, Active experts, K cache precision, V cache precision. Help text is attached per field in `lm-studio-workspace.js`, and every field now has some: a field with no written help falls back to the SDK description, or "<name> is passed to LM Studio. Leave blank to keep its default; support depends on the selected engine." Context length says "Tokens for messages, tools, and the answer. Longer contexts use more memory." Concurrent predictions says "Simultaneous predictions on this model, from 1 to 64. Agent Rocko uses the confirmed capacity and still checks its resource limits."

Some fields have their own controls. When the SDK reports its GPUs, **GPUs allowed for this load** is a checkbox per card ("<name> · <size> GiB", with "· GPU <id>" added when names repeat; tooltip "LM Studio GPU ID: <id>") and **Main GPU** is a menu starting at "LM Studio chooses". Its help says "Allow all cards or untick those to exclude. LM Studio decides placement among the allowed cards; GPU offload must also be enabled to use them. Agent Rocko's memory reservations are separate." Loading is refused with "Allow at least one GPU, or choose CPU only." and "The main GPU is excluded. Allow that card or choose a different main GPU." **MLX KV quantization** is a menu (LM Studio default, Disabled, Customize cache compression); Customize shows a group "MLX cache compression settings" with Compression, "Cache precision (bits)", "Quantization group size" and "Start compressing after (tokens)" and refuses an incomplete one with "Complete the MLX cache compression settings." K and V cache precision read "F16 (16-bit)", "Q8 (8-bit)", "Q4 (4-bit)", "Q4_1 (4-bit)", "Q5 (5-bit)", "Q5_1 (5-bit)" and "IQ4 nonlinear (4-bit)". **Jinja template settings** is a multi-line box ("Paste your Jinja chat template; no JSON wrapper is needed.", up to 65,536 characters). **Use built-in drafts (MTP)** ("Use draft heads bundled with a compatible model. Cannot combine with a separate draft model.") and **Use a separate draft model** ("Use a separate downloaded draft model to propose tokens for verification.") exclude each other; the draft model and token fields stay disabled until one is on, and a load is refused with "Choose built-in MTP or a separate draft model; they cannot be combined.", "Choose a downloaded draft model for separate drafting." or "Minimum draft tokens must not exceed maximum draft tokens." The raw engine fields (Engine configuration file contents, Engine working directory, Engine argument overrides) sit in a closed **Expert: raw engine overrides** disclosure ("These can override ordinary settings. Loads using engine overrides remain manageable here but are not shared with agents.").

The page ends with the same **Load when needed** panel as the Load tab. It saves the LM Studio model, settings and reservations as an on-demand choice, refuses a non-language model with "Choose a language model for agent chat.", and refuses while another action runs with "Finish the current model action before saving a setup."

**Active models** lists instances this app owns. States `released` and `rejected` move under "Recent instances (N)", and the live panel hides when every instance is in one of those states. A loading row has a progress bar named "Model load progress". Each row shows state, context or requested context, and active requests. When routing is off, the line is the snapshot's routing note, or "Engine overrides are for manual use; this model is not published as an agent route." A capacity line reads "Concurrent predictions: N." A failure reads "Needs attention: …". An earlier failure can sit under **Original failure**. Applied settings, or Requested settings when there is no snapshot, show the load JSON. A readback can say "LM Studio did not report: …" and "Some applied settings differ. Review Applied settings below." An ownership problem says "Ownership check needs attention: …".

An uncertain instance says "Agent Rocko keeps the memory reservation until it confirms the model stopped. Check recovery to find the existing instance; this does not load another copy." **Check recovery** is disabled while busy. It says "Checking the interrupted instance…". A found instance adds "Found <model key> with <context> context. Recovery will use this existing instance." and **Recover this instance**. That button says "Recovering the observed instance…" and, on success, "Instance recovered. No model was reloaded." The prompt before it is "Review the observed model, then choose Recover this instance."

When that uncertain instance has no snapshot, **Release after remote stop** says "Use only after stopping this load in LM Studio or fully quitting and restarting LM Studio. Stopping its HTTP server alone is insufficient. Agent Rocko will also check that this instance is absent." **How was the load stopped?** max 512. The checkbox is "I confirmed that this remote load stopped". **Release reservation** stays disabled until the note has text and the box is checked, and while busy. The status is "Checking the instance and recording your confirmation…". Success is "Reservation released. Your remote-stop confirmation was saved."

**Unload** stays disabled while busy, while the instance has active requests, while it is loading, and while it has no snapshot. With no snapshot its title is "Recover a confirmed instance before unloading it." The line is "Unloading the selected Agent Rocko instance…". Success is "Model unloaded." After an instance action has completed, its buttons stay disabled for that instance.

When Chat's agent calls the same fleet actions, `lmstudio.load` and `lmstudio.unload` are effect tools and require approval. A person pressing **Load model** or **Unload** on this page is the renderer above.

### What happens next

An owned instance is visible on Loaded. Chat reaches it through a route. This tab does not open a second conversation.

### Requires

LM Studio management has to be available in this build. When it is not, the page shows the reason from the snapshot, or the fallback sentence above.

### Source read

- `model-workspaces.js`, `lm-studio-workspace.js`, `setup-hardware.js`, `on-demand-setup.js`

## Loaded

> **In plain words.** Models that are in memory right now. **Use it to:** see what is running and unload a model you no longer need. **Next:** Library lists models that are saved but not running.

Route: `#/models/loaded`
Section: System / Models
Renderer: `model-workspaces.js` · `loaded`
Opened from: the Loaded tab

### What this page is for

Active instances, replicas, endpoints, unload, and reload. Definitions stay on Library. This tab is what is in memory now. The navigation title is "Manage loaded models". Its description says to inspect running model connections and release resources when work has finished, and that a release review checks ownership and active work first.

### What you see

The page title is "Loaded Models". The line is "See local models available to agents, their context limits and current activity." Chips read the status, "Private endpoints hidden", and "Manual refresh". The pool heading is "Local model pool". Its line is "Refresh to see availability. Manage LM Studio models in their tab; review distro models here before unloading." While the inventory is loading: "Reading loaded routes" and "Loading model connection status…". **Refresh loaded routes** reads "Reading..." during that load and stays disabled while loading or while a review or release is in flight. A hidden page can warn "The retained route inventory became stale while hidden." A failed refresh that still has a previous inventory warns "Route refresh failed; retained validated state remains visible."

When both the distro list and the LM Studio list are empty, the page says "No local models loaded" and "Load a downloaded model from Load or LM Studio, then return here to see its availability." (the Load tab is labelled Load local) LM Studio cards, when any exist, are grouped as "LM Studio models in the pool". Each card is marked LM STUDIO and lists status, agent availability (Ready, Busy, or Not available), context tokens or "Awaiting load", active requests, available slots, and the route. **Manage in LM Studio** opens `#/models/lmstudio`.

Distro instances are listed under the kicker MODEL CONNECTIONS (EXACT ROUTES in the Tester) as "Select one owned instance". With nothing selected the inspector (kicker CONNECTION DETAILS, formerly ROUTE INSPECTOR) says "Select a route" and "Selection reads no additional status until you explicitly review release readiness." A selected card can warn "This model's resource reservation expired or could not be verified. It cannot accept work. Review release readiness, release this route, then load it again." Rows include instance, engine and runtime build, published, capacity, active and available, context (Shared context for llama.cpp and tqllm, otherwise Context per request), GPUs or "CPU-only", cleanup state, and Private endpoint "Not exposed" (an unsafe exposed endpoint is "Unsafe response rejected"). The summary card for private listeners reads "Hidden" with "Reachable only through Agent Rocko ingress".

### Controls

**Review release readiness** is disabled unless the page is ready, no action is in flight, and the last release outcome is known. While it runs the label is "Reviewing...". The review is marked "NO-EFFECT STATUS REVIEW". A ready route says "Route can be submitted for release". Otherwise "Route is not presently release-ready". The review says it performs no effects, and that the release itself rechecks ownership, state, and every capacity permit. While active invocations hold capacity, the warning is "Finish or cancel active requests before releasing this connection. This page will not force-stop them." In any other blocked state it is "Release is disabled while the route is <state>."

The checkbox is "Release this model connection". **Release route** stays disabled until it is checked, and under the same ready and idle gates. While it runs the label is "Releasing...". If the request returns no validated receipt: "The release request did not return a validated terminal receipt. Its outcome is not inferred; refresh loaded routes before reviewing or submitting another release."

Unload of an LM Studio instance is the LM Studio tab. This page releases a distro route.

### What happens next

A released route leaves the loaded list. Routes shows where work can still go. Loading again is Load local.

### Requires

The fleet status. With no distro route and no LM Studio route, the empty lines above are the whole list.

### Source read

- `model-workspaces.js` · loaded

## Routes

> **In plain words.** Which model answers which kind of request. **Use it to:** see which connections handle worker and reviewer requests, and whether they are private or hosted. **Next:** Saved connections to change a connection.

Route: `#/models/routes`
Section: System / Models
Renderer: `app.js` · `renderModelsRoutes`, `renderModelsRoutesSnapshot`
Opened from: the Routes tab

### What this page is for

Which provider and model currently receive worker traffic and independent-review traffic. The navigation title is "Worker and reviewer connections". Its description says to see which models handle worker and review requests, along with privacy and connection type, and that other services have separate API settings. The page that renders is the canonical worker and reviewer list. Preferred-model picking for a new agent is Chat → Team, written in chapter 03.

### What you see

The kicker is "CANONICAL MODEL ROUTES". The title is "Worker and reviewer routes". The line is "See which provider and model each worker or reviewer uses, along with its privacy settings and connection type." The header lists workspace state, source state, freshness, completeness, rows on this page, whether another page exists, automatic continuation "off", and the last completed read. While the read runs, **Refresh model routes** reads "Checking the latest status…". A hidden page warns "This retained page became stale while hidden. Refresh explicitly for current runtime truth." A failed read says "The runtime view could not be read." or the client message.

Before a page exists, loading says "Loading model connections…". Any other missing page shows the error with **Try again** and the fallback "Model connections could not be read. Try Refresh."

When a page exists, the panel (kicker AVAILABLE RESOURCES) has the heading "Worker and reviewer connections". Its paragraph says "This page shows worker and reviewer connections. Creative engines and the API server have their own settings. Credentials stay private." An empty page says "No model connections on this page" and "Open Connect AI to add a connection. This page shows status; it does not test or load a model."

### Controls

**Refresh model routes** rereads the supplemental provider `model-routes`, up to 99 rows, and replaces a read already in flight. Cards are named "Model connections". Each card is marked "TEAM ROLE", shows the role and the item id, and a chip "remote endpoint" or "local endpoint". Rows are Provider, Model, Privacy, and Endpoint class (remote or local). The card note says "View model connections and their status. To change a connection or its backups, open Connect AI."

### What happens next

Saving an API connection is the Saved connections tab. Loading a local model is Load local. Chat → Team can prefer among routes that are already configured.

### Requires

The model-routes supplemental page. Opening this tab does not test or load a model.

### Source read

- `app.js` · `renderModelsRoutes`, `renderModelsRoutesSnapshot`, `modelsRuntimeHeader`

## Connections

> **In plain words.** Your saved AI connections. **Use it to:** add or edit hosted services, CLI accounts and backup choices. Secret keys are never shown here. **Next:** Routes shows where each connection is used.

Route: `#/models/connections`
Section: System / Models
Renderer: `endpoint-settings.js` · `createEndpointSettingsRenderer`
Opened from: the Saved connections tab

### What this page is for

Saved API routes: context, concurrency, timeouts, and credential references. A new hosted connection can become available at once; edits to an existing one wait for a restart. The page's subject is the saved reference. Secret values stay off the page. The navigation title is "Saved AI connections". Its description says to add or edit hosted services, CLIs and backup choices, to refresh provider information to check models and usage limits, and that a provider may not expose its balance.

### What you see

The heading is "API connections". The line is "Save models hosted by OpenRouter, LM Studio, or another compatible API. New hosted connections can become available immediately. Changes to existing connections or resource limits apply on restart." Opening status is "Reading saved connections…". A finished read with nothing waiting says "Connections loaded. No model was contacted."

The summary is one of three lines. A startup override: "A startup configuration overrides saved connections. Remove that override before restarting to use these settings." A pending restart: "Saved changes are waiting for a restart. Running work keeps its current connections." A match: "Saved connections match the running configuration." A load error is appended to that line. When settings are unavailable, the summary and the status both say "Saved connection settings are unavailable in this session."

The saved-connection menu always includes "New connection", then one row per saved route as "<id> · <model>". Up to 32 routes. A new connection starts with an empty id, Remote allowed, Unknown account usage, 8192 context tokens, 1 concurrent request, and a 120 second timeout. There is no second empty slogan.

### Controls

Fields stay disabled while a save is busy, while settings are unavailable, and while a harness save is pending. **Refresh** is disabled while busy.

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Saved connection | A saved route, or New connection. The accessible name is "Saved connection" | The gates above |
| Connection ID | Max 200. Help: "A stable name, such as endpoint:assistant." | Same |
| Provider | Providers that already have a request budget, or "Choose a provider". Help: "Choose a provider. Add its request limit in Harness startup on this page if it is missing." | Same. A provider with no budget says "This provider needs a configured request budget before it can be saved." |
| Base URL | Max 2048. Help names `https://openrouter.ai/api/v1` or an LM Studio `/v1` URL | Same |
| API Windows Python path | Optional WSL bridge. Max 4096. Blank means direct access. The help says this setting does not load or unload the server's model | Same. The field is hidden, and its value ignored, unless Privacy is Local only and the base URL is plain http on 127.0.0.1 or localhost |
| Model ID | Max 512. Help: "Use a model ID listed by this API." | Same |
| DeepSeek reasoning | Provider default, Off, Low, High, or Maximum. Help: "Official DeepSeek API only. Off supports agent tools. Explicit Low/High/Maximum currently support text-only requests; tool continuity is not qualified. Provider default preserves existing behavior. Reasoning shares the response token budget." | Disabled unless the provider is `deepseek`; changing the provider clears it |
| Privacy | Remote allowed, or Local only | Same |
| Saved credential | "No API key", or a saved key whose provider and base URL match. The help reads "Only saved keys for this provider and API address are shown." or, when none matches, "No saved key matches this provider and address. Add one under API keys, or choose No API key if the server needs none." A key kept from an earlier choice that no longer matches is listed as "<ref> (does not match this provider or address)" and cannot be chosen | Same. Save stays disabled with the title "Choose a matching API key, or No API key, before saving." while the chosen key does not match |
| Account usage | Unknown, Free tier, Limited trial, or Metered / paid. The help says this is your declaration, not a verified balance | Same |
| Context tokens | 512 to 2,097,152 | Same |
| Concurrent requests | 1 to 64. The help says the shared provider budget also applies | Same |
| Request timeout (seconds) | 0.1 to 3600, step 0.1 | Same |
| Save connection | Sends `endpoints.update`. Busy label "Saving connection settings…". After an uncertain result the label is "Check save" and repeats that same request. Success: "Connection saved." plus one of those endings. A startup override adds "The startup override remains active." Otherwise the message ends "Available for future requests; running work keeps its connection." when the service applied it live, "Changes apply on restart." when it did not, and, after a removal, "A loaded connection remains available until restart." | Disabled until the form is dirty, and while busy or unavailable |
| Remove saved connection | Sends `endpoints.remove`. Success: "Saved connection removed. A loaded connection remains available until restart." | Disabled on New connection, while the form is dirty, and while busy |

A known shared budget adds "Shared provider limit: N simultaneous requests across all its connections." A live route can append last response headers for remaining requests, remaining tokens, and token limit, and says that is an observed rate allowance, not a monetary balance. A free or trial cooldown adds "This free/trial route is backing off for about N seconds." A refused save says the service message, or "Connection settings were not saved." An uncertain save says "Save outcome needs checking. Check save repeats the same request safely." A refresh that keeps a dirty draft says "Settings refreshed. Your draft is preserved; reselect the saved connection to review newer values before replacing them."

**API keys** says "Store keys in Rocko's encrypted vault. Agents use the saved key names." **Key to manage** is "New key" or a saved reference. A new key starts with the provider and base URL of the connection form. Opening the key editor with nothing chosen selects "New key". Up to 128 credentials. Key provider and Key name max 64. Key base URL max 2048. **API key** is a password field, max 16,384, autocomplete off. The field is cleared as soon as a save or removal starts, and the value is not put back into the draft. **Save key** needs a provider, a name, a base URL, and a new secret. **Remove key** needs a selected key and a clean key form. Provider and name stay locked while an existing key is selected. Busy lines are "Saving key…" and "Removing key…". Success is "Key saved. Restart Rocko to update running connections." or "Key removed. Restart Rocko to update running connections." A conflict says "This key changed. Refresh and reselect it before editing." An unconfirmed change says "Key change could not be confirmed. Refresh status before trying again." This manual does not include a key.

**Harness startup** says "Choose coding and review models, shared limits and the LM Studio connection. Changes apply on restart after active work ends." Status is "Harness settings loaded.", "Saved harness changes are waiting for a restart.", a launch-override sentence, or the harness error. **Save harness settings** becomes "Check harness save" while a save is unconfirmed, and stays disabled until the harness form is dirty. Success: "Harness settings saved. Changes apply on restart." **Reload saved harness settings** rereads and drops the draft.

Shared provider limits show "<provider> requests" from 1 to 64, **Remove <provider> limit**, and **Add provider limit**. The name field is "Provider to limit", placeholder "openrouter or lmstudio", max 256. A bad or duplicate name, or a 65th provider, says "Enter a new provider ID (up to 64 providers)."

| Harness field | What it changes |
| --- | --- |
| Background worker slots | 2–63 sets an exact count on the worker's provider. Blank or 1 uses the default provider limit, and a provider limit above can go lower. Help says chat retains its interactive slot |
| Model call timeout (seconds) | 1–3600. Blank uses the launch default of 120 seconds unless an override says otherwise |
| Chat output limit | Use launch settings, 2,048, 4,096, 8,192, or Custom. Custom is "Custom chat tokens", 1 to 32,768. The help says this is a ceiling, not reserved GPU memory |
| API model temperature | 0–2, step 0.05. Blank uses the launch default of 0.2. The help says it applies to native API chat and worker requests |
| LM Studio management | Use launch settings, or Saved server. Saved server shows the server URL, starting at `http://127.0.0.1:1234`, and an optional Windows Python path |
| Coding CLI / Review CLI | Use launch settings, Codex CLI, Grok CLI, or Claude Code (SDK). A chosen CLI then asks for model, an "available model" menu ("Choose a model from the installed version") when the installed account software lists models, reasoning, and for Codex a service tier of Default or Fast |

Coding and Review reasoning lists the levels the chosen model reports (Low, Medium, High, Extra high; Codex also Minimal, Maximum, and Ultra; Claude also Maximum), and keeps a saved level that the model no longer lists. Claude's blank reasoning is "Default (Medium)". Grok's blank is "CLI default", and Grok shows CLI turns from 1 to 200. The CLI turn limit help reads "Optional Grok internal turn limit, 1–200. Agent Rocko's task and tool limits still apply." and the concurrent requests help "Provider and system resource limits also apply." Each role has a timeout of 1–3600 seconds, a context size of 512 to 2,097,152 tokens, and concurrent requests from 1 to 64. A newly chosen CLI starts with `configured-default`, 8,192 context tokens, and one request at a time. The closing help says "Agent Rocko manages tools, web access, skills, sessions and teams. CLI requests run in an isolated read-only workspace; use Agent Rocko's conversation and task controls to resume work." An unconfirmed harness save says "The save result needs checking. Check harness save uses the same request to avoid duplicates." A key typed into a Chat draft is handled on send, written in chapter 03.

### What happens next

A new hosted connection may be available for future requests at once; edits to an existing connection, its limits and the harness settings take effect after a restart. Routes can then show the worker or reviewer route.

### Requires

The connections snapshot. The page opens on New connection when nothing is saved. Opening it does not contact a model.

### Source read

- `endpoint-settings.js` · `createEndpointSettingsRenderer`
- `model-workspaces.js` mounts that renderer on the connections tab
- `endpoint-settings.js`, `endpoint-key-intake.js`, `connector-accounts.js`, `setup-options.js` (the model and reasoning lists)

## Capacity

> **In plain words.** A planner for GPU, memory and queue space. **Use it to:** try a "what if" placement before loading, and set up model teams. It does not install or load anything. **Next:** Load local to actually start a model.

Route: `#/models/capacity`
Section: System / Models
Renderer: `model-workspaces.js` · `createCapacityRenderer` / `renderTeamControls`
Opened from: the Capacity tab

### What this page is for

Plan GPU, RAM, context, queue, and quota, including a what-if placement, before work is admitted. The navigation title is "Resources and model teams". Its description says to inspect available resources and existing model connections, that you can assign existing connections to a team or reopen a saved team, and that this does not install or load models. The page line reads "See model capacity, reserved memory and waiting work. Review a model in Load local to check whether it will fit." The "No active probe" and "No polling" chips are gone; only the status chip remains. The same page holds the inference-team panel. Teams are not a Settings page and not a Chat tab.

The panel (kicker REVIEWED MODEL TEAM, heading "Assign models to a team") states: "Choose an existing local model connection for each role group. Review changes nothing. Apply creates the team and its agents; it does not download, install or start a model, or change who manages the connection."

### What you see

Until a load plan has been reviewed, the forecast panel says "No placement what-if has been reviewed" and "To check a proposed setup, open Load local and choose Review settings. The Capacity page shows existing setups." **Open Load local** goes to `#/models/load`. After a plan (kicker LAST LOAD REVIEW), the panel shows the served model, plan id, preset, CPU in logical cores, RAM, GPUs or "CPU-only", and "Effects executed: No". Scheduler demand (kicker QUEUED AND SCHEDULED WORK), when the authority is available, includes the count "Not yet eligible" and a "Work queue available" row. When it is not: "Scheduler projection unavailable" plus the reason. Above these sit the capacity snapshot (kicker CAPACITY SNAPSHOT, heading "Resources reserved by Agent Rocko", with the line "These are scheduler reservations. Open Operations › Observe for live hardware usage. Connection health and unavailable queues are shown as unknown until checked.") and four metrics: "Request readiness" (Not checked, No ready capacity observed, or Capacity available (reported); "Reported status; no live test request was sent"), "Configured models", "Ready workers" and "Reserved capacity". The reservation details panel (kicker RESERVATION DETAILS) lists Basis ("Active reservations / configured budget"), "Waiting work" and "Reserved resources". Loading says "Loading model and resource information…"; an unavailable broker says "Resource capacity is unavailable" and "Model and worker status is still available. CPU, memory, GPU and queue capacity could not be confirmed."; no configured models says "Open Load local to review a downloaded model and its resource needs before loading." The team panel is below.

Four specifications. Seat numbers are min / default / max.

| Id | Name | Max parallel | Roles |
| --- | --- | --- | --- |
| `general.quality-gated` | General quality-gated team | 4 | conductor 1/1/1; workers 1/2/8; verifier 1/1/2; reviewer 1/1/2 |
| `coding.parallel-review` | Parallel coding and review team | 6 | conductor 1/1/1; coders 1/3/12; verifier 1/1/2; reviewer 1/1/3 |
| `research.parallel-review` | Parallel research and review team | 5 | conductor 1/1/1; researchers 1/2/8; browser 1/1/3; reviewer 1/1/2. No verifier role |
| `creator.multimodal-review` | Multimodal creator and review team | 5 | conductor 1/1/1; media 1/1/4; speech 1/1/2; timeline 1/1/2; reviewer 1/1/2 |

All four use topology `review_gated_star`, completion authority `conductor`, and require reviewer independence. Empty team list copy: "No reusable team specifications" with "No model-team setups are available to configure."

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Team specification | Selects a catalog spec | Empty state above |
| Team name | 1–64 characters. Placeholder "Local quality team" | — |
| Admission class | Batch, Interactive, or Recovery. Planning only | — |
| Seats | Per role, inside that role's min and max | — |
| Existing model route | A route that declares the role | Disabled with "No compatible existing route" when none exist |
| Review team adoption | Calls `teamPlan`. Busy label "Reviewing..." | Disabled until every role has a route |
| I reviewed this exact team plan | Checkbox | Shown only when the plan says apply is available |
| Apply reviewed team | Calls `teamApply`. Busy label "Applying..." | Disabled until the checkbox is set |
| Existing adoption ID / Open saved team | Calls `teamStatus`. Busy label "Reading...". The panel (kicker REOPEN A SAVED TEAM) says "Reopening checks the saved team’s current status. It does not recreate a missing team." The id field help reads "Paste the reviewed update confirmation after a restart or page change." | A stored id is only a pointer. Open does not recreate a missing team |
| Release this owned logical team | Checkbox. Help: "Cancels only capsules owned by this adoption. The shared model route stays loaded." | Shown when the adoption is not already released |
| Release adopted team | Calls `teamRelease` with `confirmed: true`. Busy label "Releasing..." | Disabled until the checkbox is set, and while another team action is in progress. It does not uninstall a model |
| Refresh team status | Calls `teamStatus`. Busy label "Reading..." | Disabled while a team action is in progress |
| Open Load local | Opens `#/models/load` | — |

The preview panel carries the kicker TEAM REVIEW and the saved team panel SAVED MODEL TEAM (its count row reads "Agents"). A failure is reported as "Recover this model team". `team_apply` and `team_release` send `confirmed: true`. Apply also sends `reviewed_plan_sha256`. When the agent calls them, they are effect actions and require exact user approval.

### What happens next

Apply creates the logical team and its agents. The new agents can appear on Work → Agents and in the Chat switcher. The model route you named is still owned where it was. Download and load stay on Install and Load.

### Requires

Compatible existing routes if you want Apply to become available. The capacity page itself opens without a team.

### Source read

- `model-workspaces.js` · `renderTeamControls`
- `inventory/inference-teams.json`
- [WRITER-FACTS.md](../WRITER-FACTS.md), Inference teams

## Engines

> **In plain words.** A checklist of the engines Agent Rocko can use. **Use it to:** see which are installed, which versions, and which model formats they support, and review updates. **Next:** Install to add or update an engine.

Route: `#/models/engines`
Section: System / Models
Renderer: `model-workspaces.js` · `engines`
Opened from: the Engines tab; Settings → Manage Engines; the first-run setup "Engines" button

### What this page is for

Readiness for vLLM, the llama.cpp families, TTS, Omni, hosted, CLI, and the other catalog engines. One lifecycle, with qualification visible. The navigation title is "Inference engines". Its description says to inspect optional engines, installed versions and supported model formats, and to review updates before preparing or selecting a replacement runtime. The page line reads "Find local inference engines, creative runtimes and AI account tools. Review and install what you need; load models from the Load tab."

### What you see

The page opens with "Inference Engines & Optional Runtimes" and an engine lifecycle panel headed "Choose the runtime you need" (kicker ENGINE LIFECYCLE), with **Refresh engines** and a primary **Install or update** button that opens `#/models/install`. It reads two authorities: inference presets and the optional-component catalog. While either is missing, the page says "Reading engine authorities" and "Loading saved setups and optional components…" and waits for both. If a read fails before both are available, an error panel offers a retry. If a refresh fails after a validated read, the retained state remains visible with a warning. Returning after the page has been hidden can show "Retained engine state became stale while hidden." Refresh for a current read.

Four summary figures show the number of engine and runtime offers and how many are installed, the number "Catalog qualified" and how many are pending or unsupported, the number of local inference presets ("Available load configurations"), and "Installation: You choose" ("Nothing starts automatically"). These are live counts, not fixed promises for every copy.

Below the search field, each offer has a card with its name, description and "Catalog qualification: <state>". A closed **Version, compatibility and capabilities** disclosure holds the component ID, installed status, catalog qualification, catalog version and revision (or "Not pinned"), install method, environment, whether it starts automatically, whether it is expensive and requires confirmation, and up to twelve capability labels. When the installed runtime or its dependencies differ from the catalog target, the card warns "The installed runtime or its dependencies differ from this catalog target. Catalog qualification does not establish load readiness for the installed version. Review the blocker in Load." A catalog qualification is not the same as installation or a successful run. Hardware limits and other restrictions belong to the individual card description. Chapter 12 indexes the families from the dated catalog snapshot.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh engines | Reads the preset and component authorities again. It does not start an engine, load weights, contact a provider, or check for updates | Disabled while the read is in progress; the label is "Reading..." |
| Search | Filters the cards by component ID, name, kind, description, or capability. The live count says how many offers are shown | Available after both reads succeed. Clear the field to show all cards |
| Open Install / Install or update | Opens `#/models/install` to review an optional component. The panel below the cards says "Review before installing" and "Open Install to review requirements, download size, build time and licensing before installing an engine." | Shown after both reads succeed; it does not itself start a download |
| Try again | Repeats the authority reads after an error | Offered by the error panel when an initial read fails |

### What happens next

Install for a component that is absent. The studio in Create once it is installed. Operations → Training has an "Install training software" button that opens the Install tab, not this one. Training does not start a run.

### Requires

The component catalog.

### Source read

- `model-workspaces.js` · engines
- [CATALOG.md](../CATALOG.md) for the limits to keep

## Playground

> **In plain words.** A place to test one model directly. **Use it to:** pick a model, write a prompt, review the request, and read the reply, without starting a Chat conversation. **Next:** Chat for real work.

Route: `#/models/playground`
Section: System / Models
Renderer: `model-workspaces.js` · `playground`
Opened from: the Playground tab

### What this page is for

A direct test of one model and one route. The navigation title is "Try a model directly". Its description says to select a model connection and write a prompt, to review the request before sending it, and that advanced settings let you test messages and tools without creating a Chat conversation. The request and the response stay on this page. The test keeps no durable agent and no memory. Master Rocko's transcript is untouched.

### What you see

The title is "Direct Model Playground". The line under it reads "Try a model directly. These requests are separate from Chat." The two status chips are gone. The kicker is "TRY A MODEL". The heading is "Write a prompt, review it, then run", and the paragraph says "Review checks your settings without calling the model. Run sends one request and waits for the complete response. Use Chat for a continuing conversation." While the catalog is loading: "Reading callable models" / "Loading the list of available models. This does not run a model." If the capability is down: "Direct model catalog is unavailable", and the body says Playground will not invoke the unavailable capability or start a model to make itself available. With an empty catalog: "No callable model route is configured" / "The Playground does not load a model to make itself available. Configure a canonical provider or use Load local for an already-local model." A hidden tab can say "The saved model list may be out of date. Refresh models before sending a request."

The inspector has the kicker "MODEL" and the model's label as its heading. It lists Connection ("Default route" or the connection kind) and Conversation ("One request"). Tester also listed the raw endpoint, agent identity and chat memory rows.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh models | Rereads the callable catalog. Busy label "Reading..." | Disabled while loading, while a run is in progress, or while an outcome is unknown |
| Model | The model this test calls. Entries read by display name (plus "· <level> reasoning" where the model has one); the default connection reads "Default model (<name>)"; two saved connections with the same label are told apart by their id. The help says "Uses the app’s default model connection." or "Uses this saved model connection." A canonical route sends no route ref | Disabled while the catalog is not ready, an action is in progress, or the outcome is unknown |
| System instruction | Optional instruction | Same form gate |
| Prompt | Placeholder "Send this model a message…" | Same. Hidden when exact messages JSON is on |
| Request session ID | Inside the **Advanced messages & tools** disclosure. Starts as `models-playground`. Help: "Groups request recovery only; it does not create a Chat conversation." | Same |
| Maximum output tokens | 1 to 32,768. The field starts at 2048 | Same |
| Temperature | 0 to 2, step 0.1. The field starts at 0.2 | Same |
| Require a JSON object | Asks for a JSON object | Same |
| Top-P, Top-K, Min-P | Local sampling only, under "Local sampling". Blank uses the engine default. Top-P is greater than 0 through 1. Top-K is 0–1000; 0 disables the filter. Min-P is 0–1; 0 disables the filter | Shown when the provider is `agent-rocko-local` |
| Edit message history as JSON | Switches to Messages JSON, up to 256 messages. A user message may carry `image_artifact_ids`, at most two saved image artifact IDs per request, and only on user messages ("Images must be saved artifact IDs on user messages, with at most two per request."); images need a vision-capable managed local route with a qualified image reader | Same form gate |
| Tools JSON | Optional tool definitions (a tool may carry `strict`, true, false or null). Empty array means no tools. The help says "This does not grant access to Agent Rocko’s app tools." | Same |
| Review request | Builds the request locally. The panel has the kicker REVIEW REQUEST and the heading "Check your settings before sending". The status says "Review validates bounds and route identity locally. It does not contact a model." | Disabled while not ready, while an action is in progress, or while an outcome is unknown |
| Send this reviewed request to the model | Checkbox shown after a review. The ready line reads "Ready to send. Review the request below." | Clears when the form changes |
| Send to model | Calls `infer` once. Busy label "Running...". Success notice: "Direct model inference completed without creating an agent conversation." | Disabled until the checkbox is set, and while not ready or not idle |

Changing any field clears the review and says "Settings changed. Review them again before running." A mismatch at run time says "Request changed after review." The advanced note says "This page displays the complete response when it finishes. Chat also supports live responses."

A response is headed "DIRECT RESPONSE" and lists provider, finish reason, latency, prompt tokens, completion tokens, whether it was replayed, and a response checksum. Tool calls are under "Requested tool calls (not executed)". If the request was refused before execution (a validation refusal, an unknown route, a request-identity conflict, or an unadmitted resource request): "The request was refused before model execution. Correct it and review again." If the model stopped at its output limit: "The model reached its output limit. Increase Maximum output tokens, then review and send a new request." (the review is cleared and the outcome is not treated as unknown). If the outcome is unknown the page says "The model response could not be confirmed. Retry previous request sends the same request again with its original request ID to prevent duplicate work.", the button reads **Retry previous request**, and the UI never retries automatically. Nothing is written into Master Rocko's transcript.

### What happens next

You read the response here. To keep a conversation, use Chat with a connected route.

### Requires

A callable route. The empty and unavailable lines above are the page's own copy. Playground does not load a model to create one.

### Source read

- `model-workspaces.js` · playground

## Figures worth capturing

- Connect on a fresh copy, before a key is typed. The primary-chat choice should be visible, and no secret should be in the frame.
- Library with one fleet preset card readable, including "Starts a model: No". A second crop of Hugging Face search with the token disclosure closed, so the frame contains no token.
- LM Studio after Find models, with the confirmation checkbox still unchecked. The unavailable reason is its own figure, only when that state is the subject.
- Loaded on an empty pool, with "No local models loaded" in frame, and a second crop of Review release readiness before the checkbox.
- Install on the review step, requirements visible, confirm not yet pressed. A second frame of "not installed" beside an installed `tts.core` or `omni.core` row.
- Capacity with the team panel: specification, seats, and Apply still disabled before the checkbox.
- Engines with one pending row (`tts.vits`) and one qualified row in the same crop, status words readable.
- Playground with a short prompt and response, captioned as a direct test so it cannot be mistaken for Chat.

The install catalog in older evidence also showed a runtime-source notice. Recapture without that notice before using the shot in the book.
