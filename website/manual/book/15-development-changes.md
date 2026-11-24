# Development changes

> This chapter lists how the packaged Tester copy differs from the development build that chapters 01–14 and 16 describe. Both were read from source on 2026-10-30 and the app was not started. The app is under construction, so this list will go stale. It does not establish that any change has shipped or works in a running build.

Chapters 01–14 and 16 describe the development tree (`E:\AgentRocko\src\agent_rocko\ui`, `config/product`). The packaged Tester copy (`shadow_auditor/AgentRocko-Tester`) is an older build with older labels. If you are holding the Tester, use this chapter to translate; chapter 00 still describes the Tester copy's identity, ports and folder.

## What is the same

Both trees declare the same 57 section-and-tab routes and the same route ids, so every `#/section/tab` address in this book works in both. The application-service catalog (71 capabilities, 73 route entries), the four inference-team specs, the private-worker list, the product file and the published skill routes are byte-identical. The source comparison on 2026-10-30 found 50 UI files that differ, 16 UI files that exist only in the development tree, and none only in the Tester. On 2026-10-26 the same comparison found 47 and 16, so the tree kept moving.

## Catalog differences

Read from `config/product/optional-components.json`, `omni-engines.json`, `inference-fleet-presets.json` and `tts-engine-lock-status.json` in each tree. Chapter 12 has the ids.

| Catalog | Tester | Development |
| --- | --- | --- |
| Optional components | 62 | 87 (25 added, none removed) |
| Components marked `qualified` | 61 | 86 |
| Components pending qualification | 1 (`tts.vits`) | 1 (`tts.vits`) |
| Components with `default_installed` | 2 (`omni.core`, `tts.core`) | the same two |
| Shared dependency groups | 14, one pending (`system.native-build`) | the same |
| Omni engines | 12 | 13 (`yue2` added) |
| Fleet presets | 19 | 20 (`local.strata-qwen36` added) |
| Speech lock entries | 20 | 34 |
| Pack manifests, native locks, wheels | 39, 14, 33 | 63, 15, 71 |

The 25 added components are `tts.audiocpp`, the Whisper size packs (Tiny, Small, Medium, Large, Turbo), `tts.underdog`, thirteen more TTS packs, and the five YuE2 packs. Two targets changed version: `inference.vllm` (`0.28.0+agentrocko.1` to `0.31.0`) and `creative.libraries` (`2026.09.19` to `2026.10.27.1`). All are catalog states, not evidence of a successful installation on any machine.

## Tab labels and page titles

Every tab keeps its place and route. The Tester's page titles read like "Inspect this orchestrator's exact process."; the development titles read like "Plans and running work". Where a tab label changed, the chapter keeps its old heading so its anchors still work.

| Route | Tester tab label | Development tab label | Development page title |
| --- | --- | --- | --- |
| `#/welcome/start` | Start Here | Start Here | Get started |
| `#/home/overview` | Overview | Overview | Your workspace |
| `#/chat/artifacts` | Artifacts | Files & results | Files and results |
| `#/chat/evidence` | Evidence | Checks | Checks and activity |
| `#/work/orchestrators` | Orchestrators | Agents | Find an agent |
| `#/work/workers` | Workers & Review | Workers & reviews | Workers and reviews |
| `#/media/lineage` | Lineage | Sources | Where a file came from |
| `#/models/connect` | Connect | Connect AI | Connect your first AI |
| `#/models/load` | Load | Load local | Load a local model |
| `#/models/connections` | Connections | Saved connections | Saved AI connections |
| `#/operations/observe` | Observe | Health | Health and resources |
| `#/operations/evaluate` | Evaluate | Compare | Compare results |
| `#/operations/respond` | Respond | Incidents | Investigate a problem |
| `#/operations/govern` | Govern | Rules & approvals | Rules, access and app updates |

The other tabs keep their label and gain a new page title; the titles are quoted in the chapter for each page. Section wording also changed: the Chat eyebrow "SELECTED ORCHESTRATOR" is "YOUR AGENT", Work's "EXECUTION" is "JOBS AND AGENTS", "capsule" and "orchestrator" in user text mostly became "agent", and "AR" became "Agent Rocko". The Models tab rail now groups tabs as "Setup & use" and "Manage & inspect". A tab with no workspace yet shows "COMING LATER" and "Not available yet: <tab label>" (Tester: "RESERVED FOUNDATION SLOT").

## Where the Tester pages differ

Each chapter now describes the development page. The notes below are the places a Tester reader will notice first.

