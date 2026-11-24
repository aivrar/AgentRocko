# Manual validation record

## Source and structure checks, 2026-10-26

- The packaged Tester source is the baseline for chapters 00–14. The main development tree is different; chapter 15 records selected observed changes, not a complete migration of the book to that tree.
- `python tools/audit_manual.py` reads only the two source trees and the manual. It checks route coverage, required page-section headings, local Markdown links, and selected source and catalog differences. At this checkpoint it found 57 Tester routes, 57 documented routes, 57 development routes, and 134 checked links with no reported errors. A matching route or heading does not prove that the content under it is correct or complete.
- `python tools/compare_control_labels.py` compares harvested literals with route text. Its output is a review queue, not a count of missing controls: it cannot follow shared descriptions, distinguish accessible names from visible labels, or assign some harvested helper panels to their actual page. Compare each candidate with its renderer before changing the book.
- The source review expanded Omni worker and adapter controls, model load settings, browser tools, beat analysis, speech controls, and video editor inspectors, production, subtitle placement, render settings, and status. It corrected known inconsistent descriptions. The development appendix also records the inspected Canvas app preview and conversation-context changes. The editorial pass added navigation, a glossary, and walkthroughs for optional installs, workflows, media organization, and operation inspection. It removed several writer-facing instructions and checked table-column consistency, inline backticks, code fences, and common UTF-8 corruption. Those mechanical checks found no warnings. It was not an exhaustive re-read of every function in the 47 UI files that differ between the two source trees.
- Existing Home, Welcome, Chat, and video Add-menu candidates were visually inspected, and all six PNG files passed an image integrity read. The old Welcome image has six cards and does not represent the later Tester Welcome. No new screenshots were made.

## Development-tree refresh, 2026-10-30

Chapter 15 was re-read against the current development tree. The optional-component catalog is now 87 entries (chapter 15 had 82, with 19 of the 20 additions pending), and every one of the 25 additions is marked qualified. The Omni engine list is 13, the fleet presets 20, and the speech lock list 34. The UI comparison is 50 changed and 16 added files (it was 47 and 16 on 2026-10-26). Chapter 15 now records these figures, the development Home and Welcome, the Chat routing notice, Media thumbnails, native-install time limits, the shared error states, and the YuE2 music controls. Chapters 00–14 were not changed by this refresh.

## Label-queue pass, 2026-10-30

