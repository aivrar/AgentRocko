# Claude audit 3 - Codex four-donor work C013-C044

Date 2026-09-27. Scope: the new source code recorded in receipts C013-C044 of the [four-donor ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), reviewed for gaps, bugs and resource traps. Entry point was [2026-09-27-FOUR-DONOR-50PCT-CLAUDE-HANDOFF.md](2026-09-27-FOUR-DONOR-50PCT-CLAUDE-HANDOFF.md).

**Source only. Nothing here is built, installed or activated.** No rebuild, activation, Rocko restart, WSL stop or runtime change. The frozen candidate `build/portable/AgentRocko-0.1.0-20260926-082339`, `guardian-state` and `port19-final-readiness` were only read, as the diff baseline. The ledger was not edited. Codex should append a receipt for the files below instead of refreshing hashes.

## 1. Method

- The review baseline is the frozen PORT19 candidate. 95 of Codex's 111 recorded files matched their C0xx `before_sha256` there exactly. The rest were new files or already carried my earlier audit fixes, which I separated out. Per-file diffs: 14.8k changed lines, in the scratchpad (not retained).
- Read in full, or all added lines:
  - All Python backend changes in C013-C044.
  - New modules:
    - `comfy_output_ownership`
    - `comfy_start_options`
    - `omni_result_spool`
    - `omni_model_assets`
    - `model_images`
    - `browser_vision`
    - `conversation_branches`
    - `tts_diagnostics`
    - `tts_precision`
  - The TTS engine changes: `job_manager`, `worker_manager`, `worker_registry`, `tts_api_server`.
  - The Omni engine loaders.
- UI (JS) diffs: scanned for timers, listeners, object URLs, polling, storage and unbounded state. Key new modules were read: `tts-voice-batch`, `vme-json-studio`, and the processor-options validator.
- All four original source files matched Codex's last receipted after-hashes (C024, C024, C040, C033) before I changed them. The provenance chain is clean.

Checked and found sound, with no change needed:

- **C015:** Comfy per-operation output prefixes and exact receipt-verified cleanup.
- **C016:** VME unreadable-project quarantine.
- **C018/C020/C021:** vLLM bounds, projector references, and saved setups (bounded 64 per principal, 256 total).
- **C026:** model image preparation (decompression-bomb guarded, 16 MP cap, two-image cap).
- **C028:** workspace index reads (no fd leaks, link checks).
- **C029:** conversation branches (bounded copies, retry-safe creation).
- **C041:** Comfy startup flags. Every forced and optional flag exists in the qualified `comfy/cli_args.py`.
- **C042:** mask binding.
- **C043/C044:** JSON studio. Bounded diff and drafts, timers cleared.
- **UI panel disposal.** Audition, abort controllers and object URLs are released.

## 2. Findings fixed in working source

| ID | Receipt | Severity | Defect | Fix |
|---|---|---|---|---|
| X1 | C024 | **High** | Pinned public-HTTPS downloads connected only to `sorted(addresses)[0]`, with no fallback. `huggingface.co` resolves to IPv6 CloudFront addresses that sort first (observed live: `2600:9000:...`). On a distro without an IPv6 route (the WSL2 NAT default), every Model Hub download would fail on every retry. This covers Hugging Face files as well as direct URLs, because both use `_open`. C024 RESULTS says no real remote download was run. | Keep the resolver's order, deduplicated. The resolver already ranks reachable destinations first. Try each validated public address in turn. A TLS failure is still fatal; only a connect failure moves on. |
| X2 | C013 | Medium | Each TTS worker owns a `BoundedSubprocessLogFile` monitor thread (5 s poll). `_force_kill` stops it, but the gateway's `_finalize_worker` does not. That function handles an inference-timeout kill and a worker whose process died during inference. It closed the handle and unregistered the worker, so one monitor thread leaked per such worker for the gateway's lifetime. | New `_stop_worker_log` stops the monitor. If it cannot stop, the worker stays registered as `dead` (port and log path kept), matching `_force_kill`'s rule, and the health loop retries. |
| X3 | C017 | Medium-High | Generic Omni result slots (32) leaked permanently, after which **all** generic Omni generation was refused with "recover or cancel unfinished operations first". (a) Cancel never released a slot. (b) An operation interrupted by an app restart stays `reserved` with an empty slot: `recover` answered 409 and kept it, and `cancel` cannot reach a worker that no longer exists. | (a) Cancel releases the slot, including when the operation is already terminal. (b) `recover` marks a reserved operation created before this service instance started as `indeterminate`, the same rule MiniMax already applies, and frees its empty slot. An `indeterminate` operation without a response also frees its empty slot. A slot holding a completed response is never dropped by recover, and a reserved operation from this process is left alone. Also, a cancel that races a returning call no longer turns into an error: `retain_result` accepts that cancel released the slot. |
| X4 | C024 | Medium | A direct-URL download that completed but failed import left the full staging `direct/<plan>/transfer.bin` behind. Causes: non-GGUF content, a cancel during import, or the artifact store full or failing. No receipt names that file, and stale cleanup only matches `transfer.bin.part`, so up to the reviewed byte ceiling (potentially tens of GB) was stranded and invisible per failure. | Staging is removed whenever the import does not complete; the original error is still raised. |

