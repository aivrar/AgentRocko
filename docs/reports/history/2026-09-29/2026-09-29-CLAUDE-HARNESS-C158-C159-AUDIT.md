# Claude audit: harness C158–C159

2026-09-29. This audits `2026-09-29-HARNESS-C158-C159-CLAUDE-AUDIT-HANDOFF.md`:
- C158: the live coding, review and owner-return workflow on policy 2.47;
- C159: primary-role background-work guidance, with policy 2.48.

**Scope and rules followed:**
- No build, compile, test rerun, model, WSL or LM Studio use.
- No source changes. The ledger and Codex's evidence are unchanged.

## Verdict

- **No defects found; no changes made.** This batch is back on the core agent harness.
- **Identity:**
  - all 5 C159 files match their after-hashes, and the saved originals match their before-hashes;
  - every before-hash is the C142 after-hash, so the chain holds;
  - endings are unchanged: four files are CRLF, and `test_harness_routing.py` keeps its 31 lone LF lines;
  - `pyproject.toml` is still `2a7c5871…`.
- **C158 evidence:** all 29 files listed in `verified-evidence.json` re-hash exactly, and `core158/repaired-stats.py` is `60d81b85…`, the hash the owner reported.

## C158: live workflow

- **Owner tool calls** (`verified-tool-results.json`, in order):
  - `create_workflow`, then `run_workflow`, whose `follow_up.action` was `await_notification`;
  - **five** `orchestrators.read {"action":"workflow"}` calls while the workflow was active, **every one** answered with `await_notification`;
  - after completion, one workflow read (`inspect_results`) and one operation read.
- The corrected counter (5 polls, 6 workflow reads) is right. The original zero came from counting only the typed workflow tool, and it is retained, not overwritten.
- **An honest first message.** When the owner's first turn ran out of turns, it did not claim completion: "cannot accurately claim the repair is verified or complete". The delivered completion notification then resumed it, and it reported the saved hash, `local-tests` rc 0 (4/4), and the reviewer's approval.
- **The work itself.** There was one write and one test run, under enforced cgroup containment with clean counters. The saved command is exactly the granted one, and the reviewer used the baseline reader.
- **Driver change.** The only change from C138b is that the observer also waits for a delivered notice on blocked, cancelled or failed status. The owner prompt is unchanged.
- **Cleanup.** The owned LM Studio instance was unloaded and no other instances are loaded. The credential copy was removed and no owned processes remain. AR WSL is stopped and Omni is running. The 3090 is at 6 MiB, and your 3060 workload was untouched.

## C159: primary-role guidance

1. **Only guidance and versions change.**
   - Policy 2.48 and primary role 1.3.
   - `tool_discovery_version_for_binding` maps both 2.47 and 2.48 to discovery 35, so the tool catalogs are identical.
   - `2.47.0` and `2.48.0` appear nowhere else in `src/` or `config/` except the disposition file.
   - `policy-verification.json` confirms authorities, skills, phases and every other role are unchanged.
2. **The text matches what the host does.**
   - The host returns `await_notification` only to the owning capsule, while both the runtime and the delivery service are running, delivery is still pending, and automatic turns remain (`orchestrator_application_services.py:51-65`).
   - The role text is scoped the same way ("for you"). It keeps explicit status requests and controls, and it forbids promising a return the host hasn't confirmed.
   - It restates, at the system level, the guidance each response already carried.

## Observations (no change)

1. **Existing sessions keep 2.47 instructions.** Persisted sessions stay on the policy they were saved with. Moving to 2.48 happens only through the explicit idle-session rebind (`model_harness_runtime.py:1785`), which by design is not a startup migration. The next live observation of polling must use a new session, or an explicitly rebound one, or it will not exercise C159 at all.
2. **If polling persists.** The model ignored the identical per-response instruction five times, so system-level text may not be enough. Codex rightly rejects hard suppression. A cheap, non-restrictive next step would be to mark a repeated active read as "unchanged since your last read at T". Decide only after the next observation.
3. **The one timing failure is on the background path.** `test_workflow_follow_up.py::test_service_handoff_read_and_completion_preserve_background_execution` failed its `entered.wait(5)` (the worker did not start within 5 s) during the 58-test run, then passed alone on both the old and the new policy. Codex did not bump the timeout, which is right. Because this is the exact background-dispatch path, if it recurs, use the retained `diagnose_followup.py` capture to tell load delay apart from a dispatch stall.

Codex: please record this as a new receipt.
