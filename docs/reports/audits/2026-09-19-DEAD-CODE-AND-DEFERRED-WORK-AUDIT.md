# Dead code and deferred-work audit — 2026-09-19

Status: audit completed; subsequent authorized cleanup removed DC19-01 through
DC19-07 from the source tree. Bugs and deferred features remain unmodified.

Cleanup: six files, eight listed symbols plus the regex constant made unused by
DC19-03, 142 net lines removed. Shared/live UI paths and provenance-bound DC19-08/09
remain intact. Original files and the exact cleanup diff are retained under
`artifacts/maintenance/dead-code-cleanup-20260919-*`. No installation/restart.

Validation: 47 backend tests and 54 UI tests passed; JavaScript syntax and focused
Ruff checks passed. Six donor-index tests failed. Re-executing those tests with the
exact pre-cleanup module reproduced the same six failures and assertion messages:
`production policy/service basis differs from reviewed truth`. Recorded as
BUG19-03 for later investigation; not repaired or suppressed during cleanup.

The useful cleanup is small and targeted. There is no evidence supporting wholesale
deletion of a subsystem. Much of the apparently old code is retained donor evidence,
an intentionally unsupported feature, a public interface, or a dynamic registration.

## Scope and confidence

Static inventory/reference analysis covered 1,709 code/configuration files across
`src`, `engines`, `native`, `packaging`, `scripts`, root import shims, `config`,
`contracts`, and tests. This includes 484 main-source files, 50 engine files,
34 native files, 46 packaging files, 204 preserved donor Python files, and 625 test
files (including packaged self-build tests). Generated builds, installed runtime
disks, caches, and historical QA copies were excluded from live-code reachability.

Checks: Python AST parsing, identifier occurrence analysis across these trees,
simple unreachable-statement detection, exact duplicate source-file detection,
focused Ruff unused/undefined-name checks on maintained Python trees, and manual
review of candidate bodies, UI routing, native backend selection, and feature
disposition records. No Python syntax errors or exact duplicate main-source files
were found. Ruff reported one unused import and no selected undefined-name errors.
Engine and preserved-donor code was included in AST/reference review, not the
maintained-code Ruff result.

This is a repository-wide static audit with focused manual follow-up, **not a
line-by-line correctness proof or runtime qualification of every library/backend**.
Single-occurrence symbols are leads, not automatic deletion instructions. No model
trials, installs, full test-suite runs, or application restarts were needed.

## High-confidence cleanup candidates

These eight symbols formed seven small cleanup groups, now removed by the
subsequent authorized cleanup. Locations below refer to the pre-cleanup source.
Before applying deletions, check the focused affected tests and any exported API
commitments; this audit does not claim deletion tests have passed.

| ID | Location | Evidence and recommendation |
| --- | --- | --- |
| DC19-01 | `src/agent_rocko/agent_graph_checkpoint.py:5` | `AgentGraphArchive` import is unused (Ruff F401). Keep `ARCHIVE_MEDIA_TYPE` and `_reference`, which are used. Check accidental external re-export expectations before deleting the import. |
| DC19-02 | `src/agent_rocko/finished_media_contracts.py:159` | `_optional_number` has only its definition across code/config/tests. Ordinary `_number` validation is live. Remove only the unused helper. |
| DC19-03 | `src/agent_rocko/four_donor_behavior_index.py:168` | `_sha256_value` has only its definition. Preserve the behavior-index module and its other validators. |
| DC19-04 | `src/audiogen/synth/voices/sfx.py:26` | `_amp_env` has only its definition. It is a plain private helper, not a registered voice. |
| DC19-05 | `src/audiogen/patterns/drums.py:23` | `_import_dyn_mult` has only its definition. `_vel` already imports the dynamics mapping directly. Registered drum patterns remain live. |
| DC19-06 | `src/agent_rocko/ui/app.js:4823` and `:4566` | `renderModelsLoaded` has no caller; its sole callee `renderModelsLoadedSnapshot` is referenced only by that dead wrapper. The actual `models.loaded` mount uses `modelWorkspaceRenderers.loaded` at line 8995. Remove this obsolete two-function chain, not the current Loaded Models workspace. Shared `mountModelsSupplemental`, runtime headers, and route renderer remain used. |
| DC19-07 | `src/agent_rocko/ui/app.js:7690` | `renderOrchestratorReserved` has only its declaration. Actual orchestrator tabs mount through the lazy renderer factory. Do not remove the shared `reservedPanel`/`renderReserved` fallback. |

## Dead at runtime, but preserve or qualify before removing

- **DC19-08 — old native stub backend:** `native/windows_host/src/linux/stub_backend.c`
  implements only unavailable responses. `linux_backend_create_stub` has a declaration
  and definition but no source caller; `detect.c` selects real constructors instead.
  CMake still includes this source at line 23. This is a coherent future cleanup of
  the file, declaration, and CMake entry, but native build provenance also records the
  source (`config/product/native-host-build-receipt.json`). Rebuild/requalify and
  regenerate provenance together; do not silently delete the recorded file.
