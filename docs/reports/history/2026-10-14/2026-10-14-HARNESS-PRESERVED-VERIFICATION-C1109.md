# C1109: preserved-code verification, review and delivery

The preserved C1106 utilities now have a passing current-source test receipt, an independent review and a delivered completion. This closes the unfinished verification of that copy. It does **not** turn the original blocked workflows into autonomous successes.

This follows the C163 ratings audit recorded in C1108. The canonical roadmap remains `docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md`. Evidence is in `artifacts/maintenance/harness-preserved-verification-20261014/`; start with `qualification.json`, `result.json`, `code-export/receipt.json` and `manifest.json`.

## What actually ran

- Visible source UI, isolated retained state, normal chat Send and normal workflow run request. The installed distro was not rebuilt or activated.
- Sol 6.1 lead, Qwen3.8-27B worker, independent Sol 6.1 reviewer. No Astra.
- Workflow `c1109-preserved-verification`; copy `c1106-utils-copy`.
- One explicit operator-assisted test-only request. It supplied the preserved copy, exact authorized command, unused run ID, worker/reviewer selection, finite deadlines and a 2,048-token worker allowance. The full prompt is saved in `run.json` and `qualification.json`.
- The UI continued the original remaining permission. No workspace grant was created or extended. Its last test attempt was used: **3/3 tests and 8/8 writes spent** afterward.
- Qwen made **one tool call**, `application.workspaces.run_tests`; it did not list, reread or edit source. No implementation was rerun.
- Exact command: `python -m unittest discover -s artifacts/maintenance/harness-four-slot-retry-20261013/fixture`, timeout 20 seconds.
- **21 tests passed**, exit 0. Test run `c1106-current-integration-3`; record SHA-256 `f97594e40d6bb20cfe6a7d1a5b9afaad5217252a1044eb1e03f9a0a485f3a24f`.
- Source SHA-256 `16b7630fc5009af78b0793f1b4d6f621516f3891c323d6f51ed5cf5faf3c5232`, 7,921 bytes, unchanged during execution.
- Sol independently read all six current files, all six baseline files, the changes receipt and saved test result. The changes receipt confirmed that this exact test covers the current source. Sol returned a structured approved verdict, bound to worker artifact `a01721e280940db35b06c9b02c2331ed7342f49543f08b2c03af7af8b18ede41`.
- The workflow was accepted, completion was delivered, and the lead reported the actual acceptance automatically. There was no follow-up operator prompt.

All six files remained byte-identical to the preflight. The three previous workflows remain blocked and their history remains intact. The new accepted workflow is a separate continuation.

## Timing and cost boundary

| Measurement | Observed |
|---|---:|
| Chat message to normal run request | 72.017 seconds |
| Chat message to final delivered assistant reply | 209.562 seconds |
| Model exchanges | 12: 10 Sol, 2 Qwen |
| Provider-reported prompt tokens, summed per exchange | 233,141 |
| Provider-reported completion tokens | 3,895 |
| Provider-reported total tokens | 237,036 |
| Operator setup: model load plan | 222.080 seconds |
| Operator setup: load | 223.301 seconds |

Cold setup is excluded from the 209.562-second task figure and explicitly listed above. Token sums include repeated context and are not unique context or a monetary bill. This was one verifier and one reviewer, not a new four-worker concurrency benchmark. The individual unittest execution reports 0.001 seconds; that does not describe the model orchestration time.

## Self-audit and limitations

The verifier's final prose incorrectly calls the prior used allowance remaining/unused. Canonical records show all three test attempts and all eight writes spent. The independent code review did not flag this wording. The final parent response does not repeat it. This is a model reporting defect, not extra permission, and the saved output is preserved unchanged.

The successful continuation demonstrates a bounded way out of the earlier read loop using existing supported tools. It does not establish that an unassisted lead will always choose that decomposition, or that general repeated reads have been prevented. C1110's later instruction correction did not cause this result; this live run used the previous policy 2.88.0.

The UI screenshot shows Ready, Turn complete and the accepted team-result header. The full delivered reply is proven by the saved UI snapshot, transcript and events; the screenshot viewport does not show the whole reply. The source launch uses the documented development dependency boundary, not installed-package qualification.

Two helper mistakes were corrected without product changes: a local `inspect.py` filename initially shadowed Python's standard library before the preflight ran; and the first result collector incorrectly assumed the normal workflow list fit in one page. The corrected collector followed bounded cursors. Its original and both logs are retained.

## Integrity and cleanup

The compact event export proves **12,763 previous events across 775 streams remain exact**, checks all event links, exports 141 new events and verifies 44 referenced blobs. No full-history duplicate was needed.

Shutdown used the UI. The browser controller reports no remaining workers/resources; the source process/port check is clean; the source resource broker has zero active workloads, processes, activities and provider reservations. Resource settings retain their previous fingerprint. The managed model was unloaded; the 3090 subsequently showed zero MiB. The other GPU's desktop workload was not terminated. No global WSL shutdown was used.

## Next useful work

Use C1110's concise verification guidance on a genuinely fresh ordinary task, with the existing bounded deadline and actual remaining grant checked first. Do not manufacture more attempts for the now-exhausted C1106 grant. Measure useful completion and model-call cost; do not rerun these 21 unchanged tests merely for another count.

The broader ratings remain where documented: this is assisted recovery evidence, not a universal 10/10 claim. Efficiency, unassisted task sizing, repeat-read control, useful learned-skill evidence and installed/platform qualification remain separate gaps.