Every label in the `compare_control_labels.py` queue was looked up in the whole book, not only in its own chapter. Most flagged names were already documented on the page that owns them (for example Chat → Manage's list came from the Process, Team and Govern builders). The real gaps were written from the Tester source:

- Operations → Govern: the six-step self-build path (assess, propose, approve and prepare, inspect and qualify, review, readiness and handoff) and the Apply changes panel, with fields, limits and messages (chapter 09).
- Models → Load: a field reference covering core fields, model source, vision projector, roles, resources and GPU placement, and every llama.cpp, vLLM, SGLang, tqLLM, Magnitude, Strata, ExLlamaV3, NInfer and HyperQwen control (chapter 08).
- Create: the shared Omni worker, placement, LoRA and asset fields, the MiniMax GPU selection fields, and several exact labels in Speech, Soundtrack Composer, Project Transcription and Comfy templates (chapter 05).
- Chat → Canvas: a field reference for Search & news and every Browser tools group (chapter 03). Chat → Process: the Repeat interval (seconds) label.
- Projects → Video: a table of the editor's accessible names (chapter 07). Media: the Storage category menu (chapter 06). Models → Connect: the Cloudflare account ID field, which the form's own type menu cannot reach (chapter 08). Region names for assistive technology (chapter 01).

After the pass, the queue holds seven entries on Models → Connections (`context_tokens`, `credential_ref`, `provider_id`, `route_ref`, `timeout_seconds`, `usage_policy`, `windows_python`). They are request keys used in validation code, not labels on the page, so they are intentionally absent from the book. This pass compared names and limits against the renderer text. It did not run the app, so it does not show that a conditional field appears in the order or state the source implies.

## Chat chapter line-by-line pass, 2026-10-30

Chapter 03 was read line by line against the Tester UI source (`app.js`, `conversation-client.js`, `setup-chat-bridge.js`, `chat-artifact-actions.js`, `chat-canvas.js`, `canvas-workspace.js`, `canvas-browser-tools.js`, `orchestration-workflow-panel.js`, `workflow-recovery-controls.js`, `skill-candidate-panel.js`, `capsule-memory-panel.js`, `workspace-task-permissions.js`, `orchestrator-workspaces.js`, `governance-workspaces.js`). Quoted strings were extracted and searched in the source, and numeric limits were compared one by one. Corrections made:

- Add-setup-request button: disabled when the combined text would pass 49,152 bytes (the check includes the blank line).
- Artifact chips: the label is "Open in Media · " plus the first eight hash characters; the id counts only when not glued to letters, digits or underscore; workflow results read "View workflow result · ".
- Process task list: prompts over 160 characters are cut to 159 plus an ellipsis.
- Memory notes: title limit is 256 bytes, content 16 KiB (bytes, not characters).
- Process secondary reads: failure notice text and the Retry runs / Retry canvas links buttons.
- Manage: the terminal-transition danger style applies only when the form is drawn with a terminal state selected; policy hash is lowercased before the hex check; placeholders and help for Scope ID, Expires at and Active grant; identifier rule; grant card fields; routing blocker and fallback text.

Not established: the text was compared with source, not with a running window, so the order of conditional fields and the live look of each state are unconfirmed. Process defaults for Write/Test attempts, timeout and Candidate limit were read earlier in the session and not re-derived in this final pass.

## Models chapter line-by-line pass, 2026-10-30

Chapter 08 was read against `first-connection.js`, `setup-options.js`, `model-workspaces.js`, `lm-studio-workspace.js`, `endpoint-settings.js`, `app.js` (Install) and `config/product/inference-team-specs.json` in the Tester copy. Quoted strings, numeric limits and defaults were searched in the source. The four team specifications match the catalog exactly. Corrections made:

- Connect: the API key limit is 16 KiB counted in bytes with no null characters (with its error text); Save API key is not disabled by the "enter a new key" state the way Find available models is.
- Library: Save as accepts at most 255 characters.
- Connections: per-role CLI context (512 to 2,097,152), concurrency (1 to 64) and the starting values for a newly chosen CLI.

The Load field reference was checked earlier in the day for names and limits. The Load opening tables in this pass were spot-checked (SGLang chunked prefill and watchdog, vLLM media limits, DFlash tokens), not re-derived line by line. Install button states and gates were read against the book's text, not re-traced through every branch of `renderComponentManagement`. As with Chat, nothing was run, so field order and conditional display are unconfirmed.

## Settings and API chapter line-by-line pass, 2026-10-30

Chapters 10 and 11 were read against `settings-workspaces.js`, `app.js` (General, Appearance, the API pages), `server-access-panel.js`, `runtime-update-panel.js` and `connector-accounts.js` in the Tester copy. Every quoted string was found in the source (the few that did not match were templates with placeholders), and the limits, defaults and button gates were compared by hand.

- Settings: the four directory pages share a frame the book had not described (header chips, link panel, durable-definitions inventory, capability and component catalogs with their 48 and 64 row bounds and collapsed disclosures). Added, with the filter words for Intelligence and Creation. System now documents the six-figure truth panel, Telemetry storage, Harness storage, CLI updates (including the 3 second refresh, up to 150 reads) and requirements. Advanced now documents the contracts panel. General gained the scope panel's kicker and line.
- API: Server refresh does not replace unsaved drafts (the book said it could); added the gateway and port lines, Windows forwarding text, CLI route field labels and status line. Routes, Clients and Documentation each have a header with a Refresh button. Clients lists the scopes in the two fixed presets and the limit defaults. Documentation filters match different fields for routes and examples, and the facts label is "OpenAPI".

Not established: the app was not run, so the order and visibility of panels, and what the service actually returns (Python version, storage figures, CLI rows), are unconfirmed. The scope lists in the presets come from the renderer and are limited to what a running service advertises.

## Work and Operations chapter line-by-line pass, 2026-10-30

Chapters 04 and 09 were read against `app.js` (Active, Orchestrators, Inbox, Overview, Observe, Investigate), `work-operations-workspaces.js` (Workers, Schedules, History, Evaluate, Training, Respond, Govern), `execution-history-panel.js`, `workspace-checkpoints.js` and `debug-report.js`. Quoted strings were searched in the source; the unmatched ones were messages built from a template (counts, "entry/entries", "Review <decision>"). Numeric limits were checked by hand.

- Work, Active: added the operation summary cards (fields, Open details, the 100-job rule), the Read details list, the page size of 25 and the 128-page back stack, and the whole cancel and detail panel (lifecycle, jobs, events, outcome lines). Clarified that only moving to another page clears the selected operation.
- Work, Inbox: the book said an artifact reference opens that artifact. The card shows only a count of references, with no link. Corrected, and added the card fields, state colors and the 2,048-character payload preview.
- Work, Orchestrators, Workers, Schedules, History: added kickers, header facts, row limits (99 workers, 100 schedules), ordering, card fields, and the recall panel text.
- Operations, Investigate: the page has Copy and Download debug report buttons (described in chapter 03) that the chapter omitted; added them with their scope, plus the exact Read details labels and the event and request id patterns.
- Operations, Govern and Overview: the real order of Govern is header, checkpoints, collapsed Capabilities, then the workbench; added its kicker and line. Overview gained the kickers and line of its second panel.

Observe, Evaluate, Training and Respond were compared and found accurate. The Govern checkpoint, experiment, run and review limits (64 paths, 512 files, 20 and 25 per page, 512 KiB, 256 MiB, 16 processes, 30 seconds, 128 runs) match the source. As in the earlier passes, nothing was run.

## Create chapter line-by-line pass, 2026-10-30

Chapter 05 was read against `app.js` (`renderCreateStudio`), `creative-workspaces.js` (Speech, Omni renderer, Soundtrack Composer, Beat Analysis, Project Transcription, Workflows), `finish-workspace.js` and the Tester `config/product` catalogs. Quoted strings and numeric limits were checked. Strings the checker could not match were template-built messages. Nothing was run.

- Studio: added the metric sub-lines and the Product state values, the six outcome cards (kicker, description, footnote, **Open workspace**), and the destination of each.
- Image & Video and Music & Audio (shared Omni renderer): replaced the one-line result description with the real inspector (REQUEST & STATUS, Technical details, check chips, saved audio candidates, Audio created / Output saved, status lines). Noted that local tab changes remount the page.
- Soundtrack Composer, Beat Analysis, Project Transcription: added chips, subtitles, panel headings, starting values, step sizes, prefilled artifact, and inspector and notice text.
- Specialist Text: added the engine count chip, loading text and the Omni-unavailable readiness panel, and the other button labels.
- Audio Edit & Finish: added starting values by mode, thread and timeout defaults, EQ heading, and loudness, limiter and low-pass ranges.
- Workflows: added the page header, Saved workflows panel and the RESULTS inspector texts.

Speech numeric limits and the Finish limits matched the source. Field order inside conditionally shown groups was not confirmed without running the app.

## Projects and Media chapter line-by-line pass, 2026-10-30

Chapters 07 and 06 were read against `project-workspaces.js`, `vme-layers.js`, `vme-beat-tools.js`, `vme-curve-editor.js`, `vme-motion-presets.js`, `vme-json-studio.js`, `app.js` (`renderMediaLibrary`, `renderMediaPlayer`, `renderMediaLineage`), `hosted-media-panel.js` and `hosted_media_contracts.py`. The quoted strings that did not match the source were all template-built messages. The numeric limits checked (snap tolerance, minimum clip length, timeline zoom 1 to 8, bin page size 120, beat tool bounds, motion and text-animation durations, JSON draft limits, Media page size, export limits, curation limits) match. Nothing was run.

- Projects, All Projects: added the card heading and chip rules, the Details disclosure, the delete confirmation label and help text, and the selection reset.
- Projects, Video Editor: added the loading and error states, the editor header (counts, Project details, All projects, Refresh, Focus editor, Detach editor with its pop-up size and blocked message), the banners (delayed live updates, imported clips needing media, rendering unavailable, selected-media handoff), the preview help disclosure and the stale-render notice, the layer settings panel field table, the media bin paging (120 per page) and Custom order buttons, the zoom range, and a new section for the six lower-inspector tabs (Selection fields, Command, Import, Production builder limits, JSON Studio, Render) and the PROJECT facts panel. Deliverables matched the source.
- Media, Library: the chapter did not mention the Hosted image & video panel at all. It is mounted on the page and generates through saved OpenAI or xAI API keys with provider charges. Added its fields, models, modes, settings, limits, job cards and cancel and remove behavior. Also added the header and Library details, the column order, the card contents, the item inspector texts, the Organization and Batch organize fields and limits, export options, and cleanup defaults (older than 30 days, no size target).
- Media, Player and Lineage: added headers and kickers, the details panel, the download label and file name, toolbar zoom step (1.25) and rotate, frame step limits, waveform and text-preview messages, the Lineage limitation notice, facts panel, and input bindings with paging (20 per page).

Hosted media model lists and settings come from the service, so they follow the Tester source read on 2026-10-26 and can change. Conditional field order inside the editor panels was not confirmed without running the app.

## Consistency sweep, 2026-10-30

Chapters 00, 01, 02, 12, 13, 14 and 16 were checked after the page chapters stopped changing. Quoted strings in 00, 02, 13, 14 and 16 matched the source or were template-built. The strings quoted in 01 live in `index.html` and `app.js` and also match. Nothing was run.

Rechecked and unchanged: the Tester product facts in chapter 00 (window 1440×900, product port 10190, release 0.1.0, CPython 3.14.7, loopback only, `omni.core` and `tts.core` as the only default-installed components), and the headline counts in chapter 12 (62 components, 61 qualified with `tts.vits` pending, 14 shared groups with `system.native-build` pending, 19 inference engines, 21 `tts.*` components, 12 Omni engines, 19 fleet presets, 71 capabilities with 73 route entries, 20 speech locks, three navigation groups, 57 routes). Every button name used in the walkthroughs in chapter 14 exists in the page chapters.

Changed:
- Chapter 01 said the address is only `#/<section>/<tab>`. The video editor's Detach editor opens a window at `?vme_project=<name or current>#/projects/video`, and the editor reads it. Added that exception, and described the editor's Focus editor mode (hides sidebar, page heading and tab rail; the top bar stays). Chapter 07 now points at the exception.
- The Hosted image & video panel, found missing from the Media chapter, is now also in chapter 12 (family table), chapter 13 (hosted providers and the results table), chapter 14 (a new walkthrough, with the provider-name requirement for the saved key) and the glossary.

Not established: whether a key saved through Models → Connections under the provider name `openai` or `xai` is accepted by the hosted panel end to end. The panel's own message and its key filter say so, but no key was saved.

## Chapter 15 check against the page chapters, 2026-10-30

Chapter 15 was rechecked against the current development tree (`src/agent_rocko/ui` and `config/product` in the main tree) and against the page chapters as expanded in this pass. Nothing was run.

Confirmed unchanged: 50 shared UI files differ and 16 are main-only; the catalog figures (87 components with 86 qualified, 14 shared groups, 13 Omni engines, 20 fleet presets, 34 speech locks, 25 added components, `application-services.json` identical at 71 capabilities); the native-install time limits (7,200 s, 10,800 s for BeeLlama, 1,800 s, 895 s, default 300 s except ninfer, pack review 1,795 s); the thumbnail limits (16 MiB images, 64 MiB videos, 20 million pixels, 5 s deadline, 96 MiB per visit); the Canvas app preview limits (32 files, 2 MiB each, 8 MiB total); the agent finder threshold (more than ten); and the Page help, Choose from Media, Change model and Load when needed labels.

Corrected: chapter 15 said Open by ID appears on Chat -> Manage on the development build. Tester already has it in the agent selector bar (chapter 03), so the chapter now says "also".

Added: a "Media and Projects wording and layout" section covering development changes to the pages that chapters 06 and 07 now describe in detail (a Library tools disclosure holding the hosted panel, Files and Select wording, Player and Lineage plain-language texts, regrouped Deliverables with Technical reports, the Review media import handoff, the TIMELINE EDIT kicker, the retained retry key), and short notes on Settings panel names, Work -> Workers, Schedule "Repeat", API documentation cards, and the DeepSeek reasoning menu and key matching in Connections.

Not covered: the development tree has larger diffs in model-workspaces.js, conversation-client.js, connector-accounts.js, lm-studio-workspace.js, orchestrator-workspaces.js, setup-options.js and creative-workspaces.js than chapter 15 describes. The chapter calls itself a set of landmarks, and these remain unread in detail.

## Chapter 15 file-by-file diff pass, 2026-10-30

The seven development-tree UI files that chapter 15 had not described in detail were diffed against the Tester copies (carriage returns stripped) and their user-visible strings read: `conversation-client.js`, `model-workspaces.js`, `connector-accounts.js`, `lm-studio-workspace.js`, `orchestrator-workspaces.js`, `setup-options.js` and `creative-workspaces.js`. Nothing was run.

Added to chapter 15: "Models: Load local, Playground and LM Studio" (renamed page and kickers, library cards, engines, CPU cores, load form, the `local.strata-qwen36` options, Playground wording, LM Studio fields); "Connect AI, Settings accounts and Chat approvals" (the AI-account panel and its update button, account access policy and sign-in states, expired-approval messages); and "Agent pages and Create wording" (Agent, Files, checks and settings pages, Speech, and image and specialist tools). Every quoted development string was found in the development source with `quotes_dev.py`; the unmatched ones are the Tester strings the text names as replaced and the count line built from a template.

Not covered: only user-visible strings were read. Logic-only changes (request keys, polling, focus handling), and the development files that the request did not list (for example `canvas-workspace.js`, `governance-workspaces.js`, `tts-client.js`, `app.js` beyond the Media sections already covered, and `app.css`) were not read line by line. The development tree keeps moving, so chapter 15 is a dated snapshot.

## Text polish pass, 2026-10-30

Checked across chapters 00 to 16 and the book index: trailing spaces, doubled words and spaces, runs of blank lines, heading levels, and table column counts (all clean, no change needed except one heading level). A scan for working-note language and for internal jargon in prose followed. Most hits for "exact", "durable", "bounded", "truth" and "authority" are the Tester's own labels (for example "Retry exact read", "Explore exact routes"), so they were kept.

Changed: two sentences that described how the text was written, not the app (Operations log correlation, Media lineage "honest empty state"); the opening notes of chapters 01, 02 and 14 now follow the same form as the other chapters; chapter 00 no longer calls the navigation snapshot a "draft"; the Settings section "What the four directory pages share" is now a second-level heading; the maintenance `ROADMAP.md` example file name is corrected and its file list and status now include chapters 14 to 16.

Left as is on purpose: source identifiers in reader text (about 400 across chapters 01 to 11) and the "Figures worth capturing" lists, which keep the detail and the traceability to source; no live tests or screenshots, as requested. The audit reports 57 of 57 routes, 138 links and 0 errors, and the edited files are LF with no BOM or mojibake.

## Chat wording follow-up, 2026-10-30

In `03-chat.md` the Selected orchestrator, Stop response, Message box, Send, Allow isolated builds and Maximum candidates rows, the phase-label sentence, the Markdown sentence and the 48 KiB prompt limit sentence now lead with plain wording and keep the source name in parentheses only where it explains a condition (`selectedCapsuleId`, `stopAllowed`, `sendAllowed`, `MAX_PROMPT_BYTES`, `mountConversationHandle`, `conversationPhaseLabel`). No fact, limit or label changed. The remaining client-call names in control tables across chapters 04 to 11 (for example `teamPlan`, `cancelOperation`) were left, because the roadmap's definition of done ties every control to the function or client method that was opened.

## Remaining development-file diffs, 2026-10-30

Read the user-visible strings in the development-tree changes to `canvas-workspace.js`, `governance-workspaces.js`, `governance-client.js`, `tts-client.js`, `app.js` (navigation block, Home/Overview, Work, Operations, Models, Chat composer; Media and Projects were covered earlier), `work-operations-workspaces.js`, `finish-workspace.js`, `endpoint-settings.js`, `first-connection.js`, `workspace-task-permissions.js`, `orchestration-workflow-panel.js`, `saved-chat-activity.js`, `comfy-client.js`, `comfy-placement.js` and `components-client.js`. Nothing was run.

Main finding: the development `NAVIGATION` block has the same 57 route ids but 12 renamed tab labels (Files & results, Checks, Agents, Workers & reviews, Sources, Connect AI, Load local, Saved connections, Health, Compare, Incidents, Rules & approvals) and a reworded title and description for every route. Chapter 15 now has a table of all 57, a section on the Chat composer (Message options, Ask before actions, Copy message to draft), Work, Canvas, Governance and Operations wording, and notes on the first-connection screen, workspace deletion permission, Comfy placement names and the BeeLlama package check. `README.md` in this folder no longer says the navigation block is identical.

Not read in detail: `app.css` (1,030 changed lines, styling only), `tts-client.js` response validation beyond the model-part placement and transcription recovery fields, the other small files (`omni-client.js`, `vme-client.js`, `vme-live-player.js`, `work-view-model.js`, `orchestration-run-panel.js`, `index.html`), and logic-only changes everywhere. The audit still reports 57 of 57 routes, 138 links and 0 errors.

## Full re-baseline to the development tree, 2026-10-30

The user chose a full re-baseline ("this app is currently under construction and things can change instantly, just do the best you can"). Chapters 01-14 and 16 were re-read against `src/agent_rocko/ui` and `config/product` in `E:\AgentRocko` and rewritten to describe the development build. For each chapter: a script listed quoted strings and bold control names in the chapter that no longer appear in the development `ui/*.js`; each hit was checked against the source and the chapter corrected or the hit set aside as a false positive (placeholder templates, "N item(s)" counts, dynamic headings, HTML-only text). Chapter 15 was rewritten as a short list of Tester differences. Chapter 00 still describes the Tester copy's folder and identity. `tools/audit_manual.py` now compares against the development tree.

Changes that matter to a reader: tab renames (Connect AI, Load local, Saved connections, Sources, Files & results, Checks, Agents, Workers & reviews, Health, Compare, Incidents, Rules & approvals); "capsule" and "orchestrator" in user text became "agent"; shared loading and error panels with **Try again**; Page help in the header; the Chat "Message options" disclosure and **Ask before actions**; Media picker fields; Speech tabs **Models & engine** and **Jobs & transcription**; YuE2; the Training button now opens Install training software; Settings panels and Accounts access; the catalog recounted from the development files (87 components, 13 Omni engines, 20 fleet presets, 34 speech locks, 63 pack manifests, 15 native locks, 71 wheels).

Audit result after the pass: 57 of 57 routes in the navigation, the book and the controls extracts; 140 links; 0 errors; 50 UI files differ from the Tester, 16 exist only in the development tree, none only in the Tester.

Not established: nothing was run and there are no screenshots, so every claim is a source reading. Not read in detail: `app.css`, most of `tts-client.js` and `omni-client.js`, `work-view-model.js`, `orchestration-run-panel.js`, and logic-only changes that alter no visible text. The `inventory/*.json` extracts and `CATALOG.md` remain the Tester snapshot of 2026-10-20 (chapter 12 says so). The tree keeps changing, so any label here can already be out of date.

## Plain-language layer, 2026-10-30

At the user's request (no rewrites; make new text easier), text was added and none was changed. Each of the 57 page briefs and chapters 01-11 now open with a boxed "In plain words" note (what the page is for, what to use it for, where to go next), written from the page's own "What this page is for" text. A new `book/start-here.md` has a first-ten-minutes path, an "I want to..." table, a short word list and a common-problems table, all drawn from chapters 02, 08, 09 and 14. `book/README.md` points to it. Audit afterwards: 57 of 57 routes, 147 links, 0 errors; no encoding problems. The plain notes are summaries written from the chapters and were not run against a live build.

## Validation when a suitable build is available

Use a separate, explicitly suitable copy with safe sample data and the owner's agreement on timing. Do not start, stop, change settings on, install into, or submit jobs to a copy used by the active app workers. Record build identity and component state first. When the intended release is selected, compare its source and catalog against the version named in the book.

| Path | Checks to record | Effects that require a suitable isolated copy |
| --- | --- | --- |
| Window and Welcome | Navigation, labels, lazy-load and error copy, selected tab, sidebar and settings | Changing preferences or restarting |
| First connection and Chat | Form gates, restart/load instructions, composer, status, approval and recovery copy | Saving credentials or a route; sending a request; approving or stopping work |
| Create and Media | Component readiness, check/run gates, operation status, import, Player and Lineage | Installing or loading an engine; generating or importing sample media |
| Projects | Project creation, bin and timeline, preflight invalidation, render status and Deliverables | Creating or changing a project; rendering sample output |
| Models and Operations | Install review, load and capacity checks, status and read-only inventory | Confirming install, load, unload, cancel, or any governance effect |
| API and Settings | Route documentation, empty and error states, availability of controls | Issuing tokens, changing network exposure, accounts, runtime or settings |

For each result, record the build, date, route, inputs, whether an effect was submitted, observed outcome, and the manual passage checked. A disabled control or a submitted request is not evidence of a completed job. Capture figures under [FIGURE-PLAN.md](FIGURE-PLAN.md) only when requested and safe. Do not put credentials, user data, or private paths in the manual or figure record.

## Remaining editorial work

- Recheck the full control-label queue and engine-specific fields against the intended build, especially shared Omni controls, model load variants, and video inspectors. The present descriptions are a substantial draft, not a certification that every conditional field is covered.
- Reconcile the complete development-tree changes and current catalog with a selected release before changing the book's baseline. The app is still being edited, so an undated merge of the two versions would create a misleading manual.
- Revisit the page descriptions and cross-references when the intended release settles; some conditional and engine-specific controls may have changed since the Tester source review.
- Perform the isolated workflow checks above and the figure capture and visual review when authorized. Record any observed differences and correct the affected chapters before calling the manual release-ready.
