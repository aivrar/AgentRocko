---
name: repository-reconnaissance
description: Map an entire repository with bounded parallel specialists before creating an implementation checklist. Use when asked to index, understand, audit, inventory, finish, or substantially improve a whole codebase or project rather than a narrow file-local task.
---

# Repository Reconnaissance

Perform reconnaissance only; do not edit, install dependencies, or start implementation.

1. Read repository guidance and classify top-level paths as source, tests, assets/content, documentation, generated/vendor, cache, or mutable data.
2. Use bounded counts and targeted searches. Never crawl outside the assigned workspace and never mistake build output or archived evidence for authoritative source.
3. Divide evidence into independent domains: architecture/source topology; build/tests/runtime; assets/content/data; and product behavior/UX. Add domain-specific slices when the project warrants them.
4. For each slice, report inspected paths, entry points and symbols, subsystem connections, observed gaps, excluded areas, and concrete candidate tasks. Separate facts from inference.
5. Reconcile overlaps and contradictions across reports. Produce a coverage matrix showing every major area as covered, intentionally excluded, or still unknown.
6. Discover the repository-owned quality contract before planning edits. Record
   the maintained lint/static-check command for source and tests, the bounded
   full deterministic test command, packaging/build and isolated public-import
   check when the project ships an installable artifact, and the repository's
   generated/temp-output boundaries. Do not invent conventional commands.
7. Construct the durable checklist only after the coverage matrix is satisfactory. Give every pending implementation item explicit dependencies, a non-empty wave and rationale, non-overlapping owned paths, and observable acceptance criteria. Put one `review_after` marker on the closing item for each meaningful wave, make that item depend on the other tasks in its wave, and verify the returned durable checklist matches the displayed plan. Persist material questions and decisions in the operation contract, set `require_task_contracts=true` for concurrent execution, and preserve explicit non-goals. For a multi-slice code phase, include one closing repository-quality gate that reuses the discovered project-owned commands; do not duplicate that gate after every narrow edit.

Stop after synthesis when execution has not been authorized. A broad file count alone is not repository understanding.
