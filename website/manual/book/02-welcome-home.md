# Welcome and Home

> This chapter describes Welcome and Home in the development build, read from source on 2026-10-30. Welcome is read from `createWelcomeWorkspaceRenderer`; Home from `renderHome` and `homeWorkspace` (`ui-presentation.js`). The app was not started, and the build is under construction, so labels can change.

> **In plain words.** Two pages: Welcome (your first connection) and Home (the desk you come back to). New here? Read Welcome first.

Welcome is the first-run guide. Home is the desk you return to. Neither one installs an engine by itself.

## Start Here

> **In plain words.** The first-run guide. It helps you connect one AI so you can start talking to Rocko. **Use it to:** pick how to connect (an AI account, an API key, LM Studio, or a model on this computer). **Next:** when it says the connection is ready, open Chat. Nothing is installed or downloaded just by opening this page.

Route: `#/welcome/start`
Section: Start / Welcome
Renderer: `welcome-workspace.js` · `createWelcomeWorkspaceRenderer`
Opened from: first launch, while `general.show_welcome` is true; **Open Welcome** on Settings → General; the Welcome item in the sidebar

### What this page is for

The navigation title is "Get started". Its description says to connect a CLI, a hosted AI service or a local model, then ask Rocko to help set up the rest of the app, and that optional installations show their requirements first. The page asks for one connection, then offers Chat. The kicker is "YOUR FIRST CONNECTION" until a primary AI is ready, then "YOUR WORKSPACE".

### What you see

The stack is the hero, the connection status, the chooser, the connection form, the hardware panel, the "Find your way around" shortcuts, then the footer.

The heading starts as "Meet Rocko. Let's get connected." After a primary connection is loaded and a restart is not required, it becomes "Welcome back. Let's talk to Rocko." The intro says "Start with one AI connection. Then talk to Rocko to set up more models, build, create and get things done." Three steps follow as buttons: Check your computer, Connect one AI, Talk to Rocko, each with a short state under it (see Controls). Once a primary AI is ready, the intro reads "Your AI connection is selected. Open Chat to get started, or explore more connection options below." The Rocko picture has the accessible description "Rocko, your cyborg dog assistant".

Status starts as "Checking your saved connection...". **Open Chat** and **Let Rocko guide my setup** stay hidden until a primary is loaded, restart is not required, and there is no load error and no harness error. The **Choose a connection** button under the steps is hidden in that same state.

The chooser heading is "How would you like to connect?" The help says "No dedicated GPU? An account or hosted API works too. You can add other connections later." Four cards, in this order:

| Card | Subtitle | What the card says |
| --- | --- | --- |
| Use an AI account | Codex, Grok or Claude | Sign in to Codex, Grok or Claude through Agent Rocko. No local GPU needed. |
| Connect an API | Hosted or your own server | Choose a provider, add a key and check a reply. Free tiers depend on your account. |
| Use LM Studio | Models you already run | Connect its server and choose a model. Keep using LM Studio's loading controls. |
| Run on this computer | Optional local engines | Use one GPU or a selected group. Supported engines can split a model across your cards. Review setup before starting. |

The local card also shows a hint. Before a hardware read it says "Choose GPUs and review their memory limits before loading a local model."

The hardware heading is "Your computer, your options". The note starts as "Checking only local resource information. No model, download or sign-in starts." While the check runs, the facts line is "Checking CPU, memory and visible GPUs...".

The footer says "Only need one connection to begin. Optional engines and creative tools can wait until Rocko is ready to help."

An older 1440 walk showed six getting-started cards. This renderer draws the four cards above. Treat the older frame as a previous figure.

Loading and failure of the module itself use the window's "Opening workspace…" / "Workspace could not open" pair from chapter 01.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Choose a connection | Scrolls to the chooser (or the open form) and focuses the first path button. It does not open a route by itself | Hidden once a primary AI is ready |
| Check your computer (step) | Scrolls to the hardware panel and focuses **Check again**. Its state reads "Checking…", then "Checked", "Not reported" or "Could not check" | — |
| Connect one AI (step) | Same as **Choose a connection**, or focuses **Choose another way** when the form is open. Its state reads "Choose a connection", "Finish setup", "Restart needed", "AI selected" or "Could not check" | — |
| Talk to Rocko (step) | Opens `#/chat/conversation`. Its state reads "Connect an AI first", "Check connection first" or "Ready to try a message" | Disabled until a primary AI is selected and loaded with no restart or error pending |
| Use an AI account, Connect an API, Use LM Studio, Run on this computer | Hides the chooser and opens the first-connection form, titled with that card's label. The form is [Models → Connect AI](08-models.md) | — |
| Choose another way | Closes the form, shows the four cards again, and focuses the first path button | Shown on the form |
| Open Chat | Opens `#/chat/conversation` | Hidden until a primary is loaded and no restart or load error is pending |
| Let Rocko guide my setup | Asks Chat to check connections and resources, then opens `#/chat/conversation` when that handoff is accepted | Same hidden gate as Open Chat |
| Check again | Rereads saved connection status and the hardware snapshot | Disabled while that hardware read is in flight |
| Hide Welcome | Hides the guide. Same preference as Settings → General, key `general.show_welcome` | Disabled until preferences are ready and while a save is in flight |

