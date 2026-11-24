# Claude independent audit: C344 (file handoff, completion guidance, skill candidates)

2026-10-01. Read-only review of the 34 recorded files, their callers and integration boundaries, and the saved evidence. Evidence is in `artifacts/maintenance/claude-harness-c344-review-20261001/`.

**I changed no source, ledger, scorecard or Codex evidence.** I made no builds, installs, downloads, model calls, credential reads or WSL changes.

## Verdict

**C344 fits the harness. There is no blocker.**
- It adds no new permission and leaves every older tool catalog untouched.
- Exact replay holds: a replayed Canvas command never re-reads a copy.
- The completion and learning claims are mostly accurate.

**Four small defects reproduce:**
- one record gap;
- one latent identity mismatch in candidate capture;
- one misleading "unreviewed" label;
- one API example that contradicts its own published schema.

None changes stored data or older sessions.

## Reproduced defects

| # | Severity | What | Where | Reproduction | Smallest fix |
|---|---|---|---|---|---|
| D1 | Low–medium (record) | A new test file changed in C344 is missing from the receipt. The receipt lists 34 files; 35 changed. | `tests/ui/workspace-file-handoff.test.mjs`: new, 7,548 bytes, 109 LF, sha256 `064766da…d4e4`. It is listed in `ui/manifest.json:225` and `ui/self-audit.json:61`, but not in `source-changes.json`, the C344 ledger entry or the root manifest. Cause: the hand-written `new` list in `record_completion.py:29-37` omits it. | `integrity-and-endings.txt`. A scan of files modified 17:25–19:00 finds exactly one unrecorded source/test file: this one. | Codex records an addendum receipt for the file (before `null`, after `064766da…`, 109 LF, line endings preserved). C344 itself stays as is. A future record helper should take its file list from the sub-manifests rather than a hand list. |
| D2 | Low (latent; no live bypass today) | A candidate captured from the real UI gets a hashed importer ID, `candidate-<sha>`. Everywhere else the platform calls that same person `user`. The self-publication check compares exactly these strings, so it does not fire if the same person later reviews as `user`. | `src/agent_rocko/workflow_skill_candidates.py:88-90`. Compare `orchestrator_fabric.py:3289-3290`, `agent_profiles.py:69`, `conversation_branches.py:196` (all map `first-party-ui:` to `user`). The real UI principal is `first-party-ui:owner-<32 hex>` (`first_party_ui.py:307`). The check is at `agent_skill_packages.py:747`. | `repro_c344_candidate_identity_and_labels.py::test_b1…` passes. A capture as `first-party-ui:owner-000…` returns `importer_id` `candidate-…`. `publish_active` with reviewer `user` gets past the self-review check and stops later on "learned skill artifact is not active". Today no production service calls `publish_active`, so this cannot happen in the product yet. The packet's claim that the user identity still blocks self-review is tested only for the literal principal `user`, which the real UI never sends. | At `:88`, use `"user" if principal_id.startswith("first-party-ui:") else principal_id.removeprefix("capsule/")` and keep the hash fallback. Add `("first-party-ui:owner-" + "0"*32, "user")` to `test_workflow_skill_candidates.py:127`. Only future UI captures change; stored packages are untouched. |
| D3 | Low (labelling) | A blocked source that reviewers saw and rejected is shown as "Source work unreviewed". The model tool description also says blocked/cancelled sources "stay labelled unreviewed". The saved evidence is accurate: it keeps `source_status`, `source_reason` and the real review receipts. | UI: `src/agent_rocko/ui/skill-candidate-panel.js:37`. Tool text: `src/agent_rocko/mediated_orchestrator_tools.py:239`. Blocking after review comes from `orchestration_workflow.py:1288/1292/1302` (`review_blocked:no_repairs`, `repair_budget_exhausted`). | `test_b2…` passes on Codex's own blocked fixture: reason `repair_budget_exhausted`, review verdicts `['rejected', 'approved']`. The panel would still say "unreviewed". | Panel: for statuses other than `accepted`, show "Source work `<status>` (not accepted); procedure not qualified." Tool text: "blocked/cancelled sources keep their actual status". The tool text is part of the discovery-50 definition hash, so change it only while no discovery-50 session has been saved (C344 is source-only); otherwise wait for the next discovery version. |
| D4 | Low (contract) | The new public example `canvas-copy-file-inspect` calls `GET /api/v1/canvases` with `action=inspect_workspace_file`. The generated OpenAPI enum for that parameter allows only `snapshot`, `directory` and `events`, so a client that validates against the contract rejects the documented call. The runtime accepts it; the enum is used only for generation. The missing enum value predates C344; C344 is the first to publish an example that hits it. | Enum: `src/agent_rocko/api_contracts.py:166`. Example: `config/product/api-examples-v1.json:4010`. | `contract-check.txt`: regenerated OpenAPI and manifest match the committed bytes, but `example canvas-copy-file-inspect: action='inspect_workspace_file' allowed by its own schema: False`. | Add `"inspect_workspace_file"` to the enum at `api_contracts.py:166` and regenerate the two contract files. Alternatively, move the example to `POST /api/v1/canvases/preview`, which the UI already uses. |

