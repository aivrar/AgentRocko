---
name: completion-gap-review
description: Review an integrated implementation or managed-operation wave for missing requirements, unreviewed directories, stale alternatives, cross-subsystem defects, incomplete checklist evidence, and overlooked product gaps. Use for integration reviewers, completion judges, final audits, or any claim that a broad task or checklist is exhausted.
---

# Completion Gap Review

Judge the complete approved scope rather than one worker receipt.

1. Reconstruct the objective, constraints, durable checklist, declared exclusions, changed paths, verification receipts, and current workspace inventory.
2. Build a coverage matrix for source, tests, UI, data/state, documentation, configuration, packaging, generated/stale alternatives, and subsystem interfaces. Mark each area covered, excluded with rationale, or still unknown.
3. Inspect integration seams and directory-wide consistency: entry points, duplicate or obsolete implementations, defaults, package metadata, ignore/exclusion rules, saved state, and UI-to-API round trips.
4. Distinguish an evidence contradiction from missing evidence. Never let a receipt-only pass substitute for workspace inspection when completeness itself is under review.
   For named code behavior, search the exact symbol first and read from its
   returned line; do not infer absence from the first page of a long file.
   Formal reviewers share a server-maintained catalog and must not launch
   competing full refreshes. Retry one transient stale/deferred targeted read
   before classifying the criterion as unknown.
5. When the claim is explicitly an entire-repository audit, the close of a
   multi-slice code phase, or final code completion, require one current
   repository-quality receipt. It must use repository-owned commands and cover
   source-and-test lint/static checks, the bounded full deterministic suite,
   diff/whitespace integrity, and a bounded inventory of generated or stale
   test outputs. If packaging, entry points, resources, or dependency metadata
   changed, it must also cover a clean build plus isolated installed public
   import/resource behavior. Run these gates sequentially and once; this rule
   does not broaden a narrow slice review into a repository audit.
6. Return a structured verdict. Suggest a new task only when it is material, in scope, absent from the checklist, non-duplicate, and has bounded owned paths plus observable acceptance criteria. Put creative growth in non-blocking suggestions unless explicitly promoted.

If acceptance depends on authoritative source outside the managed workspace,
compare against the bounded reference packet supplied by the parent. Every
independent reviewer must receive the same packet; absent evidence is unknown,
not permission to traverse outside the workspace or infer the contract.

Do not rerun every worker check, expand cancelled scope, or mark the operation complete; the orchestrator owns completion.
