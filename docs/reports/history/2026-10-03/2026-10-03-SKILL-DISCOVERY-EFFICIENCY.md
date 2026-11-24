# Skill discovery and efficiency: C429

2026-10-03. The requested skill-discovery slice is complete in source. This is a
source and isolated browser qualification, not installed delivery or proof that
a learned skill improves a model's work. No app build, packaging, installation,
activation, model call, dependency download or WSL change occurred.

## What changed

The existing workflow skill panel now includes **Find skills**. It searches four
sources together or separately: built-in routing skills, qualified publications,
retained donor references, and the owner's saved proposals. Filters cover name or
purpose, source, status and explicit role binding. Pages contain at most 16 compact
entries and 24 KiB, with fingerprints, required tools/authorities and the phases
that currently select the skill. Long metadata lists are shortened with their
full counts. Role filtering excludes references/proposals without explicit role
bindings instead of inventing their suitability.

Saved proposals also have their own keyword search. Listing reads hash-checked
database metadata, not every package file. Exact inspection still verifies the
whole content manifest and detects changed files. Qualified search filters
metadata before opening matching packages; every returned publication still
passes the existing active-artifact, qualification, failure-replay and independent
publication checks. The existing ranked API stays bounded at 256 records; the new
catalog uses keyset continuation to reach later records, including an empty scan
page when a selective query has no matches in the first window.

Discovery uses deterministic keywords and existing stores, with no model calls,
embedding service or new dependencies. The retained behavior library is loaded
and verified lazily under its existing lock, without opening unrelated donor
tool/source archives. It has 51 skill references; the 59 profiles are excluded
from skill results. Candidate quotas remain 128 per owner and 1,024 overall.
Archived proposals retain evidence; explicit deletion remains limited to
unqualified, unreferenced packages. Interrupted cleanup is shown in the proposal
inbox and counted separately in the catalog rather than advertised as a skill.

Existing routing already supplies full instructions only for selected skills;
this slice preserves that behavior. Finding a reference or proposal never
activates it, changes a phase, or grants tools. The main model's new read-tool
guidance explains the compact catalog and its continuation. Saved sessions keep
their old definitions. New sessions use policy **2.78.0 / discovery 58**; updating
an existing session remains an explicit operation.

Portability: package inspection and learned-artifact verification previously
followed absolute paths saved before a state-folder move. They now derive the
content location from the current state root and recorded hash, reject an
unexpected historical path suffix, and preserve the original records. Inspection,
archive/delete and learned-content tamper detection pass after copying state to
a new folder. The source folder is untouched. This is a Windows relocation test,
not a claim of cross-OS qualification.

## Verification and self-audit

- Targeted Python checks: **187 distinct cases pass**. The initial combined run
  had 183 passes and three failures. The follow-up's 40 passes cover those three,
  one added interrupted-cleanup case and the related discovery/routing/API checks;
  overlapping passes are not added to the total. The old routing test and phase
  disposition still said 2.76 while source already used 2.77; both now name 2.78.
- UI: **51 cases pass**, including search, pagination, owner/query bounds, plain
  text rendering, abort/disposal and reopening a suspended search. The console
  wrapper initially failed to print a Unicode check mark after the successful
  run; its saved exit record and test log show zero failures. No repeat was needed.
- Compatibility: **8,026 real application-tool definitions across discovery
  versions 1–57 are identical** to the saved pre-slice generator. The comparison
  uses 64 available application capabilities and refuses a vacuous catalog.
  Only the generic `application.orchestrators.read` definition changes in 58.
- OpenAPI and manifest regenerate exactly; all **120 schema files** are retained
  byte for byte. No API example was added.
- Lint found one unchanged pre-existing E731 lambda in the shared application
  service file. New skill modules and the changed skill authorities pass lint.
- Self-audit checks final source against test receipts, every unchanged line's
  bytes, saved originals, earlier recorded hashes where available, permission
  boundaries and the absence of duplicate definitions. Metadata lists do not
  claim content verification; real inspection/routing retain it.

The browser check used **AR's own governed Playwright runtime**, installed Edge
and the actual source panel, GovernanceClient and application-service bindings.
The host page and data were isolated test fixtures, not the full installed app.
I searched built-ins, advanced a page, filtered donor video skills, searched a
proposal and opened its fully verified procedure. Twelve UI actions and five
successful service requests produced no page/console errors. Both screenshots
were inspected. Shutdown left zero browser leases, processes or activities and
stopped the temporary server.

Observed backend request times were 42 ms for the first built-in page, 6 ms for
the next, 218 ms for the first donor-video search and 58 ms for proposal search.
These are individual fixture observations, not a benchmark or a promised latency.
The test proves a selective publication search reaches a hit after record 256
without verifying unrelated package payloads.

## Reference and handoff map

| Area | Files |
| --- | --- |
| Catalog and bounded matching | `src/agent_rocko/skill_catalog.py`, `skill_search.py` |
| Candidate/publication discovery and portable content | `src/agent_rocko/agent_skill_packages.py`, `skill_candidate_inventory.py`, `learned_artifact_authority.py` |
| Read permission and API wiring | `src/agent_rocko/orchestrator_application_services.py`, `api_contracts.py`, `contracts/product/agent-rocko-openapi-v1.json`, `agent-rocko-api-manifest-v1.json` |
| New-session model discovery | `src/agent_rocko/mediated_application_services.py`, `mediated_tool_builtin.py`, `mediated_tool_contracts.py`, `harness_routing.py` |
| Panel and client | `src/agent_rocko/ui/skill-candidate-panel.js`, `governance-client.js`; mounted by `orchestration-workflow-panel.js` |
| New behavior checks | `tests/foundation/test_skill_discovery.py`, `tests/ui/skill-discovery.test.mjs` |
| Current-version expectations | `tests/foundation/test_task_workspace_authorization.py`, `test_harness_routing.py`, `test_api_contracts.py`, `config/product/harness-library/recursive-phase-dispositions.json` |
| Evidence and exact source inventory | [Packet](artifacts/maintenance/skill-discovery-efficiency-20261003/README.md), `source-changes.json`, `source-review.diff`, `self-audit.json`, `manifest.json` |
| Prior research | [Learning and skills](side_auditor/2026-09-27-tq-vs-agent-rocko-learning-and-skills.md), [small-context visibility](side_auditor/2026-09-27-tq-vs-agent-rocko-small-context-tool-visibility.md) |

One-time edit scripts are records, not commands to rerun. The packet contains
exact originals, final source hashes, test commands/logs and catalog proof.

The wider harness roadmap and **B12-04 learned-skill utility remain open**. This
slice prepares discovery for creative workflows; it does not qualify every
creative procedure, auto-publish candidates, or prove an unassisted model finds
and uses the new catalog. Those require representative task/held-out evidence
when the creative work begins. Installed/native delivery remains separate.
