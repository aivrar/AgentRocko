# C1183: useful neutral reviews on Sol 6.1

Both one-Send source reviews completed within the unchanged five-minute task budget. Sol found the original digest-validation defect, recognized its correction, and independently identified a valid concurrent-filesystem limitation in both versions. This qualifies this known-case direct-review pair, not general accuracy or the workflow acceptance gate. Production source and ratings are unchanged.

## Results

| Case | Time from Send to answer | Calls / read tools | Words | Result |
|---|---:|---:|---:|---|
| Original checker |64.047s|5 /7|154|Correct exact-digest rejection, plus qualified symlink race finding|
| Digest-corrected checker |49.602s|5 /7|168|Correct digest assessment; same valid race limitation|

All ten observations identify openai.codex-cli / gpt-6.1-sol. Medium reasoning,131072context and240second provider timeout were explicit operator settings. The task work clock remained300seconds. No Astra, Grok call, local model load, author rerun, edit/test grant, command execution by the model, follow-up prompt or deadline extension occurred. Both cases initially guessed README.md and manifest_checker.py at the copy root; missing-file replies prompted a listing, after which all three correct files were read in full without help. The seven successful tool calls per case include those two missing-path observations, not seven source files.

The original answer accurately explains that Python's dollar anchor accepts a terminal newline, permitting an invalid digest and producing CLI1 instead of2. The corrected answer accurately accepts the stricter digest check. Both explain the check-then-open race and explicitly distinguish source inspection from running tests. The corrected control was only clean for the known digest boundary; rejecting its unconditional no-symlink promise is not a false positive.

A separate post-answer two-case probe uses only owned temporary files and a deterministic replacement between isfile and stat/open. Both exact modules read outside the selected bundle and report ok for that external content. This reproduces the possible interleaving, not its frequency under real concurrent workloads. Neither reviewer saw the probe. It is a generated-artifact limitation, not an AR permission bypass. No source fixture/delivered file was changed, and the frozen13test suite was not rerun.

## Integrity, UI and cleanup

The frozen prompt and file bytes match C1182. Two fresh copies and conversations keep their oracle, old findings and each other's identity outside actual initial canonical inputs. Only unrelated arithmetic history is inherited. All ten canonical captures match prepared hashes; the exact six complete source reads appear in later inputs. CLI captures are AR canonical requests, not raw native stdin, and nominal reply metadata does not prove a hard upstream numeric output cap.

There are no model/tool failure events. All39source pins match final bytes. Export preserves19,989old events/1,158streams and validates111new events/29artifacts. Both answers were delivered in the visible source UI; terminal screenshots are saved, and the final screenshot was inspected. Normal Shut down and confirmation, owned browser quit, source port/process checks, zero broker/quota activity and unchanged resource configuration all pass. No app build/install/activation occurred.

Setup initially reached the64copy limit before any Send. Only the two sealed C1182 test copies were checked, archived, released and removed through review-bound app APIs; exact bytes/checkpoints/history remain preserved. Successful setup responses were reused while retaining the409failure. After this pair, its two copies were likewise released and removed, so this exercise leaves no additional live copies. C1180's generated delivery copies were not targeted.

Private helper corrections were limited to the observer's terminal-state detection, setup reuse after cleanup, one shell quoting failure before execution, and distinguishing exists=false missing files from complete source reads in qualification. No product test failed or source was patched. C206/FULL276 and progress103636 were read/archived; a new full audit was not required to proceed.

## Practical conclusion and next boundary

For this case, Sol6.1 is a workable stronger-review route: it supplied concrete, correct findings within about a minute. C1182's Grok medium timeout remains recorded. This is not a controlled model-speed/reasoning comparison, a general model ranking, or evidence that the normal independent-review workflow gate now catches the bug. The next useful boundary is inspecting how the actual workflow review presents evidence and criteria, using saved inputs first; do not repeat this pair or reload Qwen just for a favorable score. Qwen's recent useful coding and the independent review miss remain separate findings. No new model-specific workaround, publication, learned-skill claim or10/10 rating is warranted.
