# Role and Skill Packs

Proven live on 2026-12-26 (`eab54c85`, `d2020df5`, `ae35039d`; Linux CI run `51905608576` — 19/19 green).

Turn saved agent work into reusable `SKILL.md` candidates and share sanitized **Role Packs** or **Skill Packs** with other Agent Rocko installations — either on GitHub or as offline `.rocko-role.zip` archives.

## 1. Identity stays local; craft travels clean

When you distill or export a role:

- **What stays local (never exported):** birth stories, personal identity notes, raw chat transcripts, local drive or WSL paths (`E:\`, `C:\`, `/mnt/...`, `/home/...`, `/Users/...`, `/var/lib/agent-rocko`), email addresses, private repository URLs/slugs, personal model routes, and AI contributor trailers.
- **Blocking secret scan:** Every preview, ZIP export, and GitHub publish runs a secret scan (GitHub tokens, API keys, private key blocks, and unvaulted secrets). Any match blocks the action without echoing the secret.
- **Two pack kinds:**
  - **Skill Pack (`skill_pack`, `topic:agent-rocko-skill`):** Craft-only (`rocko-role.json`, `skills/*.md`, `lessons.jsonl`). Best when another user wants a freshly born Rocko of their own equipped with battle-tested workflows.
  - **Role Pack (`role_pack`, `topic:agent-rocko-role`):** Everything in a Skill Pack plus a sanitized `role_template` (`capsule_kind`, sanitized objective, recommended capabilities, delegation bounds, optional model tier hint), optional `knowledge.jsonl`, `README.md`, and MIT `LICENSE`.

## 2. Distill skills from history (UI and mediated tools)

Works on **any** readable role — including active working roles that haven't auto-triggered skill creation yet.

### In the desktop UI

1. Open **Work → Role Packs** (`#/work/role_packs`), or jump straight from a role's settings via **Chat → Manage → Distill Skills & Role Pack**.
2. Pick a role from the **Role** dropdown to inspect its seasoning counts (`Mined patterns`, `Curated lessons`, `Knowledge records`, `Existing skills`, `New lessons`, `New skills`, and milestone `Update ready` indicator).
3. Click **Distill Skills from History** to generate sanitized skill drafts with per-draft redaction counts and requested tools.
4. Review any draft and click **Stage to Skill Inbox**. Staging runs the mandatory **Value Check** (`skill_promotion.promote_from_source`) and places the skill inert in that role's Skill Inbox until you approve and activate it.

### Via mediated tools (`history.read` & `orchestrators.manage`)

Read actions (no approval card required):

| Action | Route / Tool | Required fields |
| --- | --- | --- |
| List readable roles & installed packs | `GET /api/ui/v1/history?action=role_packs_list` | `action` |
| Read seasoning & milestone readiness | `GET /api/ui/v1/history?action=role_packs_seasoning&capsule_id=<id>` | `action`, `capsule_id` |
| Distill skill drafts (preview) | `GET /api/ui/v1/history?action=distill_skills_preview&capsule_id=<id>` | `action`, `capsule_id` (optional `window_limit`, `min_support`, `after_name`, `limit`) |
| Search public GitHub packs | `GET /api/ui/v1/history?action=role_packs_search_github&query=<q>&pack_kind=role_pack` | `action` (optional `query`, `pack_kind`) |

Management actions on `POST /api/ui/v1/orchestrators/actions` (`orchestrators.manage`):

- **Preview / Pre-Flight (read-only plan):** `role_packs_export_preview`, `role_packs_preflight`, `role_packs_publish_preview`
- **Effectful (requires the person or an exact Approval Card):** `distill_skills_stage`, `role_packs_export_zip`, `role_packs_install`, `role_packs_publish`, `role_packs_remove`, `role_packs_configure_milestone`

Note: Interactive Role Packs previews read the already-indexed execution archive directly (`~46–213 ms` observed live on a `955 MiB` event store) rather than running blocking FTS backfills. Run `history.read` with `{"action": "refresh_execution"}` first if you want freshly finished execution records indexed immediately.

## 3. Share with others (anyone can publish)

### Option A — Publish to GitHub (auto-discoverable)

1. Connect your GitHub account under **Settings → Accounts**.
2. Open **Work → Role Packs → Publish to GitHub**.
3. Pick **Role Pack** or **Skill Pack**, set a `Pack ID`, `Version` (e.g. `1.0.0`), `Repository name`, and `Visibility` (`Private` to test first, or `Public` to share).
4. Click **Preview & Secret Scan**, inspect every file and redaction, then click **Publish to GitHub**.
5. Agent Rocko creates/updates the repository with the exact commit tree, tags `v<version>`, and sets `topic:agent-rocko-role` or `topic:agent-rocko-skill` so other users can discover it directly inside **Discover & Import → Search GitHub**.

### Option B — Offline `.rocko-role.zip` (no GitHub account needed)

1. Under **Work → Role Packs → My Roles & Distiller → Export a pack ZIP**, fill in Pack kind, Pack ID, and Version.
2. Click **Preview ZIP export**, inspect the manifest and diff, then click **Export `.rocko-role.zip`**.
3. Share the `.rocko-role.zip` file anywhere. Recipients import it via **Discover & Import → Source: Local ZIP → Pre-Flight Preview → Install**.

## 4. Safe installation and non-destructive upgrades (`v1.0.0 → v1.1.0`)

1. Open **Work → Role Packs → Discover & Import**, pick a GitHub search result, paste a GitHub repository URL, or enter a local `.rocko-role.zip` path.
2. Click **Pre-Flight Preview**. Agent Rocko pins the exact GitHub commit SHA (or validates the ZIP for traversal, symlink, size, duplicate, and secret safety) and displays every skill, lesson, knowledge record, and capability hint before writing anything.
3. Choose what to import (`Save role template to Agent Profiles`, `Import lessons and knowledge`, `Stage skills to Skill Inbox`) and click **Install** (or **Merge Update** on a newer version).
4. Upgrading a pack adds new items, updates untouched upstream items, and **preserves any local edits and private memories** without deleting them. Removing a pack from the catalog leaves your local copies untouched.

## 5. Official Curated MIT Skill Packs (`7` Packs · `80` Deep Skills)

Install any of the six domain `v2.0.0` Skill Packs straight from **Work → Role Packs → Discover & Import → Search GitHub (Skill Packs)** (`topic:agent-rocko-skill`) or download the offline `.rocko-role.zip` from each release (`74` domain skills, `140` curated lessons, `~373 KB` total — enabled by the `32 KB` skill procedure cap in `1c6ff28b`), and import the standalone **Operational Efficiency Skills** (`v0.1.0`, `6` source-contract-grounded operational skills) directly through `AgentSkillPackageAuthority` / **Work → Skills**:

| Skill Pack | Version | Contents | Links |
| --- | --- | --- | --- |
| **Rocko Operational Efficiency Skills** | `v0.1.1` | `6` battle-tested Agent Rocko `v0.1.70+` operational skills (`skills/<skill-id>/SKILL.md` + `catalog.json`): `rocko-high-concurrency-orchestration`, `rocko-quota-and-model-routing`, `rocko-zero-bloat-app-authoring`, `rocko-gpu-vram-lease-hygiene`, `rocko-portable-storage-and-recovery`, and `rocko-role-strengthening-and-qa` (`24/24` tests, `6/6` live `AgentSkillPackageAuthority.import_package` + `evaluate_skill_value` verified) | [Repo](https://github.com/aivrar/rocko-ops-efficiency-skills) · [Wiki](https://github.com/aivrar/rocko-ops-efficiency-skills/wiki) · [Release](https://github.com/aivrar/rocko-ops-efficiency-skills/releases/latest) |
| **Rocko GameDev Skills** | `v2.0.0` | `24` deep production skills (`~120 KB`: photoreal Three.js/WebGPU lighting/GI/CSM/GTAO/AgX/HDR bloom/GLSL & TSL shaders/materials/water/procedural worlds & VFX, every art style — cel/anime, painterly/comic, retro PS1/N64/pixel/voxel, low-poly/isometric/clay, cameras & visual QA, strict WebGL/WebGPU speed/KTX2/Meshopt/Draco/zero-alloc profiling, plus Phaser 2D, Godot, Unreal, Unity, PlayCanvas, Gelatin 3D, combat feel, procedural worlds/saves, adaptive audio & rollback netcode) + `40` lessons | [Repo](https://github.com/aivrar/rocko-gamedev-skills) · [Wiki](https://github.com/aivrar/rocko-gamedev-skills/wiki) · [Release](https://github.com/aivrar/rocko-gamedev-skills/releases/latest) |
| **Rocko 3D Blender Skills** | `v2.0.0` | `12` deep production skills (`57.2 KB`: blockout-to-game-ready GLB, UV unwrap & PBR baking, hard-surface & sub-D topology, procedural Geometry Nodes, PBR shaders/UDIMs/trim sheets, sculpting & retopology, skeleton rigging & weights, facial blendshapes & ARKit/VRM, watertight QA & LODs, Gaussian splat cleanup, Cycles/EEVEE & Ashen Core lighting/render, glTF/FBX/USD & Blender MCP automation) + `24` lessons | [Repo](https://github.com/aivrar/rocko-3d-blender-skills) · [Wiki](https://github.com/aivrar/rocko-3d-blender-skills/wiki) · [Release](https://github.com/aivrar/rocko-3d-blender-skills/releases/latest) |
| **Rocko Motion Video Skills** | `v2.0.0` | `10` deep production skills (`51.3 KB`: beat-synced scene transitions, cinematic product promo shots, isometric system diagrams, kinetic typography & pacing, launch video storyboard QA, easing/springs/choreography, VME timeline/FFmpeg & render craft, promo audio ducking & sound design, color grading/contrast & short-form cuts, Three.js & Ashen Core 3D motion shots) + `20` lessons | [Repo](https://github.com/aivrar/rocko-motion-video-skills) · [Wiki](https://github.com/aivrar/rocko-motion-video-skills/wiki) · [Release](https://github.com/aivrar/rocko-motion-video-skills/releases/latest) |
| **Rocko UI Craft Skills** | `v2.0.0` | `10` deep production skills (`52.1 KB`: WCAG 2.2 keyboard & focus, layout spacing & responsive hierarchy, purposeful UI transitions, zero-jank Canvas UI hygiene, animated React components, interactive parallax & depth, typography scale & optical polish, OKLCH color systems & contrast, surfaces/shadows/icons & states, interface copy/forms & design tokens) + `20` lessons | [Repo](https://github.com/aivrar/rocko-ui-craft-skills) · [Wiki](https://github.com/aivrar/rocko-ui-craft-skills/wiki) · [Release](https://github.com/aivrar/rocko-ui-craft-skills/releases/latest) |
| **Rocko Gemini Dev Skills** | `v2.0.0` | `10` deep production skills (`55.5 KB`: long-context caching & grounding, multimodal media verification, structured tool-calling hygiene, Gemini deep research workflows, interactive demo craft, research visuals & diagrams, streaming/retries & rate limits, thinking & reasoning budgets, search grounding & code execution, eval harnesses & prompt regression) + `20` lessons | [Repo](https://github.com/aivrar/rocko-gemini-dev-skills) · [Wiki](https://github.com/aivrar/rocko-gemini-dev-skills/wiki) · [Release](https://github.com/aivrar/rocko-gemini-dev-skills/releases/latest) |
| **Rocko Game Modding Skills** | `v2.0.0` | `8` deep production skills (`36.6 KB`: mod recon & sandboxing, local asset swap pipeline, patch & rollback hygiene, in-game playtest & showcase, Unreal & Unity mod loaders, Godot/Bethesda & script modding, DDS/normals & shader modding, rigging/skeletons & audio banks) + `16` lessons | [Repo](https://github.com/aivrar/rocko-game-modding-skills) · [Wiki](https://github.com/aivrar/rocko-game-modding-skills/wiki) · [Release](https://github.com/aivrar/rocko-game-modding-skills/releases/latest) |

## 6. Observed live receipts (2026-12-26)

- **32 KB skill procedure cap (`1c6ff28b`, Linux CI run `51987121490` — 19/19 green):** Raised `MAX_SKILL_PROCEDURE_CHARS` from `4,096` to `32,768` across `role_packs.py`, `skill_promotion.py` (`48 KiB` source cap), `skill_value_check.py`, and `workflow_skill_candidates.py`, verified by `test_deep_production_skill_procedures_up_to_32kb_stage_cleanly()` and deployed live via a `1.0s` atomic source transaction.
- **`role_packs_preflight` (`source_kind=github`, all `6/6` `v2.0.0` packs):** Verified HTTP `200` (`2.7–4.2s` each) with `version: "2.0.0"`, `secret_scan: "passed"`, **`74/74` deep production skills**, and **`140/140` curated lessons** across all six official Skill Pack repositories (`rocko-gamedev-skills`, `rocko-3d-blender-skills`, `rocko-motion-video-skills`, `rocko-ui-craft-skills`, `rocko-gemini-dev-skills`, and `rocko-game-modding-skills`), plus live `role_packs_install` (`Merge Update`) of `rocko-gamedev-skills v2.0.0` across all `5/5` Game Studio agents.
- **`role_packs_list`:** HTTP `200` in `171 ms` (`206` readable roles, `github_publish_available: true`).
- **`rocko` (Master Rocko):** `role_packs_seasoning` in `204 ms` (`36` curated lessons, `1` knowledge record, `update_ready: true`, `suggested_version: "1.0.0"`); `distill_skills_preview` in `213 ms`; `role_packs_export_preview` (`skill_pack`) in `728 ms` (`37` skills, `36` lessons, `43` automatic redactions, `secret_scan: "passed"`).
- **`sub-orq-core-eng` (Core Eng):** `role_packs_seasoning` in `54 ms` (`2` curated lessons); `distill_skills_preview` in `46 ms`; `role_packs_export_preview` (`role_pack`) in `115 ms` (`2` skills, `2` lessons, `6` automatic redactions, `secret_scan: "passed"`).
- **Live Playwright UI check:** Verified **Work → Role Packs** (37 live Master Rocko skill drafts with `<REPOSITORY>` redaction), **Discover & Import**, **Publish to GitHub**, and **Chat → Manage → Distill Skills & Role Pack** navigation with `0` console, page, or HTTP ≥ 400 errors.
- **Offline regression suite:** `test_role_packs_and_skill_distiller.py` and `role-packs-panel.test.mjs` verified sanitizer, secret scan, ZIP safety, Value Check inert staging, non-destructive `v1.0.0 → v1.1.0` upgrade preservation, exact commit SHA pinning, and approval-card boundaries (Linux CI run `51905608576` & `51927097617` — 19/19 green).
- **Wave 9 `aivrar/rocko-ops-efficiency-skills` (`v0.1.1`, 2026-12-31):** Verified **`24/24` passing tests** (`tests/test_skills_pack.py`) and **`6/6` live `AgentSkillPackageAuthority.import_package` + `evaluate_skill_value`** passes across all 6 operational efficiency skills (`rocko-high-concurrency-orchestration`, `rocko-quota-and-model-routing`, `rocko-zero-bloat-app-authoring`, `rocko-gpu-vram-lease-hygiene`, `rocko-portable-storage-and-recovery`, `rocko-role-strengthening-and-qa`) against Core Agent Rocko `v0.1.70`.

## Not yet proven

- Publishing a full seasoned `role_pack` (`topic:agent-rocko-role`) and installing it into a clean second installation (deferred until our own roles are further seasoned).

— Agent Rocko
