# Settings

> This chapter describes Settings in the development build as of 2026-10-30, read from the source. Nothing was run. The packaged Tester copy differs in places (chapter 15 lists the differences), and the app is under construction, so labels can change. Source details appear under each page.

> **In plain words.** Settings has only a few real preferences. Several tabs are just shortcuts to the pages where the real settings live.

Settings contains the Welcome and appearance preferences, account controls, runtime updates, and links to other configuration pages. The section eyebrow is "CONFIGURATION" and its description is "Set up your preferences, connections, creative tools and system." Per-job parameters stay on the Create pages and in the video editor. The durable settings catalog in this snapshot has four keys.

| Key | Control | Values | Default |
| --- | --- | --- | --- |
| `general.show_welcome` | Hide Welcome / Show Welcome | boolean | true |
| `appearance.theme` | Theme cards | the nine ids in chapter 01 | `midnight` |
| `appearance.density` | Comfortable / Compact | `comfortable`, `compact` | `comfortable` |
| `appearance.motion` | Standard / Reduced | stored `full`, `reduced` | `full` |

Shut down is the top bar, documented in chapter 01. Host storage, the speech cache, and the artifact budget render on Media → Library. Server access renders on API → Server and API → Clients.

Intelligence, Creation, System, and Advanced do not declare more durable keys. `PAGE_CONFIGS` in `settings-workspaces.js` holds the link lists. What they render today is a row of quick links, a read-only look at the catalogs, and the panels named below. A "Saved defaults" panel would appear only if a durable key were declared for that area; with none declared it is hidden. The links change workspace only. They do not start a model, install a component, run a creator, mutate a project, or change server state.

Each of those four pages has **Refresh**, a loading line ("Loading settings and software information…"), and, when the read fails, the shared error panel with a **Try again** button (fallback message "Settings could not be loaded.") and a closed Technical details disclosure.

## What the four directory pages share

All four are drawn by one function, so they share a frame:

- **Header.** The kicker, title, and description differ per page (given below). One chip sits beside the title: "Loaded" (read finished), "Read unavailable" (read failed), or "Reading" (still loading). The Tester's "Read-only directory" and "Manual refresh" chips are gone.
- **Link panel.** The kicker is "QUICK LINKS". The heading is "Open a workspace", except on Creation, where it is "Choose a creative tool". The line is "Choose where to view or change these settings." The first button is drawn as the primary one.
- **While loading** the page shows the shared loading panel: "Loading settings and software information…". **If the read fails** it shows the shared error panel (human title and message, a **Try again** button, and a closed Technical details disclosure). The Accounts panel (Intelligence) and the Runtime updates panel (System) are mounted outside this read, so they appear and work while the rest is still loading or has failed.
- **Footer.** **Refresh** is disabled while loading. The small line beside it reads "Manual read only · requests abort when this tab is hidden or closed". On System it reads "CLI progress refreshes while an update is active. Reads stop when this tab is hidden or closed." If the CLI status stops refreshing after 150 reads, or a status read fails, the line becomes "Status is not refreshing. The last reported update may still be running; press Refresh to check." or "Status is not refreshing after a failed read. The last reported update may still be running; press Refresh to check." and the same text is added under any CLI that is still updating.
- **Saved defaults.** The kicker is "SAVED DEFAULTS", the heading is "<Area> defaults (N)", and the line is "Saved preferences for this section." The panel is hidden when the area declares no durable settings, which is the case for all four pages today. A declared setting would list its title, key, description, and "Allowed scopes: …; effective value: present or not present." (The Tester always showed a "Durable settings authority" panel with "No durable definitions are declared for this area.")
- **Capability catalog.** The kicker is "LIVE CAPABILITY CATALOG" and the heading is "<title> (N)", where N is every match. At most 48 rows are drawn; any more are summarized as "N additional matching capabilities are omitted from this bounded view." The rows sit in a disclosure that starts collapsed and reads "Show N capabilities" (or "Show 48 of N capabilities"); the open state is kept while you stay in the app. Each row shows the capability id, an availability chip (Available in green, Degraded in amber, anything else in red), the summary, and "N public route(s) · <required scopes>" or "no caller scopes". A filter is matched against the capability id, summary, required scopes, and route paths.
- **Component packs.** The kicker is "OPTIONAL TOOLS" and the heading is "<title> (N)". At most 64 rows, then "N additional matching components are omitted from this bounded view." The disclosure reads "Show N components". Each row shows the display name, an installed-status chip, the component id, the description, and a line of kind, qualification, activation ("starts only on demand" for on-demand components), and "expensive" and "build required" when they apply. A filter is matched against id, name, kind, description, and capability labels. When nothing matches: "No matching optional component is cataloged." / "Only optional components managed by Agent Rocko are listed here." Nothing here installs anything; Models → Install does that.