Scripts (single-use records, not replayable): `artifacts/maintenance/port19-claude-audit3/fix_x1_pinned_download_fallback.py`, `fix_x2_tts_finalize_log_monitor.py`, `fix_x3_omni_result_slots.py`, `fix_x4_direct_download_staging.py`, and the helper `_patch.py`. The helper preserves line endings per anchor, because `tts_api_server.py` mixes CRLF and LF. Originals are in `originals/`. The combined diff is `source-fixes.diff` (6 files); `git apply --check -R` passes.

## 3. Findings that need a decision (not changed)

- **D1 - C013, High resource. TTS temp jobs are never reclaimed automatically.** C013 deliberately changed `cleanup_old_jobs` and orphan cleanup to skip any directory that has a `job.json`. Every AR synthesis creates a `temp_` job (audio, chunks, captions), and those now stay until a person confirms `job_delete` for each job, one at a time. The periodic sweep from audit 2 (A2) therefore reclaims almost nothing. The installed build still does startup reclamation, so this is a disk-growth regression at the next delivery.
  - Codex's reason is valid: a donor "not running" status is not an AR import acknowledgement.
  - Recommended: reclaim when AR's own durable TTS operation is terminal and its artifacts are committed, as audit-2 A1 does for MiniMax. That means AR issues the delete after import, or a retention window after AR's completion receipt. Otherwise, bulk "delete imported jobs" at minimum.
- **D2 - C014, Medium availability. A single malformed stream halts all workflow completion delivery.** C014 removed the per-descriptor catch in `_scan`, so any non-transient error on one stream halts dispatch for every workflow. Examples: a missing `root_id`, an empty stream, or an integrity error. The UI says "restart Rocko", but the same stream re-halts it after restart, and the user cannot repair event-store records.
  - Recommended: skip and record the bad stream in a bounded set with a visible reason, and keep delivering the others.
  - This needs a UI health-state decision, because the client accepts only `running/retrying/failed/stopping/stopped`.
- **D3 - C025, Medium resource. Manual package-file import can leave an invisible full-size copy.** `upload_file` stores the verified bytes in the shared artifact store with no reference, then copies them into the pack cache. Installing the pack reuses that store copy by content address, and uninstalling deletes it, so the normal path is fine.
  - If the import finishes but the pack is never installed, the copy is unreferenced. Its type is `application/octet-stream`, which is outside the Library retention scan, so it is never listed or reclaimed. These files are model weights of 1-27 GB.
  - Recommended: a time-limited retained reference that the install then takes over, or staging straight into the pack cache.

## 4. Lower-severity observations (recorded only)

- **L1 (C013).** Worker logs are now named per incarnation (`worker_<model>-<uuid>.log`). Startup pruning keeps 50 `worker_*.log` files but ignores rotation archives `worker_*.log.N`, which are orphaned when their base file is pruned. Archives appear only above 64 MiB, so growth is slow.
- **L2 (C040).** Registered Omni custom assets are hard links to Hub files. If the Hub source file disappears, `remove` refuses, because `resolve_downloaded_file` raises. The linked bytes then cannot be removed in the app.
- **L3 (C026).** Every screenshot-based vision `describe`/`locate` stores a PNG in the product store. It is visible and deletable in the Media Library, but an agent loop accumulates them.
- **L4 (C017).** `*.private-results.sqlite3` never shrinks (no `auto_vacuum`/VACUUM). It is capped by `max_page_count` at about 2 GiB after a burst of large responses.
- **L5 (C032).** `read_speech_log` fails the whole tail with HTTP 400 if one line's redacted JSON preview is cut at 6000 bytes. That needs about 1000 control characters in one line, so it is practically negligible.
- **L6 (C038).** The Simple Mode planner may pick a duration above the 240 s result-transport limit. It is rejected after planning, not after diffusion; the user must set a duration.
- **L7 (C017).** Cancelling a generic Omni operation whose worker no longer exists still fails, because `abort` raises for an unmanaged worker. After X3, `recover` is the working cleanup for those operations.

## 5. Flags

