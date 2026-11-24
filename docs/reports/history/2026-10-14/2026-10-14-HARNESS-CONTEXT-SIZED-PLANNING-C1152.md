# C1152: keep useful planning tools within the model's actual capacity

New chat runs can retain their validated planning tools using AR's existing context-proportional schema allowance. Ordinary optional tools keep their compact page. This addresses the C1151 observation that three tools were advertised and then disappeared, causing fresh lookups despite ample lead context.

Only `mediated_model_tools.py` changes in production. A strict saved `context_sized_tool_preferences: 1` flag selects the new behavior. It requires nonempty validated preferences, ordered selection and the chat phase, and excludes native-owned tool surfaces. This includes chat-labelled completion/production returns; worker, reviewer and other nested phases keep their existing selection.

## Bounds and compatibility

The wider preferred-tool target reuses the existing 14%-of-declared-context reservation, the existing 192 KiB hard schema limit, the actual remaining encoded request capacity and the unchanged answer reserve. It changes no model context length. The existing tool-count and request-size limits still apply, and the final encoded envelope is checked normally.

Only currently permitted preferred definitions can use the wider target. Unrelated optional tools cannot inherit that target. Required/promoted tools, explicit steering, leading-tool handling and schema-lookup index overhead retain their existing rules. Preferred tools remain optional; a crowded request can omit them without failing merely because the preferred set does not fit. No grant, execution check, tool schema or routing version changes.

The seven planning definitions plus discovery need roughly 37 KiB. A 131K-context route's existing reservation can accommodate them; the previous optional target was 32 KiB. The 8K, 16K and 65K cases retain their prior definitions. The new flag is saved only for newly started chat runs. Runs without it preserve exact old selection, binding, visibility and refusal behavior.

## Verification

- Before the change, two focused regressions fail: workflow creation is omitted initially, and read/run tools disappear after workflow-schema discovery.
- **50 distinct cases pass on final production bytes:** 19 cases on the final two preference-test files, plus 31 related unchanged cases from the preceding focused run. Overlapping runs are not added together.
- New cases cover the complete current catalog, a second call after schema discovery, small/medium context equality, crowded messages, the permitted high reply reserve, preferred-only expansion, strict saved flags and non-chat exclusion.
- **24 complete legacy comparisons** cover 8K/16K/65K/131K, absent and ordered preferences, and explicit workflow-schema promotion. Definitions, bindings, visibility or legitimate refusals match the saved pre-change selector exactly. Full before/after comparison outputs are retained, not only hashes.
- Self-audit confirms only five expected production methods changed, all 3,433 unchanged source lines remain byte-exact, and local context projection and tool definitions are untouched.

The first broader run had 48 passes and one invalid new test fixture: a single 360,000-character message exceeded the preexisting per-message cap before reaching selection. The corrected fixture uses two valid bounded messages and also checks a 32,768-token reply allowance. Production code did not change between those test runs. This was a test setup failure, not a product defect; both logs and the original test draft are retained.

An earlier edit helper also assumed LF in a CRLF source file and refused before writing. Its accidentally started unchanged-source test command was interrupted; the matcher was corrected to preserve the source's endings. The partial log and operator note are retained. No app or model was launched in this slice.

## What the saved local requests actually showed

The C1151 Markdown worker had its complete successful write receipt before rereading the file. Its next response already contained the exact saved file hash and write receipt while also requesting the archived exchange. That is a model efficiency concern, not evidence that AR lost the receipt or needed another context-retention policy. No local projection change follows from that trace alone. `saved-cost-diagnosis.json` retains the exact joins and the distinction between model-call duration and removable task time.

Shadow C185 independently corroborated C1151's integrated test/review lineage, worker/request overlap and qualified result. Its complete report and incoming message were read, recorded and archived. The proposed C1152 bounds were also reviewed before implementation; final source review is requested with this seal.

## Remaining qualification

This is a source correction with deterministic tests, not a demonstrated reduction in live calls, tokens or time. It does not promise every future planning tool remains visible, or make learned skills, broad research quality, all hardware or installed/native delivery qualified. Ratings remain 9 / 8.5 / 8.5 / 9 / 9 / 8 / 8.5 / 6.5 / 6 for architecture, simple autonomy, task loops, coordination, review, context, resources, efficiency and useful learning.

The successful C1151 task is preserved and will not be rerun unchanged. The next useful live slice should address an open capability boundary and exercise the current code through the UI, with finite calls, exact evidence and normal cleanup. The full roadmap and current-boundary report remain the navigation points; this packet is `artifacts/maintenance/harness-preferred-context-20261014/`.
