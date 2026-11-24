# Creative donor behavioral-asset preservation

Date: 2026-08-31

## Outcome

Agent Rocko now retains the creative donor skill packages, prompt metadata,
references, helper scripts, and Linux VME specialist prompts that the full
four-distro audit found absent. The transfer is intentionally preservation
only. It does not import a skill package, execute a helper, activate a prompt,
publish a skill, change role selection, or add a runtime route.

The existing singular donor archive and exactly-once disposition ledger remain
the machine authorities:

- `config/product/donor-source/source-manifests.json` records exact provenance,
  byte counts, extension counts, and aggregate hashes;
- `config/product/donor-source/feature-dispositions.json` assigns every retained
  file exactly one explicit `preserved_unbound` disposition;
- `src/agent_rocko/donor_source_archive.py` performs bounded, symlink-safe,
  metadata-only verification;
- `src/agent_rocko/donor_feature_dispositions.py` fails closed on missing,
  duplicate, unknown, executable, importable, activatable, or routable claims.

No second preservation system or behavior registry was introduced.

## Exact transfer

| Payload | Donor source | Files | Bytes | Aggregate SHA-256 | Provenance |
|---|---|---:|---:|---|---|
| TTS skill | `E:/tts_server/skills` | 6 | 20,838 | `3276ed8fc55fa41e3b8657c5e44f707d2f0711d7519dbac6378e461894760e1d` | donor tree has no Git metadata |
| Omni skills | `E:/linux/template/app/apps/Omni_Studio/skills` | 22 | 108,964 | `67300ee44dd136b3c2917d6efdcf69ce41c28dfdb469e664d61a0a414205e52c` | clean subtree at `0d03820f443e74b34fae5b604a1924157ba80505` |
| Linux VME prompts | `E:/video-maker-editor/docs/ai_skills` | 9 | 11,640 | `e782f22a186d4cb6bd80e21dea9959edbba65bb5c954d4b2516c6dfe3d7d5774` | exact files from dirty donor tree at `189789d69f07392d7876077d41658c2a35747a5d` |

The tranche is 37 files and 141,442 bytes. Every retained file is byte-identical
to its named donor source, including donor line endings. The aggregate is the
archive's deterministic hash over sorted relative path plus each file's exact
SHA-256; it is not a hash of concatenated file content.

TTS contributes one complete six-file `use-tts-server` package: `SKILL.md`, one
`openai.yaml`, three references, and one API helper. Omni contributes all six
packages and all 22 files: audio API, capability audit, Comfy API, Comfy
testing, GPU orchestration, and model API. Linux VME contributes the nine role
prompts for critic/validation, effects, GPU/model operation, local endpoints,
music-video planning, Omni media, timeline JSON, TTS scripts, and video
direction.

The separate Windows VME build is deliberately excluded.

## Why these files are not active AR behavior

The donor instructions contain useful, tested operating knowledge, but also
name retired ports, donor-specific paths, old launchers, direct helper calls,
mutable update procedures, and resource assumptions. Treating their presence
as production readiness would bypass AR's one ingress, artifact authority,
optional-component truth, H2 resource broker, mediated tools, approvals,
containment, logging, and complete shutdown.

Accordingly, every new disposition has:

- `status: preserved_unbound`;
- no AR implementation paths;
- `production_enabled: false`;
- import, execution, prompt activation, and production routing disabled by both
  the archive policy and disposition policy.

The two retained Python helpers are source evidence only. Nothing adds the
archive root to `sys.path`, registers those scripts as tools, or invokes them.
The YAML and Markdown files are not fed into a model or exposed by production
skill search.

## Later adaptation gate

A later non-UI tranche may adapt useful behavior package by package. Presence
in this archive is never enough. Each adaptation still needs current AR-owned
contracts, single-ingress semantics, mediated tools, exact approval behavior,
safe artifacts, qualified optional components, resource ownership,
cancellation, logging, shutdown, and focused independent verification. Linux
VME prompts must additionally be reconciled with the master/sub-orchestrator
role model rather than installed as a parallel VME orchestrator.

This preservation closes the irreversible-loss gap only; it does not raise the
three donor skill families or VME roles to production-ready status and does not
authorize UI work.

## Updated archive truth

The unified creative archive now contains 7 payloads, 185 files, and 4,881,030
bytes. The exactly-once ledger contains 27 groups. Its file states are:

- 3 `adapted_bound`;
- 86 `adapted_partial`;
- 9 `installer_evidence_only`;
- 84 `preserved_unbound`;
- 3 `superseded_by_unified_ar`.

The unresolved count is 179 because all 37 newly retained behavioral files are
truthfully unbound.

## Verification scope

Focused tests validate exact production aggregates, all three new payload
hashes, bounded Markdown/Python paging, explicit import/execution/activation/
routing denial, exactly-once disposition coverage, all eight new disposition
groups, tamper rejection, unsafe-policy rejection, and self-awareness totals.
The verification reads static files only. It starts no product process, donor
daemon, browser, model, GPU workload, listener, installer, or helper script.