The Intelligence and Creation filters use these words: Intelligence matches conversation, harness, history, model, orchestrator, resource, and tool. Creation matches artifact, canvas, comfy, media, omni, tts, and vme. A match is a case-insensitive substring of any of the fields above.

Hide Welcome, Show Welcome, every theme card, Comfortable, Compact, Standard, Reduced, and Reset appearance all use the same gate: disabled until `settingsReady`, and disabled while a save is in flight. A click before the snapshot is ready records "Settings are still connecting. Try again in a moment." A second click during a save is ignored. A snapshot with no usable user revision records "The durable Settings revision is unavailable." A conflict records "Settings changed elsewhere. The current values were reloaded." Any other save failure records the error message, or "Settings could not be saved."

## General

> **In plain words.** General preferences. **Use it to:** reopen the Welcome guide or choose whether it shows at start. **Next:** Appearance for how the app looks.

Route: `#/settings/general`
Section: System / Settings
Renderer: `app.js` · `renderGeneralSettings`
Opened from: the sidebar

### What this page is for

The Welcome guide. The tab's page title is "General preferences". Although the navigation description also mentions notifications, language, and resettable defaults, this renderer does not show controls for them.

The page is the guide control plus a scope panel. Kicker: "STARTUP & NAVIGATION". Heading: "Welcome guide". Then "Find the right settings". Effective scopes, shown under a closed Technical details disclosure: `app:agent-rocko → user:user`.

### What you see

The guide panel says "Show the first-use guide in Start, or keep the navigation quiet after you no longer need it." The status is "Visible in Start" or "Hidden from Start". Under that, while settings are still connecting: "Loading settings…". Once they are ready: "Saved for your account and available after restart."

The scope panel has the kicker "SAVED PREFERENCES" and the heading "Find the right settings". Its line reads "Use the tabs for AI connections, creative tools, appearance and system settings. A setting can apply to the whole app, your account, a project or one agent; its scope shows which." Its facts are "Settings service" ("Connecting" until the snapshot is ready, "Unavailable" when that read has an error, and "Connected" when it is ready) and "Changes" ("Saving…" or "No changes waiting to save"). A closed **Technical details** disclosure lists Effective scopes (`app:agent-rocko → user:user`), User revision, and Pending write (yes or no).

When the settings read has failed, both this page and Appearance show a connection notice. While a retry is in flight the heading is "Reconnecting settings" and the body is "Reconnecting settings. Your current view remains available." The button is "Reconnecting…" and it is disabled. After a timeout the heading is "Settings unavailable" and the body is "Settings timed out. Retrying automatically when the service is ready." Otherwise the body is "Your current view remains available. Retry to reconnect settings." The button is **Retry Settings**.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Hide Welcome | Sets `general.show_welcome` so the guide is hidden. `aria-pressed` follows visibility | Until settings are ready, and while a save is in flight |
| Show Welcome | Sets the guide visible. Same button, other label | Same gate |
| Open Welcome | Opens `#/welcome/start`. Drawn as the primary button, before Hide Welcome | Rendered only while the guide is visible |

### What happens next

Welcome, chapter 02. The rest of the app stays available either way. Home remains the initial route in `uiState`.

### Requires

`settings-client.js`. While the snapshot is still connecting, the guide stays on screen and says "Loading settings…". Hide Welcome and Show Welcome stay disabled until that wait ends.

### Source read

- `app.js` · `renderGeneralSettings`
- `settings-client.js`
- `inventory/settings-keys.json`

## Appearance

> **In plain words.** How the app looks. **Use it to:** choose a theme, how tightly things are packed (density), and how much motion you want. Changes preview straight away. **Next:** General.

Route: `#/settings/appearance`
Section: System / Settings
Renderer: `app.js` · `renderAppearance`
Opened from: the Appearance tab

### What this page is for

Theme, density, and motion. Preview is immediate. The nine card names are in chapter 01. The tab's page title is "Make the app comfortable". Its description also mentions text size, but this renderer has no text-size control.