## Code-supported risks (not reproduced as failures)

- **R1: saved candidates can't be seen or removed afterwards.**
  - No product path lists, opens or removes captured candidates. The only callers of `import_package` and `skill_packages` are the capture itself (`orchestrator_application_services.py:916`), and the package ID appears only once, in the success message.
  - Captures have no count or retention limit. Each one is small (≤32 KiB output plus ≤32 KiB evidence) and needs explicit approval or a click.
  - C344 is the first production writer to the skill-package store. The packages are inert, so this is not a permission expansion. But "next step: qualification and review" currently has no product path to follow.
- **R2: a copy deleted outside the app reports a misleading error.**
  - If a bound copy's folder is deleted outside the app (not the normal release), inspect and attach return 500 `canvases.storage_failure`, "Durable Canvas state could not be safely read or changed". That blames Canvas state.
  - A normal release returns 409 correctly. Codex's test pins the 500 at `test_canvas_experiment_handoff.py:181-183`.
  - A clearer outcome would be a 409 "Workspace copy files are unavailable".
- **R3: a hard crash mid-capture can leave a temporary folder behind.**
  - The leftover is a `.skill-candidate-*` folder of about 70 KB in `ecosystem/skills`.
  - Nothing sweeps it. That matches the existing `.skill-package-*` behaviour, so it is not a regression.

## Qualification gaps (unmeasured, not defects)

- **Completion guidance (policy 2.68.0) has no model run.**
  - It is unmeasured whether it reduces or adds clarification questions ("Make a calculator." is ambiguous by design), or whether the model reports entry points, usage and test status accurately.
  - The model can't do the file handoff itself. Mediated calls carry only the capability's own scopes (`mediated_application_services.py:1655`), and Canvas copy inspect/attach need `workspaces:read`/`workspaces:manage` (`canvas_application_services.py:128,232`). The handoff is a user action under Work → Govern → Edit copy.
  - The guidance says "offer its available View/Download handoff… If access is unavailable, say so." That is not an overstatement, but it doesn't name where the control is.
- **Browser evidence** used actual source renderers with stand-in authorities and a 13-byte fixture. It is not installed/native acceptance and not the real calculator file.
- **Full CLI startup** is not qualified; the mocked startup failure predates C344. I checked statically that the changed call is safe:
  - `orchestrator_fabric` is defined as `None` first (`cli.py:1197`);
  - it is composed with the same `workspace_experiments` object (`cli.py:1789`);
  - `_binding` refuses cleanly when the fabric is absent (`workspace_commands.py:103`).
