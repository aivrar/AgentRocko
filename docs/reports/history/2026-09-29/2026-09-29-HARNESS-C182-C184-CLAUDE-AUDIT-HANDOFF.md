# Claude audit handoff: C182-C184 recovery planning

Please audit this combined **core harness** slice after accepted C181. No app build, installation, activation, native compilation, downloads or UI changes. The installed guardian was never started. No new model run or full suite is needed for this audit.

## Read first

1. [Results, limits and driver corrections](artifacts/maintenance/harness-recovery-planning-20260929/RESULTS.md).
2. [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
3. [Diff](artifacts/maintenance/harness-recovery-planning-20260929/source.diff), [final fingerprints](artifacts/maintenance/harness-recovery-planning-20260929/source-identities.json), [prior chains](artifacts/maintenance/harness-recovery-planning-20260929/source-chain-verification.json), `originals/` and [line-ending verification](artifacts/maintenance/harness-recovery-planning-20260929/line-ending-verification.json).
4. [Your preceding audit](2026-09-29-CLAUDE-HARNESS-C178-C180-AUDIT.md) and [C181 acceptance](artifacts/maintenance/harness-c178-c180-audit-acceptance-20260929/RESULTS.md).

## Review scope

| Receipt | Change/evidence | Main checks |
|---|---|---|
| C182 | Explicit review-only continuation using existing code | Exact saved Qwen output, two exact file reads, strict Astra approval; no worker/test rerun; original blocked workflow unchanged. Operator-authorized, not a new user-facing recovery API. |
| C183 | Recovery preview and discovery guidance | Optional policy parsing; every backup visible before preview; same normalization/authority as creation; no inference/admission; disabled/no-round/planned distinction; old catalog integrity. |
| C184 | Live Sol policy choice and real recovery execution | Final policy previewed before creation; controlled outage labelled; worker runs once; real Astra fallback and strict approval; truthful completion delivery and cleanup. |

Production locations: `workflow_failure_recovery.py` adds only a preview method; `orchestration_workflow.py` integrates it; `orchestrator_application_services.py` parses optional policy and checks backup visibility; `mediated_application_services.py` adds guidance only at discovery38. Mapping/schema/policy versions and API example/generated documents are updated. Existing recovery/retry selection methods are unchanged. Role/skill text is unchanged.

## Evidence index

Root: `E:\AgentRocko\artifacts\maintenance\harness-recovery-planning-20260929`.

- `targeted-tests.txt`: 224 passed, one incorrect expected error string. `corrected-assertion-test.txt`: that case passes; **225 distinct passing cases**. No passing suite rerun. The changed test verifies both preview and creation refuse the wrong backup role.
- New test: `tests/foundation/test_workflow_recovery_preview.py`. Includes durable real-engine fallback, retained completed workers/peer review, replay, permissions and legacy catalogs.
- `legacy-catalogs-before.json`: pre-edit read/manage catalog hashes for 1/31/36/37, pinned by the new tests. `lint.json`, `lint-baseline.json`, `lint-comparison.json`: no new lint findings.
- `review182f/result.json`, `qualification-verification.json`, `verified-tool-results.json`, `all-events.json`, `review.txt`: successful explicit backup review on policy2.50 before source edits. Exact prior output SHA is recorded. Original C180 state remains blocked; no automatic retry is claimed.
- `review182` through `review182e`: five pre-inference driver failures and cleanup. `review_saved_*_original.py` retain intermediate scripts. `review_saved.py` is the final one-time continuation, **not** a fresh-state runner; do not rerun it. It resumes the already admitted exact review operation.
- `planning184/result.json`, `qualification-verification.json`, `verified-tool-results.json`, `all-events.json`, `initial-owner.json`, `owner-prompt.txt`: final-source live planning and fallback on policy2.51. The synthetic worker and primary timeout are expressly labelled; only Sol and Astra are live models here. No Qwen/Grok inference or LM Studio use was repeated.
- `live_planning.py`: one-time fresh-state driver. The lead picks recovery values; the operator supplies agent identities and bounds. Its source comments/documents do not turn this into unconstrained pool discovery.
- `inspect_slice.py`: read-only artifact/hash and outcome verifier. `review182-verification.txt`, `planning184-verification.txt` contain results.
- `cleanup-verification.json`, `final-state.json`: no owned processes/credentials/resources; AR stopped, Omni preserved, no GPU model loaded.
- `evidence-manifest.json`: final evidence/handoff hashes. Recording/edit/live scripts are historical one-time records, not instructions to rerun.

The preserved Linux states are `/tmp/ar-repository-discovery180` and `/tmp/ar-planning184` in stopped `linbox-Agent_Rocko`, without credential copies. Offline exports are sufficient for review; do not start WSL merely to re-prove already saved outcomes.

## Boundaries and remaining work

`planned` means valid policy and backup task authority, **not** route readiness or guaranteed recovery. Privacy, context, independent model identity, route capacity, terminal failure evidence, tool effects and deadline are checked by the unchanged recovery engine. Zero repair rounds still means no recovery; this preview reports the problem without changing old creation behavior. No default retry was added.

This closes the specific missing-review task and qualifies one lead-selected recovery policy. Broader B09-03 remains open: spontaneous model-pool/role selection, practical mixed-provider coding and useful resource-bounded concurrency are not proven by a tiny supplied-data task. Grok's earlier high-reasoning verdict stall remains evidence, with no blanket timeout increase or model-quality verdict.

Record audit findings in a new receipt, preserving these identities. Keep the focus on the harness; installation/backup/native-delivery and creative work remain parked. Preserve portability, permissions and old sessions; use targeted tests that include affected workspace cases for future tool-version changes.
