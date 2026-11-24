# Local inference engines: C421–C425 audit follow-up

This is the current follow-up to `2026-10-03-CLAUDE-LOCAL-ENGINES-C421-C425-AUDIT.md`. Earlier sealed packets are historical evidence and were not changed. Read this file for the corrected status.

## Changes and checks

| Finding | Outcome |
|---|---|
| D1: creative/speech plugin patched inference vLLM | New vLLM workers receive an empty `VLLM_PLUGINS` allowlist. The real server received that environment, and the API server/engine logs contain no installed-patch markers. |
| D2: utilization exceeded AR's reservation | Both planning and loading reject the allocation before resolving a runtime or claiming resources. The check uses current physical GPU totals, rounded up, plus the broker's total. A smaller policy budget cannot hide a larger physical GPU. Every selected GPU is checked. |
| D3: repeated full checkpoint verification | One in-memory, five-minute cache reuses the most recent verified snapshot only when bounded path/stat metadata, including change times and receipts, is unchanged. Linux plan/load verified the real checkpoint once. Windows always rehashes because its ctime is creation time. Runtime qualification and remote-code review remain live checks. |
| D4: default prefix caching off | New option objects and the UI default to on. An explicitly saved false remains false and compiles to `--no-enable-prefix-caching`. The fresh live run used on. |
| D5: blanket qualification claim | UI now says “engine controls”; it labels native TurboQuant experimental and explains GPU/attention restrictions. Reviewed plans carry and display TurboQuant and prefix-cache qualification warnings. |
| D6: missed hybrid conventions | Added the audited Jamba, Zamba, Bamba, Falcon-H1, MiniMax, LFM2 and RecurrentGemma configuration conventions. The refusal is AR's qualification policy, not a claim that upstream vLLM universally cannot support those models. |
| D7: checkpoint completeness | Numbered shard families must contain every shard, even without an index. A complete safetensors checkpoint does not require an unused PyTorch index. Existing index/path checks remain. |
| D8: reviewer alias bypass | Native routes retain transport identity as well as stable content identity. A generic endpoint naming the same worker and another native load of the same fingerprint both conflict. |
| D9: receipts and content identity | Snapshot payloads are hashed, including SHA-256-named blobs; available download receipts must match bytes, digest and binding. Receipts and partial downloads are excluded from model identity. Receipt timestamp changes cannot make a new model identity. The inventory example now distinguishes snapshot checks from GGUF receipt reuse. Published API files regenerate exactly. |
| D10: registration proof limits | The helper now verifies the pip wrapper's direct interpreter and exact entrypoint structure. Its review inventories installed vLLM plugins without importing them and records the empty inference allowlist. It still does not claim to hash every transitive dependency or detect every extra package file. |
| R2 / R3 / T1 | WSL detection also checks kernel version; llama slot readback is labelled as potentially sharing the KV pool; the sampler test no longer depends on an unmocked host nvcc path. |

No dependency/catalog, routing policy or model-tool schema changed. No new fork, model download, app package, installation or activation was performed. vLLM's existing maintenance registration stayed at revision 49; this slice did not alter component state. Tests use an injected GPU observer; the real run used the production physical inventory and the real component authority.

## Verification

- Final targeted Python checks: **157 passed, 1 Windows skip**, in 25.01 seconds. The skipped POSIX expiry behavior was checked directly inside AR's Linux distro, together with reuse, receipt changes and same-size corruption with restored mtime.
- Final UI checks: **56 passed**. They exercise reviewed load configuration, the prefix default and displayed qualification warnings. This slice did not launch the installed UI or take a fresh screenshot; the changes are labels, defaults and warning text.
- Published API checks: **9 passed** after final regeneration with all 120 product schemas present. Self-audit caught that regenerating into an empty temporary folder had omitted existing schema entries; the corrected package retains them. App source matches its final test fingerprints; contracts have their own later check.
- Ruff: clean on the changed production Python modules and new regression file.
- Registration review: all **4,834** installed payload files still match the qualified wheel; the real **181-byte** console wrapper passed verification. The plugin inventory correctly identifies vllm-omni as installed but excluded.
- Source self-audit checks final test fingerprints, prior receipt chains, unchanged line endings, duplicate definitions, generated contracts and the old sealed manifests. Its machine result is in the packet.

Initial regression failures and the first combined test log are retained. They caught a Windows cache assumption and a fixture creating the same directory twice. A one-time edit script also required reconstruction from its saved originals after chained replacements undid a follow-up. Final checks ran after that correction. No model call used those earlier drafts.

The live run preceded a final newline-only restoration. Runtime behavior did not change; source tests and fingerprints were checked again after it. The model run was not repeated for formatting.

## One fresh isolated vLLM run