### What you see

Kicker "APPEARANCE", heading "Choose a theme", and the line "Pick a look. Your layout and controls stay the same.", then the theme cards, a Density panel ("Density changes presentation, not what information or controls remain available."), a Motion panel ("Reduced motion disables decorative transitions while preserving state and navigation. Your system’s reduced-motion preference is also respected."), and **Reset appearance**. Each card carries a one-line note, for example "Cool blue accents on a dark background" for Rocko Midnight.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Rocko Midnight, Rocko Mono, Daylight Paper, High Contrast, Aurora Signal, Deep Ocean, Electric Plum, Warm Ember, Studio Sand | `appearance.theme` | Until settings are ready, and while a save is in flight |
| Comfortable / Compact | `appearance.density`. Confirms "Workspace density updated." | Same gate |
| Standard / Reduced | Writes `appearance.motion`. The button ids are `full` and `reduced`. The handler confirms "Motion preference updated." (The Tester labelled the first button Restrained.) | Same gate |
| Reset appearance | Writes midnight, comfortable, and full. Confirms "Appearance reset to Rocko Midnight." | Same gate |

### What happens next

The window updates around you. No job is started.

### Requires

The settings snapshot.

### Source read

- `app.js` · `renderAppearance` (the motion pair is ids `full` / `reduced` with labels Standard / Reduced), `THEMES`
- [WRITER-FACTS.md](../WRITER-FACTS.md), Settings

## Intelligence

> **In plain words.** A shortcut page for AI settings. **Use it to:** jump to the Chat and Models settings, and manage account access for connected AI accounts. **Next:** Models → Connect AI.

Route: `#/settings/intelligence`
Section: System / Settings
Renderer: `settings-workspaces.js` · `createRenderer`
Opened from: the Intelligence tab

### What this page is for

A directory into Chat and Models, plus the Accounts panel (`connector-accounts.js`). It filters the capability and component catalogs with `INTELLIGENCE_TERMS`. Profiles and defaults, where a durable key exists, would appear here. No extra durable key is declared, so the directory and the accounts panel are the page. The tab's page title is "AI preferences"; its description says to review model and agent defaults, reasoning options and related settings, and that options depend on the selected provider or engine.

### What you see

Kicker "INTELLIGENCE SETTINGS". Title "AI connections and agent settings". The description reads "Connect accounts, choose models and manage your agents using the links below."

From top to bottom after the header and link panel: the Accounts panel (below), the "Saved defaults" panel (hidden while no durable key is declared), "Intelligence capabilities (N)" with the description "Availability, public routes, and required caller scopes come directly from the unified capability catalog.", and "Intelligence component packs (N)" with "Definitions, installation state, qualification, cost class, and on-demand policy remain separate from model loading and live agent identity." The Accounts panel is left out if the application client is not available. It does not wait for the snapshot read.

The Accounts panel is `connector-accounts.js`. Heading "Accounts", with a **Refresh accounts** button beside it. The help says: "Connect GitHub, Gmail, Outlook, Discord, Telegram or X. New accounts are read-only with agent access off. Select allowed agents and destinations under each account; writes also follow your approval settings." While loading: "Loading accounts…". With none connected: "No accounts connected yet." A failed refresh keeps the last list on screen and prints the error above it.

Each connected row shows the account name, the service title, and the status in words: Ready, Needs sign-in again, Error, Sign-in cancelled, Waiting for sign-in, Sign-in expired, Replaced, or Status unknown. **Allow writes (send, post, comment)** calls `set_policy`. **Allow destructive actions (merge, delete)** stays disabled until writes are allowed. Turning writes off clears destructive permission. Both switches send the saved policy's fingerprint, so a change made elsewhere is refused instead of being overwritten. **Check** calls `health`. **Disconnect** becomes **Confirm disconnect** on the first click, then disconnects. Every one of those controls is disabled while the panel is busy.