- **Window (01).** The development header adds a closed **Page help** disclosure that shows the tab's title and description; Escape closes it. Shared loading and error panels (`ui-states.js`) replace per-page wording, with a **Try again** button and a Technical details disclosure.
- **Welcome and Home (02).** Home is "Your workspace" with **Open Chat**, **Create something**, four destination cards, a "Pick up your work" panel and a collapsed "App status and inventory details" disclosure, in place of the Tester's four quick links and four metric cards. Welcome's three progress steps are buttons, and a "Find your way around" panel appears.
- **Chat (03).** The selector is "Selected agent" with **Find agent**; **New agent** opens a short creation form; **Change model** and a routing-notice with **Review routing** are new. The composer options sit in a closed "Message options" disclosure, and the mode menu reads **Ask before actions** (stored value `approval_guided`). A failed turn offers **Copy message to draft**. Canvas gains **Fit content** and app previews. Workspace permissions add an optional **Files allowed for deletion** box.
- **Work (04).** Workers is "App workers" with **Include stopped workers**; Schedules show a readable "Repeat"; History is "Search past conversations and work".
- **Create (05).** Fields take saved media through a Media picker (**Choose from Media**). Speech's Runtime tab is **Models & engine** and its other tab is **Jobs & transcription**. Whisper adds Turbo and Underdog sizes. Music & Audio → AI Engines adds YuE2 load controls.
- **Media and Projects (06, 07).** Library tools move inside one disclosure; the Player button is **Load preview**; Lineage is **Sources**; Deliverables are cards with thumbnails; the editor's media handoff has **Review media import**.
- **Models (08).** Load & Place is **Load local**; panel kickers are plainer; the Load and LM Studio pages add **Load when needed**, **Fit context to memory**, profile buttons and format-dependent fields; Playground says **Review request**, **Send to model** and **Retry previous request**; Engines adds **Install or update**; Connect AI's account panel is "Use your AI account" with **Update account software and model list**.
- **Operations (09).** Health, Compare and Incidents have new headings; Compare no longer shows "Promotion readiness"; the activity log adds **Errors only (this page)** and **Hide results**.
- **API (10).** Routes cards hold their details in a disclosure; Documentation puts routes, examples and integrity in disclosures; "AR client token" is "Agent Rocko client token".
- **Settings (11).** Panels read QUICK LINKS and SAVED DEFAULTS (hidden when empty); the chip "Live authority" is "Loaded"; the motion button "Restrained" is "Standard"; Accounts add per-account agent access, destinations and app registration.

## Media thumbnails

The development Media library cards and Projects → Deliverables cards try to draw small preview tiles in place of the type icon (`media-thumbnails.js`). The rules are conservative: images (PNG, JPEG, WebP, GIF, AVIF) up to 16 MiB and videos (MP4, WebM, Ogg) up to 64 MiB only; one decoder at a time; only tiles on or near the screen; images over 20 million pixels are refused; each decode has a 5-second deadline; about 96 MiB of source media for each visit; and a small cache. Deliverables previews only image and video outputs. Hiding the window or leaving the page cancels pending work. If a preview fails or a file is too large, the type icon stays. The tile is decoration only.

## Longer native installs

The Install review (`native-install-limits.js`) sets the time limit for a native install from the preparation the review reports. For a source build the maximum is two hours, or three for the BeeLlama build; a prepared asset, a wheel install or a release-component install allows 30 minutes; any other install keeps 895 seconds. A pack install review is capped at 1,795 seconds. At two hours the review warns that large CUDA builds can take hours on smaller PCs and that progress and Cancel are in Settings → System → Runtime updates. The Tester does not have these longer limits.

## Sources and limits

- Both trees' `src/agent_rocko/ui/app.js` navigation blocks; `tools/audit_manual.py` compares the route sets and the UI files.
- Both trees' `config/product/optional-components.json`, `omni-engines.json`, `inference-fleet-presets.json`, `tts-engine-lock-status.json`, and (compared byte for byte) `application-services.json`, `inference-team-specs.json`, `private-workers.json`, `published-skill-routes.json`, `agent-rocko.json`.
- The development UI files named in each chapter's Source read.
- Not read in detail: `app.css`, most of `tts-client.js` and `omni-client.js`, `work-view-model.js`, `orchestration-run-panel.js`, and logic-only changes that alter no visible text.

These observations were made from files that workers may continue to edit. Recheck the intended release's source and package before taking screenshots.
