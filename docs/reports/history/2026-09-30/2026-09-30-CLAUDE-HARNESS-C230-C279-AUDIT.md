# Claude audit: harness C230–C279

2026-09-30. This is an independent audit of the accumulated C230–C279 changes: 50 receipts and 100 changed source and test files. The scope is `docs/reports/audits/2026-09-26-four-donor/HARNESS-REVIEW-PACKET.json`, the roadmap, the ledger and the C231–C235 self-audit handoff.

**Rules followed.**
- No build, installation, activation, credentials, model calls, WSL or LM Studio.
- No historical scripts were rerun, and the ledger and Codex's evidence are unchanged.
- **No source changes.** Every finding below is reported for Codex to decide.
- **What I ran:** one targeted Python run and one targeted UI run on the final bytes, to close concrete coverage gaps; in-process contract regeneration; and one in-process reproduction.
- **Evidence** is in `artifacts/maintenance/claude-harness-c230-c279-review-20260930/`, and its README lists the hashes.

## Verdict

The batch is in good shape: integrity is complete, older catalogs and contracts are intact, and the priority areas are carefully built. There is **one real regression** (F1), plus two lower-severity product issues and some risk and hygiene notes.

| # | Severity | Receipt | Finding | Files |
|---|---|---|---|---|
| F1 | **Medium: defect** | C231 | A user-configured route named `lmstudio` (fixed or API pool) now fails every identity check, and a fixed harness configured that way can't start. | `model_provider.py:215-219`, `model_harness_runtime.py:704`, `harness_bootstrap.py:406` |
| F2 | Low–medium | C231 | A same-model worker/reviewer pair is refused only at reviewer dispatch, after the worker has spent its run. Saved in-flight runs can newly block (details below). | `orchestrator_fabric.py:6143`, recovery `preview` |
| F3 | Low | C265 | The SDK updater holds the exclusive execution lock for the whole install, so Claude calls fail as "updating" for up to about 2.5 minutes at startup. | `claude_sdk_upgrade_worker.py:149-162` |
| F4 | **Dependency flag** | C265 | A new startup auto-install of `claude-agent-sdk` from PyPI pins only the top-level version. Its dependencies float, with no hash lock. | `claude_sdk_upgrade_worker.py:107` |
| F5 | Unqualified risk | C266 | The worker and reviewer now share one Claude config directory, but running both at once, including a simultaneous token refresh, was never exercised. | `harness_bootstrap.py:366` |
| F6 | Maintenance | C247, C256 | Some version-gated tool fingerprints depend on a mutable shared list, and some description changes were made without a tool-version bump. | `mediated_application_services.py:1245` and the v45 blocks |
| F7 | Cosmetic | C237, C265, C274 | Added lines use the wrong line ending in 4 files. No unchanged line was altered. | See below |
| F8 | Evidence hygiene | C232, C237, C238, C247, C265, C269 | There are missing or stale test logs and one post-manifest edit. The coverage gaps are closed by my runs. | See below |

**Model and fixture failures are not product defects.** Codex also recorded several of these, and they were correctly classified:
- C235's GPT-4.1-mini inventing fields;
- the C231 reader-test projection;
- the C247 hint assertion;
- the corrected fixtures in C256 and C265.

**Performance claims are appropriately bounded.** C274 measures retrieval economy, C276 is deterministic admission evidence, and C275 is a test-level request saving. None claims model-quality or product superiority.

## Verification performed

**Identity.**
- All 100 packet `final_sources` match the current bytes.
- The 50 packet receipts equal their ledger rows, and IDs are unique.
- Every per-file chain links to the previous receipt, with one exception. `orchestration-workflow-request.schema.json` changed after C029 without any receipt. That version already existed in the 2026-09-27 four-donor delivery, so the gap predates this range, and C235's saved original is the correct baseline.

**Originals and line endings.**
- Every saved original and intermediate version exists and matches its hash.
- Across all 185 checked stages (edits plus newly created files), zero unchanged lines changed ending (F7 covers added lines only).
- `pyproject.toml` is unchanged. C230 cites my C225–C229 report at its exact hash (`a9ca8ece…`).

