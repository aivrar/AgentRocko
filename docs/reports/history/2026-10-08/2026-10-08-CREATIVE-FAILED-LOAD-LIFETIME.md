# C780: collect failed model loads after releasing traceback references

The shadow auditor's CL-71 finding is reproduced and corrected. A loader or placement validator can retain its candidate in finished traceback frames while the cleanup helper collects and empties CUDA caches. Clearing only the top-level candidate or traceback misses wrapped errors.

The generic Omni load failure path now clears finished frame locals across the original exception, cause/context and exception-group graph, with cycle protection, before the existing held-lock cleanup. It preserves the original error type/message/traceback structure and re-raises it. The nonreentrant load lock is never reacquired. Successful loads, owned-folder checks, admission and permissions are unchanged. The engine source-transfer receipt updates only this deliberate worker hash. This changes the next Omni component identity; no application build, installed replacement or live native memory measurement occurred.

Four real GC/weakref tests fail on the old source for validation, direct load failure, chained failure and a cyclic exception-group graph. All four now establish that the candidate is unreachable at cleanup collection. The final nine lifetime/cleanup tests pass, including successful load/unload and exact private-folder/neighbor preservation. Four transfer checks also pass. Ruff reports the same pre-existing unused config.MODELS_DIR import in original and final source and no new findings. Every unchanged line retains exact bytes. These are isolated source tests, not a CUDA allocator or peak-memory benchmark. A native refused-load retry qualification is still separate.

Audit recorded: shadow_auditor/mail_archive/main_coder_read/for_main_coder_20261008_235059.md and its linked C776-C779 combined report were read and archived; their SHA-256 identities are in audit-reference.json. Prior C776-C779 results remain qualified only at their reported scope.

Provenance correction to C778: tests/foundation/test_omni_ace_advanced_controls.py's original SHA256 3aa341f5d0aeae875cd1c719229967fd4203a0243e25409ce1459f8b5ccff921 exactly matches C036 added_source_files. C778's source_changes-only lookup missed it. The other two disclosed test baselines and C779 planner baseline still have no matching earlier receipt. Historical sealed reports/receipts remain unchanged; this is the prospective correction. New recording searches both receipt collections.

The separate 48-second story is active on its existing source process. This worker-only correction does not interrupt or qualify that production. The full creative operation continues.

Evidence: artifacts/maintenance/creative-failed-load-lifetime-20261008/manifest.json.

