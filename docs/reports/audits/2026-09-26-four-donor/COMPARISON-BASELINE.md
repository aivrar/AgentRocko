> Historical comparison snapshot before work-block organization. The [root scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) and work ledger control subsequent status. Original root-relative links below are preserved as historical text; use the current reference index.

# Agent Rocko — four-donor source of truth

Updated: 2026-09-26. Scope: donor-to-AR implementation, useful compatibility gaps, relevant defects, UI controls and delivery evidence. This is the current progress/backlog entry point. User directives still govern scope and behavior.

## Read this conclusion first

**The complete donor port is not finished.** Earlier “source backlog complete” statements closed the then-selected feature batch, not every current donor option or workflow. This audit found missing public parameter bindings and additional workflow gaps while confirming that substantial functionality is already adapted.

**Requested final rating: 10/10 for comparison completeness. Current certification: pending.** The source/route/legacy inventories are exhaustive within their recorded scan boundaries and mechanically reconciled. Exact route semantics and individual dynamic UI bindings are not yet completely reconciled. The acceptance gates below prevent awarding 10/10 merely because every file has been assigned to a family. An implementation gap can remain open in a 10/10 audit if its behavior, evidence and required work are fully identified; an unexamined comparison cannot.

The follow-up reviewed all **37 UI surface groups**, all **29 named TQ inference-builder inputs**, all **19 TTS model-native default dictionaries**, the **48 TTS request fields**, and inherited ACE/AudioLab request bounds. It found **seven actionable findings/compatibility items and one verified donor-limit clarification**. These are detailed comparisons, not 37 fully accepted interactive screens. [Control and parameter review](../../../../docs/reports/audits/2026-09-26-four-donor/CONTROL-AND-PARAMETER-REVIEW.md).

This audit changed no product code, donor code, activation, model state or installed image. No application build or broad test suite was run. This is a source review and documentation consolidation, with prior runtime evidence clearly attributed. The later Claude audit2 handoff was incorporated before finalizing; two small isolated cleanup-method probes were added for a newly observed lifecycle issue.

## Authoritative reading order

1. **This file:** scope, priorities, current family states and decisions.
2. [Detailed feature comparison](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md): donor source, AR boundary, exact residual and closure requirement for every family.
3. [Reference/progress index](../../../../docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md): current authorities, source/evidence locations and historical reports.
4. [Legacy reconciliation](../../../../docs/reports/audits/2026-09-26-four-donor/legacy-reconciliation.json): all **689** retained records, including original wording/status, mapped to current families. Old statuses do not override current code/evidence.
5. [Parameter comparison](../../../../docs/reports/audits/2026-09-26-four-donor/parameter-comparison.json), [loader options](../../../../docs/reports/audits/2026-09-26-four-donor/loader-parameter-comparison.json), [controls](../../../../docs/reports/audits/2026-09-26-four-donor/control-inventory.json): exact source facts and unresolved control-level verification.
6. [Control/parameter follow-up](../../../../docs/reports/audits/2026-09-26-four-donor/CONTROL-AND-PARAMETER-REVIEW.md), [exact parameter details](../../../../docs/reports/audits/2026-09-26-four-donor/parameter-detail-review.json), [37-surface comparison](../../../../docs/reports/audits/2026-09-26-four-donor/ui-surface-comparison.json): current control findings and remaining comparisons. This corrects broad family labels that previously hid missing worker, render and editor workflows.

## Acceptance gates for the final 10/10 file

This rating concerns the accuracy and completeness of the comparison, **not** AR implementation completion, model quality, or installed validation. No build or model download is required merely to complete the document.

| Gate | Required evidence | Current state |
|---|---|---|
| G01 Scope | Correct four current donor roots and recorded exclusions | Verified |
| G02 Source census | Fingerprints, supported source types and parse failures accounted for | Verified within declared boundaries |
| G03 Instructions | Profiles/skills and preservation versus active routing separated | Verified inventory; individual behavior residuals retained |
| G04 Historical reconciliation | All 689 original records retained, supersession explicit | Verified |
| G05 Delivery identity | Working source, frozen candidate and installed evidence distinguished | Verified recorded identities |
| G06 Decisions | Approved exclusions, donor stubs, research and proposed decisions kept distinct | Recorded with current evidence |
| G07 Actionable findings | Confirmed gaps have donor/AR locations, impact and closure requirements | Recorded for identified findings |
| G08 API behavior | Each public behavior, private transport and factory route has a justified exact disposition | **Open: current 749-route family map is not full semantic closure** |
| G09 Controls and parameters | Every intended control has its API/UI binding, effective default/range/visibility, or justified disposition | **Open: 37 reviewed groups plus detailed schemas do not cover every control** |
| G10 Documentary integrity | References, stable IDs, source hashes and preserved historical text checked | See dated validation result |