**Evidence manifests.**
- Every manifest entry re-hashes, except as follows:
  - 314 entries resolve inside a subfolder, and one is a historical copy;
  - `harness-claude-init-20260930/self-audit.json` was edited after its manifest (F8).

**No older catalog changed.**
- Recomputing `orchestrators.read`, `orchestrators.manage`, `workspaces.read` and `contracts.read` for discovery versions 1–40 on the final code gives **160/160 hashes identical** to my C198-era baseline.
- Current policy 2.60.0 maps to discovery 45, and the dispositions config matches.

**Contracts.** All 4 request schemas, the OpenAPI document and the API manifest regenerate **byte-identically**, and the schema generator is deterministic across calls, so no shared constant is mutated.

**Final-byte tests (my runs).**
- **Python:** 21 targeted files, **310 passed**, 0 skipped. They cover the identity, preflight, discovery, context-search, run-limit, browser, CLI runtime, endpoint-configuration and catalog-store paths.
- **UI:** 4 changed test files, **90 passed**.
- Source fingerprints were identical before and after, and no bytecode was written.

## Findings

### F1. C231 breaks user-configured `lmstudio` routes (medium, reproduced)

**The cause.** `ModelRoute.review_identity` raises `lmstudio_model_identity_unavailable` for **any** route whose provider is `lmstudio` and which has no `model_key`.
- Only the managed LM Studio adapter sets `model_key`.
- Nothing reserves the provider ID. The endpoint settings UI even suggests it: its provider-limit placeholder is "openrouter or lmstudio" (`endpoint-settings.js:388`).
- So a user can reasonably point a fixed route or API-pool route at LM Studio's OpenAI-compatible server under that name.

**Effects.**
- **Fixed harness.** With `AR_HARNESS_WORKER_PROVIDER_ID=lmstudio` and a different remote reviewer, `ModelHarnessRuntime` construction fails, so the harness can't start. Before C231 this configuration was valid.
- **API-pool routes named `lmstudio`.** Several paths now raise a `ValueError`:
  - reviewer dispatch, for authors or reviewers on such a route;
  - recovery planning;
  - the backup-independence preview, whose `identity()` catches only `ModelRouteExecutionUnavailable`, so the lead's workload preview fails.
- **Reproduced in-process:** `repro-lmstudio-provider-name.txt`.