- **Native code:** none.
- **Dependencies:** none.
- **Catalogs:** none edited.
- **TTS engine file changed (X2):** `engines/tts_server/server/tts_api_server.py`. This changes the TTS engine component identity at the next catalog update, as the pause handoff already notes for C013/C030-C033.
- **Stored-data compatibility:** no schema change. X3 only uses existing Omni operation states: `reserved`→`indeterminate` on recover of a pre-start operation, and slot-row deletion.
- **Ledger:** the four source files now differ from their last receipted after-hashes (C024 twice, C040, C033). Codex should append a receipt citing this handoff rather than rewrite earlier ones.

### Ready-to-append receipt data (for Codex)

`validate_work.py` fingerprints three of these files in its review records: `tts-route-review`, `omni-route-review`/`omni-control-review`, `tq-route-review`/`tq-control-review` and `control-review-findings`. It will report "Review source drift" until a receipt covers this change. The chain below runs from Codex's last receipted state to the state immediately after my fixes.

Codex has since edited `tts_api_server.py` (01:12) and `omni_application_services.py` (01:09) on top of my fixes, which are still present. Its own next receipt continues from these after-hashes.

```json
{"source_changes": [
 {"path": "engines/tts_server/server/tts_api_server.py", "before_sha256": "439540e06cdcc92127f1977871f76d75755dac63fa813db23f020931029fc6b8", "after_sha256": "89942132580bd0632ff5f95400c72dfaeee0276f8d5e00fd20deff62d46b7888"},
 {"path": "src/agent_rocko/model_hub.py", "before_sha256": "1b3409848c3da3a53e7dafbab98d81eca92e21e8858aa5a413ae674f0d6e19a8", "after_sha256": "58c1b556db860e8903675f0049b60bdf5ca3101a7cb74f0c42174c2b4107882f"},
 {"path": "src/agent_rocko/model_hub_download_worker.py", "before_sha256": "a5210615296b6485692147dde0f81665493198f71fcc0c636a09b9ab7097ca26", "after_sha256": "bc05612444f281b4471361b1970f4a85e34ab1acdba972b581e7175e3494a57a"},
 {"path": "src/agent_rocko/omni_application_services.py", "before_sha256": "9c61eeefa4976bbf57549c4184bc45ffcdc26e32053b9e62fb40d5f5b9bddd73", "after_sha256": "4a808eed3de26e731fc66b5f991477529f056ea685b1c415f5a757cec7e90e88"},
 {"path": "tests/foundation/test_model_hub_direct.py", "before_sha256": "eb408f9aeccfc0298a62eb8e07fa795b217fe75914599fb27896f298dc1c4759", "after_sha256": "57011d017ca5f730352d17f4f9f586d2cccff7ea04d5757730e76cf5b9736bd7"}],
 "added_source_files": [
 {"path": "tests/foundation/test_claude_audit3_fixes.py", "sha256": "dcae71a4075c6aad1d14bc1fd4b74f9dde86bcfef7e57d400da6b31a876fee21"}]}
```

## 6. Changed files

| File | Fix |
|---|---|
| `src/agent_rocko/model_hub_download_worker.py` | X1 |
| `src/agent_rocko/model_hub.py` | X4 |
| `src/agent_rocko/omni_application_services.py` | X3 |
| `engines/tts_server/server/tts_api_server.py` | X2 |
| `tests/foundation/test_model_hub_direct.py` | X1: updated constructor keyword plus one new test. X4: one new parametrized test. |
| `tests/foundation/test_claude_audit3_fixes.py` (new) | X2 and X3 regressions |
| `artifacts/maintenance/port19-claude-audit3/*` | Scripts, originals, `source-fixes.diff` |

## 7. Test results

All runs used Windows host Python 3.13 with `PYTHONDONTWRITEBYTECODE=1 -p no:cacheprovider -o addopts=""`. Nothing ran in the distro. No model, GPU or network download was involved.

- **Pre-fix proof.** Codex's originals were swapped in place, with an automatic restore:
  - Six new tests fail on the originals: X1, X2 (two cases), X3 cancel and restart-slot, and X4 (two cases).
  - The cancel-race guard for X3 passes on both, as intended: it protects behavior X3 introduces.
  - All pass with the fixes.
  - The restore was verified: `git apply --check -R source-fixes.diff` succeeds against the working tree.
