# C1174: local coding, selective repair, unfinished verification

One visible source-UI request produced both Python modules, a real independent rejection, and a selective repair that passed review. It did **not** finish the user task: no test ran and the continuation paused for approval. No rating increase or final-summary qualification is claimed.

## Scope and result

Grok low led and reviewed; dense Qwen3.8-27B authored in four managed 16K slots on the 3090. The operator supplied interfaces, stubs, sample data, twelve frozen behavior tests, eight writes and three exact test attempts. One Send, no rescue prompt, no granted follow-up approval. Only the two authorized modules changed; README, sample and tests remain exact. Five writes were consumed; zero tests were consumed.

The two authors ran concurrently. Grok found the summarizer exhausted an iterator before counting it; the repair changed only the affected author result. Two rounds ultimately accepted. The reader reviewer prompt incorrectly included null rejection even though the README and worker prompt allow null. The final reader does allow null. Acceptance here is code review, not execution verification.

The lead then proposed a second testing workflow through generic application.orchestrators.manage/create_workflow. That broad tool correctly required approval. Its proposed command (-m unittest test_quality_summary -v, timeout30, optional cwd) also differs from the actual grant (-m unittest discover -s artifacts/maintenance/harness-quality-summary-ui-20261015/fixture, timeout20, no cwd). No proposed test workflow was created. Do not bypass approval or change command matching to make this pass.

## Time and local reasoning

Send to settled approval observation: 1071.696 seconds. The observer settled naturally before its 1200-second ceiling. UI Stop response happened afterwards to cancel the pending continuation; it was not a rescue or interruption of running author work. Forty-three completed model calls: 24 Grok, 19 local. Per-call local counters sum to 4684 generated tokens / 217.811 decode seconds = 21.50 tokens/s, and 770.01 prefill tokens/s. Calls overlapped; these sums are not aggregate wall throughput or causal speedup. Separate cold plan/load: 243.833/222.380 seconds.

The exact live llama-server.real argv includes --reasoning off. The captured binary help distinguishes this from reasoning-format. Reasoning control was therefore already active; this run is not evidence that enabling/disabling thoughts fixes the remaining handoff. Two initial observer process-name filters missed the .real executable; corrected PID/argv inspection succeeded without changing the model.

## Boundary and next fix

The UI accurately displayed accepted team work plus a pending approval. No final answer was delivered. The saved last assistant message is a progress message, not completion. The twelve frozen tests have not been run by AR or by the operator in this qualification.

Source inspection finds that completion notifications restore the original Full auto request, but the workspace context lookup uses the new notification ID and does not restore the exact original workspace grant card. This is a concrete omission in the new host context, not proof that no historical input mentioned the command. The existing typed create_workflow/run tools already support scoped continuation. Next: restore immutable exact workspace guidance on new notifications with typed-tool cues, preserve accepted-context hashes and all live permission checks, then finish verification of the saved code without rerunning its authors.

## Evidence and cleanup

Packet: artifacts/maintenance/harness-quality-summary-ui-20261015. qualification.json, measurements.json, actual-plans.json, actual-outputs.json, effective-engine-launch.json, effective-engine-help.txt and the inspected UI snapshots contain the evidence. All 19 local envelopes fit their declared 16K limits. All 36 source pins stayed exact. The delta preserves 18988 prior events across 1104 streams and adds 434 events / 192 artifacts with verified hashes.

Normal UI shutdown completed; the actual shutdown receipt includes the Windows counter participant. Source port closed, no owned model/app processes, broker reservations zero and resource configuration unchanged. Browser cleanup was completed. No distro build/install/activation. Shadow C200 full report and C201 substantive progress messages were read and archived exactly; their identities are in this packet.

Self-audit: accepted review is not test success; original fixture/limits and operator assistance are declared; cold setup is separate; final-summary guidance adoption remains unqualified; no capability or speed rating is raised. Installed/native, cross-platform, held-out learning and broad autonomy remain separate open qualifications.