- **B12-04 learned-procedure usefulness** is unmeasured, and there is no product path from a candidate to qualification (see R1).
- **Not yet qualified:**
  - managed-local first primary;
  - fresh-machine login;
  - native/installed delivery;
  - cross-OS.

## Cosmetic notes

- **Frontmatter encoding.** `workflow_skill_candidates.py:96` writes the description with `ensure_ascii=False`.
  - A description containing U+0085 is silently folded to a space.
  - U+007F–U+009F fail with "frontmatter is invalid YAML".
  - Fix: use plain `json.dumps(description)`; its `\uXXXX` escapes are valid YAML.
- **Duplicate saves.** The panel ignores `result.replayed`, so a duplicate save reads like a new one ("Saved proposed candidate…"). It is still accurate, just less informative.
- **Log encoding.** 10 packet logs are UTF-16, from PowerShell redirection: the `backend/*.txt` files and `learning/capture-identity-corrected.txt`. They are harder to grep but complete.
- **Test-file lineage.** Older port19 source snapshots (19–26 Sep) carry `94bdaa7d…`, which predates C075 (27 Sep, recorded `7a649fd4…`). No saved copy with `7a649fd4…` exists. The C075-to-delivery step remains unexplained, exactly as Codex records.

## What holds up (fit assessment)

**Integrity**
- The ledger C344 entry equals `source-changes.json`.
- All 34 current files match their recorded after-hashes.
- 33/34 before-hashes continue from the latest prior receipt or are new. The one break is the documented `workspace-checkpoints.test.mjs` drift; its saved before-bytes equal the frozen 27 Sep delivery.
- All 27 originals were found.
- The packet manifest matches (121 files).
- The earlier 343 receipts are unchanged; only items B11-08, B11-11 and B12-04 changed.

**Line endings**
- All 44,746 unchanged lines are byte-exact, including endings.
- Every added line uses its file's existing ending.

**File handoff (permissions, safety, replay)**
- **Independent permissions.**
  - Source: the existing copy binding, `read_content` on the copy's owner, plus `workspaces:read` (inspect) or `workspaces:manage` (attach).
  - Destination: the Canvas `publish_content` row check.
  - No fallback to the base workspace.
- **Copy exclusion.** Inspect and capture hold the copy's normal non-blocking execution lease (`workspace_artifact_handoff.py:16-24`), with the binding checked again under it.
- **Path safety and hash races.** These reuse `inspect_artifact_file`/`capture_artifact_file`:
  - normalized relative path;
  - regular file, 16 MiB maximum;
  - stat identity checked around the hash;
  - expected SHA and size checked again on store.
- **Deferred capture.** Capture runs only after Canvas authorization, replay and revision checks (`canvas_authority.py:1473-1478`, `1614`).
- **Exact replay after copy removal.** A replay returns before capture. The copy ID and path are part of the request hash (node annotation/provenance), so the same command with a different copy is a conflict, not a silent replay.
- **Drafts.** "Use file in Canvas" is offered only for a saved, clean, opened file (`workspace-checkpoints.js:246-288`). Canvas rejects a changed file and claims no earlier approval.
- **Startup wiring.** The `cli.py` change is a single composition argument.

**Guidance and version boundaries**
- 2.68.0 maps to discovery 50 (`mediated_tool_builtin.py:1656`).
- Context policy includes 2.68.0 (`mediated_model_tools.py:708`).
- Corrective schema now covers 1.6.0; the historical `run_workflow` redirect stays 1.4.0-only.
- Older sessions keep their policy until an explicit idle rebind.
- No other policy- or discovery-version gate misses 50 (searched across `src`).
- **Catalogs** (corrected full method, all 65 capabilities plus ALL, both coordination modes):
  - discovery 1–49: 6,468/6,468 identical before and after C344;
  - discovery 50 differs only in the `ALL` and `orchestrators.manage` scopes: +1 tool (`capture_skill_candidate` 1.0.0) and generic manage 1.5.0 → 1.6.0;
  - both require approval (`external_effect`) in both coordination modes.

