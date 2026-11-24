# C1179: bounded optional workspace tool pages

New API-mediated workspace-edit workers now expand the optional tool page only enough to fit the first relevant complete schema. Previously this exception raised the entire page to its available ceiling and admitted other optional schemas. Required, discovered, used and recall tools keep their existing independent allowance. Every complete request still passes the same context, reply and byte limits.

The behavior is saved as leading-schema policy 3, allowed only for workspace-edit workers. Saved policies 1/2 and absent-policy behavior are unchanged. Chat planning retains policy 2, including its useful larger planning bundle. Native CLI adapters, other roles, tool catalogs, routing policy, model settings, execution permissions and authority are unchanged. This is a role/capacity adjustment, with no Qwen-specific branch.

## Verification

Two new before-fix failures demonstrate bulk optional expansion and the missing new saved policy. On final production code, 44 distinct targeted cases pass: the main 44-case run passed 41 and exposed three test-expectation problems; after correcting the two affected test files, all nine cases in those files passed. The other 35 cases were not repeated. Coverage includes exact old selection/replay, full leading schemas, discovery, required and promoted tools under tight context, and real workflow permission enforcement.

Two existing expectations were stale: a historical-policy test assumed the current context version was still 20, and a current-workflow test omitted the already-required run_tests schema. Both failures reproduce using the saved pre-C1179 production module. The historical test now explicitly selects its intended version; the current test includes the actual prerequisite. The new role-change test initially expected the later leading-schema error, but an existing workspace-format guard correctly rejects first. Its assertion now accepts that explicit invalid-policy rejection.

Operator test-script mistake: an edit helper assumed CRLF in an LF test file and refused before changing it. The surrounding shell then ran the unchanged nine tests once. That extra failed run is retained as test-corrected-final.txt and is not counted. The corrected edit preserves each file's actual line endings; test-expectations-final.txt is the final nine-case pass. Production was unchanged throughout these expectation corrections.

## Corrected saved-data diagnosis

Shadow C203 found a real gap in C1178's diagnostic: the replay supplied no pending promotions. A successful write_file schema lookup must remain available until use. The wide old page accidentally included it, masking the missing replay state. C1178's sealed arithmetic remains retained but is superseded as runtime-state evidence.

replay_with_history.py now reconstructs each attempt's pending promotions and remaining preferences from exact, ordered tool receipts between the policy and prepared request. Successful schema results are hash-checked. All 19 original schema lists still reproduce exactly. On the final production policy-3 path, the pending write_file schema stays available. Corrected summed schema bytes are **168,590 → 150,506 (10.7% fewer)**; identical adjacent lists are **7 → 9 of 16**. These are counterfactual schema-size/stability results on saved messages, not measured speed or completed model behavior. Some future tools may require discovery; that tradeoff needs a distinct useful UI task.

C203 report and message were whole-read and archived exactly: report 11,792 bytes/SHA-256 52d5d934d029b967d35bf663c270fcc3d8110cc93ed9a8cba926b48ed6dcb659; message 4,750 bytes/SHA-256 3ea60ce5866bfbfc1eb941a060d7c37192c83cd7bfc471ae487d76a75fecff67. Its earlier progress message was also read and archived. No new model run, app build, launch or rating increase in this slice.

Evidence: artifacts/maintenance/harness-worker-schema-budget-20261015. Next: one new useful UI task, original finite authority, local worker, independent review, factual automatic delivery and measured latency. Preserve previous accepted results and avoid repeating the old task just for a score.