The guide prompt, when the handoff accepts it, is: "Check my available connections and system resources. Help me choose and set up any useful additional AI accounts, local models, workers and an independent reviewer. Ask me about missing information and explain each proposed download or install first." If the handoff does not accept it, status says "Open Chat once Rocko's conversation is available, then ask for help setting up your models and accounts." The sentence above is the prompt Welcome passes in. Chapter 03 describes the handoff: an empty composer receives it, and a draft you already typed stays until you use **Add setup request**.

Status lines, after the saved-connection read:

| Situation | Line |
| --- | --- |
| Status unavailable | Saved connection status is unavailable. You can check again or open the connection form. |
| Load error or harness error | Your saved setup needs attention. Open its connection form to check the configuration. |
| Restart required | Connection saved. Shut down and reopen Agent Rocko to apply it, then return here and open Chat. |
| Primary loaded | Your primary AI is selected. Try a message in Chat, or ask Rocko to guide the rest of your setup. Account access is checked when you send a message. If sign-in fails, open Models > Connect AI to reconnect. |
| Saved, not loaded | A primary AI is saved. Finish its setup and restart to use it. Local models must also be loaded before chat can work. |
| Nothing saved | Let's give Rocko its first AI connection. Choose any option below; you don't need a local model to get started. |
| The status call fails | Saved connection status could not be checked. Choose a connection below or check again. |

Hardware, after a successful read, replaces the note with "A current snapshot, not a model-size or speed guarantee. GPU details cover visible NVIDIA devices; Agent Rocko rechecks resources before admitting a load. Nothing was installed or loaded." CPU, when reported, is "N logical processors available to Agent Rocko". Memory is "X GiB available / Y GiB in Agent Rocko's environment", one decimal place. When the host is not available, one line covers both: "Not reported. Account and API connections are still options." Each visible GPU is its name plus "X GiB VRAM free / Y GiB". With at least one GPU, the local hint becomes "N visible NVIDIA GPU(s). Choose your GPU group in Models > Load. Splitting depends on the engine; memory budgets remain per card." With no NVIDIA device, the GPU line is "No NVIDIA device visible to Agent Rocko. Other GPU types were not checked." and the hint is "CPU inference may be possible. Check memory and supported hardware in Models before downloading." When GPU state itself is unavailable: "GPU information is unavailable; this does not mean you have no GPU." System headroom appears only when the snapshot marks it advisory and the byte count is a non-negative integer: "X GiB RAM after system reserves". If that snapshot also says to defer a new batch, the local hint becomes "Your system is busy. Use an account/API now, or wait for pressure to ease before loading local models."

A failed hardware read says "Hardware could not be checked. You can still connect an account, hosted API or running local server." The hint becomes "Hardware information is unknown. Review resources in Models before choosing a local load." The note becomes "Check again to retry. No CPU, GPU or memory capacity has been assumed." Those three sentences are written by Welcome. `setup-hardware.js` only checks the snapshot. It requires schema version 1. GPU data must come from `nvidia-smi`, cover visible NVIDIA devices, be `available` or `unavailable`, and hold at most 64 devices. A bad snapshot throws "invalid hardware schema" or "invalid GPU capacity". Welcome's catch does not show those thrown words. The file's own note says unknown is never interpreted as absent. The same helper is used by the connection form.

A **Find your way around** panel sits above the footer. It says "Open a workspace to explore. These shortcuts never start a download, load a model or send a message." and has seven buttons, each with a line under it: Chat with Rocko ("Ask for help once your AI is connected", Chat → Chat), AI connections ("Accounts, APIs and local servers", Models → Connect AI), Find local models ("Search models before downloading", Models → Library), Load a model ("Choose an engine, GPUs and context", Models → Load local), Active work ("Follow tasks and background jobs", Work → Active), Media library ("Find, play and organize your creations", Media → Library) and Video projects ("Assemble and edit a project", Projects → Video Editor).

### What happens next

A path card continues in the first-connection form, which is the same Connect AI surface as [Models → Connect AI](08-models.md). Open Chat continues in [Chat](03-chat.md) (`#/chat/conversation`). Hide Welcome leaves Home and the rest of the sidebar. Show Welcome brings this page back from Settings → General.

### Requires

The page opens on the local app. A model is optional at this step. Check again reads connection status and a local hardware snapshot. It does not install an engine or start a sign-in.

### Source read

- `src/agent_rocko/ui/welcome-workspace.js` · `createWelcomeWorkspaceRenderer`, including `showPrimary`, `inspect`, and `openPath`
- `first-connection.js` · the connection form described in chapter 08
- `rocko-brand.js` · `ROCKO_PICTURE`
- `setup-hardware.js` · `readSetupHardware`
- `controls/01-start.md` · extracted control labels

## Overview