**Candidate capture**
- **Ownership and authority.**
  - The owner must equal `capsule_id`, and the caller needs `read_content` and `publish_content` on the owner (checked again just before import).
  - Approval exceptions for coordination are refused (`orchestrator_application_services.py:909`).
  - The fabric requires `publish_content` for capsule-originated calls.
- **Integrity and bounds.**
  - Revision is checked under the workflow lease.
  - Output SHA and size are verified on read.
  - Output and evidence are each ≤32 KiB.
  - Reviews come from at most 5 rounds, which is the workflow maximum (`max_repair_rounds ≤ 4`).
- **No activation.** Packages request no tools, and nothing qualifies, activates, publishes or trains.
- **Duplicates and publication reporting.** Exact duplicates replay. `currently_published` is true only for this exact package.
- **Names.** Reserved Windows names are refused before any temporary file is created; `com0`/`lpt0` are usable on this Windows 10 machine.
- **UI.**
  - Retries resend the exact pending request.
  - Stale responses are dropped by epoch.
  - Suspend aborts and keeps the retry.

**Codex's test history is reported accurately.** Each final production byte had a passing run after its last edit, ordered as described:
- 13 candidate cases, then 2 corrected fixtures;
- 5 mounted panel cases after the last panel edit;
- 72 discovery-50 integration cases.

The regenerated OpenAPI and manifest match the committed bytes.

## Correction to my two earlier audits

The catalog figures in my C280–C318 report (5,940/5,940) and my C324–C341 report (6,336/6,336) came from a helper that bound a plain-dict status. The registry treated every capability as unavailable, so only the 5 built-in tools were compared. I re-ran both ranges here with the corrected helper (5–153 real tools per catalog):
- pre-C280 vs pre-C324, discovery 1–45: 5,940/5,940 identical;
- pre-C324 vs pre-C344, discovery 1–48: 6,336/6,336 identical.

The conclusions stand; they are now actually tested. I have not edited those reports, because Codex recorded their hashes.

## What I ran, what it covered, what I did not verify

**Final source identities:** 35 files recorded before any run, all unchanged afterwards (`final-bytes-identities-before-run.json`).

**Ran on final bytes:**
- the corrected catalog builder against four source trees: final; pre-C344, built from the packet originals; and my saved pre-C324 and pre-C280 trees;
- `contract_check.py`;
- `repro_c344_candidate_identity_and_labels.py`: **2 passed**, both reproducing findings.

These reuse Codex's fixtures. I did not repeat Codex's passing suites; the gaps they left were closed by the regeneration and catalog checks above. Don't add my runs to Codex's totals.

**Not verified:**
- live/installed app, native startup, the real calculator file download, model behaviour under 2.68.0;
- Windows-only vs POSIX differences in copy leases;
- browser screenshots, beyond reading Codex's recorded results;
- the exact cause of the C075 test-file drift.

## Changes made

None to source, ledger, scorecard or Codex evidence. New files:
- `E:\AgentRocko\2026-10-01-CLAUDE-HARNESS-C344-AUDIT.md`
- `artifacts/maintenance/claude-harness-c344-review-20261001/`: README.md, `final-bytes-identities-before-run.json`, `integrity-and-endings.txt`, `catalog_compare.py`, `catalog-compatibility.txt`, `contract_check.py`, `contract-check.txt`, `repro_c344_candidate_identity_and_labels.py`, `repro-candidate-identity-and-labels.txt`

**Codex:** please record this audit as a receipt. Suggested order:
1. D1: record the missing file.
2. D2: one-line identity mapping plus a test case.
3. D3: UI label; tool text only while no discovery-50 session has been saved.
4. D4: enum value plus regeneration.

R1–R3 and the cosmetic notes are optional. No blocker.