Each row also holds a closed **Account access and allowed destinations** disclosure. It says "Choose who may use this account. Access stays off for agents until you select them. Allowed tasks can then run within these rules; ordinary approval settings still apply." **Allowed agents** is a multi-select of the agents Chat lists (hold Ctrl or Cmd; "No selection means no agent access."); an agent that is saved but no longer listed shows as "Saved agent (<id>)". Depending on the service the disclosure adds **Allowed email recipients** (Gmail and Outlook; exact addresses, one per line; every To, Cc and Bcc recipient must be allowed, including when a saved draft is sent), **Allowed repositories** (GitHub; `owner/repository`, one per line; required for changes, and when set it restricts reads too), **Allowed Discord channels** (numeric IDs; required for sending), **Allowed Telegram chats** (chat IDs or @channel names), or **Allow public posts from this account** (X; off by default, and write permission is also required). A nested disclosure, **Limit tasks, set an expiry or allow a specific API client**, holds **Allowed account actions (optional)** (a multi-select of the service's tools, each marked "read" or "changes account"), **Allowed task IDs (optional)**, **Other allowed callers (optional)** (exact authenticated client IDs), and **Access expires (optional)** (your local time; blank leaves access active). **Save account access** confirms "Account access saved." and refuses a bad expiry with "Choose a valid access expiry." If the account was changed elsewhere while the draft was open, the form says "Account permissions changed while this draft was open. Reload saved access before saving; your draft has not been applied." **Reload saved access (discard draft)** confirms "Saved account access reloaded."

The connect form’s Service menu is whatever the status call returns, and the form keeps what you typed while the list refreshes or a sign-in is polled. Sign-in follows the provider’s method. GitHub (device flow) and the browser-flow services now need your own registered OAuth app first: until one is saved the form asks for **Client ID**, plus **Client secret** (not for GitHub) and, for Microsoft mail, **Tenant**, and shows the help ("For GitHub sign-in, register your own OAuth app with Device Flow enabled, then enter its client ID. You can also paste a personal access token below." or "<Service> sign-in needs your own registered app. Use this redirect URI: …"). **Save app registration** stores that app, and refuses a blank client ID with "Enter the registered app's OAuth client ID before saving." Once an app is saved the fields move into a closed **Change app registration** disclosure that says "App registered · client ID ending <6 characters>" (and "· client secret saved"), the secret box reads "Leave blank to keep the saved secret", and **Remove saved client secret** clears it. After that a device flow offers **Sign in with GitHub** (help: "Sign in on github.com with a one-time code, or paste a personal access token.") and a browser flow offers **Sign in with <service>**. A waiting flow says "Open the page below and enter this code:" or "Finish signing in on the provider's page, then return here." with **Open sign-in page**, or, for a flow you opened earlier, "Finish on the sign-in page you opened earlier, or cancel and start again."; it has **Cancel sign-in**. If the status stops refreshing it adds "Sign-in status is no longer refreshing. Press Refresh accounts to check again." or "Sign-in status could not be checked. Press Refresh accounts to check again." A flow that ended shows "Sign-in failed.", "Sign-in expired." or "Sign-in was cancelled." plus the reason (or "Try signing in again."), and one that vanished says "This sign-in is no longer available. Check your connected accounts or start again." A pending sign-in that is not the active one is listed as "A sign-in for <service> is still pending." with **Resume sign-in** and **Cancel pending sign-in**.

**Connect with token** is always on the form. The token field is a password (up to 8,192 characters). Its help says "Stored encrypted in Agent Rocko and never shown again." The name field is labelled **Account name** with the placeholder "Optional name, e.g. work" (up to 128 characters). A bot-token provider labels the token field "Bot token"; other providers say "Or paste a token". The token field's accessible name is "Bot token" for a bot-token provider and "Access token" for the others. An empty token is refused with "Paste an access or bot token before connecting." The Tenant field's placeholder is "Tenant (common, organizations, or a tenant ID)", and the labels in the app-registration form are Client ID, Client secret, and Tenant. Keep tokens, client secrets, and one-time codes private.

### Controls

**Refresh** rereads the snapshot. On failure the shared error panel shows the human message and **Try again** runs the read again. **Refresh accounts** rereads only the Accounts panel.

| Link | Opens |
| --- | --- |
| Open Chat | `#/chat/conversation` |
| Manage agent | `#/chat/manage` |
| Model Library | `#/models/library` |
| Load local model | `#/models/load` |
| Model Routes | `#/models/routes` |
| Model Playground | `#/models/playground` |

These links change the workspace only. Saved API routes stay on Models → Saved connections.

### What happens next

Each link changes workspace only. Connecting a model continues on `#/models/connect`. A conversation continues on `#/chat/conversation`.

### Requires

The settings workspace module. While that module is loading, the page shows "Loading settings and software information…". The directory links still render when a catalog filter matches nothing. An empty durable-key list simply hides the Saved defaults panel. An empty capability filter says "No matching capability is declared." An empty component filter says "No matching optional component is cataloged." Only optional components managed by Agent Rocko are listed.

### Source read

- `settings-workspaces.js`
- `connector-accounts.js`

## Creation

> **In plain words.** A shortcut page for creative settings. **Use it to:** jump to speech, image, video and audio settings, which live on their own studio pages. **Next:** Create.

Route: `#/settings/creation`
Section: System / Settings
Renderer: `settings-workspaces.js` · `createRenderer`
Opened from: the Creation tab

### What this page is for

A directory into Create, Media, and the video editor. The filter is `CREATION_TERMS`. Per-job creator fields stay on Create and on Projects. No extra durable key is declared. The tab's page title is "Creative defaults"; its description says to review speech, image, video and audio preferences, and that engine-specific controls remain in their creative workspaces.

### What you see

Kicker "CREATION SETTINGS". Title "Creative tools and defaults". The description reads "Open a studio to choose models, make media or edit a project." No extra durable key is declared. After the link panel come the Saved defaults panel (hidden while none is declared), "Creative capabilities (N)" ("Browse the creative tools available through Speech, image and video engines, ComfyUI, Media, the video editor and Canvas."), and "Creative component packs (N)" ("Optional creator engines remain shared, qualified, explicit, and on demand. Per-job engine fields stay in Create.").

### Controls

**Refresh** and **Try again** work as on Intelligence. Studio controls remain on the pages linked below.

| Link | Opens |
| --- | --- |
| Open Creator Studio | `#/create/studio` |
| Speech | `#/create/speech` |
| Image & Video | `#/create/visual` |
| Music & Audio | `#/create/audio` |
| Audio Edit & Finish | `#/create/finish` |
| Comfy Workflows | `#/create/workflows` |
| Media Library | `#/media/library` |
| Video Editor | `#/projects/video` |

### What happens next

Each link opens that studio. Per-job values stay there.

### Requires

The settings workspace module.

### Source read

- `settings-workspaces.js`

## System

> **In plain words.** System status and updates. **Use it to:** check runtime health, storage, and updates to the runtime. Preparing an update can take time, and it only activates when conditions allow. **Next:** Operations → Health.

Route: `#/settings/system`
Section: System / Settings
Renderer: `settings-workspaces.js` · `createRenderer`
Opened from: the System tab; API → Clients → Security settings

### What this page is for

System truth and runtime updates. The tab's page title is "System and updates". Its description says to inspect runtime health, storage, source updates and restart controls, and that preparing a runtime update can take time and activation waits for the required conditions. The navigation promise also names storage, API access, and shutdown policy. Storage panels are on Media → Library. Server access is on API → Server. Shut down is the top bar. Install, Engines, API, and logs stay on their own pages. This page links to them and mounts the runtime update panel.

It also mounts a system-truth panel. The headings on that panel are "Runtime and updates", "Telemetry storage", "Harness storage", and "CLI updates". `host-storage-panel.js` and `server-access-panel.js` are not mounted here. This page links to them: Unified API opens `#/api/server`, and Remote Clients opens `#/api/clients`. Host storage stays on Media → Library.

### What you see

Kicker "SYSTEM SETTINGS". Title "Updates, storage and recovery". The description reads "Check installed software, apply updates, manage storage and connect remote apps." After the link panel come the runtime update panel (left out when the update client is not available; it does not wait for the snapshot read), the Saved defaults panel (hidden while none is declared), and the system-truth panel.

The system-truth panel has the kicker "INSTALLED SOFTWARE", the heading "Runtime and updates", and the line "CLIs install and update only when you ask. Review other optional component installations in Models > Install." Six figures follow:

| Figure | What it shows |
| --- | --- |
| Python | The Python version, with the virtual-environment policy under it, or "policy unavailable" |
| Base install | The base-install name, with "optional work requires selection" or "selection contract unavailable" |
| Tracked components | How many components have a state row, with a count per status such as `installed: 2`, or "no state rows" |
| Pending component updates | How many optional-component plans the update read reported ("Unavailable" when that read failed), with "Optional component plans; CLI updates shown below" |
| Available API capabilities | How many public capabilities report Available, with "N total declared" |
| Native execution | "Available" or "Unavailable", with "whole-product replacement declared" or "no whole-product replacement" |

**Telemetry storage** shows a chip ("Within budget", "Near capacity", or "Capacity reached"), the database size against its maximum, the history segments against their maximum, and the rollover target ("Rollover target: <size> or <n> events per segment. Older records stay searchable."). Sizes are written in B, KiB, MiB, GiB or TiB (or "Size unknown"), not always MiB. With normal pressure the note is "History is never automatically deleted. Back up the complete telemetry directory while Agent Rocko is stopped." Otherwise it is "Storage review is needed before collection reaches its bound. Existing history stays readable; Agent Rocko will not delete records to make space." If the read failed: "Telemetry capacity is unavailable. Refresh to try again; a successful read is required to confirm its state."

**Harness storage** shows "Within budget" or "Storage review needed", the retained agents against their maximum with the graph stream events against theirs, the space reserved for harness evidence against its maximum (sizes as above) with the file count, and two notes. The first says archived agents count toward capacity, reservations include interrupted writes, evidence is never deleted automatically, and new writes stop at the bound. The second is "Back up retained state before storage maintenance. Graph snapshots preserve graph data; they do not replace a complete runtime backup." If the read failed: "Harness capacity is unavailable. Refresh to try again."

**CLI updates** appears when the update read carries CLI rows. The note is "CLIs install and update only when you ask, in Runtime updates or by asking Rocko. Each gets the current stable release. Existing calls keep their version." Each row is Codex CLI, Grok CLI, or Claude Code (SDK), with a phase chip, "Installed <version> · latest <version>", and "Last confirmed: <time> · <source>". Failed, deferred, and cancelled phases use the warning color. While any CLI is checking, downloading, verifying, or activating, the page rereads every 3 seconds, up to 150 times, and stops when the tab is hidden. At the limit, or after a failed read, the status notice from the footer is shown under the CLI that is still updating.

Below those, each optional-component requirement (up to 64) shows its id, an action chip, the reason, and "Qualification: <status> · version <v>". With none: "No optional component update requirement is reported." and "Optional component installations remain explicit. CLI updates are reported separately above." If the update read itself failed: "Update status unavailable" / "Other settings remain available. Choose Refresh to try this status read again." More than 64 add "N more updates are not shown."

### Controls

**Refresh** and **Try again** belong to the settings directory. The runtime update panel is `runtime-update-panel.js`, and it sits directly under the quick links. Its heading is "Runtime updates". The opening line is "Check ComfyUI, SDK and engine releases without installing them. Updates use reviewed packages; a changed upstream revision may still need qualification or a runtime delivery. Existing calls keep their version. Other work can continue when resources permit."

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Check upstream updates | Sends `runtime_update_check`. Does not install | Disabled while a request is in flight |
| Refresh saved status | Rereads the monitor | Disabled while a request is in flight |
| Retry the same request | Repeats the last body | Shown after a finished request that can be retried |
| Install or update selected CLIs | Sends `runtime_cli_update` with `confirmed: true` for Codex CLI, Grok CLI, and Claude SDK and bundled CLI. Each one gets the current stable release, and nothing updates on its own | Disabled while busy, or when no CLI is checked. The note says downloads and checks can take several minutes, up to ten minutes per selected CLI, and that a busy activation is deferred and does not stop a working call |
| Switch <name> to <version> | Sends `runtime_cli_switch_back` with `confirmed: true`. Puts the kept earlier release of that CLI back after checking it. The release it replaces is kept, so the same button can undo it. A running call keeps the release it started on. Sign-in and model support are not checked | Shown for each CLI with a kept earlier release. Disabled while busy or while any update request is active |
| Cancel update | Sends `runtime_update_cancel` for that job | Shown on an active job. Disabled while another request is in flight |
| Remove request record | Sends `runtime_update_remove` | Shown when the job is no longer active |
| Approve and install prepared runtime | Sends `runtime_native_install` after each required "Accept <id>" checkbox, with a timeout of at most 1,800 seconds | Disabled until every required notice is accepted, while a request is in flight, or while any job is still active |
| Activate verified engine | The same install action when no prepared license review is attached | Disabled while a request is in flight or any job is active |
| Review <name> in Models | Opens `#/models/install` | Omitted when the row says changing the dependency requires a reviewed runtime/source delivery |

While the first read is empty the panel says "Reading saved runtime update status...". With no jobs: "No saved runtime update requests." A row whose upstream differs says "Upstream differs. This does not qualify it for installation." A qualified package difference says "Agent Rocko offers a different qualified package. Review installation before changing the runtime." Busy progress is named "Submitting runtime update request". A background metadata check is named "Checking runtime release metadata" and says "Checking release metadata in the background. Other work can continue." A failed outcome is "Update request outcome is unknown. Refresh before retrying." A prepared runtime says "The runtime files are ready. Review these notices before installing offline. Agent Rocko’s own dependencies stay unchanged." Each version row reads "Installed: <version or not installed> · Agent Rocko offer: <version>". A native install's progress notice on Models → Install still points here.

| Link | Opens |
| --- | --- |
| Add or update software | `#/models/install` |
| Manage Engines | `#/models/engines` |
| Unified API | `#/api/server` |
| Remote Clients | `#/api/clients` |
| Live resources | `#/operations/observe` |
| Logs and diagnostics | `#/operations/investigate` |

### What happens next

Those six pages. Storage cleanup stays on Media → Library. Shut down stays on the top bar.

### Requires

The settings workspace module and the runtime update client for that panel.

### Source read

- `settings-workspaces.js`
- `runtime-update-panel.js`, `runtime-update-client.js`

## Advanced

> **In plain words.** Low-level configuration and diagnostics. **Use it to:** inspect technical settings. Read each explanation before you change anything. **Next:** back to General if you are unsure.

Route: `#/settings/advanced`
Section: System / Settings
Renderer: `settings-workspaces.js` · `createRenderer`
Opened from: the Advanced tab

### What this page is for

Contracts, compatibility, diagnostics, and the full public capability catalog. No extra durable key. The tab's page title is "Advanced settings"; its description says to inspect lower-level configuration and diagnostics, and to read the explanation for each setting before changing it. Private worker ports are not on this page. Self-build readiness is used from Operations → Govern.

### What you see

Kicker "ADVANCED SETTINGS". Title "Developer tools and diagnostics". The description reads "Inspect API documentation, compatibility information and detailed system status." After the link panel come the Saved defaults panel (hidden while none is declared), the contracts panel, and "All public capabilities (N)" with every capability unfiltered (the first 48 rows), described as "These are the APIs available to the app and remote clients. Internal worker ports and installation paths are not shown." There is no diagnostic-export button on this page.

The contracts panel has the kicker "API CONTRACT". Its heading is the contract package version, or "Contract package unavailable", and its line is "Contract identities and runtime boundaries are reported by Agent Rocko. This view intentionally provides no raw shell or unbounded diagnostic command surface." Six figures:

| Figure | What it shows |
| --- | --- |
| API version | The version, with the capability count |
| API description size (bytes) | The size of the OpenAPI document, with its SHA-256 or "digest unavailable" |
| Example size (bytes) | The same for the examples document |
| Public schemas | How many schemas the manifest lists, with "Available API definitions" |
| One default Python runtime | "Yes" or "No", with "Small base installation" or "base policy unavailable" |
| Large jobs start automatically | "No" or "Unknown", with "Only explicitly approved work can start" |

### Controls

**Refresh** and **Try again**.

| Link | Opens |
| --- | --- |
| Open API Documentation | `#/api/documentation` |
| Explore API Routes | `#/api/routes` |
| Govern | `#/operations/govern` |
| Investigate | `#/operations/investigate` |
| Capacity | `#/models/capacity` |
| Routes & Compatibility | `#/models/routes` |

### What happens next

A capability in the catalog is read here. The schema and the route table are the two API links. Self-build readiness stays on Govern.

### Requires

The public capability catalog.

### Source read

- `settings-workspaces.js`
- `controls/09-api-settings.md`

## Figures worth capturing

- General, with the Welcome guide heading, Hide Welcome, and Open Welcome, scope line readable.
- Appearance on Rocko Midnight, all nine cards visible, with the Standard / Reduced motion pair. A second frame after Reset, with the confirmation "Appearance reset to Rocko Midnight."
- Comfortable and Compact of the same Home page, for readers who want to see density. Those can live in chapter 01 and be referenced here.
- Intelligence showing the directory links and the Accounts panel header, with no credential value filled in.
- System with the runtime update panel in its idle state, and the link row that leaves this page for Install or API.
- The four-key idea as a quiet table in the book, not as a screenshot of JSON.

The navigation promise on General mentions notifications and language. Do not mock those controls into a figure. They are not on the page.