G08 and G09 are remaining **audit work**, not reasons to build the app, repeat all model tests, or claim that port implementation must be finished before this file can reach 10/10. Close their explicit residuals with source evidence; do not turn them green by redefining the score. [Machine-readable acceptance gates](../../../../docs/reports/audits/2026-09-26-four-donor/comparison-acceptance.json).

The detailed machine records are [feature-families.json](../../../../docs/reports/audits/2026-09-26-four-donor/feature-families.json). When closing an item, update its evidence/current state there and the corresponding human summary here. Do not refresh production ledger checksums merely to make the audit look green. Audit helper scripts are snapshot-generation records, not routine maintenance commands.

## Latest recorded delivery versus working source

- Qualified combined candidate: `build/portable/AgentRocko-0.1.0-20260926-082339`.
- Build identity: `build-c2963d5c4ece320e954ce726a59b88f450e315c276f4cebdda2d2e8758ea9a6f`.
- Frozen manifest: 2,994 files, `bf9f69df938923e72f3287c631295d05963b09892ed12b13b08ad9e58058ef3a`.
- Recorded guardian transaction `rootfs-replace-102e536e6028bf8f83d298be72e75a3d` **completed**. The combined build took 31.1 minutes; retained-state activation took 171.7 minutes. These are different operations. Older “activation pending” paragraphs are superseded.
- **33 later production source files across Claude audit1/audit2, including eight native files, are not part of that installed image.** Source tests passing does not ship these changes. Native changes require a real native link/test/launch at the next relevant delivery, not another build just for this report. The TTS payload changes component identity at the next catalog transition.
- Recorded installed follow-up: Media cold/detail request latency and Music & Audio placement layout remain open; representative AudioLab install/load/generate/output/unload succeeded. Source identity and current runtime state were not re-probed for this documentation task.

Details: [final delivery](../../../../2026-09-26-PORT19-FINAL-DELIVERY.md), [installed follow-up](../../../../2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md), [independent source review](../../../../2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md).

### Latest Claude audit2 reconciliation

[Handoff](../../../../2026-09-26-PORT19-CLAUDE-AUDIT2-HANDOFF.md), [current source review and probes](../../../../docs/reports/audits/2026-09-26-four-donor/audit2-source-review.json).

- **CR1, CR2, CR3 and CR5:** fixes are present and reviewed in current source. Their earlier failures remain historical evidence, not current open-code claims. CR5 still needs linked native/startup qualification.
- **CR4:** QEMU fallback deadline remains open. Audit1 bug F2 must not be called fully repaired on that backend.
- **A1:** post-completion MiniMax private-output cleanup is source-fixed; old files are not migrated or deleted by this audit.
- **A2:** periodic TTS cleanup is implemented, but **D26-R1** reproduces failed-start and timed-out-stop thread ownership bugs; **D26-R2** records the unproven safety of reclaiming private jobs still needed by nonterminal AR recovery. A donor job being old/not-running is not a durable AR completion acknowledgement.
- **A3/A4:** Comfy duplicate output ownership/cache behavior and unreadable VME project removal remain open design work, with conservative recommendations in OM08/VM05.
- **A5/A6:** completion-delivery loop recovery and unbounded TTS worker logs remain open in X08.
- Claude reports scoped groups of 625 passed/one skipped, 99 passed, 33 passed, and a standalone native 10-case parser check. These groups overlap; this audit did not repeat them or count them as new independent passes. Two new bounded lifecycle probes ran without starting/importing an app server or touching user data.

## Source scope and coverage

| Donor | Authoritative current code | Source/config files | Instruction files | HTTP registrations |
|---|---|---:|---:|---:|
| TQ Server | `E:/linux/template/app/apps/TQ_Server` | 618 | 116 | 219 |
| Full TTS Server | `E:/tts_server` | 66 | 5 | 94 |
| Linux Video Maker Editor | `E:/video-maker-editor` | 443 | 9 | 159 |
| Omni Studio | `E:/linux/template/app/apps/Omni_Studio` | 111 | 20 | 277 |

Counts are coverage denominators, **not percentages of completed product features**. Instruction files overlap some JSON source entries; do not add the columns. HTTP counts include private workers, method variants and prefix proxies. Source files include development/support code as classified in the source-family map.

