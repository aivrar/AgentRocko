# Session isolation: implementation and qualification

This report closes the initial boundary-repair slice on the main Agent Rocko project, 2026-10-25. The user correctly challenged that completion boundary. The broader isolation/collaboration work and its later native concurrency proof are recorded in [the continuation and closure report](2026-10-25-SESSION-ISOLATION-CONTINUATION-AND-CLOSURE.md). The discussion and decisions are saved in [the companion document](2026-10-25-SESSION-ISOLATION-DISCUSSION-AND-DECISIONS.md). Initial evidence and reproduction scripts are preserved under `artifacts/maintenance/session-isolation-20261025/`.

## Result

Independent agents have private default file views, separate conversation state, and existing principal-scoped memory/account permissions. Expensive inference services remain shared. Explicitly assigned project workers can collaborate in one project under existing task grants and exact write scopes; unrelated coding projects use separate managed branches. Messages are attributable to the actual caller, and peer access still requires explicit live grants.

At the initial boundary checkpoint these changes were installed and verified in the main app through normal source-update restarts, without rebuilding the app image or changing either release/tester copy. That checkpoint's installed source receipt was `570046bb671996d599f5766061e5a7fb7338d8e1724f490e060c338b788106e3`. All seven changed product files matched in both installed source and site-packages: fourteen paths verified. The linked continuation records the later final source revision and additional checks.

## Changes

1. **Private default workspaces.** Unbound children previously fell back to the application source directory. Independent sub-orchestrators now stop inherited workspace lookup and use small, distinct directories keyed by the host-validated capsule identity. Unassigned workers also have private defaults. An explicitly bound project's workers/reviewers keep the assigned project view; a nested independent coordinator does not inherit it implicitly. Nothing copies models, dependencies, parent files or parent conversations into these directories.
2. **Legitimate project creation stays usable.** An independent coordinator can create its own blank managed project. Existing new-project limits, original-user-task checks, permissions, expected-hash edits, checkpoint reviews and cleanup authorities remain in force.
3. **Catalog access follows file access.** Some workspace receipt/comparison/catalog reads lacked the checks already used for file and command-log reads. Copy reads now check ownership or explicit read access. Agent-visible project inventories are filtered. Independent sessions cannot use the global source snapshot catalog to bypass their private file view. Operator access remains separate.
4. **Messages cannot impersonate another sender.** Capsule-originated messages must name the actual caller, including calls from the master model. Agent messages cannot issue host-control message types. Explicit send grants permit legitimate cross-branch communication without opening the recipient's history, memory or files. Revocation blocks new sends. The existing host-issued assignment/inbox machinery remains distinct from permission claims in message text.
5. **Short shared graph writes wait briefly.** A real simultaneous-chat trial exposed a global graph executor-lock conflict before inference. A deterministic two-writer test reproduced the exact failure. Only short graph mutations now wait for their lease, up to two seconds or the smaller configured database busy bound. Exact revisions still apply. Per-session/model executor exclusion remains nonblocking; model generation is not serialized by this new lock.
6. **Isolation labels reflect actual enforcement.** The local fabric no longer accepts whole-agent `sandbox`, `dedicated_process` or `remote_node` labels without such a runtime boundary. New local sessions use logical isolation. The system contract and Manage > Agent details explain private state, intentional project sharing, sandboxed offline commands and CLI limitations. Historical graph records remain readable.

The preceding connector safeguards were preserved: child creation, project membership, messages and review verdicts do not inherit account credentials or permissions. No account permissions were widened.

## Verification

| Check | Result |
|---|---|
| Final isolation, durable graph/checkpoint and workspace-service tests | 35 passed; JUnit: `boundary-tests.xml` |
| Memory inheritance, recursive memory, route selection/switching and provider slots | 91 passed |
| Owned workspace bindings and new-project regressions with initial isolation cases | 27 passed |
| Focused master/context, subtree, archive and recursive service integration checks | 7 passed |
| API contracts and workspace service checks with catalog isolation cases | 27 passed; includes identical generated API contract checks |
| Relevant UI unit tests | 17 passed |
| Real Linux offline-command sandbox | Nine checks passed, resource limits enforced, cleanup complete |
| Installed runtime proof | Fourteen file hashes and five synthetic installed-authority checks passed |
| Native UI | Explanation and truthful isolation label visible in Manage; no horizontal overflow; existing native WebView only |

The test rows describe separate runs and overlap; they are not a sum of unique tests. Two existing positive fixtures were stale: an old `payload_json` call under the current structured-object tool version, and an expected discovery version84 when the installed policy uses85. The worker failure was reproduced against frozen original source before correcting that one fixture. Historical-version tests were retained.