**Why I didn't fix it.** The right fix is a design choice about identity semantics and saved-run compatibility. Options:
1. Treat a missing `model_key` as a legacy managed instance (keeping today's fail-closed rule) only when `model` is an AR-issued managed instance ID, which AR controls. Otherwise, use the ordinary origin-and-model identity.
2. Reserve `lmstudio` for managed routes and reject it in fixed and pool configuration with a clear message.

Either needs a regression test through bootstrap and through a pool route.

### F2. Same-model pairs are caught late, and saved runs can newly block (low–medium)

**The gap.**
- C231 now refuses a reviewer whose recorded author has the same model identity. This is correct, and it closes a hole where same-model primary pairs were previously allowed.
- But there is no check at creation or preview time: the recovery preview compares backups, not primary pairs. A plan whose primary worker and reviewer share a model therefore runs the worker, and only then blocks with `reviewer_not_independent`.
- **Recommendation:** compare primary pair identities in `preview_context` and at creation, where the route bindings are already built for the fingerprint.

**Saved-run compatibility.** After upgrade, two kinds of saved in-flight run now block at review, by design (fail closed):
- runs whose worker output came from a managed LM Studio load recorded before `model_key` existed;
- runs whose worker and reviewer share a model.

This is documented in C231's self-audit ("Legacy local outputs lacking model_key require explicit handling") but should be visible to users as a known upgrade behaviour.

### F3. The SDK updater blocks Claude calls during the whole install (low)

**The behaviour.** `update()` takes `store.lock(writer=True)`, the exclusive execution lock, before cleanup and holds it through the whole run:
- venv creation (up to 30 s);
- `pip install` (up to 90 s);
- the probe and `cli --version` (up to 15 s each);
- `fsync` of up to 1 GiB;
- activation.

Execution uses a non-blocking shared lock, so any managed Claude call in that window fails with "Claude runtime is unavailable or updating".

**Why it isn't necessary.** The new release installs into an unreferenced `release-<uuid>` directory. Only `clean` and `activate` need the exclusive lock, and the separate update lock already serializes updaters.

**Suggested change.** Install and verify first, then take the writer lock only for clean, activate and clean. I did not change it: the lock tests are Linux-only and skip here.

### F4. New startup dependency path: unpinned transitive dependencies (flag)

**What's pinned and what isn't.**
- The installer runs `pip install --only-binary=:all: --isolated … claude-agent-sdk==<latest>` into an AR-owned venv.
- Only the top package is pinned. Every transitive dependency resolves to the newest compatible PyPI release at each startup update, with no `--require-hashes`, no lock and no published digest check.
- By contrast, the Codex and Grok updater checks published digests where they exist.
- `install-report.json` records what was installed, which helps audit but not integrity.

**Why it's flagged.** It is a new runtime dependency path affecting the installed runtime, per the standing rules. The main risks are a compromised or broken upstream dependency release and non-reproducible installs. Options: a constraints or hash lock for known dependencies, or at least surfacing the report's dependency versions in update status.

### F5. The shared Claude login is not tested under concurrent use (risk)

**What changed.** C266 points both roles' `CLAUDE_CONFIG_DIR` at the worker's `.claude` directory. Isolation is otherwise sound:
- `setting_sources=[]`, no plugins or skills, strict MCP, no session persistence;
- separate HOME, workspace and scratch.

**What wasn't tested.** The evidence is sequential `auth status` checks only, with zero model calls. The CLI keeps its OAuth refresh and cache state in that directory, and the worker and reviewer, or two workflows, can run at the same time. Two processes refreshing a token at once, or writing its global config file, is not qualified.

**Suggestion.** Qualify it once with two overlapping calls, or serialize Claude SDK calls per shared config directory.

### F6. Version-gated tool text and fingerprints (maintenance)

- **C247.** Tool 1.3.0's implementation hash includes `ORCHESTRATOR_MANAGEMENT_ACTIONS`, the same list returned by `capabilities`. Adding an action later would silently change saved v43–v45 tool definitions unless the discovery version is bumped too. Freeze a per-version copy of the list.
- **C256.** v45 changes descriptions and fingerprints of `application.orchestrators.manage` and `.create` without bumping their version strings.
  - Replay still resolves the right definition, because each registry is built for its saved discovery version, so this works.
  - It does depart from the earlier "text change implies version bump" convention, which C240 did follow (skill 1.1.0 → 1.2.0).

### F7. Mixed line endings on added lines (cosmetic)

Zero unchanged lines were altered, but some added lines don't match their file's convention:
- `src/agent_rocko/ui/endpoint-settings.js`: lines 446–474 are CRLF in an LF file (C237, plus one line in C265);
- `src/agent_rocko/native_cli_upgrade_worker.py`: lines 309–320 are CRLF in an LF file (C237/C265);
- `src/agent_rocko/endpoint_configuration_service.py`: line 91 is CRLF (C237);
- `src/agent_rocko/mediated_context_rollover.py`: line 33 is LF in a CRLF file (C274).

These are harmless, because Python and JS normalize them. Normalize them at each file's next edit rather than now, since that would change pinned hashes.

Note that `grep` under Git Bash hides CR characters; Python byte counts show them.

### F8. Evidence hygiene

**Coverage gaps, now closed by my runs.**
- **C232 and C247** kept no test logs; their results exist only as prose in JSON.
- **C237.** `endpoint_configuration_service.py` was rewritten at 08:03:51, after its last Python test (07:48:54). `record_progress.py` writes no source, so the cause is unrecorded.
- **C265 and C269.** UI and updater files were edited (12:35, 13:57) after their last saved test log.

**Other.**
- `harness-claude-init-20260930/self-audit.json` gained `root_review` and `receipt` after its manifest was written (08:07 → 08:12).
- C232's interrupted Camoufox download cache (about 479 MB) still remains, as Codex noted.

**Suggested practice.** Always save the test log after the final edit, and write manifests last.

## Priority areas reviewed (no further defects)

**Identity, rollback and learning (C231, C267, C279).** Apart from F1 and F2:
- `recorded_model_identity` reads immutable admission and completion receipts for recursive and nested outputs. Replay uses the reviewer's recorded route, and malformed keys fail before use.
- Instance ownership, leases and route activity stay per load.
- C267 checks only the phase being bound, and that phase remains fully verified.
- C279 correctly makes a zero floor disable its dimension, and validation still requires one non-zero floor. Saved outcomes are stored as hashes and never recomputed, so old decisions are unaffected. Any pre-C279 zero-floor outcome is not re-evaluated; none is known.

**Discovery and preparation (C234–C261).** Everything is version-gated, older catalogs are identical, and saved-run markers are validated on resume. Specifically:
- **Validator:** the pure argument validator runs before approval and on every approve and execute path. It only tightens input.
- **Creation decoder (C235):** it keeps every earlier limit and default.
- **Corrective schema (C236):** it's offered only after a durable no-effect rejection, from trusted names, and is reconstructed on replay.
- **Schema budget (C244/C258):** the larger allowance stays inside the hard schema budget and reply reserve, and saved v1 runs keep 24 KiB.
- **Lookup choices (C251):** the index is capped at 4 KiB and never displaces a schema.
- **Capabilities tool (C254):** it forces its single action.
- **Missing-capsule errors (C258/C261):** they convert only a participant's own error.
- **Turn limit (C250):** it keeps 2.43–2.57 at 8 turns.
- **Approval:** nothing bypasses it.

**CLI and SDK lifecycle and UI truthfulness (C232, C233, C237, C238, C263–C266, C269).** Apart from F3–F5:
- **Codex catalog probe:** strongly isolated, with an empty home, refusal of machine-wide config, bounded frames and time, no server-initiated requests, and a check on Codex's home directory.
- **Help qualification:** gates activation and re-checks without downloading.
- **SDK init checks:** C238/C263 are tight.
- **Runtime store:** the lease covers the whole call, and paths are checked for escapes and symlinks.
- **UI wording:** C269 removed untrue "working version retained" claims, and the new CSS classes exist.
- **Browser check:** availability no longer downloads.

**Connectors (C270).** Everything uses one `RLock`, so the nested acquire is safe. Specifically:
- policy is re-checked after getting a token and again after a refresh, with network calls kept outside the lock;
- refreshes are fenced against the exact credentials they captured;
- disconnect ends pending sign-ins and deletes secrets under the lock;
- a slow token save can't recreate a deleted account;
- an already-sent remote call can't be recalled, as documented.

**Archive search (C274).** Context v14 is additive, and all feature checks use `>= 13`, so no exact-version check misses 14. The recovery reader table is built generically, older reader versions are unchanged, and the search returns exact offsets.

**MCP and ACP (C277/C278).**
- one bounded input queue;
- one prompt per connection, with a busy reply to any other;
- cancel stays on the control thread;
- the admission handshake fires only after the prompt is registered;
- `close()` blocks late admission and cancels active work under one lock;
- the writer is locked and handles partial raw writes;
- the MCP framing change (oversized input now fails immediately) is covered by C277's final check.

The input thread's pipe read can't be interrupted portably, as the roadmap states.

## Changes

- **No source, test, ledger or evidence file was modified.**
- **New files only:** this report and `artifacts/maintenance/claude-harness-c230-c279-review-20260930/`, whose six files and README are hashed in that README.

Codex: please record this audit as a new receipt. It contains new test evidence (310 Python and 90 UI cases on final bytes) and one reproduction. F1 should be resolved before relying on user-named `lmstudio` routes. F2–F6 are for Codex to schedule.
