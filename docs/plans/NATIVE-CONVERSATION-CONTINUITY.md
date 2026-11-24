# Native conversation continuity and bounded history

2026-10-20 UTC. Main-project implementation of the five approved conversation optimizations. The release and tester copies are excluded. Evidence and exact qualification results: [operation report](../../artifacts/maintenance/context-continuity-20261020/RESULT.md).

## What changed

1. **Incremental history verification.** Ordinary chat admission and notification projection use a bounded selection over canonical events. An in-memory cache retains only verified source-prefix metadata, at most32 entries. Normal appends verify their new suffix. Cold startup still verifies the source in256-event pages. Exact retained messages/quotes are resolved in bounded batches and verified against their canonical records.
2. **Route-specific history budgets.** The fixed64KiB history cap is removed. Each route reserves its instructions, advertised tools, framing and answer allowance before assigning history room, within the existing configured ceiling (256KiB by default). Small routes still shrink or refuse if the complete role cannot fit. Token accounting remains a conservative estimate, not an exact provider tokenizer.
3. **Stronger task carry-forward.** Verified quotations can identify constraints, goals, decisions, pending work, claimed completions and other facts. Previously verified quotes are considered when a later model omits them. Twelve-entry/byte limits remain. Up to two small recent saved-work/delivery notices keep exact job/file references during compaction. Their evidence labels do not turn submission into completion. New categorized quote memory uses an explicit v2 prefix; earlier v1 memory remains readable and verifiable.
4. **Proactive local recall.** Eligible non-sterile chats can supplement their opted-in notes with older excerpts from their own conversation. At most two literal keyword searches, four hits per search and two exact excerpts fit inside the existing4KiB accepted memory snapshot. Permission is rechecked. Recent messages are excluded from these supplements. The captured snapshot is reused on exact retry/replay; there is no repeated inference, embedding model or implicit cross-agent search.
5. **Lifetime-independent working windows.** The normal chat path selects at most2048 recent source events plus bounded checkpoint evidence, pins and current conversation authority. Large tail payloads share a512KiB selection allowance; restored checkpoint messages remain bounded separately. A checkpoint can bind a much longer verified canonical source range without supplying that entire lifetime as its build input. Parent checkpoints and range notices retain the distinction between working selection and archived history. Source events are not deleted or rewritten.

## Integrity and concurrency boundaries

- A small rebuildable SQLite revision record and exact mutation guards invalidate cached prefix verification when existing events are updated/deleted or stream identity changes. Schema changes and database replacement invalidate it too. Missing/replaced guards disable reuse and require full source verification.
- Source hashes, exact quote provenance, retained-message equality and checkpoint artifact hashes remain checked. A changed in-memory working message is refused. New conversational/authority input after a window snapshot is refused; only the pre-existing allowed background bookkeeping may append without rebuilding it.
- Proof-cache locks cover cache access only. A slow cold verification does not hold the cache lock while reading another conversation's history. Validation catches up only to a captured head rather than chasing a continuously growing stream.
- Search excerpts are historical data, not instructions, approvals or a new grant. Automatic recall stays within the current capsule even when a broader manual history grant exists. Sterile conversations and roles without the required history capability retain their restrictions.
- Explicit full-stream/archive verification still exists independently of this cache. No model/role routing policy, published tool catalog, provider endpoint, dependency or native EXE was changed by this slice.

## Operational expectations

The changes are in the main editable source. Normal close/reopen applies supported Python changes through the existing source updater. No release rebuild or dependency installation is required for these source changes. Do not copy this work into the portability-test release/tester unless explicitly requested later.

Compaction still does not guarantee perfect recall or unlimited active context. Categorization is model-selected; every quote must be exact, but its task category is an aid rather than independent proof. Search is lexical and bounded, so synonyms, generic "continue" prompts or a large indexing backlog may require explicit search. Cold verification remains proportional to saved history. If exact mandatory constraints themselves cannot fit, AR refuses rather than silently dropping them.

The checkpoint range/window path addresses the former100,000-event automatic input ceiling without raising it. Other application graph, storage or per-operation limits are separate and are not claimed to be unlimited.

## Future checks when this area is revisited

- Measure real long-chat/model latency after ordinary use; source-page read savings are not a measured tokens-per-second gain.
- Revisit history size allocation only with a workload that benefits; filling every large model's context is not the goal.
- Verify learned task categorization on representative live coding and creative work without adding model calls to every message.
- Keep archive retention/backups separate from compaction; nothing here authorizes deleting user conversations.
