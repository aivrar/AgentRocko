# Agent Rocko website content audit

Recorded 2026-10-26. The audit preceded the copy and content revisions described below. Those revisions were published to the password-protected site on 2026-10-26. The manual is based on a dated source review of a Tester build and selected development changes; feature claims need verification against the intended release.

## Main page

### Hero and first impression

1. **Headline and introduction:** Explain what Rocko is, why someone would want it, and who it is for. The live site's introduction is older than the local draft.
2. **Product identity:** Explain how conversations, agent work, model connections and creative tools form a coherent desktop workspace.
3. **Primary action:** Make its destination a substantive product introduction.
4. **Evidence of the app:** Add a real app image with an honest caption when screenshots are available; until then make the copy do the explanatory work.

### 01 — The idea

5. Explain the problem Rocko solves and what bringing the tools together changes for a person.
6. Describe the intended audience without implying the app is finished for everyone.
7. Explain AI accounts, hosted APIs and local models, including their different setup, hardware, account and internet requirements.
8. Give the local-operation, retained-work and installation-review principles concrete meaning, with qualified claims where needed.
9. Make the Think, Build and Create links lead to meaningful examples.

### 02 — Inside Rocko

10. **Think:** Explain agents, conversations and Canvas with an approachable example.
11. **Build:** Explain orchestrators, workers, activity and approvals with appropriate limits.
12. **Create:** Represent speech, image/video, music/audio and workflows, with engine and availability caveats.
13. **Media and projects:** Distinguish finding and inspecting artifacts from editing a project on a video timeline.
14. **Models and connections:** Explain connecting an account or API, using a local model, installing an engine and loading a model.
15. **Review and visibility:** Explain activity, history, evidence and request review without implying every action needs approval.
16. Expand the examples into meaningful end-to-end paths, identified as illustrative until verified in the intended release.
17. Later capture actual Chat/Canvas, activity/review, creative studio, Media and video-timeline views, with honest build captions and no unavailable features presented as ready.

### 03 — How it runs

18. Explain WSL's implications for setup, disk space, updates and local models in plain language.
19. Separate current behavior from distribution plans, especially folder layout, moving a copy and installation.
20. Explain local, online and optional remote behavior without suggesting hosted providers keep all data local.
21. Verify update/rollback claims and describe their limits.
22. Explain that a listed engine is not necessarily installed, qualified, loaded or compatible with a given machine.

### 04 — Build notes

23. Replace the generic status ledger with a factual, dated development snapshot, including ongoing work and undecided details.
24. Distinguish source-level observations, tested functionality and release plans.
25. Reduce repetition of development and unreleased status.

### 05 — Download, installation and FAQ

26. When a Windows release exists, provide its verified link, version, notes, size, checksum and filename. Until then show a clear unavailable state without letting inactive downloads dominate.
27. Confirm the actual public source repository, license and publication details before presenting them as complete.
28. Recheck the proposed native Linux build against the release plan and distinguish it from a release.
29. Mark planned installation steps provisional; rewrite against the actual tested installer when available.
30. Verify supported Windows versions, virtualization, WSL, GPU guidance and disk requirements against the release.
31. Verify the checksum command, filename and source of the published hash against the release.
32. Expand the FAQ with useful, evidence-backed answers on setup, online use, models/accounts, optional downloads, hardware, portability, troubleshooting and support.

### Footer and site-wide content

33. Provide support, issue-reporting and documentation paths once public destinations are decided; do not invent contact details.
34. Review navigation labels and destinations after expanding the content.
35. Prepare appropriate title, description and future social-sharing information while retaining password protection and noindex.

## Projects page

36. Give the collection a clearer introduction explaining what connects the projects and their relationship to Rocko.
37. Review featured project descriptions and provide readable, accurate explanations for visitors.
38. Describe the configured featured set as selected; a decision to change it to dynamic ranking remains open.
39. Fill the empty descriptions for Hermes on AMD and Scoop Bucket from their public repositories or handle absent descriptions deliberately.
40. Review the display names and categories for Hermes on AMD, Psychedelia Studio and Scoop Bucket, currently shown under More.
41. Review catalog descriptions for clarity and accuracy; persist website-specific descriptions in the curation source.
42. Keep project statistics dated and establish a refresh process. The October 26 local draft contains 31 projects; the live snapshot is older.
43. Clarify that the catalog intentionally excludes the profile repository and links model files as an extra, rather than claiming every repository appears separately.
44. Recheck the Portable Linux in a Box relationship and approximate launcher size, and explain why the relationship matters.
45. Improve the projects footer's connection back to Agent Rocko.

## Constraints

Work on the website only. Do not start, rebuild, expose or alter the desktop app or interfere with workers. The user instructed on 2026-10-26 that website edits must always be published unless they say otherwise. Keep Basic Auth and noindex. Preserve the approved mascot byte-for-byte. Screenshots of the actual app come later; do not fabricate them. Do not invent release, support, license, hardware or hosting details. Projects page output is generated: change its template or curation and run the generator. Public GitHub reads are anonymous only.

## Work completed in the local draft (2026-10-26)

