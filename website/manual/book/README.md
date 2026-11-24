# Agent Rocko

A manual for the local desktop app, based on a read-only source review of the development tree (`src/agent_rocko/ui` and `config/product` under `E:/AgentRocko`) as of 2026-10-30. The app is under construction and things can change at any time, so labels here may already differ. Nothing was run and there are no screenshots. The packaged Tester copy is an older build; [Development changes](15-development-changes.md) lists how it differs, and chapter 00 describes the Tester copy's folder and identity. Product version in the catalog is 0.1.0. It is not a complete description of a future release.

This book explains the window a person opens. The public website at agentrocko.com is a separate static site.

## How to use this manual

**New here? Read [Start here](start-here.md) first**: a one-page plain-language guide with a first-ten-minutes path, a "I want to..." table and fixes for common problems. Every page in the chapters also opens with a boxed **In plain words** note you can read on its own; the details and technical notes follow it. Then, for more depth, read [How Agent Rocko is put together](00-arrangement.md) and [The window](01-window.md), and use [Everyday paths](14-everyday-paths.md) for a first task. Chapters 02–11 follow the sections and tabs in the sidebar; use them as a reference when a control or status needs explanation. Chapters 12 and 13 cover components and the path a job takes.

The manual maps all 57 routes in the development navigation (the Tester declares the same 57). The developing app can change after a source read, so check the build described above when a label or option differs from the copy in front of you.

The app was not started for this source-based edition. The checks and a plan for later runtime validation are recorded in [MANUAL-VALIDATION.md](../MANUAL-VALIDATION.md).

| | Chapter | What it covers |
| --- | --- | --- |
| 00 | [How Agent Rocko is put together](00-arrangement.md) | Folder, ports, and what `start.sh` does on launch |
| 01 | [The window](01-window.md) | Sidebar, tab-rail scroll, themes, health words, in-memory navigation context, the one `vme_project` query value, and editor Focus mode |
| 02 | [Welcome and Home](02-welcome-home.md) | Welcome picture, hardware check, connection cards, and Home's four links |
| 03 | [Chat](03-chat.md) | Composer, Process workflow status and proposed skills, Context, Artifacts, Evidence, Team, and Manage |
| 04 | [Work](04-work.md) | Active, the read-only agent tree, Inbox empty pages, Workers, Schedules, and History |
| 05 | [Create](05-create.md) | Speech, Omni, Finish, workflows, extension review, saved runs, and live preview |
| 06 | [Media](06-media.md) | Library cleanup and batch review, Player transport, image pan and zoom, and lineage Back |
| 07 | [Projects and the video editor](07-projects-video.md) | Project list, bin, preview, timeline, Speech undo, and Deliverables |
| 08 | [Models](08-models.md) | Connect AI, Library, Install, Load local GPU budget, Capacity what-if, and the other model tabs |
| 09 | [Operations](09-operations.md) | Overview, Health (Observe), Compare (Evaluate), Govern capability cards, the activity log, Training offer cards, and the Incidents (Respond) picture |
| 10 | [API](10-api.md) | Server network and CLI routes, Routes filters, Clients token-once panel, Documentation search |
| 11 | [Settings](11-settings.md) | Four durable keys, the settings gate, empty directory lines, Runtime updates, and Accounts |
| 12 | [Libraries, engines, and runtimes](12-libraries.md) | Family index (now with hosted image and video). Engine rows point at the page that runs them |
| 13 | [How a job moves](13-how-a-job-moves.md) | The service path and the different endings. Private worker ports are omitted on purpose |
| 14 | [Everyday paths](14-everyday-paths.md) | Practical routes for connecting, installing, creating, hosted generation, editing, finding media, and inspecting work |
| 15 | [Development changes](15-development-changes.md) | A short list of how the packaged Tester copy differs from the development build: catalog counts, tab labels, page-by-page notes, thumbnails and install limits |
| 16 | [Glossary and finding your way](16-glossary.md) | Common terms, page destinations, and what to check when a task cannot continue |

## A few useful terms

The selected agent is an *agent*; the source and the API still call the top one the *orchestrator* and an agent's owned scope its *capsule*. Master Rocko is the top agent. An *artifact* is a registered piece of content identified by `sha256:` and a hash. A component marked *qualified in the catalog* is not necessarily installed on your machine, and installation alone does not prove that a particular job will succeed. The [glossary](16-glossary.md) explains these terms in context.

## Last checked against source

On 2026-10-30 the user chose a full re-baseline. Chapters 01–14 and 16 were re-read against the development tree and rewritten to describe it; chapter 00 still describes the Tester copy's folder and identity; chapter 15 is now a short list of Tester differences. This replaces the earlier dated rows, which described the Tester read on 2026-10-26.

| Chapter | Re-baselined 2026-10-30 to the development tree |
| --- | --- |
| 01 The window | Navigation, tab labels, Page help, themes, health words, loading and error states |
| 02 Welcome and Home | Welcome steps, hardware check and Find your way around; the new Home |
| 03 Chat | Selected agent, New agent, Change model, routing notice, Message options, Canvas app previews, Context measurements |
| 04 Work | Agents, App workers, Schedules, Inbox, History and the Active page |
| 05 Create | Media picker, Speech (Models & engine, Jobs & transcription), Image & Video, YuE2, Finish, Workflows |
| 06 Media | Library tools disclosure, Player, Sources, hosted media |
| 07 Projects and the video editor | Project cards, import, media handoff, Whisper sizes, Deliverables |
| 08 Models | All eleven tabs: Connect AI, Library, Install, Load local, LM Studio, Loaded, Routes, Saved connections, Capacity, Engines, Playground |
| 09 Operations | All seven tabs, including Health, Compare, Incidents, Rules & approvals, and the self-build path |
| 10 API | Server, Routes, Clients, Documentation |
| 11 Settings | General, Appearance, the four directory pages, Accounts access, runtime updates |
| 12 Libraries | Recounted from the development `config/product`: 87 components, 13 Omni engines, 20 fleet presets, 34 speech locks |
| 13, 14, 16 | Labels and anchors brought to the development wording |
| 15 Development changes | Rewritten as a short Tester-differences list |

Headline counts in the development tree: 57 routes, 11 sections, 87 optional components (86 qualified, `tts.vits` pending), 14 shared groups, 19 inference engines, 71 capabilities and 73 route entries, 20 fleet presets, 13 Omni engines, 34 speech locks. [MANUAL-VALIDATION.md](../MANUAL-VALIDATION.md) records what each pass did and did not establish.

## Figures

Each chapter ends with shots worth taking. Existing candidates already live in [figures/](../figures/README.md). Capture new ones from a running copy only when a later writer is asked to. Prefer 1440×900, the size in `app.json`. Skip frames that show a runtime-source notice, a blocked package, or an unavailable banner unless that state is the subject of the figure.
