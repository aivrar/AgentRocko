---
name: tq-self-development
description: Implement user-requested TQ Server capabilities through its own coding harness while preserving repository boundaries, using the shared workspace index, focused ownership, independent verification, and reviewed learning.
---

# TQ Self Development

Use this procedure only when the assigned workspace is TQ Server and the user
asks TQ to inspect, repair, extend, or improve itself.

1. Treat repository guidance, current source, regression tests, and maintained
   documentation as authoritative. Never infer work from dated evidence or old
   task lists, and never reset unrelated dirty-tree changes.
2. For a broad request, inspect `workspace_index` once. Refresh it at most once
   when stale, then use `workspace_search`, `workspace_describe`, and
   `workspace_read`; do not recursively rediscover the same tree in each role.
   For an exact named file, read it directly.
   Before delegating, call `fleet_status` once and use only exact advertised
   profile identifiers. Never invent a role or profile name. Use at most two
   reconnaissance helpers, only for named non-overlapping questions the shared
   index cannot answer. Preserve the remaining turn for implementation,
   focused verification, and a useful response before the parent deadline.
3. Convert the user's ordinary-language outcome into a bounded implementation
   contract. Locate the owning source, its incoming/outgoing connections,
   related tests, UI surface, and maintained documentation before assigning
   edits. Ask a question only when a material choice cannot be discovered.
4. Give each writer non-overlapping paths and observable acceptance criteria.
   Prefer deterministic code and typed structures over asking a model to emit
   fragile JSON or invent schemas that TQ already knows.
5. Run the smallest relevant test first. Independently review behavior,
   routing, permissions, stale-state handling, resource use, and documentation.
   Restart the bridge or app only when the changed runtime requires it.
6. At the close of a multi-slice self-build phase, run one repository-owned
   quality closeout rather than repeating broad gates after every edit. Cover
   source and maintained tests in lint/static checks, the bounded full suite,
   diff integrity, stale generated/test output, and—when packaging changed—a
   clean artifact with an isolated installed public-path check. Every command
   must be valid from its declared working directory and independent of a
   caller's previous current directory.
7. A successful episode remains evidence, not automatically executable skill
   code. Recommend retention only when the procedure is generalized, free of
   session/workspace identifiers, objectively verified, profile-scoped, and
   useful beyond the current repair.
8. Report exactly what changed, what was verified, and what remains unproven.
   Do not claim 10/10 from source inspection or a single happy-path run.