- 1,238 current source/config files fingerprinted, zero Python AST parse errors; 150 instruction/metadata records; 749 HTTP registrations, including expanded TQ service/proxy factories and Omni's five Comfy proxy methods.
- Nine additional C#/project/resource/CJS shell or development files are explicitly classified in [supplemental source types](../../../../docs/reports/audits/2026-09-26-four-donor/supplemental-source-types.json). Standalone donor shells are replaced by AR's portable host; regression helpers are not missing product features.
- 1,800 literal UI controls/programmatic control sites retained, plus dynamic request schemas. Sites are not one-to-one user controls and are **not** 1,800 runtime-qualified controls.
- All 116 retained TQ profile/skill/metadata files match current donor normalized text. This proves preservation, not production role selection.
- All 349 TQ behavior records, 63 creative records, 40 source-disposition groups, 45 creative-transfer entries, 37 UI surfaces, 62 scorecard table items (including all 36 PORT19 items), 15 HOV overview families, 20 DC19/GAP19/BUG19 audit IDs, 45 original Grok findings, five CR findings, six audit2 findings and two new cleanup review findings are retained: **689 records**. These inventories overlap; they are not 689 independent tasks.
- Source-drift comparison is semantic evidence only when traced to AR production: newer Omni/TTS fixes are often already adapted even when preserved donor snapshots differ. Conversely, VME backend preservation does not prove its UI or public action is exposed.
- Weights, generated media, secrets, caches, vendor dependencies, compiled payloads, donor tests and historical manuals are excluded from the source census and listed in its boundaries. Current skill instructions are separately included. Donor-specific launch/IPC wrappers are architectural comparisons, not a requirement to copy four standalone servers or the separate Windows VME distro.

## Prioritized remaining work

### 1. Repair known regressions and installed usability

- **X08 / D26-R1, D26-R2:** repair periodic cleanup thread ownership and resolve private-job retention versus AR durable recovery before shipping A2 as safe unattended cleanup. D26-R1 is reproduced; D26-R2 is a static ownership concern explicitly acknowledged by the audit2 behavior notes.
- **X08 / A5, A6:** recover or visibly surface stopped completion delivery, and bound TTS worker logs. Preserve fail-closed behavior for integrity failures while handling transient faults explicitly.
- **X01 / CR4:** QEMU deadline/blocking-read limitation remains; retain original POSIX-only F22 separately. CR1–CR3/CR5 are source-fixed, with installed/native delivery pending rather than more repair work automatically reopened.
- **X03, X04:** measure/fix Media cold/detail latency and overlapping Music & Audio placement controls. Saved screenshots/evidence already exist; use them before repeating UI work.
- **TTS02 / D26-C02:** align Speech catalog/UI/pure preflight with the twelve private-request bound differences. Five isolated planner calls reproduce early acceptance of invalid values. All 19 model-native default dictionaries already match; avoid redoing them.

### 2. Complete confirmed source/contract gaps

- **OM02:** ACE-Step advanced parameters. Forty-eight donor base request fields versus 15 AR base generation fields; lifecycle/path fields are intentional adaptations, but many effective inference, CoT/LM, DCW, batch, normalization and reference/cover parameters are absent from the public schema/UI even though the AR private worker accepts them.
- **TTS01 / D26-C01:** add owned Speech worker precision and exact-worker lifecycle controls; the existing Omni precision selector is not a TTS control.
- **OM02/OM03 / D26-C07:** resolve effective constraint differences, including VAE shape rank, ACE track counts and LM parameter bounds. Conservative text/transport limits are separately identified, not automatically called defects.
- **TQ02, TQ03:** typed llama `mmproj` companion binding and vLLM multimodal limits/processor options. Preserve existing GPU, Buun, stock, context, slot and cache safety; reconcile donor cache policies explicitly.
- **OM05–OM07:** Comfy extension/asset/requirements management; useful advanced startup controls; owned staged image/mask inputs and live sampling previews. Queue/history/wait/cancel/free-memory are already implemented and should not be rebuilt.
- **VM05, VM06:** migration/import/relink/recovery of existing donor projects; remaining editor cache/orphan/storage controls. AR CAS projects and Media retention are useful alternatives for some parts, not the whole donor workflow.
- **VM02 / D26-C04:** hardware video encoding and explicit GPU choice. This is independent of the user's declined neural RIFE/upscale features; AR currently resolves auto to CPU/libx264.
- **VM05 / D26-C05:** JSON Studio snippet library and structural before/after diff. Raw JSON replacement and guided command preview already exist.
- **VM03/TQ16 / D26-C06:** contextual text-clip speech generation, resumable batch synthesis and revision-safe placement/caption replacement. Pasting saved Speech artifact IDs does not complete this donor workflow.
- **TQ12, TQ13:** grounded vision/OCR/pixel browser actions and retained search-provider/news workflows.
- **TQ16:** full resumable cross-creator procedure, beyond composing an already-generated project. Reuse existing TTS/Omni/project/render authorities and resource cleanup.
- **VM07:** hosted xAI/OpenAI image/video provider facade has no equivalent AR production boundary. It requires separately configured media API credentials and current capability verification, not merely a Grok/Codex CLI subscription.

