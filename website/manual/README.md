# Agent Rocko manual and writer's kit

The manual is in [book/](book/README.md). The files in this folder support its maintenance: they map the application source, catalog, controls, evidence, and review process. Since 2026-10-30 the book describes the development tree (the app is under construction and changes quickly); the packaged Tester copy is an older build, and [book/15-development-changes.md](book/15-development-changes.md) lists how it differs.

For maintenance, read [ROADMAP.md](ROADMAP.md), [WRITER-FACTS.md](WRITER-FACTS.md), and [MANUAL-VALIDATION.md](MANUAL-VALIDATION.md). For a page chapter, start from the matching file in `controls/` and the row in [UI-PAGES.md](UI-PAGES.md). Open the source function that file names when the extract does not establish behavior. The inventories in `inventory/` are extracted facts from the Tester release on 2026-10-20 and have not been regenerated for the development tree; chapter 12 recomputes the counts from the development `config/product`. Regenerate catalogs with `python tools/extract_release_inventory.py` and controls, recipes, tools, settings, teams, and the test index with `python tools/extract_writer_surface.py`. The scripts read the app files and write their extracts under this manual folder; they do not start the app.

## What the manual covers

Agent Rocko is a local Windows desktop app. `AgentRocko.exe` is the guardian. `AgentRockoRuntime.exe` hosts a WebView2 window and a Linux runtime. The window is one product with three navigation groups, 11 sections, and 57 tabs. Behind those tabs are chat and orchestration, model routing, speech, image and video, music, Comfy workflows, a media library, a video editor, operations, an API, and settings.

The manual explains every page a person can open and every library, engine, and runtime the product can install. It explains what each control does, what the page shows when it is empty, busy, failed, or missing an optional component, and which other page continues the same job.

## Which tree to read

| Tree | Use it for |
| --- | --- |
| `E:\AgentRocko\shadow_auditor\AgentRocko-Tester` | The packaged Tester copy, an older build. It is the source for chapter 00 (folder, ports, identity) and for the Tester column of chapter 15. |
| `E:\AgentRocko` | The development tree: `src/agent_rocko/ui` and `config/product` are what chapters 01-14 and 16 describe, plus docs, tests, decisions, and appendices. |
| `E:\AgentRocko\website` | The public website. One sentence in the manual is enough: it is a separate static site and it is not the desktop app. |

On 2026-10-20 the `NAVIGATION` block in `src/agent_rocko/ui/app.js` is identical in the Tester release and the main tree (SHA-256 prefix `8b1c1fa20d616d32`). On 2026-10-30 the user chose to describe the development tree, so the main tree now wins when they differ. The block no longer matches: the 57 route ids are the same, but many tab labels and every page title and description are reworded in the main tree (listed in `book/15-development-changes.md`).

## Identity of this copy

`instance.ini` in the packaged Tester folder names that copy **Agent Rocko - Tester**, port **10191**, Linux distro **linbox-Agent_Rocko_Tester**. `app.json` and `config/product/agent-rocko.json` still describe the product default: loopback port **10190**, distro id `agent-rocko`, release **0.1.0**, direct CPython **3.14.7**. `START HERE.txt` in the same folder still mentions port 10190 and `linbox-Agent_Rocko_Release`. For this copy, `instance.ini` wins. The manual should teach the product default and the per-copy override, and it should not repeat the stale line in `START HERE.txt` as this copy's port.

## Rules for the writer

- Describe the product a person uses. Cite the file you read. A mounted tab means the screen exists. It does not mean every engine on that screen is installed, loaded, or qualified to run a job.
- Optional components start uninstalled except `omni.core` and `tts.core`, which are `default_installed: true`. Opening the app does not download models.
- Catalog qualification and a successful generation are different facts. Copy the catalog status, then say what the UI does when the component is absent.
- The shadow-auditor maps under `E:\AgentRocko\shadow_auditor\01_APP_MAP.md` through `05_COMPONENTS_AND_VERIFICATION_MAP.md` are orientation from 2026-10-05. Counts have moved (49 components then, 87 in the development catalog now; 65 capabilities then, 71 now). Re-read the development source before you repeat a number or a modality list.
- Root `README.md`, harness scorecards, and dated reports in `E:\AgentRocko\docs` record the day they were written. They are not the current feature list.
- Do not start `AgentRocko.exe`, import a Linux image, install a component, or run a generation while writing. Read source, catalogs, and tests.
- Do not read `free-ai-keys.env`, `website/.env`, credential vaults, `storage\models.vhdx`, `cache\`, or WSL disks under `guardian-state\`.
- Do not publish this folder. It sits next to the website and stays private with the rest of `website/` outside `site/`.

## Layout of this kit

| Path | Contents |
| --- | --- |
| [ROADMAP.md](ROADMAP.md) | Chapter order, pass plan, and what "done" means for a chapter |
| [WRITER-FACTS.md](WRITER-FACTS.md) | Confirmed wiring: settings keys, audiogen, Omni verbs, teams, tools, video modules, labels the harvest misses |
| [FILE-TREE.md](FILE-TREE.md) | Where to look, and which trees to leave closed |
| [UI-PAGES.md](UI-PAGES.md) | All 57 routes, their renderer, and the files that implement the screen |
| [CATALOG.md](CATALOG.md) | Services, optional components, engines, packs, wheels, and in-app libraries |
| [PAGE-BRIEF.md](PAGE-BRIEF.md) | The section shape every page chapter uses |
| [TESTS.md](TESTS.md) | How to pick a main-tree test after the page behavior is already named |
| `controls/` | Harvested buttons, fields, headings, and client calls per route |
| `inventory/` | JSON extracts: components, capabilities, engines, controls, recipes, teams, settings keys, tools, tests |
| `tools/extract_release_inventory.py` | Regenerates the catalog JSON |
| `tools/extract_writer_surface.py` | Regenerates `controls/` plus recipes, tools, settings, teams, and the test index |
| `book/` | Create this when a chapter is written. One markdown file per roadmap chapter. Do not add empty stubs |
