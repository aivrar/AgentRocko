# Baseline coverage and explicit Codex reasoning

This continuation establishes a clearer baseline and installs one bounded
model-configuration repair. It does not complete the retry, recovery, update,
promotion, creative or UI campaigns. Current evidence:
artifacts/qa/harness-baseline-20260906/.

Chris clarified that TQ is a baseline and AR should substantially improve on it.
The original reliability priorities alone did not cover that concern. The new
TQ-BASELINE-AND-AR-ACCEPTANCE.md maps baseline, orchestration, memory, model
control, retries, recovery, updates, self-building, creatives, video/UI and
performance to explicit acceptance and remaining gaps.

## Baseline findings

AR uses its own orchestration/kernel implementation and retains selected TQ
source as evidence. It is not running the complete TQ runtime. Its tested
ownership, history, review and verification mechanisms provide a useful core;
desired behavior coverage remains incomplete.

The current validated TQ ledger has349 entries:31composed,28conditional,
137partial,114missing,1implementation-only,38intentionally retired/rejected.
This supersedes the September4 inventory counts without claiming a completion
percentage or upgrading any disposition. Sixteen ledger/critical-tool tests
passed; six aggregate tests still fail on the stale reviewed policy/service
basis. No index hash was refreshed. Sixty-two deterministic runtime, recursive
supervision, context and local HTTP composition checks passed in14.95seconds.
Those controlled provider tests are not live model qualification.

## AR-authored Codex reasoning repair

Actual AR capsule harness_builder_20260905 authored
baseline-reasoning-author-20260906-01 through Codex CLI in105.102seconds.
Its exact reply added optional validated reasoning to CodexCliModelAdapter,
the corresponding worker/reviewer environment setting in harness bootstrap,
and five packaged unittest methods. The command passes an explicit TOML string
through --config while preserving read-only, ephemeral, ignore-user-config,
model and MCP arguments. Blank/unset keeps the previous omission behavior.
No retry or automatic update behavior was added.

External QA applied the exact authored test first and reproduced the missing
setting/validation. Pytest reports26failed cases including subtests before the
repair. After exact production application:76tests plus24subtests passed in
3.71seconds; Ruff passed. Source application is documented external bootstrap,
not a portable promotion. Raw API reply is under
artifacts/qa/harness-reliability-20260905/; exact before/after hashes are in
reasoning-test-bootstrap.json and reasoning-production-bootstrap.json.

Installed fixed behavioral evaluation against an exact996-file clean source
copy passed6host plus28candidate tests in4.479seconds. No skips or failures;
256MiB aggregate memory/memsw,16PIDs,half CPU, complete cgroup cleanup and zero
failure counters. This was external evaluator invocation, not native promotion.

## Independent review and its limits

Native operation baseline-reasoning-review-20260906-01 completed both roles in
248.885seconds. Grok4.6 xhigh approved the supplied code with no blocking
findings and cited the exact worker artifact. Both output hashes were verified.
Worker artifact6e44542272f7793f49ace65fbb70b8a7ae95ab173c72854472a7b0d2cd8b3f2e;
review artifact0f2fa2179bdbd977ad3ecd02293ac62975e02ebfa17e474cab8dd8aa571acbc6.

The Codex worker did not return the requested ACCEPT/BLOCKED code audit. It
mistakenly applied the shared packet's reviewer dependency requirement to
itself, returning BLOCKED because a root worker has no dependency artifact.
It identified no source defect; Grok had the actual dependency and reviewed
the code successfully. Do not report this as two accepting reviews. Future
external QA packets should give each role only its own response instructions.
This was supplied-excerpt review; neither model executed the tests.

## Actual Astra medium trial

The temporary qualification profile restarted through the normal guardian at
15:46:06.8376787 UTC, launcher PID15208/runtime PID21488. Static UI appeared
after86.582seconds. All nine hashes across the three changed workspace,
copied-source and installed-package files matched.

A fresh AR child capsule astra_medium_baseline_20260906 ran two actual native
chat requests. Its scope prohibited edits, installs, approval requests and
delegation; it could read self_build.manage status.

