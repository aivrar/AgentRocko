# Workspace navigation

## Current work

- [Current user directives](../CURRENT-USER-DIRECTIVES.md)
- [Harness overview](../HARNESS-MASTER-OVERVIEW.md)
- [Readiness scorecard and open issues](../2026-09-06-OVERALL-READINESS-SCORECARD.md)
- [Build entry point](../START-HERE-FULL-BUILD.md)

## Where to search

- Implementation: `src/`, `native/`
- Tests: `tests/`, `src/agent_rocko/self_build_tests/`
- Configuration and contracts: `config/`, `contracts/`
- Packaging and tooling: `packaging/`, `scripts/`
- Reports and research: [documentation index](README.md), `docs/reports/`, `docs/research/`, `appendices/`
- Historical trial evidence and helper scripts: `artifacts/qa/`
- Cleanup inventory and receipts: `artifacts/maintenance/`

Use `rg PATTERN src tests config contracts` for focused code searches.
Routine ripgrep searches now omit runtime state, caches, and the large QA tree
through the root `.ignore`. To search retained evidence explicitly, use
`rg --no-ignore PATTERN artifacts/qa/harness-readiness-20260907 -g '*.json'`
or supply a particular file. Avoid unrestricted recursive `rg -uuu` searches.

Historical reports are grouped by topic under `docs/reports/`; design research is
under `docs/research/`. Current entry points and the five provenance-bound donor
inventories stay at the root. Runtime disks, models, credentials, recovery
snapshots, and current release/rollback files are not ordinary caches.