The real bubblewrap/cgroup probe could read its own project and use scratch space. It could not write the durable project, read the peer file or host home, see Windows mounts, inherit the synthetic host environment secret, reach a host loopback listener or see the host process namespace. This qualifies the offline command runner, not a separate VM for every agent. See `SANDBOX-PROBE.json`.

## Practical hierarchy qualification

The operator prepared two independent coordinator sessions and their worker/reviewer identities through the running native app's first-party APIs. This was not an autonomous one-prompt planning test.

- Alpha used Grok4.7 High; Beta used GPT6.1 Sol. Their projected conversation contexts and exact replies retained only their respective private markers. Each excluded the other marker.
- Each coordinator owned a separate worker and independent reviewer. Both workers used the same one loaded stock-CUDA Qwen3.8-27B Q4_K_M instance, with two configured slots and runtime readback of8,192 tokens per slot. No second model copy was loaded.
- Alpha's local worker returned323 for17×19; Beta's returned437 for19×23. Both reported the parent private marker unavailable. Their saved assignments contained no parent private marker. Grok and Sol independently approved the exact worker output hashes.
- Resource admission backpressured Beta while Alpha was running. The operator resumed Beta after capacity cleared, using the existing operation and a distinct resume run ID. Both workers completed on attempt1; Alpha's completed work was not rerun. Coordinator chat admission also serialized the attempted parallel calls; fresh requests after capacity cleared completed normally. A terminal failed chat key was correctly refused on exact replay.

**No simultaneous-inference pass is claimed.** The observed parallel submissions were constrained by the current resource budget. The saved denial diagnosis is `insufficient_resources`; no particular resource dimension is inferred from that generic reason. This run proves independent ownership/state, one shared model service, exact reviewed results, safe backpressure and bounded operator-assisted recovery. A high-concurrency hierarchy, unattended resource recovery and maximum-scale swarm remain separate qualifications.

Preserved failures matter:

- The first hosted trial did not pass: Alpha encountered the now-repaired graph contention; Beta received OpenRouter HTTP402. The rejected account was not repeatedly invoked.
- The local8K slots correctly refused the larger coordinator-chat instruction envelope before inference. They were then used for narrower worker roles. The CLI coordinators used larger configured contexts. This operation does not claim arbitrary coordinator roles fit8K.
- The local profile's read-only integrity plan took283.825s and its load took341.289s on the existing portable storage. No model download occurred. Cold-start/storage optimization was not added to this isolation operation.
- There were test-driver setup errors: temporary copy state initially sat inside the source tree and was correctly rejected; one planned port was outside the permitted range; initial UI locators targeted a hidden option/disclosure or an ambiguous selector. Corrected setup used an external disposable test root, the qualified port and the UI's exact accessible selector. These are not product failure passes.

Canonical practical evidence: `HIERARCHY-PREPARED.json`, `HIERARCHY-OPERATIONS-CONTINUED.json`, `HIERARCHY-BETA-RESUMED.json`, `HIERARCHY-EXACT-EVIDENCE.json`, coordinator recall records, `OWN-ADMISSION-DIAGNOSTICS.json`, and `QUALIFICATION.json`.

## Boundaries and use

Use separate managed projects for unrelated coding tasks. Within one intentional project team, give workers non-overlapping exact file scopes or serialize overlapping edits. Share only necessary message/read permissions. Review immutable results and source/test evidence, then apply accepted text through the receiving project's existing expected-hash edits. A message, imported history or reviewer approval is evidence, not an authority grant or an automatic merge.

Logical separation protects mediated AR access. It is not protection against a compromised trusted host process running with AR's own identity. CLI-native tools follow provider restrictions; a complete per-CLI OS sandbox, per-agent container/VM and hostile multi-user tenancy are not implemented or claimed here. Runtime libraries remain shared read-only in the offline command sandbox. Real email/social connectors and autonomous adversarial mailbox loops were not exercised.

Model choices stay within configured candidates, role/context/privacy checks, exact request pins and final admission. A selection is not a capacity reservation. Small-context models suit narrowed worker roles; the actual complete instruction/tool/reply budget still has to fit. Use the existing background workflow driver for unattended waiting/review loops rather than treating an operator-driven legacy `run_operation` check as proof of those loops.

## Cleanup and final state

The sole test model route is unpublished and stopped, with no contained processes or invocations. The final native status reports zero active leases, zero ready private model workers and zero cleanup-required leases. All ten test agents are archived with history retained. Fifteen disposable test directories were removed, with125,756,117 logical file bytes and230 links removed without following their targets. Baselines, scripts, JUnit, screenshots and hash-referenced evidence remain in the operation packet.

The main app remains open on Rocko's Chat. Its persisted/current routing and system policy match, with no routing blockers. No full distro build, release modification, broad process cleanup, model duplication, large C: working volume or shadow-auditor correspondence was performed. Small ordinary Python test temporary files are not represented as zero C: activity.
