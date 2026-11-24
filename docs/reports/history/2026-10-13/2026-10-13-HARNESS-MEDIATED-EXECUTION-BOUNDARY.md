# Mediated CLI execution stays mediated on answer-only turns

C1093 follows C1092 and records shadow C151. Source-only correction; no app build, install, model, WSL, credentials or browser work.

## Defect and fix

The final host-mediated turn deliberately offers zero tools. Codex used this as a signal to require AR MCP again and omit the four native-feature exclusions; Grok with an MCP bridge selected its native workspace. This is a confirmed configuration mismatch, not proof that an unauthorized operation occurred or that the mismatch caused earlier timeouts.

The mediated runner now binds a private adapter to mediated mode independently of the current tool count. Codex keeps shell/apps/plugins/goals disabled and its configured MCP bridge disabled; Grok keeps its validated isolated MCP-disabled workspace. Intentional native calls and Grok without an MCP bridge keep their previous settings. Direct tool-bearing calls remain compatible. The mode survives managed-release and caller adapter copies without mutating shared providers.

## History and authority

Execution mode is trusted adapter configuration derived from the host runner, not model content or an ID heuristic. Model requests, their fingerprints, policies, catalogs and event shapes are unchanged. Old completed results replay without CLI calls or rewritten history. An unfinished resumed mediated run derives the corrected, more restrictive execution configuration. No claim is made that its actual command bytes match the old erroneous command. Existing refusal of an indeterminate previously-started call remains unchanged. Permissions, effects, process ownership and resource gates are unchanged.

## Verification

- 140 final targeted cases passed: new real-runner/fake-process regressions, native providers, Grok workspace isolation, system-prefix/replay and Claude SDK tests.
- Six regressions fail on old source; four controls pass. The first test draft wrongly included Grok's required empty `content` field in a Codex tool envelope; corrected before production edits, with both logs retained.
- Tests cover a one-turn final, a real tool turn followed by final, MCP present/absent, direct native calls after mediated calls, managed runtime and caller binding, replay, and changed Grok isolation refused before process creation.
- Lint passes. AST comparison limits changes to the intended five methods; every unchanged line retains its ending.
- Test process creation is replaced with deterministic output, and Windows process-recovery/CPU launch adapters are test stand-ins. This does not qualify a real Windows managed CLI or a new performance improvement.

## C1091 claim correction

The small UI task used the normal lead with 64 capabilities and child creation enabled. The prompt requested no jobs or edits, and no extra workspace execution grant was supplied. Its observed four read calls and unchanged workspace are valid. It was **not a host-enforced read-only role**. Frozen C1091 evidence is left unchanged; this correction supersedes broader readings of its scope wording.

## Evidence and remaining work

Packet: `artifacts/maintenance/harness-mediated-execution-provenance-20261013/`. C151's full letter/report hashes and archive disposition are in `C151-ack.json`. Original source, final source, diffs, before/after logs and self-audit are recorded. Automatic approval review rejected deletion of three contained test-state folders with ?blocked by policy? and no detailed reason; retained state is inventoried, with no alternate deletion attempt.

C1092's Grok verdict timeout remains an unresolved outcome, not attributed to this fix. The next useful focus remains delivered quality per minute and a bounded accepted local concurrency result; no repeated unchanged model lane, expanded permissions or higher default limits is justified by this correction.
