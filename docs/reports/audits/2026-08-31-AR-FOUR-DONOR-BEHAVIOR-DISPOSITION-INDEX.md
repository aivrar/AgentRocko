# Agent Rocko four-donor behavioral disposition index

Date: 2026-08-31

## Outcome

The first bounded pre-UI exit-gate item is closed as a truth and decision
layer. Agent Rocko now has one authoritative, non-executing index for every
behavior named by the audit across TQ, TTS, Omni Studio, and authoritative
Linux Video Maker Editor. The index contains 412 semantic decisions while
avoiding a second copy of TQ's 349 large records: it binds the complete TQ
ledger by exact path, ledger ID, SHA-256, count, and record-ID-set hash, then
itemizes the 63 creative decisions.

The machine authority is
`config/product/four-donor-behavior-dispositions.json`. Its validator is
`src/agent_rocko/four_donor_behavior_index.py`; the explicit regeneration
utility is `scripts/generate_four_donor_behavior_index.py`.

This work does not enable a donor import, helper, alias, prompt, skill,
`run_skill`, route, listener, UI, or process.

## Exact scope

| Donor | Semantic items | Exact source scope |
|---|---:|---|
| TQ | 349 | 239 tools, 59 profile prompts, 18 maintained skills, and 33 curated skills/workflows, delegated to the schema-2 full TQ ledger by exact hash/reference |
| TTS | 1 | One `use-tts-server` package containing exactly six files |
| Omni | 7 | Six skill packages containing exactly 22 files, plus one chat behavior bound to the session store, session routes, worker chat/OpenAI routes, and model worker |
| Linux VME | 55 | Exactly 46 statically inventoried `TOOL_DEFINITIONS` symbols and nine exact AI prompt files |
| **Total** | **412** | Windows VME remains excluded |

The validator resolves every creative source through the existing exact donor
archive and exactly-once feature-disposition ledger. The TTS package, all six
Omni packages, and all nine VME prompt files must cover their named payloads
without omission or duplication. The VME tool catalog is parsed with Python's
AST as data; donor modules are never imported.

## Aggregate decisions

| Disposition | Count |
|---|---:|
| `adapt` | 91 |
| `optional` | 192 |
| `reject` | 12 |
| `retire` | 29 |
| `unify` | 88 |
| **Total** | **412** |

| Production-equivalent state | Count |
|---|---:|
| `composed` | 51 |
| `conditionally_composed` | 40 |
| `implementation_only` | 3 |
| `intentionally_rejected` | 12 |
| `intentionally_retired` | 29 |
| `missing` | 114 |
| `partial` | 163 |
| **Total** | **412** |

There are 91 production-composed equivalents, including conditional optional
runtime equivalents, and 321 decisions with an exact remaining gap or an
intentional reject/retire basis. Every one of the 63 creative entries names
concrete current AR authority files; this does not turn a partial target into
a composed claim.

## Creative disposition truth

The creative-only 63 decisions are 23 `adapt`, 13 `optional`, one `reject`,
two `retire`, and 24 `unify`. Their states are 23 `partial`, 13
`conditionally_composed`, 23 `composed`, one `implementation_only`, one
`intentionally_rejected`, and two `intentionally_retired`.

Important boundaries are explicit:

- The TTS package and all six Omni packages remain partial adaptations. Typed
  AR services and policy 2.0.0 observer skills are real, but there is no claim
  that the donor instruction packages, prompt metadata, or helper scripts are
  published AR skills.
- Omni chat remains partial. Its intended target is an explicit split:
  direct multimodal model testing belongs in a labeled model playground;
  agentic creator assistance belongs in a durable creator sub-orchestrator.
  Existing model inference, orchestrator chat, and creator observation do not
  silently qualify the donor session/stream/cancel/context behavior.
- Linux VME's generic JSON-pointer project-patch preview and separate TQ
  companion probe are intentionally retired. AR uses schema-bound timeline
  commands and its own model/fleet truth.
- The VME `timeline_json_builder` prompt is intentionally rejected because it
  permits generic patching and guessed metadata placement. Useful edit intent
  remains available through typed revision-fenced VME commands.
- The manual-BPM preview is `implementation_only`: its compiler/core behavior
  is real and tested, but no exact standalone production application-service
  action currently composes that donor tool.
- Other VME items are marked composed only where a concrete unified service
  implements the same behavior. Optional TTS, Omni, and Comfy effect paths are
  conditional on their qualified installed runtime rather than falsely
  advertised as installed engine parity.

## Policy 2.0.0 revalidation

The TQ profile and skill production-equivalence claims were rechecked against
`agent-rocko.default@2.0.0`: 16 roles, 19 skills, 13 production phases, and 34
exact specialist read projections. The index binds the policy semantic hash
and the canonical projection-inventory hash.

No TQ disposition or state required promotion or demotion:

- all 59 TQ profiles still have zero whole-prompt production-equivalence
  claims;
- 51 TQ maintained/curated skills retain 10 production-composed-equivalent
  claims after their exact retained sources and current services were checked;
- specialist roles and read projections improve the concrete adaptation
  target, but a related AR role never establishes whole donor prompt parity.

## Hash and drift boundaries

The index binds:

- TQ full behavior ledger SHA-256
  `0359b2429b8c4e3371aadefbf517581ab427eb4cd9183d6a023be13676d23929`;
- creative source-manifest SHA-256
  `0bb12fa54ded1ceafa256ccf3266c19fd91fdfd44bab4e3404aa16a05d654280`;
- creative feature-disposition SHA-256
  `35e1a92963e4ffbce78f78b866c4425023ef1c59ccc749f387bfe5d6643bc5f9`;
- Linux VME orchestrator-tool source SHA-256
  `24b87577805a88ae41bd41435a24c4093842adef6e379eb3c7c39aafccb59404`;
- policy semantic SHA-256
  `dddec9c1ddd3734c142c38fde5d975d91a03fb9ca088eeabb767c669846702cd`;
- specialist projection inventory SHA-256
  `44a3fb076db65864b4bc41bd17ec8f0e3c00ed58346d891c4593cffbc905b29c`.

Loading fails closed on a changed source ledger, payload aggregate, feature
ledger, VME symbol/description, prompt/package frontmatter, policy,
application-service catalog, projection inventory, disposition vocabulary,
state/qualification pair, omission, duplication, unsafe authority path, or
attempt to enable donor execution/routing/prompt assembly/aliases.

## Qualification

- Six four-donor index tests passed, including exact counts and deliberate
  omission, duplication, hash, symbol, and decision-drift failures.
- Nine focused TQ full-behavior ledger tests passed.
- Ruff passed for the new loader, generator, and focused tests.
- JSON parsing passed, and deterministic regeneration check passed.
- No GPU/model work, service, listener, UI, donor helper, or donor import ran.
