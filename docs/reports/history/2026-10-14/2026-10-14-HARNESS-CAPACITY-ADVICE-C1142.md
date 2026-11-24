# C1142: accurate local context capacity advice

Fixed a resource-planning discrepancy observed in the C1141 load plan: llama.cpp's shared65536-token arena with four slots was presented as four65536-token requests. The actual runtime correctly used four16384-token slots throughout. Only the advisory output, UI validation/label and their tests change.

Evidence: `artifacts/maintenance/harness-capacity-advice-20261014/manifest.json`.

The backend now takes per-request budget from the existing engine configuration property and exposes `request_context_tokens`. Aggregate planned request budgets are that value times capacity. The original configured context field stays unchanged. This preserves vLLM's per-request semantics; llama.cpp floors its shared arena division exactly as the existing admission contract does. A65536 arena across three slots is21845 per request/65535 aggregate budget, not a claim about padded physical allocation. Runtime flags, reservations, catalogs, permissions and model loading are unchanged.

The UI validates both derived figures and says, for example, "4 concurrent sequences; planned budget16,384 tokens per request, subject to runtime readback." Existing shared-pool and peak-memory qualifications remain. It does not promise that arbitrary concurrent requests fit physical memory merely from these token counts.

Verification: the six new targeted cases fail before the fix. On final source,19 Python cases and89 UI cases pass. Backend cases compare actual compiled context flags with one-slot/four-slot/non-divisible llama configurations and per-request vLLM. UI cases exercise load review and verify the labels without loading a model; the complete affected UI file covers unchanged confirmation/placement behavior. No live model run, build or repeated successful test was needed for this small display/accounting change.

Test-helper disclosure: both final test processes returned0 and saved their full UTF-8 logs. Printing Node's success checkmark to the Windows cp1252 console then failed before the helper wrote its combined metadata. `final-runs-recovered.json` records that failure, exact tested hashes/log identities and source-before-log times. The executed helper is retained; its printing/metadata order was corrected without rerunning passing tests or changing production/test bytes afterward. No success is inferred from a misleading filename.

This was done only after C1141 had terminal delivery, verified cleanup and exact source-pin checks. Shadow C176 independently corroborated the original issue. Source originals, unchanged-line checks and final files are preserved. No general resource/throughput rating increase follows from correcting a label.
