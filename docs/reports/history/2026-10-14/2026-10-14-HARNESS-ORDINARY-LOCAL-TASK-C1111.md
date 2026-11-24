# C1111: ordinary local coding task — blocked, repaired source preserved

One natural-language request was sent through the visible source UI. Sol 6.1 planned the work; local Qwen 3.8 27B implemented it; Sol independently reviewed the first result. No operator follow-up, code repair or extra permission was supplied during the run. This was a configured development environment, not fresh-machine or installed-app qualification.

## Outcome

- Qwen's initial implementation and first correction failed the frozen eight-test suite. The independent reviewer correctly rejected the code and identified three parsing defects.
- AR automatically started the repair round. Qwen repaired the file and all eight tests passed. The final `durations.py` SHA-256 is `7c03ceb89886eb5df575f9c169e6ff2d8556fc4cd03302fd7b84e64800eaf534`. README and tests stayed unchanged.
- Qwen then compared that individual file hash with the **whole-copy file-manifest** hash `5a6d7fb1c0dd60a432463a3b9e8cd4f96f4d2b1eeb4843fd6853b46c1faf8dfc`. It incorrectly concluded the source had changed and requested a fourth test. AR refused because all three authorized runs were spent. Only three of six write attempts were used.
- **No edit occurred after the passing test.** A subsequent permission-checked changes read identifies `duration-repair-run-1` as matching the current copy. The successful receipt's record SHA-256 is `766ac6fe4da8d315c95faa56b89651a64c10a5b6623a7f62369fd91af65bc834`.
- The repair round never reached independent review. The workflow remains blocked; passing tests are not final acceptance.
- The parent completion notification separately failed in Codex CLI. Its sanitized diagnostic contains `error`/`turn.failed`, 497 captured bytes and no recognized cause. Do not infer an account, quota, timeout or authentication cause from this record.

## Timing and scope

Send to Run: **212.966 seconds**. Workflow terminal: **765.483 seconds**. Settled observation: **799.257 seconds**. The five-minute target was missed. Thirty completed model exchanges reported **510,763 tokens** (11 Codex, 19 local); one additional Codex exchange failed. Forty-four prepared tools succeeded; the fourth test was denied before execution. Summed completed model latency was 696.055 seconds; this is not an end-to-end clock or an inference-only benchmark.

The operator supplied a fresh workspace, local model profile and a six-write/three-test UI permission. The prompt supplied no tool names, workflow graph, IDs or reply budget. The lead chose one worker, two allowed repair rounds and a 650-second workflow deadline. Qwen used the existing four-slot, 16K-per-request, reasoning-off profile. No claim is made that this is its best coding profile.

## Evidence and self-audit

Packet: `artifacts/maintenance/harness-ordinary-local-task-20261014/`.

- `criteria.json`, `run.json`, `terminal-operations.json`, `terminal-changes.json`, `measured-result.json` preserve the prompt, grant, exact outputs, rejection and current-source comparison.
- `code-export/receipt.json`: 12,904 prior events across 784 streams preserved; 291 new events and 160 referenced artifacts verified. No unresolved artifact references.
- AR's Playwright runtime drove visible Edge. The terminal owner screenshot and text show the blocked result/provider failure. An earlier terminal screenshot was on Process; another briefly showed the default Rocko after navigation. Neither is substituted for the owner-specific terminal evidence.
- The first cleanup observation was too early: the browser and broker were clear but source ingress was still closing. `linux-cleanup-settled.json` confirms the process and port subsequently closed, all four broker counts are zero and the resource configuration is unchanged. No global WSL shutdown was used.
- The operator initially described the post-test sequence as another edit, then corrected that statement after ordering the saved events. The actual issue was a mistaken comparison, not a source mutation.
- C164's full report/reply were wholly read and acknowledged in `C164-ack.json`; they establish C1109 assisted completion and C1110's narrow guidance scope, not success of this run.

## Next boundary

C1112 clarifies test-receipt identities without changing authority, saved receipts, catalogs or test execution. Use read-only receipt/current-copy comparison and independent review to finish the preserved work. Do not rerun its passing test or reset the exhausted grant. Ordinary unassisted completion and economical planning remain unqualified by this attempt; ratings are not raised.
