# Four-donor API and control review

[Current scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) · [Findings and owners](COMPARISON-FINDINGS.md) · [Acceptance assessment](comparison-assessment.json)

## Completed source pass

| Donor | Route registrations compared | Named UI surfaces reviewed | Detailed records |
|---|---:|---:|---|
| TQ Server | 219 | 10 | [API](TQ-API-COMPARISON.md), [controls](TQ-CONTROL-COMPARISON.md) |
| Full TTS Server | 94 | 6 | [API](tts-route-review.json), [controls](TTS-CONTROL-COMPARISON.md) |
| Omni Studio | 277 | 12 | [API](OMNI-API-COMPARISON.md), [controls](OMNI-CONTROL-COMPARISON.md), [MOSS](CONTROL-REVIEW-2.md#d26-c13) |
| Linux Video Maker Editor | 159 | 9 | [API](VME-API-COMPARISON.md), [controls](VME-CONTROL-COMPARISON.md) |
| Total | 749 | 37 | Source-only; no new installed qualification |

Each route has a donor implementation reference/fingerprint, an AR operation or explicit replacement/gap/private-transport disposition, and semantic differences. Mappings do not promise the donor's old URLs, status codes or unrestricted path/proxy access.

Control evidence records 458 TQ and 678 VME static HTML elements and 151 Omni dynamic field expressions in addition to the original census. These overlap earlier inventories and must not be added together as feature counts. Literal attributes/expressions alone do not prove dynamic defaults or visibility.

The detailed comparisons include 19 TTS model-default dictionaries, 48 TTS request fields, 29 inference-builder inputs, 32 Comfy launch descriptors, 27 audio effect fields, 148 Video Editor effect-specific fields and 13 transform fields. All 148 video effect fields have guided AR counterparts; two 0/1 inputs become equivalent selectors. Strength-linked blank defaults are explicit. Edge-detection high threshold differs (.30 versus .42); this is tracked, not silently counted equal.

## Findings and task ownership

[Thirty-two findings](COMPARISON-FINDINGS.md) include missing controls, source defects, deliberate differences and corrections of older overstatements. Six independently closable tasks were added during this pass; other findings attach to existing work. There are now 65 non-audit tasks in the ledger, not 65 newly discovered bugs.

Examples needing work: operation checklist revision/reviewer-task acceptance; generic Omni output recovery; workflow GPU placement; long-form audio composition; guided MiniMax loading; native CLI control dispositions; ACE optional-boolean defaults; music key/seed guidance.

Corrected stale gaps: backend Comfy PNG staging, large media uploads, multi-clip drag, Media Library grid/list and transport/zoom/rotation, layer loudness/quality, and chromatic angle/offset animation already exist. Their narrower remaining UI or qualification gaps stay explicitly tracked.

## Acceptance and next bounded step

All ten source-comparison gates are satisfied. The comparison artifact is rated **10/10 for its recorded four-donor source scope**. This is not an AR product-readiness score or a guarantee that future runtime testing cannot find bugs.

[The final dynamic-field dossier](DYNAMIC-FIELD-COMPARISON.md) resolves the three earlier residual groups with36 individual TQ profile fields,15 Omni fields,22 Video provider fields,35 beat targets and50 keyframe targets. The apparent AnyGPT256-token default mismatch was ruled out by tracing the actual request DTO, and four donor keyframe labels without continuous renderer consumers were kept out of mandatory port work.

All42 audit items are closed. The65 implementation/repair/decision/qualification/delivery items remain separately open. Start the next implementation batch with B01-01/B01-02, which protect TTS cleanup ownership and recovery. No product fixes, full test suites, builds, activation, downloads or live model calls were needed for this comparison pass.