> **In plain words.** Your starting desk. **Use it to:** jump into Chat or Create, pick up recent work, and see whether Agent Rocko is healthy. **Next:** Chat to talk to an agent, Create to make something, Work to see what is running, Media to find saved files.

Route: `#/home/overview`
Section: Start / Home
Renderer: `app.js` · `renderHome`; `ui-presentation.js` · `homeWorkspace`, `homeActivityPanel`
Opened from: the sidebar Home item; the initial `uiState` route

### What this page is for

Home sends you to Chat or Create and shows where your work stands. The navigation title is "Your workspace". Its description says to continue in Chat, find running jobs in Work, or open saved creations in Media, and that System status explains connections and resource availability. The section description is "Start a chat or jump back into your work."

### What you see

The heading is "Your workspace" with the line "Ask your AI for help in Chat, or choose a workspace below." Two buttons sit under it: **Open Chat** (primary, to Chat → Chat) and **Create something** (to Create → Studio).

A region named "Your workspaces" holds four destination cards:

| Card | Line under the title | Opens |
| --- | --- | --- |
| AI connections | Choose your account, model or local server | Models → Connect AI |
| Your jobs | Follow work and collect its results | Work → Active |
| Media library | Find and play your saved files | Media → Library |
| Projects | Assemble and edit your creations | Projects → All Projects |

**Pick up your work** is a panel built from the activity snapshot. With no jobs and no saved outputs it says "Your recent jobs and saved outputs will appear here. Start a conversation to make something with Rocko." Otherwise it shows **Browse recent work** (to Work → Active) when jobs exist, and up to three buttons for the newest image, audio, video or text outputs, each labeled "Open <title>" (the artifact id is its tooltip). An output button opens Media → Library with that item selected. Under the buttons: "Open Work for all your jobs, or Media for your saved files."

When the app status is Degraded, Unavailable or Recovering, a notice at the top reads "App status: <word>. Some services may need attention." with **Check system status** (to Operations → Overview). The status words are the ones chapter 01 uses for the top bar.

At the bottom, a collapsed disclosure, **App status and inventory details**, lists:

| Row | Value |
| --- | --- |
| App status | Ready, Degraded, Unavailable, Paused, Recovering, or Connecting |
| Updated | "Waiting for the product-state service" until a snapshot time exists, then "Updated <time>" |
| Jobs in this activity snapshot | The number of operations on the snapshot, or "Checking…" |
| Agents in this directory view | How many agents are in the directory |
| More agents available | Yes or No |
| Files in this activity snapshot | The number of artifacts on the snapshot page, or "Checking…" |

Whether the disclosure is open is remembered while the window stays open.

Before any snapshot arrives, App status is Connecting. A failed product-state read shows Unavailable, a suspended read shows Paused, a refresh that still holds an error shows Recovering, health `partial` shows Degraded, health `unavailable` shows Unavailable, and health `available` shows Ready.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Open Chat | Opens `#/chat/conversation` | This renderer does not disable it |
| Create something | Opens `#/create/studio` | This renderer does not disable it |
| AI connections, Your jobs, Media library, Projects | Open the pages in the table above | This renderer does not disable them |
| Browse recent work | Opens `#/work/active` | Shown only when the snapshot has jobs |
| Open <title> | Opens Media → Library with that artifact selected | Shown only for the newest three image, audio, video or text outputs |
| Check system status | Opens `#/operations/overview` | Shown only when the app status is Degraded, Unavailable or Recovering |
| App status and inventory details | Opens or closes the disclosure | — |

### What happens next

Each button is the front door of a later chapter: Chat, Create, Models, Work, Media, Projects and Operations.

### Requires

Home renders from `app.js`. It stays available when optional engines are absent. The panels read the product-state snapshot and the agent directory. They do not start a job.

### Source read

- `src/agent_rocko/ui/app.js` · `renderHome`, `productHealthLabel`, `productUpdatedText`
- `src/agent_rocko/ui/ui-presentation.js` · `homeWorkspace`, `homeActivityPanel`
- `controls/01-start.md`
- [WRITER-FACTS.md](../WRITER-FACTS.md), Home and Welcome

## Figures worth capturing

- Welcome at 1440×900 with the heading "Meet Rocko. Let's get connected.", the three step buttons and the four connection cards. A new capture is needed: `figures/01-start-welcome-ready.png` shows the older six-card layout.
- The same page after a primary is loaded, so the heading reads "Welcome back. Let's talk to Rocko." and Open Chat is visible. Keep credentials out of the frame.
- The connect choice ("How would you like to connect?") with all four cards and the hardware facts, and no credential value.
- Home at 1440×900 on an empty start, with the two buttons, the four destination cards and the empty "Pick up your work" panel. The older `figures/01-start-home-overview.png` shows the previous layout with four quick links and metric cards.
- Home after one real artifact and one active operation exist, so "Pick up your work" shows **Browse recent work** and an **Open** button. Keep the same crop as the empty shot.
- Settings → General beside Welcome, showing Hide Welcome and Open Welcome, for the cross-link in chapter 11. One frame is enough.