Using the existing UI-downloaded **Qwen2.5-0.5B-Instruct** checkpoint, the production fleet, resource broker, containment, component authority and installed vLLM:

- Ordinary KV, **four configured 16K slots**, prefix caching on, 30% utilization, 8 GiB reservation on the 3090 only.
- All **four exact tool calls and four exact marker answers passed**; eight completed calls are retained in a coherent database backup.
- Plan preparation: **15.98 seconds**. Total plan/load readiness: **149.92 seconds**. Four-worker call phase: **2.63 seconds**.
- Peak sampled 3090 use: **7,631 MiB**. Shutdown clean; no owned processes or leases left; 3090 back to zero MiB. The 3060's outside workload was not used.
- The model snapshot was fully verified **once**, not twice. The contained server environment has an empty plugin allowlist; the engine log has zero installed-patch markers.

This proves the isolated ordinary-cache tool protocol and configured concurrency, not full 16K prompt occupancy, autonomous coding, or all vLLM models/cache formats. No stock/Buun matrix or TurboQuant quality test was repeated.

## Corrected qualification and remaining work

The previous C425 vLLM results included vllm-omni patches. They remain authentic observations of that environment, but do not qualify isolated vLLM. The fresh ordinary-cache result above replaces that qualification claim.

TurboQuant remains experimental. The earlier logs support **2.53× more KV tokens at the same allocation**, with calls about **1.5× slower**; one invented tool path still prevents a quality pass. They do not prove an isolated TurboQuant configuration. Buun VBR's 131K runtime readback is a shared pool, not four independent 131K request budgets.

Still open, with no completion claim:

1. **Cold-start import/preparation latency**: the isolated run still costs about 150 seconds. Removing the duplicate hash is proven; a general startup speedup is not. Profile the remaining CPU phase before selecting a bounded change.
2. **Durable vLLM delivery and restart acceptance**: the current immutable selection still excludes vLLM. Maintenance registration is cleared by normal startup reconciliation. Deliver through the component lifecycle; do not counterfeit the frozen selection. No whole-app build is authorized by this slice.
3. **Explicit upstream engine update discovery/qualification**: existing engines compare against qualified catalog targets. There is no general “install latest upstream” inference updater; CLI updater behavior is separate.
4. **Additional qualification only when needed for the pool**: isolated TurboQuant quality, near-full context, larger vLLM checkpoints, CUDA-toolkit/FlashInfer hosts and unbuilt Rotor/Prism. Stock CPU was not exercised here. No additional forks are needed.
5. Model identity is not a universal model-family equivalence proof across providers, quantizations or differently bound snapshots. Existing generic/native endpoint and exact native fingerprint checks are covered; do not claim broader independence.

## Reference index / handoff

Receipts **C426** (audit), **C427** (source fixes), **C428** (fresh runtime result) are in `docs/reports/audits/2026-09-26-four-donor/work-ledger.json`.

Current evidence: `artifacts/maintenance/local-engine-audit-fixes-20261003/`.

- `source-changes.json`, `source-review.diff`, `originals/`, `self-audit.json`, `manifest.json`: complete change index, originals and integrity checks.
- `python-final.txt`, `python-final-identities.json`, `ui-final.txt`, `ui-final-identities.json`, `lint-final.txt`, `lint-final-identities.json`, `contracts-final.txt`, `contracts-final-identities.json`: final checks and source fingerprints at execution.
- `linux_cache_check.py`, `linux-cache-check.json`: no-model Linux cache/integrity checks.
- `registration-review.json`: exact installed payload, wrapper and plugin inventory proof; read-only.
- `isolated_probe.py`, `vllm-4x16k-isolated-prefix.json`, `vllm-4x16k-isolated-prefix.engine.log`, `durable-invocations.json`, `vllm-4x16k-isolated-prefix.model-routes.sqlite3`, `live-evidence-check.json`: fresh runtime evidence. Open the saved SQLite database with `immutable=1` so audit reads do not create side files.
- `apply_fixes.py`, `prepare_probe.py`, `collect_live_evidence.py`, `run_checks.py`, `seal_packet.py`: records of this operation; do not rerun edit or sealing scripts over subsequent work.
- New regression file: `tests/foundation/test_local_engine_audit_fixes.py`. All other changed code/tests/contracts are itemized in `source-changes.json`.

Read-only prior references: the Claude audit and its evidence directory; `2026-10-03-LOCAL-INFERENCE-READINESS.md`; `2026-10-03-LOCAL-VLLM-RUNTIME-TESTS.md`; `2026-10-03-LOCAL-ENGINES-C421-C425-CLAUDE-AUDIT-BRIEF.md`. Their sealed packets remain unchanged.