- Rewrote the introduction, idea, illustrative workflows and principles; added a five-part guide to connections, agents, work, media and projects (items 1–3 and 5–16).
- Reworked architecture, development status, release information, FAQ, navigation and page metadata to explain known behavior and distinguish plans from confirmed facts (items 18–35, as far as evidence permits).
- Rewrote the projects introduction, featured copy, all 31 curated descriptions, catalog wording, roots explanation and footer; categorized the three newly observed repositories. Documented a manual, dated anonymous refresh process (items 36–45).
- Added [screenshot notes](WEBSITE-SCREENSHOT-NOTES.md) for items 4 and 17. No app screenshots were taken.

Still dependent on future evidence or decisions: actual app screenshots; release-specific behavior and packaging, installer, hardware requirements, download, checksum, source location and license; final support and public documentation destinations; public-launch sharing assets and settings; and the owner's choice on featured selection. These have not been invented or represented as finished.

## Item-by-item disposition

The local copy can be completed for the current development preview, but a release claim cannot be completed until there is a release to verify. The following records the state of each original item.

| Item | Disposition |
| --- | --- |
| 1 | Addressed: descriptive hero headline, introduction, audience and document title. |
| 2 | Addressed: hero and workspace guide explain how the product areas fit together. |
| 3 | Addressed: primary action opens the expanded workspace overview. |
| 4 | Deferred: real product imagery requires a later authorized capture; see screenshot notes. |
| 5 | Addressed: overview explains bringing work into one desktop workspace. |
| 6 | Addressed: overview and FAQ identify intended users while retaining development status. |
| 7 | Addressed: connection choices and their differing requirements are explained. |
| 8 | Addressed: local operation, retained work and installation review have concrete descriptions. |
| 9 | Addressed: each link opens its corresponding illustrative workflow. |
| 10 | Addressed: chat, selected agents and Canvas are explained in the guide and example. |
| 11 | Addressed: orchestrators, team activity and conditional approvals are explained. |
| 12 | Addressed: creative areas and optional-engine limits are described. |
| 13 | Addressed: Media, projects and the video timeline have distinct descriptions. |
| 14 | Addressed: model connections, installed engines and loaded models are distinguished. |
| 15 | Addressed: activity, evidence, results and request review are explained with limits. |
| 16 | Addressed with three concise, illustrative tabbed workflows. The four longer paths were removed after the user requested less text and a neater section. |
| 17 | Deferred: actual app screenshots are explicitly for later; shot and caption guidance is saved. |
| 18 | Addressed for the current preview: WSL, storage, updates and local hardware are explained without invented requirements. |
| 19 | Addressed for the current preview: known behavior and portable-release goals are labeled separately. Final package validation remains release-dependent. |
| 20 | Addressed: loopback, hosted-provider requests and optional remote configuration are distinguished. |
| 21 | Addressed for the current preview: guardian rollback is qualified; exact release behavior remains to be tested. |
| 22 | Addressed: catalog presence is distinguished from qualification, installation, loading and compatibility. |
| 23 | Addressed: development snapshot is dated and lists work, validation and undecided release details. |
| 24 | Addressed: development examples and optional components are not presented as release guarantees. |
| 25 | Addressed: status and release copy were consolidated. |
| 26 | Pending an actual Windows release: link, version, notes, size, filename and checksum cannot be supplied yet. An honest release status is present. |
| 27 | Pending a decision and release: publication, source location and license are not established. The website no longer assumes the source will be public. |
| 28 | Addressed for the current preview: native Linux is described as a future plan, not an available build. |
| 29 | Pending the actual installer: speculative instructions have been removed; WSL setup remains explicitly provisional. |
| 30 | Pending release testing: unsupported requirement numbers have been removed and requirements are identified as unconfirmed. |
| 31 | Pending an actual release and checksum: the speculative command and filename have been removed. |
| 32 | Addressed for the current preview: FAQ covers audience, setup, internet, connections, engines, hardware, portability, troubleshooting and support. Release-specific answers need evidence. |
| 33 | Pending public destinations: the FAQ states that documentation and support channels have not been announced. |
| 34 | Addressed: Overview and Release navigation labels match their current destinations. |
| 35 | Addressed for private preview: descriptive title, description and Open Graph text are in place; public social image and launch settings await a launch decision. |
| 36 | Addressed: projects introduction explains the collection's relationship to Rocko. |
| 37 | Addressed: featured projects have shorter curated explanations and repository links. |
| 38 | Addressed for now: configured projects are labeled selected; changing the selection strategy remains an owner decision. |
| 39 | Addressed: Hermes on AMD and Scoop Bucket have descriptions sourced from public READMEs. |
| 40 | Addressed: display names and categories for all three newer repositories are curated. |
| 41 | Addressed: 31 current catalog descriptions are curated in projects.json, so regeneration retains them. |
| 42 | Addressed: dated snapshot and manual anonymous refresh procedure are documented; refresh again when needed. |
| 43 | Addressed: catalog explains the profile exclusion and model-files link. |
| 44 | Addressed: roots copy explains the source relationship and omits the unnecessary size claim. |
| 45 | Addressed: the projects footer returns to a clear description of Agent Rocko. |
