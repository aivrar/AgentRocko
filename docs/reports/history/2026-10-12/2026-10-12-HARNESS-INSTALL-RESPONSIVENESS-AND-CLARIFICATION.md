# C982 — runtime verification efficiency and clarification check

This is a source-only checkpoint within the continuing harness operation. No app distro was built, installed or activated. The optional isolated vLLM runtime was installed through the visible source app; its ongoing qualification is separate from this source correction.

## Completed change

`src/agent_rocko/isolated_python_runtime.py`: the isolated runtime transaction now reuses the existing Linux file-identity verification cache across its repeated commit/cleanup checks. The cache is local to one driver, bound to the resolved target, exact component lock and receipt manifest. Every path is still enumerated and checked. A changed inode, size, mtime, ctime or mode forces a content read. Failure clears the cached entry. Windows still fully hashes files because its ctime is not a mutation counter. Separate verification and new processes do not inherit this cache.

The regression fixture read the same runtime content five times before the change and three times afterward: manifest creation, assembler verification and independent transaction verification remain. The two redundant cleanup reads are removed. This is a measured read-count reduction, **not** a measured 40% wall-time gain or a fix for every cold start. No integrity check, permission, resource reservation or persisted contract was removed.

## Live observations

- During the ordinary vLLM installation, unrelated 20-second requests and a 100-second research request timed out. UI connection status became unconfirmed. CPU was around 14%, the 3090 was idle and host RAM remained available.
- A diagnostic stack showed a chat thread in debug-log `fsync`, another request in observability `COMMIT`, and the component installer waiting for its contained assembly process. A later stack showed full runtime verification during transaction cleanup. These are evidence of storage waits; they do not fully attribute all delay or prove a global-lock deadlock.
- After assembly ended, four public status/transcript calls took about 11, 11, 196 and 41 milliseconds. The browser authority reported no sessions or orphaned workers/resources.
- S6 prompt: “Change the timer display to the format I prefer.” Rocko asked which timer and which format, with examples. It made no tool call, edit or workflow. The final transcript is complete. This is a clarification pass, not a speed pass: the UI showed 5m23s; the provider record reports 135.55 seconds, 43,753 prompt tokens and 74 reply tokens. The difference includes app/installation overhead and must not all be labelled model thinking.
- The already-running app used C981's loaded module. This correction is not retroactively credited to the ongoing installation or S6. The next model lane remains separately recorded.

## Verification and self-audit

- Eleven existing isolated-runtime tests passed on the final production bytes on Windows and Linux. They cover qualified installation, rollback, active-runtime refusal, same-size tampering, unsafe archives, manifest substitution and relocation.
- Two new Linux tests pass on their final bytes: repeated verification avoids the two duplicate reads; a same-size edit with restored mtime after the first transaction verification still makes cleanup require recovery. Separate verification rereads content. The performance case fails against saved original source (five reads versus three).
- The changed tampering case also passes on Windows. Its Linux-only performance companion is deliberately skipped there.
- Initial new-test assertions incorrectly counted the assembler's manifest pass and expected the wrong cleanup wrapper message/reference state. Those failures are retained; they were test mistakes, not product defects. Only the affected new cases were rerun after correction.
- Linux used disposable copies of existing pytest files; no packages were downloaded or installed for tests, and the temporary tools were removed.
- The change uses the existing cache comparison rather than adding a second trust mechanism. The cache is bounded to one runtime tree per transaction driver; failure clears it. No routing policy, tool catalog, API schema or dependency file changed.

Evidence: `artifacts/maintenance/harness-swarms-20261012/runtime-verification-fix/`, `s6-export/`, `s6-and-runtime-observation.json`, both diagnostic stack files and their identity observations. S6's incremental export preserves all 1,252 earlier events, adds 32, validates every hash link and resolves all referenced artifacts.

## Still open

Initial assembler disk-write congestion remains to be addressed or bounded; this patch reduces repeated reads afterward. Simple CLI requests still have substantial prompt/time overhead. The fresh Ornith 9B trial, useful parallel work, steering/repair loop, local research synthesis and remaining model lanes continue under the master plan. No universal autonomy, speed or 10/10 claim is made.

The shadow auditor has the stack evidence and cache boundary for independent review. C981's master-plan edit was saved in its checkpoint but omitted from that receipt's manifest; this checkpoint adds the original before/after identities without altering C981's sealed evidence.
