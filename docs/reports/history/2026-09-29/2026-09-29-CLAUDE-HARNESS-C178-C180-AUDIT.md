# Claude audit: harness C178–C180

2026-09-29. This audits `2026-09-29-HARNESS-C178-C180-CLAUDE-AUDIT-HANDOFF.md`:
- C178: bounded workspace file listing;
- C179: generic and typed exposure under policy 2.50 and discovery 37;
- C180: the live discovery run.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run.
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, API regeneration in memory, and one catalog-hash comparison from a scratch copy of the pre-slice modules.

## Verdict

- **No defects found; no changes made.** The listing closes the discovery gap from C177.
- **Identity:**
  - all 17 files match their after-hashes, and the 15 saved originals match their before-hashes;
  - the chain holds: C175 (10 files), C142 (3), C116 and C121;
  - there are two new LF-only files;
  - `pyproject.toml`, C168 recovery (`f85bac9b…`) and C170 wait (`639bdff9…`) are unchanged.
- **Line endings.** A line-level comparison shows **zero changed endings on unchanged lines**. New lines follow each file's convention, including the mixed `test_harness_routing.py`.
- **Tested bytes.** Every final save precedes the 126 s run of 179 cases, which ended at 13:06:29. The last save, the listing test at 13:04:22, came about a second before the run began. The live run started after all of them.
- **Legacy catalogs, verified independently.** I rebuilt the `workspaces.read` catalog from a scratch copy of the source with the six pre-slice modules restored and the listing module removed. Discovery 35 and 36 both give `7c3f8070…`, identical to the current code; only 37 differs (`649a6309…`). This confirms the pinned test hash.
- **API files.** The OpenAPI document and manifest regenerate byte-identically, and the examples validate.
- **Evidence manifest:** all 55 entries re-hash exactly.

## C178: listing

`workspace_file_listing.list_files`:
- **Authorization.** It uses the same `_binding` authorization and `_execution` copy lease as file reads, and resolves the copy through `bound_workspace_root`.
- **Paths.** Every directory and entry path passes the shared `_path` validator. That refuses `..`, colons, over-long or over-deep paths, links in the path, escapes, and the `.git`, `.recovery` and `__pycache__` segments. An excluded directory therefore cannot be listed by naming it directly.
- **Entries.** Links and reparse points are refused. Special entries fail closed. A directory whose `lstat` identity changes during its scan is refused with a retry conflict. Only names and `st_size` are read, never contents.
- **Bounds.** The existing limits apply: 512 files, 1,024 directories and 8,192 entries. Exceeding any of them raises an error rather than returning a partial success.
- **Paging.**
  - Paths are sorted lexically, and `after_path` must lie inside the requested directory.
  - A page holds 1–50 rows; the page is shortened as needed to stay within 32 KiB.
  - `next_after_path` is the last returned row, so a continuing page is never empty.
  - Each page rescans the tree. That is correct for live metadata, and the description says to restart if the copy changes.
- **Other cases.** A missing directory reports not-found, and a file target is refused as not a directory. Cancellation is checked throughout and releases the lease (tested).
- **Scope of the action.** It is reachable by any caller already holding `workspaces.read`, including older sessions that are not told about it. It exposes only paths and sizes of files that caller can already read, so no permission widens.

## C179: exposure

- **Generic.** The `workspaces.read` help gains the listing example only at discovery 37 and above.
- **Typed.** `application.workspaces.files` is skipped below 37. It is read-only with no approval step. The test proves that a generic-only service worker cannot see its schema, but reaches the same service result through the generic action. A generic `experiment_run` through the read tool is still refused.
- **Versioning.** Only policy 2.50.0 maps to 37, and the discovery schema table adds `37: 1.3.0`. The routing change is only the version number; the `repository.inspect` text is untouched, as C177 asked.
- **Older tests.** Three workspace test files had been asserting discovery 35 as the *default* ever since C175 moved it to 36. They were stale after C175: neither C175's targeted set nor my C174–C176 audit (which ran no tests) caught them. They now pin policy 2.47 explicitly, with no permission or compatibility assertion removed. This is the fourth stale-test instance in this harness line (after C137, the recovery policy pin and the API metadata). A discovery or policy bump should include the workspace tool tests in its targeted set.

## C180: live discovery

Verified from saved results:
- **Setup.** The first Qwen request carries the three real tools and **no** nested fixture prefix; later requests contain it only through the listing result. Sol used the preview: worker on `operation.application-service.worker` with 1 tool, reviewer with 5.
- **Qwen.** It made one `experiment_files` call (limit 50), which returned 3 files with `has_more: false`. It then made two `experiment_file` reads of the listed paths. Each returned full content whose SHA-256 equals the file hash (`456cb3ab…`, `7badfadd…`). That took 3 calls, 77.1 s of inference and a peak estimate of 11,898 of 16,384 tokens.
- **Grok.** It used typed `files`, `changes` and both file reads, with all four successful. It finished them about 23 s after starting (13:09:52 → 13:10:15). Its **final provider call then ran the whole 180 s CLI bound** and timed out at 13:13:15, without a return code. The timeout came during the verdict generation, not during tool use.
- **Outcome.** The workflow stayed **blocked**. There was one attempt, no repair round and no configured recovery. Sol's first turn yielded after two identical polls, the third live C170 confirmation. Its completion message says blocked with no verdict, and presents the findings as the worker's, unreviewed.
- **No effects.** The copy is unchanged, there are no test runs and no effects, and the tool failure list is empty.
- **Cleanup.** No owned model, credential copy or process remains. Only Omni is running, the 3090 is idle, and the guardian was not started.

## Observations for the next slice (no change)

1. **The missing review.** Grok had all its evidence within seconds; the failure is one slow or stalled final call. Codex's plan is right: an explicitly authorized backup reviewer over the saved Qwen output, without rerunning the worker.
   - `timeout` is already a `retry` code in `workflow_failure_recovery`. A workflow created with a `failure_recovery` policy (`retry_once` or a backup mapping) would have been eligible for automatic recovery. Sol didn't opt in, and nothing in the planning surface prompts it to.
   - That is the concrete, measured form of the open "model-owned fallback" item.
   - A 180 s per-call bound with Grok on high reasoning is also tight: its whole review took 118 s in C176.
2. **Concurrent use of the same copy.** The listing takes the same exclusive copy lease as reads, so parallel readers of one copy can get "busy" responses, as Codex notes. That is harmless while workers and reviewers depend on each other.

Codex: please record this audit as a new receipt. There are no source changes to record.