- **New and changed tests:** `test_claude_audit3_fixes.py` 5 passed; `test_model_hub_direct.py` 8 passed.
- **Focused suites:** audit3, audit2, `test_hugging_face_access`, `test_model_hub*`, `test_omni_*.py`, `test_tts_*.py`: **713 passed, 1 skipped, 3 failed** in 193 s.
  - The 3 failures are pre-existing and outside my changes. They are stale evidence fixtures left by Codex C038:
    - `test_omni_source_transfer.py::test_omni_transfer_manifest_matches_source_and_schema`: the SHA of `omni_worker.py` differs from `config/product/omni-source-transfer.json`.
    - `test_omni_source_transfer.py::test_transferred_worker_preserves_12_engines_and_50_private_routes`: C038 added `/infer/ace_simple`, making 51 routes.
    - `test_omni_comfy_lock_inventory.py::test_inventory_is_strict_schema_valid_and_binds_every_evidence_file`: `omni-engines.json` is 16432 bytes against 16422 recorded.
  - Packaging only checks that these manifests exist, but the records must be regenerated or updated by Codex before B10 (B09-04).
- **Ruff:** changed Python files pass; the F/E9 checks on `tts_api_server.py` pass.
- **Not run:** the full suite, UI tests (no JS changed), native tests, and installed or real-network acceptance.

## 8. Unresolved

- Decisions on D1-D3.
- Regenerate or update the Omni source-transfer and Comfy lock-inventory evidence after C038 (three failing fixtures, section 7).
- L1-L7, if wanted.
- Remaining items from earlier audits are unchanged: audit-2 A3/A4 are now addressed by Codex C015/C016, and CR4 is the QEMU deadline (B09-06).
- All fixes await the single B10 build and installed acceptance.
- **X1 in particular should be confirmed with one real Hugging Face download** on the installed distro during B09/B10.

## 9. Follow-up checks run while Codex continued (2026-09-27, about 01:30-02:00)

All checks were read-only against source. No source, ledger, build folder, WSL or app/WebView was touched. Outputs are in `artifacts/maintenance/port19-claude-audit3/checks/`.

1. **UI suite** (`node --test tests/ui/*.test.mjs`, 80 files): **905 tests, 893 passed, 12 failed** (`ui-tests.txt`). All failures are in Codex's in-progress work:
   - **9 failures:** `comfy-preview-panel.js` (new at 01:37, B06-06) sets `element.style.cssText`, and the test fake elements have no `style`.
   - **2 failures:** `creative-workspaces.js:3632` (changed at 01:29) calls `control.querySelectorAll`, which the fake DOM lacks. Real browsers are fine; the fake DOM or code needs updating.
   - **1 failure is a real product defect (urgent):** `config/product/api-examples-v1.json` now has **129** examples, including the new `comfy-workflow-preview`. Both the server (`api_contracts.py:597`, `1 <= len <= 128`) and the UI (`api-client.js` `MAX_EXAMPLES = 128`) reject it.
     - `load_api_examples()` raises `ValueError: API examples must be a bounded non-empty array`.
     - `build_api_contract_application_service_binding()` calls it when the backend builds its services, so the API contract service cannot build. Contract package generation fails too.
     - Fix: raise both caps together, or drop an example.
2. **Ruff over the 122 Codex-changed files:** no bug-class errors.
   - Only style issues: an unused import in `engines/omni/server/omni_worker.py:34` (`config.MODELS_DIR`), two lambda assignments, and one multi-statement line in a test.
   - The `B008` hits are the standard FastAPI dependency pattern. The `B023` hit in `test_comfy_workflow_runtime.py` is harmless, because the closure is used within its own iteration.
3. **Deeper review of the areas I skimmed.** Covered:
   - Python: `mediated_application_services`, `harness_routing`, `orchestrator_fabric`, `context_checkpoint`, `historical_archive`, `harness_context`, `component_application_services`, `inference_model_contracts`, `cli`, `browser_control`.
   - UI: `app.js` bulk and manual import, `model-workspaces.js` (direct URL, model card, saved setups).
   - Nothing that needs a fix beyond the above. Confirmed safe:
     - Model cards render as text; none of the new UI modules use `innerHTML`.
     - Manual pack import is capped at 8 GiB per file in the UI, with a 15-minute finish timeout.
     - Processor options are validated on both client and server.
   - One new observation, **L8 (C026):** `vision.click` requires a byte-identical re-capture of the screen, compared by SHA-256 of the PNG. Any animation, caret blink, spinner or video between locate and click (which includes model inference time) makes the click refuse with "The screen changed". The design is safe, but it will be refused often on live pages. A tolerance design choice is needed, for example comparing a downscaled region around the point.
4. **Live X1 proof** (`x1_live_hf_check.py`, `x1-live-hf.txt`, Windows host, a few KB read). IPv6 connects were forced to fail to simulate a distro without an IPv6 route, then real Hugging Face URLs were opened (`config.json`, plus `model.safetensors`, which redirects to `us.aws.cdn.hf.co`):
   - Codex's original C024 module **fails both**.
   - The fixed module **succeeds for both**, falling back to IPv4.
   - The fixed module also succeeds normally with IPv6 available.
   - `huggingface.co` resolves IPv6-first on this network.
