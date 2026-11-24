# Agent Rocko full TQ behavior-disposition decision layer

Date: 2026-08-31

## Outcome

The complete retained TQ behavioral inventory now has an item-specific semantic
decision rather than an all-`review_required` scaffold:

- 239 statically registered donor tool IDs;
- 59 donor profile records;
- 18 maintained `SKILL.md` procedures;
- 33 curated JSON workflows;
- six associated `agents/openai.yaml` metadata records remain hash-bound to
  their owning maintained skills.

All 349 records retain their exact donor source path, source SHA-256,
instruction SHA-256 where applicable, declared required tools, routing metadata,
and prompt-metadata hashes. Each now also records:

- one reviewed disposition from `adapt`, `unify`, `optional`, `retire`, or
  `reject`;
- one honest production-equivalence state;
- a concrete AR semantic target;
- exact current AR authority paths when an implementation or building block
  exists;
- an exact remaining gap whenever production equivalence is not composed;
- the decision basis and qualification state.

The field remains named `preliminary_disposition` for compatibility with the
existing bounded implementation-read API. Its values are now completed semantic
decisions, not the former `review_required` placeholder.

## Aggregate truth

| Decision | Count |
| --- | ---: |
| Adapt | 68 |
| Unify | 64 |
| Optional | 179 |
| Retire | 27 |
| Reject | 11 |
| **Total** | **349** |

| Production-equivalence state | Count |
| --- | ---: |
| Composed | 28 |
| Conditionally composed | 27 |
| Implementation present but uncomposed | 2 |
| Partial | 140 |
| Missing | 114 |
| Intentionally retired | 27 |
| Intentionally rejected | 11 |
| **Total** | **349** |

Therefore 55 exact records have a currently composed production equivalent, 27
of those only under an explicit optional-component condition. The other 294
records carry a nonempty exact gap or an intentional retirement/rejection
reason. This is decision completeness, not a false claim of 349-way behavior
parity.

Authority paths are attached to 244 records. The remaining records are mostly
unimplemented connector/provider features or deliberate retirement/rejection
decisions; they carry the exact gap instead. Every recorded authority path was
checked as a current repository file.

Breakdown by source kind:

| Kind | Adapt | Optional | Reject | Retire | Unify |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tools | 31 | 131 | 8 | 23 | 46 |
| Profiles | 29 | 16 | 0 | 3 | 11 |
| Maintained skills | 7 | 8 | 0 | 0 | 3 |
| Curated skills | 1 | 24 | 3 | 1 | 4 |

## Important product decisions

The pass used exact retained IDs and current AR authorities. It did not infer
parity from similar names.

- TTS, Omni, ComfyUI, and VME behaviors map to the single typed application
  service registry. Heavy engines remain optional and conditionally available;
  old sibling-app launch and arbitrary endpoint relay tools are retired or
  rejected.
- Basic browser sessions, navigation, semantic snapshots, confirmed
  interactions, screenshots, and cleanup are conditionally composed through
  `browser.control`. Advanced tabs, traces, HAR, upload/download, emulation,
  route interception, code generation, and vision-bound pixel action remain
  explicit partial or missing work.
- Repository reads, bounded search, manifests, hashes, and local-reference audit
  map to AR-mediated read tools. Direct writes, arbitrary shell text, and generic
  worktree shells do not. Product changes go through sealed H4 candidates,
  reviewed command IDs, independent qualification, and guardian-owned
  promotion.
- Generic mutable `run_skill`, arbitrary endpoint proxies, mutable web-adapter
  execution, global WSL cache dropping, and model-supplied shell execution are
  intentionally rejected.
- BraveAuto/TQ sibling control and legacy TQ configuration compilation are
  retired because AR is one distro with one harness, browser owner, model fleet,
  process lifecycle, and ingress.
- GitHub, Gmail, Outlook, Discord, Telegram, and X features remain optional but
  missing. Preserved connector source does not create an account vault,
  credentials, scopes, approval boundary, remote service, or production route.
- Media Buddy stock-media behavior is also explicitly optional/missing. It is
  not mislabeled as part of the four-distro transfer.
- Durable history, checkpoints, events, and qualified learned artifacts replace
  overlapping diary, USER.md, block, episode, archival, and shared-memory
  stores. Free-form mutable prompt-memory files are retired.
- Provider-cost preferences such as `free-first-*` are retired as behavioral
  profiles. Provider choice belongs to fleet presets and route policy, separate
  from role behavior.
- Existing generic repository, reviewer, browser, and creator roles are recorded
  as building blocks where exact donor specialist prompts/routes are not yet
  equivalent. Donor prompt text remains disabled.

## Safety and non-enablement

The ledger is a read-only truth layer. It adds no tool registration, alias,
route, prompt assembly, capability, listener, process, installer, dependency,
credential access, or UI surface. All records keep these flags false:

- donor execution enabled;
- donor routing enabled;
- donor alias added.

Top-level invariants also state that reading semantic decisions cannot change
production composition or enable preserved donor behavior. A composed decision
must name at least one AR authority and have no gap. Every non-composed decision
must carry an exact gap; partial and implementation-only records must also name
the current building-block authority. Reject and retire dispositions are
strictly paired with their corresponding intentional states.

## Dependency and prompt truth retained

The 70 behavior records with declared tool requirements still contain all 307
references to 105 unique preserved tool IDs. Six OpenAI-facing metadata records
retain their source path/hash, display name, short description, default-prompt
byte count, and default-prompt SHA-256. None of those prompts is assembled into
production messages.

The complementary 21-item critical required-tool semantic ledger remains the
more detailed source for those exact critical IDs. Its reviewed results informed
the full behavior decisions, including rejection of mutable `run_skill`,
retirement of the `workspace_branch` umbrella, conditional inference-team
lifecycle, and implementation-only Git publication.

## Files and verification

- Machine ledger:
  `config/product/harness-library/full-behavior-semantic-dispositions.json`
- Validator/read model:
  `src/agent_rocko/harness_behavior_dispositions.py`
- Explicit regeneration map:
  `scripts/generate_full_behavior_dispositions.py`
- Focused tests:
  `tests/foundation/test_harness_behavior_dispositions.py`

The generator has no heuristic fallback: every exact retained record ID must be
assigned once and only once, or regeneration fails. The loader validates the
fixed vocabularies, source snapshots, state/disposition/qualification
consistency, gap and authority rules, declared-tool coverage, and all
non-enablement flags.
