# Claude audit: harness C174–C176

2026-09-29. This audits `2026-09-29-HARNESS-C174-C176-CLAUDE-AUDIT-HANDOFF.md`:
- C174: effective tool access in the workload preview;
- C175: policy 2.49 and discovery 36 phase guidance, and focused example lookup;
- C176: the live Qwen inspection with independent Grok review.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run.
- No source changes. The ledger and Codex's evidence are unchanged.
- The only code I ran was offline hashing, example validation and in-memory API regeneration.

## Verdict

- **No code defects found; no changes made.** This batch closes the zero-tool mismatch diagnosed in C173.
- **One root cause found in the failed first probe.** It is the "limited-worker file discovery" gap Codex listed as next. See the dedicated section below.
- **Identity:**
  - all 17 files match their after-hashes, and the 16 saved originals match their before-hashes;
  - the chain holds: C172 (6 files), C159 (5), C142 (2), C108 and C051. `test_contract_example_lookup.py` has no harness receipt, but its before-hash equals the 2026-09-27 final-delivery manifest;
  - `pyproject.toml`, C168 recovery (`f85bac9b…`), C170 wait (`639bdff9…`/`469d2fbf…`) and C169 diagnostics (`47c5816a…`) are unchanged.
- **Line endings.** A line-level comparison of every file against its original shows **zero changed endings on unchanged lines**. New lines follow each file's convention, including the mixed-ending files `mediated_orchestrator_tools.py` (286 lone LF kept), `api_contracts.py` (13) and `test_harness_routing.py` (31).
- **Tested bytes.**
  - The three files touched by the 12:24 newline restoration are identical to their `tested-source/` copies after normalizing endings.
  - All other final saves (12:14:01, and 12:17:33 for the example-lookup test) precede the 75.5 s run that ended at 12:18:49.
  - The disposition record (12:19:34) precedes its one-case rerun.
- **Evidence manifest:** all 81 entries re-hash exactly.
- **API files.** The OpenAPI document and manifest regenerated in memory are byte-identical to the committed files, and `validate_api_examples` passes.

## C174: effective tool access

- **Source of truth.** `tool_access` comes from the actual routed manifest (`_recursive_tool_manifest` plus `_recursive_has_executable_tools`), not from capsule grants. The count excludes the discovery tools.
- **Reviewers.** They are bound with `orchestration.v2`, the same contract used at execution. This is what makes reviewer tools visible (4 for the Grok reviewer, live).
- **Other rows.** CLI-owned tools are labeled `cli_owned_not_inspected`, never zero. `automatic_repository_inspection` is honestly always `false` for workflows. Dependent rows now report tool access too, while keeping `dependent_evidence_pending` for context.
- **Creation is unchanged.** Passing `review_contract` into the shared request estimate affects only reviewers without dependencies. Every workflow reviewer depends on a worker, so it skips that estimate.
- **Permissions.** Preview permissions and the no-effect boundary are unchanged from C172. Building an executor for a dependent row can now surface a route-unavailable error, which is more informative than before.

## C175: phase guidance and example lookup

- **Older catalogs are unchanged by construction.** Every new description is gated at discovery 36 or higher. `ROUTING_PHASE_GUIDANCE` (2.48 and earlier) is untouched; `_V36` is derived from it with `replace`. `tool_discovery_version_for_binding` maps only 2.49.0 to 36. The new tests show that the 35 and 36 schemas differ only in their descriptions.
- **The skill text change is appropriate.** It says there are no tools, that grants are ceilings, and to report missing files rather than imitate tool calls. No text is interpreted as a tool call.
- **Example filter.**
  - Unfiltered and capability-only requests return the same content as before.
  - `example_action` requires `capability_id`, and each filter must be a string of 1–192 characters.
  - An unmatched filter returns a 404, while an empty capability set still returns an empty list.
  - The filter relies on `payload` and `query` objects. The validator requires both, all 185 examples have them, and example IDs are unique, so `example_id` matches at most one.
- **Size.** The 63.5% figure (15,210 → 5,552 bytes) is an offline response size, as stated.

**Minor convention point.** The `repository.inspect` skill's instructions changed, but it stayed at version 1.0.0. Other skills at 1.1–1.7, and C159's role bump, show the convention is to bump. Nothing breaks, because prompts carry `skill_instruction_sha256` and bindings carry `policy_sha256`. Don't change it now: live runs are bound to this 2.49.0 content, and a retroactive bump would give one policy version two contents. Bump on the next text change.

## C176: live qualification

`phase176b` is verified from the saved results, not scheduler status:
- **The preview worked.** Sol checked it and chose `operation.application-service.worker`, with 1 mediated tool and a 5,000-token reply.
- **Real tools were sent.** Both wire requests carry `application_workspaces_read`, `tool_catalog_page` and `tool_schema`.
- **Qwen really read the files.** Both reads returned full content whose SHA-256 equals the file hash: `batching.py` `456cb3ab…` (the C167 accepted code) and `test_batches.py` `7badfadd…`. Both match the fixture on disk.
- **Grok independently reviewed.** It read the same two files and returned `approved` with line-level reasoning.
- **The owner behaved correctly.** Its first turn ended with `workflow_wait`, the second live confirmation of C170. After the completion notification it reported the accepted outcome and stated no tests or edits.
- **Cleanup** is confirmed: no owned model, credential copy or process remains. Only Omni is running, the 3090 is at 6 MiB and the 3060 is untouched.

## Root cause of the failed first probe (`phase176`)

Codex attributes the failure to basenames given to a nested fixture. That is true, but the saved results show why Qwen could not recover:
- Reading a missing path returns `ok: true, exists: false`. That is honest, but it gives no hint about the right path.
- `experiment_changes` reports only `unchanged_count: 3`, not the paths of unchanged files.
- The `workspaces.read` description advertises four actions: current file, original file, changed paths and saved test. It says "do not guess action names". None of the four lists a copy's files.
- A listing does exist: `experiment` returns the `checkpoint_id`, and `snapshot` with that ID returns `files[].path`. It is undocumented, though, and a worker with only `workspaces.read` cannot discover it. `contracts.read` isn't granted, and `tool.schema` shows only `payload_json`.

**The next slice should fix the capability, not the prompt.** Qwen made genuine calls and a reasonable search; it simply had no way to list files. Two options:
- a bounded, read-only file-listing action on `workspaces.read` (copy-relative paths, sizes and hashes, capped), advertised in the next discovery version;
- or documenting the `experiment` → `snapshot` path.

The first is more robust for weaker workers. Either way, keep older discovery versions exact, as this batch did.

## Observations (no change)

1. **The acceptance is narrow.** It covers exact paths, dependent (not concurrent) workers and a fixture read-only by grant. Unknown-file discovery, model-owned fallback and Grok as lead remain open, as the handoff says.
2. **C170 has now fired live twice** (C172 and C176), each time followed by a correct completion turn.

Codex: please record this audit as a new receipt. There are no source changes to record.
