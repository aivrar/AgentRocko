# C147 harness audit checkpoint — 2026-09-28

**C148 update:** [Claude audit complete](2026-09-28-CLAUDE-HARNESS-C147-AUDIT.md): no defects or changes. Recorded in the canonical ledger. Pending-review statements below describe the original checkpoint and are superseded. Only Buun is live-qualified; other local runtimes and installed acceptance remain separate.

Use the [canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) and
[work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
C140-C145 independent review is accepted as C146. This is the next bounded slice.

## Review target

One production change: `src/agent_rocko/model_request_context.py` uses an explicit
object schema for tool-free native-local JSON requests. The current Buun runtime
emits Markdown-fenced coordinates with bare json_object mode. AR already rejects
that correctly; this change improves the generation request, not the parser.

One changed test file: `tests/foundation/test_model_request_context.py`. Check
native and LM Studio JSON answers, unchanged local tool modes and text requests,
and preservation of hosted wire compatibility. No tools or privileges were added.

## Evidence

Everything is under
`artifacts/maintenance/harness-vision-qualification-20260928/`:

- [RESULTS.md](artifacts/maintenance/harness-vision-qualification-20260928/RESULTS.md):
  findings, exact limits, passing tests and honest test-driver mistakes/time costs.
- `source-identities.json`, `source.diff`, `originals/`: exact two-file changes.
- `regression-before.txt`, `adjacent-before.txt`, `focused-tests.txt`, `lint.txt`.
- `attempt3/`: real original failure; valid OCR then rejected fenced grounding.
- `attempt4/`: captured requests/responses, result, logs and before/after screenshots.
- `probe_schema.py`: test-only hypothesis; `verify_fixed.py`: edited-source check
  without that request override; `debugger-commands.txt`: exact debugger sequence.
- `verified-evidence.json`, `final-process-state.json`: result and cleanup checks.
- `attempt1/`, `attempt2/`: setup mistakes before inference, both cleaned up.

Real Buun/Qwen/projector at 16K/one slot: OCR succeeds, strict grounding hits the
button, confirmed click changes its label. Source-fixed locate 1.206s. 56 focused
tests pass in 9.94s; lint passes. No claims of a full suite, every visual task, 8K
grounding, model-owned browser planning, native-window UI or installed acceptance.

## Rules and remaining work

Harness only, assistant directly fixes it. No speculative cleanup, refactoring,
new model campaign or repeated accepted tests. Preserve dirty work and exact line
endings; use saved hashes, not a clean Git assumption. Do not replay one-time test
drivers/receipt scripts or modify historical result identities.

No app build, package, install or activation without user permission. Keep the
installed guardian stopped until native rollback repairs receive authorized
delivery. AR WSL is stopped; user Omni/LM Studio were left alone. No downloaded
models or credentials were introduced. The native/candidate/startup acceptance
and externally blocked platform work remain open. Independent C147 review is pending.