- **DC19-09 — intentionally unreachable TTS installers:**
  `engines/tts_server/server/tts_api_server.py:4299` and `:4529` raise before their
  retained installer bodies (`:4308`, `:4538`). Both explicitly say they are donor
  evidence and must never execute. This is genuine unreachable code, but deleting
  it as ordinary debris would discard retained port evidence. If separated later,
  preserve provenance in a dedicated archival location and keep the rejection guards.
- Public helpers such as `reference_client.wait_operation`,
  `learned_artifact_authority.canary_snapshot`, and `work_path` steering helpers lack
  detected internal callers. They are **not proven disposable**: public APIs may be
  used by downstream callers. No deletion recommendation without an API decision.

## Unfinished or deliberately unavailable features to retain

| ID | Evidence | Recorded gap |
| --- | --- | --- |
| GAP19-01 | `src/agent_rocko/ui/governance-workspaces.js:571` | UI schedule create/update controls are intentionally withheld pending a precise browser date/time adapter. Due-schedule dispatch exists. This is a user-control gap, not dead scheduling code. |
| GAP19-02 | `src/audiogen/synth/voices/__init__.py:8` | Granular sample resynthesis is explicitly unimplemented roadmap work. Other synthesis/SFX voices exist. |
| GAP19-03 | `src/agent_rocko/omni_private_worker.py:577` | AnyGPT rejects audio/image/video input; the transferred route currently supports text. Preserve the explicit guard. |
| GAP19-04 | `src/agent_rocko/omni_private_worker.py:587` | MiniCPM-O video input is marked unsupported. This does not mean its chat/speech routes are missing. |
| GAP19-05 | `src/agent_rocko/omni_private_worker.py:600` | Moshi chat is explicitly unavailable because a full-duplex audio stream is not qualified. |
| GAP19-06 | `config/product/creative-donor-transfer.json:207`; `config/product/comfy-custom-node-payload.json` | Comfy Omni bridge custom nodes remain `preserved-unbound`; source preservation is not executable integration. Qualification of the checkout/dependencies/replacement gateway contract remains separate work. |
| GAP19-07 | `config/product/creative-donor-transfer.json:359` | Remaining generated/mix media, zero/multi-clip audio-track resolution, and broader production effects are still `preserved-unbound`. The record distinguishes already bound subsets. Do not count the full video-editor donor as finished or delete those retained sources. |
| GAP19-08 | `native/windows_host/src/bridge/http_bridge.c:294` | POSIX native HTTP bridge rejects HTTPS; TLS is explicitly a TODO. Windows uses WinHTTP and is not affected by this particular limitation. |

The general UI reserved-panel fallback is defensive plumbing, not proof that a
particular current tab is unfinished. Likewise, ACE-Step `NotImplementedError`
branches at `engines/omni/server/ace_step_loaders.py:833` and `:892` report missing
upstream methods/attributes after attempts to adapt them; they are compatibility
failure guards, not empty implementations to remove.

## Bugs and mismatches noted, not fixed

- **BUG19-01 — build-pruning retention risk (high):**
  `packaging/prune-build-artifacts.ps1:75` selects every portable directory outside
  its `AgentRocko-*`/rollback naming patterns; that includes current `native-health197`
  and `native-guardian171` generations. Its generated-directory selection also includes
  `portable-work` at line 96 without checking registered WSL ownership. The preceding
  cleanup verified a registered distro under that directory. Do not run its apply
  mode unchanged. Required future repair: preserve actual current/rollback identities
  and reject registered/in-use roots, with link-aware path checks. No deletion or
  unregister was attempted by this audit.
- **BUG19-02 — stale native backend descriptions (low):**
  `native/windows_host/src/linux/backend_types.h:34`, `detect.h:11`, and `detect.c:38`
  describe WHPX/TinyEMU as future/stub behavior. Real implementations and constructors
  exist (`whpx_backend.c:1575`, `tinyemu_backend.c:496`, `detect.c:166–179`). These
  comments can mislead future audits into deleting working fallback code.
- **Existing harness blockers remain open:** adaptive archive-page budgeting
  (A435-02/A424-01), restricted-regex guidance (A435-01), off-page agent navigation
  (A434-02), and the recent-workflow focus issue (A414-02). This static cleanup audit
  neither fixes nor supplies a new live reproduction of those findings.

## Keep list and next boundary

Keep root Python import shims (they preserve canonical class identity), protocol
methods and exception classes with empty bodies, AST visitor/HTTP handler callbacks,
registered audio patterns, lazy UI renderers, versioned replay code, preserved donor
trees, native platform branches, and packaged self-build tests. Their apparent lack
of direct callers is not reliable evidence of dead code.

DC19-01 through DC19-07 have now been cleaned up with focused checks as noted above. Handle native provenance cleanup, donor archival changes, and all
bug/feature work as separate explicit changes. No broad renaming or refactoring is
needed to remove the identified dead helpers.

Evidence: `artifacts/maintenance/code-audit-20260919-{static,coverage,ruff}.json`;
the scan helper and marker output are alongside them. Raw candidates contain
known false positives and must not be used as an automated deletion list.