- The real app-local Codex process PID261 was observed with --model gpt-6-astra,
  --config model_reasoning_effort="medium", --ephemeral, --ignore-user-config
  and --sandbox read-only. No raw prompts or credentials were captured by
  this argument check.
- A small four-case failure-policy audit returned every expected classification
  in40.102seconds: bounded retry for pre-work rate limits, configuration repair
  for an absent executable, reconciliation for uncertain effects and receipt
  reuse for identical completed requests. This is a small behavioral probe,
  not a broad coding benchmark or implemented retry policy.
- The next request made exactly one successful application.self_build.manage
  call with payload action=status, then summarized the real result in three
  bullets in33.757seconds. Durable prepared/succeeded events share invocation
  SHA03636753c1add4dfd133f3272cd5a6d654bbcac0a9d7c2c8806f2267a914a8c9;
  result artifact396d7c0a80ca87bc9c3d6af5d088cfd24eaffe4d59d96c384c0b37f8ec1d2af2.
  No effect, approval, failed event or delegation occurred.
- Native screenshot shows a dark1441x901 Chat, no overflow/dialogs, empty
  composer, and zero active leases/processes/activities/cleanup after the trial.

Model identity is established here by explicit observed CLI selection. The
normalizer's observed_model field can fall back to the requested name, so it
is not independent provider attestation. Earlier configured-default trials
cannot be retroactively attributed to Astra. There was no matched comparison
with another exact model; these two timings do not establish superiority.

The installed CLI is0.153.2; startup discovery reported0.153.4available. Discovery
does not install it. The model cache lists Astra and medium as its default,
including newer max/ultra options; this small adapter patch supports the
documented minimal/low/medium/high/xhigh CLI-config subset. Max/ultra need
separate compatibility verification. All-model/all-setting completeness is
not claimed. Official references:
[Astra](https://developers.openai.com/api/docs/models/gpt-6-astra) and
[Codex configuration](https://learn.chatgpt.com/docs/config-file/config-reference).

## Remaining work and restoration

General classified model retries, exact interrupted-work reconciliation,
tested CLI updates, autonomous portable promotion, desired TQ breadth,
managed creative activation and native UI/video acceptance remain open.
TQ-BASELINE-AND-AR-ACCEPTANCE.md is the coverage contract for continuing them.

The Astra profile was shut down cleanly with no draft or owned resources.
The normal codex-grok profile is restored: AgentRocko.exe PID 12388, launched
at 15:53:48.1516045 UTC. Static UI appeared at 15:55:14.814337 UTC, after
86.663 seconds. The Codex reasoning repair remains installed; the temporary
Astra model/medium selection was not made the normal default. Grok review
remains configured for 4.6 xhigh. No CLI update was installed.

Final main Rocko Chat was inspected at its actual 1441 x 901 CSS viewport:
dark surface, full-width conversation, empty composer, no open dialogs or
horizontal document overflow. Broker revision 470 records zero active leases,
processes, activities or required cleanup. Surface read took 17.660 ms and
resource read 949.398 ms in this one idle sample, not a performance benchmark.
Receipts: restored-main-chat.json, final-native.json and final-native.png.
The screenshot still exposes raw Markdown markers in an earlier answer;
message formatting remains part of UI acceptance, not a newly fixed behavior.

## QA bookkeeping

The first UI attach happened before WebView navigated from its initial blank
page; no API mutation ran. Attachment succeeded once the actual page was ready.
The event-reader initially assumed a nonexistent session_id SQL column, then
looked only in the child session. AR tool operations use the parent graph's
session identity. The corrected read uses the exact operation IDs derived by
OrchestratorFabric and verifies the actual tool events; no database writes.

At the start of this pass, the older stability final-health helper was rerun
and refreshed its final-verified.json/.png paths. The old completion manifest
retains the original hashes and must not be treated as hashing those refreshed
files. This pass uses its own final-native paths. No original production
authorship, model output, failed attempt or promotion receipt was rewritten.
