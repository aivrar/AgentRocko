# Workspace cleanup — 2026-09-19

The user redirected work from harness development to workspace cleanup.
No harness changes, model trials, application restart, or model reload were made.

## Removed material

The explicit removal manifest covers obsolete package generations (keeping the
two newest dated full builds and current native generations), old pytest scratch
workspaces, downloaded test-only CLI binaries, generated Python package output,
and Python/pytest/ruff caches. Every target was checked against the workspace
boundary and Git's tracked paths. Linked fixtures were excluded.

Exact completed removals and totals are recorded in:

- `artifacts/maintenance/cleanup-20260919-removed.jsonl`
- `artifacts/maintenance/cleanup-20260919-result.json`
- Inventory and reviewed plan are alongside those receipts.

Counts and byte totals describe logical file sizes, not measured physical disk
allocation. The receipts distinguish completed removal from planned removal.

## Preserved material

Source, tests, configuration, contracts, models, credentials, runtime state,
the primary `ext4.vhdx`, recovery snapshots, candidate source snapshots,
screenshots, trial receipts, qualification reports, research, and scorecards
remain. The subsequent documentation organization moved 182 root reports into topic
folders and updated references. See [the documentation index](README.md).

The 14 GB disk under `build/portable-work/wsl-8592-20260905-045726` is still
registered as `linbox-Agent_Rocko-build-8592-20260905-045726`. It was preserved;
retiring a registered distro requires a separate assessment of its contents.
Guardian backup images and WSL replacement state were also retained.

The existing `packaging/prune-build-artifacts.ps1` was **not** executed: its
broad selection would include this registered build workspace and current
native build directories. Do not use its apply mode without reviewing those
retention assumptions.

## Search hygiene

Root `.ignore` excludes bulky QA evidence and runtime/cache trees from routine
ripgrep searches without changing Git tracking or application behavior.
Verification found 2,396 default-search files, no excluded-tree leaks, and
the main orchestrator source still visible. Historical evidence remains
searchable explicitly with `rg --no-ignore` and a targeted path/glob.

See [Workspace navigation](WORKSPACE-NAVIGATION.md) for entry points.