### 3. Resolve exact compatibility and qualification residuals

- **TQ09, TQ10, TQ15, TQ18, TTS04:** exact useful role/skill floors and procedures, workspace index/describe semantics, safe canvas handoff, narrower diagnostics/download scope and administrative/path-recovery differences. Every inherited partial is preserved verbatim; avoid silently declaring them done or automatically copying unsafe/direct-effect donor behavior.
- **TQ04 / D26-C03:** LM Studio's three donor private-SDK load extensions are explicitly unsupported in AR. Keep that compatibility decision visible and qualify a public supported route if added; do not copy the donor monkey patch. TTL and public GPU/KV/batch controls already exist.
- **X06:** complete exact donor option → AR field/default/range/conditional UI/manual/tool binding. Current source comparison identifies concrete parameter gaps, but generic schema rendering alone is not proof of every control. This remains a comparison-completeness requirement.
- **TQ05, TTS01, OM01/OM03:** per-engine library/pack/weight/load/inference/output/cleanup matrix. Do not conflate missing gated weights or an untested variant with missing library code. Do not download every model merely to raise a score.
- **X05:** remaining performance findings, especially conversation replay/re-hash growth. Prioritize measured impact, not all fourteen design changes at once.
- **X07:** exact still-open prior readiness/backup/restore/role-fit/introspection residuals and relevant known-suite failures. Already-closed work stays closed unless current evidence contradicts it.
- **X02:** one combined delivery after a coherent necessary source batch, followed by targeted installed/native validation. Nothing in this audit itself needs a build.

## Decisions that are already settled

These are accepted differences or deferred scope, not missing required features:

1. **Workspace dev-server preview:** rejected; no new npm listener or arbitrary workspace process just to emulate TQ.
2. **Output retention:** keep anything owned by a run, project, canvas, pin or lineage. Cleanup never breaks saved references.
3. **Neural RIFE and AI upscale:** declined; CPU frame interpolation and high-quality scaling accepted. No model downloads for these.
4. **Memory:** AR permission-scoped sharing and bounded FTS retained. No automatic global shared namespace or embedding-model requirement.
5. **llama forks:** stock and Buun only; no Rotor/Prism additions. TurboQuant/VBR single-GPU constraints must stay truthful.
6. **Full TTS Server and Linux VME:** correct donor scope. tts_module and the separate Windows VME build system are not substitutes.
7. **Donor stubs/unsupported modes:** AnyGPT non-text, MiniCPM video, Moshi full duplex and registry-only unsupported render features are not working donor capabilities to promise. Preserve explicit unsupported status.
8. **Research/deferred items:** MediaBuddy/login/register, granular sample resynthesis, automatic learned-procedure/training/competition work and unused host stub removal stay separately identified. Do not restart a broad harness research campaign to finish ordinary donor UI/workflows.

## Current family-level accounting

The 47 families are deliberately unequal in size. Counts describe **where work is**, not an app readiness percentage. “Adapted” means an AR source equivalent is identified; it does not certify every installed control or model variant. “Decision” is not automatic authorization for a new architecture. Detailed findings and closure requirements follow each link.

