# C1062: local concurrent coding, repair and automatic delivery

One visible UI request completed both Python helpers, ran the frozen checks, repaired a real interval bug, obtained independent approval and delivered the result without another prompt. The lead was portable Grok; implementation/test workers used local Qwen3.8-27B Q4_K_M; all independent reviewers used Codex gpt-6.1-sol. No app build, installation or production-source edit occurred.

## What passed

- The operator prepared a new owner/copy, selected the routes and granted exactly two editable files, eight shared writes and four executions of one fixed unittest command. Concurrency was explicitly requested. This is prepared source-app autonomy, not a fresh-machine setup or spontaneous delegation claim.
- Both original implementation workers made real edits while their provider calls overlapped. Total overlapping local call time was 95.51 seconds. That is not a serial speedup measurement or proof of GPU kernel overlap.
- The first run failed one of 17 tests: the interval worker merged adjacent integer ranges despite the contract requiring overlap/shared endpoints. The independent reviewer rejected that implementation. Rocko repaired it automatically and ran the same untouched suite: **17 passed**. The original failing receipt remains failed.
- Only `text_stats.py` and `intervals.py` changed. Their signatures and docstrings, `README.md`, and the test file remain exact. I read both final implementations and checked them against the contracts. No extra test rerun was needed.
- The final shared grant records three writes and two tests. No renewal or operator repair occurred. The accepted text implementation was reused, but its review ran again because its dependency on the shared test task changed.
- The finished answer is visible in AR's chat. Normal UI shutdown exited source app and browser cleanly, closed port 10228, and left no matching source-app, llama-server or known browser-worker processes. Other WSL distributions were not stopped.

Finished files are in `artifacts/maintenance/harness-concurrent-code-acceptance-20261013/deliverable/`. The actual workspace copy is `c1062-code-copy`; the fixture remains the frozen original. Final SHA-256:

| File | SHA-256 |
|---|---|
| intervals.py | e7050a8b46a2d6edb5efdeeacf325d3ab80b40d7dd0037a60de0e731d4c4e14f |
| text_stats.py | 3053e2578e6c18d28f422410cd3c65580ad1ea37aae41f56b358679d55f6b30a |
| test_utilities.py | 03c4d0747b3047e368cd3ecc97759857b5416540d6faca29574f073d0b9e9cf9 |

## Efficiency remains the weak point

The task took **1,372.41 seconds (22 minutes 52 seconds)** from the saved user event to the saved final reply. The observer's later settling time is excluded. Model preparation was separate: load planning took 231.41 seconds and loading about 225.5 seconds.

| Milestone | Seconds after user event |
|---|---:|
| Run requested | 476.88 |
| First local call | 485.35 |
| First independent review call | 694.74 |
| Workflow accepted | 1,228.73 |
| Completion notification | 1,229.66 |
| Final answer | 1,372.41 |

There were 47 completed provider calls: 12 Grok lead calls, 23 local calls and 12 Sol review calls. Reported prompt/completion tokens were respectively 671,380/39,709; 191,933/4,858; and 507,860/4,555. These are reported usage, not billing or cache savings. Summed provider latency overlaps and must not be presented as elapsed time.

The lead created three workers and three reviewers for two small helpers. Six review executions across the initial and repair rounds were valid but expensive. Planning used 34 tools before the initial answer, including discovery, file reads, six agent creations, preview, a refused creation, corrected creation and Run. Four more tools supported final delivery.

The previewed graph was valid. The lead then added reviewer-to-reviewer dependencies before Create; Create correctly refused them. The lead removed those dependencies and started the original valid graph. This is not a preview validation defect. The existing preview's advice to use explicit dependencies for single-slot routes does not distinguish this forbidden reviewer ordering, so correcting that guidance is a justified next step. Repeating an unchanged benchmark or raising limits is not.

## Evidence and boundaries

`qualification.json` verifies source pins, model identities, file content, frozen tests, unchanged interfaces, exact grants, call counts/times, approved terminal state and cleanup. The incremental export validates all event hashes, preserves 8,592 baseline events, adds 526 events and 165 blobs across 559 streams, and has no unresolved artifact references. It does not re-export the old history.

The packet also records C127 and C128 shadow-audit acknowledgements. C128 corrects the auditor's full C1058 candidate hash; the exact chat hash is `8cbbc8dfa0b4b4c6fa9bde1820f98de71a810a5bbce03567d80d58d6b34852c3`. Earlier sealed reports remain untouched. C1060 remains blocked and independently unapproved.

The initial UI selector used the wrong accessible name and failed before any action; the corrected selector then selected the new owner. Only one model request was sent. Source startup uses the already documented development composition override, not the frozen installed image. This run proves a narrow useful autonomous repair, not broad model reliability, installed qualification or competitive leadership. No controlled serial comparison was run, because repair and orchestration dominated this measurement.

Next: fix the misleading reviewer scheduling advice and expose concise plan-size facts in the existing preview, preserving all admission and review checks. Then use the measured plan shape to choose the next bounded efficiency/quality gate. Broader research, earned skill reuse and cross-runtime qualification remain on the active roadmap.
