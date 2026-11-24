# C1053: fixed local-worker comparison and saved-output inspector

The parallel workers completed in 94.90 seconds versus 118.96 seconds serially. Neither workflow earned approval: both Grok reviews timed out, and a source check finds mistakes in all four answers. This is useful concurrency and failure evidence, not an accepted-quality speedup or an autonomy pass.

## Fixed comparison

Evidence: `artifacts/maintenance/harness-local-concurrency-comparison-20261013/`.
`criteria.json` was frozen before inference. Both plans use identical prompts, source checkpoint, roles, 3,072-token answer ceilings, 900-second workflow limits and no repair/recovery. Only their IDs and maximum worker count differ. Both start through the normal public run request. This is an operator-planned comparison; no lead planned either workflow.

Existing local Qwen3.8-27B Q4, stock llama.cpp, q8 KV, reasoning off, two 32K slots, split across the two GPUs. The load plan and actual model bindings are saved. No download, runtime build or app build. Plan verification took 245.2 seconds and loading is recorded separately from warm work. Parallel ran first; serial could benefit from warmed caches. One ordered pair does not establish a general speedup.

| Observation | Parallel | Serial |
|---|---:|---:|
| Worker envelope | 94.90 s | 118.96 s |
| Overlapping local model calls | 85.93 s | 0 s |
| Successful local calls | 6 | 6 |
| Successful reviewer calls | 3 | 1 |
| Last worker to first review call | 2.76 s | 2.60 s |
| Review elapsed to failure | 299.85 s | 248.66 s |
| Observed workflow duration | 424.75 s | 388.89 s |
| Result | Blocked: review task deadline | Blocked: CLI call timeout |

The worker envelope was about 20.2% shorter in parallel. Overlapping requests are not proof of simultaneous GPU decoding. Workflow durations include observation granularity. Successful-call token usage is retained individually; failed-call usage is unknown and is not silently counted as zero.

`review-timelines.json` records admission, the actual 500-millicore/512-MiB reviewer reservation, the 300-second task budget, provider calls, tools and terminal failures. The parallel review made eleven successful reads/hash/search calls; serial made two reads. These records distinguish review time from dependency waiting but do not explain hidden provider latency or resource use. No timeout, reservation or retry policy was relaxed.

## Quality check

Eight previously frozen pure-function oracle cases pass against the unchanged fixtures. Four additional post-run checks confirm concrete answer inaccuracies; they were not predeclared criteria or model hints.

- Parallel browser: treats invalid percent encoding as necessarily rejected and cites incorrect lines.
- Parallel direct: a root-relative join is described incorrectly, a normalized example omits the mandatory slash, and the last sentence claims a public-URL guarantee despite no DNS/private-address check.
- Serial browser: incorrectly removes an explicit port and omits a default slash in an example; its percent-encoding statement is too broad.
- Serial direct: lists a root-relative link as accepted although the resulting provider URL is rejected.

Exact texts and fingerprints are in `qualification.json`. No model-written output was patched, no workflow was relabelled and no worker/reviewer was rerun. These answers need correction before use; a completed worker alone is not accepted work.

## Product correction and visible check

The Process inspector rejected the server's valid 2,773- and 2,847-character initial output previews because the UI still enforced the old 2,000-character limit. Only `src/agent_rocko/ui/orchestrator-client.js` and `tests/ui/orchestrator-client.test.mjs` change.

Initial previews now accept expanded pages under a shared 16,000-byte compact-JSON UTF-8 cap, with the existing eight-page, owner, task, artifact and Unicode-cursor checks. Separately requested pages retain their own limits. The server's existing budget counts spaced JSON and is stricter; the client cap is explicitly a compact serialization bound, not a claim of identical encoders. Tests check exact 16,000/16,001-byte behavior, multibyte content, expanded complete/partial pages, crossed identities and wrong cursors.

Two regressions fail before the correction. All 27 relevant UI cases pass on final files in 0.48 seconds. The actual saved server response also passes the real client validator. UI assets are loaded at startup, so a reload initially still served the old file. A source-only restart then served bytes identical to the corrected source. Through AR's governed Playwright runtime, the visible Process screen selects the exact parallel owner, inspects its failed run and opens the complete saved output. `operator-ui-final/fresh-output-visible-c1053.png` was visually inspected: output is usable and failure remains visible. This is source UI qualification, not installed-app acceptance.

Operator mistakes remain disclosed: early helper calls preceded listener readiness; one reload reset the selected owner; an obsolete controller timed out and closed its session; one command used an unsupported `select` action before being corrected to the existing `select_option`. The new controller opened only after the old one reported no remaining sessions. A post-run report helper initially mishandled a null GET payload, then was corrected. None of these changed model plans, outputs or permissions.

## Integrity, cleanup and audit

The incremental export preserves all 8,129 prior events, adds 220 events, validates every chain and resolves every artifact reference. Source/model pins remained unchanged throughout the comparison. Original UI preimages, final files, exact diff and unchanged-line-ending checks are retained. `pyproject.toml` is unchanged.

Normal UI shutdown unloaded the test model. The UI-only restart loaded no model, then shut down normally. The final source PID is absent, its listener is closed, the browser controller reports zero remaining workers/resources and the scoped Linux process check is clean. This is an owned-process check, not a claim about unrelated system workloads.

Shadow C120-C122 letters and linked reports were whole-read, hash-acknowledged and their incoming letters archived. C122's integration finding is fixed and visibly verified. Its compact/spaced byte-accounting distinction is addressed above and at the exact tested boundary. Clarification carried from C120: C1052's 4,096-byte cap applies to its diagnostic projection; an existing bounded response-observation field can be added afterward, so it is not the size of the entire persisted failure object.

## Next focused work

Keep this pair blocked. Diagnose the review's saved evidence and tool usage before considering another paid call. The next useful gate is reliable, economical independent review of exact local-worker outputs and a supported correction path, not another concurrency trial or larger deadline. The wider roadmap remains active: broad research accuracy, automatic final delivery, smaller-model reliability, measured review/lead efficiency and useful learned-skill benefit are still qualified only within their recorded bounds. No universal 10/10 or competitor ranking is claimed.