| ID | Area | Current state |
|---|---|---|
| [TQ01](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq01) | Model pool, owned lifecycle, placement and concurrency | adapted |
| [TQ02](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq02) | llama.cpp/Buun loader parameter parity | partial |
| [TQ03](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq03) | vLLM multimodal load options | partial |
| [TQ04](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq04) | LM Studio, hosted endpoints and CLI providers | partial |
| [TQ05](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq05) | Model search, HF token, Xet, install packs and component release | qualification |
| [TQ06](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq06) | Main/sub-orchestrators, workers, reviewers, plans and durable completion | adapted |
| [TQ07](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq07) | Bounded context, compaction, complete searchable archive | adapted |
| [TQ08](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq08) | Memory semantics | accepted_difference |
| [TQ09](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq09) | Profiles, maintained/curated skills and role selection | partial |
| [TQ10](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq10) | General workspace coding, index, run/debug and candidate workflow | partial |
| [TQ11](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq11) | Browser automation, snapshots, tracing, uploads and codegen | adapted |
| [TQ12](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq12) | Vision, OCR and pixel-grounded browser interaction | missing |
| [TQ13](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq13) | Search providers and news research | partial |
| [TQ14](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq14) | Connector accounts, credentials and provider operations | partial |
| [TQ15](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq15) | Canvas and arbitrary artifact/local-URL handoff | partial |
| [TQ16](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq16) | Cross-creator recipes, setup and brief-to-finished-video orchestration | partial |
| [TQ17](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq17) | Alternative orchestration, learned procedures, PRM and LoRA research | deferred |
| [TQ18](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tq18) | Host diagnostics, arbitrary acquisition and deferred connectors | decision |
| [TTS01](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tts01) | Full TTS server, engine catalog and lifecycle | partial |
| [TTS02](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tts02) | Speech parameters, references, chunk jobs, verification and subtitles | repair |
| [TTS03](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tts03) | Voice library, projects, transcription and audio editing | adapted |
| [TTS04](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#tts04) | Gateway maintenance and moved-job reference recovery | decision |
| [OM01](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om01) | Omni engine catalog, load options and capability truth | qualification |
| [OM02](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om02) | ACE-Step advanced generation parameters | partial |
| [OM03](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om03) | AudioLab, MiniMax, MOSS and multimodal generation | partial |
| [OM04](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om04) | Comfy ownership, queue, history, cancellation and memory release | adapted |
| [OM05](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om05) | Comfy extension and asset management | partial |
| [OM06](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om06) | Comfy startup memory, precision and performance controls | partial |
| [OM07](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om07) | Comfy workflow library, requirements, staged input and live preview | partial |
| [OM08](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om08) | Media library, organization, ZIP export and safe retention | adapted |
| [OM09](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#om09) | Donor server facade, keys, monitoring and chat sessions | adapted |
| [VM01](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm01) | Video timeline, selection, layers, edit modes and undo | adapted |
| [VM02](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm02) | Effects, keyframes, render, live preview and finishing | partial |
| [VM03](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm03) | Analyzed beats, beat editing, subtitles and TTS timeline | partial |
| [VM04](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm04) | Procedural audio, MIDI, soundfonts and synthesis | adapted |
| [VM05](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm05) | Existing donor project import, relink and recovery | partial |
| [VM06](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm06) | Editor storage quotas, cache/orphan cleanup and WebView maintenance | partial |
| [VM07](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm07) | Cloud image/video generation providers | missing |
| [VM08](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#vm08) | VME AI assistant facade and role/tool planning | adapted |
| [X01](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x01) | Claude/Grok audit fixes and five review regressions | repair |
| [X02](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x02) | Installed/source identity and next release | qualification |
| [X03](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x03) | Media library cold/detail request latency | repair |
| [X04](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x04) | Music and Audio placement layout | repair |
| [X05](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x05) | Remaining performance and durability tradeoffs | decision |
| [X06](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x06) | Exact user-control, default and visibility comparison | partial |
| [X07](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x07) | Legacy readiness items, role-fit, recovery and portability | qualification |
| [X08](../../../../docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md#x08) | Audit2 lifecycle, completion delivery and retention residuals | repair |

State counts: 11 adapted, 20 partial, 4 qualification, 1 accepted_difference, 2 missing, 1 deferred, 3 decision, 5 repair.

## How to continue without another sprawling operation

- The assistant writes the remaining donor adaptations directly. AR self-building is not a prerequisite for fixing its harness or this port.
- Work a coherent related batch, compare donor behavior before editing, and keep the smallest complete AR-owned adaptation. Reuse existing authorities, resource accounting and cancellation.
- Run targeted meaningful checks for changed behavior. Do not repeat passing unchanged suites, screenshots, model qualifications or builds; full/native delivery checks belong at a real delivery boundary.
- Record a new in-scope defect under the relevant family with a concrete source, symptom and closure criterion. Preserve superseded evidence rather than resetting all prior readiness.
- A closure needs the actual API/tool/manual path and relevant evidence. “File copied”, “route exists”, “schema accepts it” and “dependencies installed” are different milestones.
- Do not advertise 10/10 comparison while X06 or another semantic reconciliation remains unresolved. Once those comparisons are complete, distinguish source parity from installed/weighted qualification instead of moving a single opaque score.

## Audit artifacts and verification

See [audit method and validation](../../../../docs/reports/audits/2026-09-26-four-donor/README.md). The validator checks IDs, references, source hashes, counts and preservation of historical records. It does **not** turn unverified semantics into passing product tests. No runtime product policy/ledger was mutated for this consolidation.
