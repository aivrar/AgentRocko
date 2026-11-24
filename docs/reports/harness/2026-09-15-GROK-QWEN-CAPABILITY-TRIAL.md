# Grok and resident Qwen capability trial

Source411 remains installed. These are operator-prepared tasks dispatched through
the native AR application's validated workflow API, not proof that a main model
autonomously designed its team. No application code is supplied to the workers.

## First comparison:412

Workflow `native-grok-qwen-capabilities-20260915-412` assigned the same two short
repository reads and four navigation correctness questions to Grok4.6 CLI xhigh
and Qwen3.8-27B Q4_K_M through AR's native BUUN route. The resident pool had four
confirmed16,384-token slots on the3090, with turbo4 KV. Both workers actually ran;
Qwen was not merely loaded. Codex was reserved for dependent independent review.

Both workers successfully called `repository.read_range` twice, for the actual
installed `orchestration-workflow-panel.js` ranges235–275 and510–555. No test,
candidate, source edit, installation or external-model download occurred.

Grok returned four correct, line-cited findings, no fabricated defect, and a clean
final handoff in about166s. Direct Codex inspection agrees with the cited source.
Its two model calls took39.276s and124.316s. This supports bounded source-inspection
work, alongside its previously demonstrated qualification/checker role; it does
not qualify Grok for unattended orchestration or general code authorship.

Qwen's initial tool response took8.196s,190 completion tokens and3,411 prompt
tokens. Its final-answer call took224.287s and exhausted8,192 completion tokens,
returning `finish_reason:length` with no final content. That request contained
5,409 input tokens (13,601 total), within the confirmed16K slot. Increasing the
previous4K output limit therefore did not solve the completion failure. This is
not evidence of a context overflow, unavailable model or failed repository tools.

AR marked Qwen failed with `executor_error:output_budget_exhausted`, blocked the
dependent reviewer and retained both successful tool receipts. The reviewer was
not dispatched. No automatic retry ran. Workflow completion is blocked, not
accepted. Read-only audit verifies40 events and10 artifacts, with no missing
operation. The authoritative issue index records A412-01.

## Bounded configuration follow-up:414

The exact installed BUUN executable's help confirms `--reasoning-budget`: -1 is
unrestricted,0 ends immediately and positive values bound thinking tokens. AR
already exposes this setting in its native Load form and passes the flag. No new
flag, prompt workaround, runtime fork or harness patch is needed to test it.

After412 settled, the native release controls released only pool397-buun; all
resource counts reached zero. A reviewed reload was issued once with the same
GGUF, runtime,3090 reservation, four-slot16K configuration and port. The sole
configuration change is `engine_options.reasoning_budget:1024`. The reason is
to reserve room for a final answer, not to enlarge the context or completion cap.
Reload succeeded in9.924s, generation5, four available16K slots, healthy and
published. Configuration SHA is08d6272cff0ee679b3df009e96e40fc679e721df87b42a71268b2373bb84146c.
Workflow414 repeats the exact Qwen worker prompt, routing phase and8,192 output
allowance. Its dependent independent reviewer is now Grok, so Codex will not be
used for either model role. No inference replay is issued into workflow412.
Qwen completed the worker in about57s. Its model calls took7.564s and46.675s;
the final call used1,658 completion tokens and5,393 prompt tokens, finishing with
`stop` and a usable answer. The four main observations are useful; some line
references drift by a few lines, so they still require checking against source.
Qwen additionally identified the changed-workflow keyboard-focus defect A414-02.
Codex reproduced it with native controls: focusing a different recent workflow
button and pressing Enter leaves BODY focused after the successful read. The411
unchanged-head guard protects refresh of the same workflow, not this switch.

Grok's dependent review exposed A414-03. The selected generic reviewer phase
lacks repository.read/repository.tool-inspect and advertises candidate-review
tools; this source-only task has no candidate. The operator did not supply a
usable source-evidence packet for that review path. Grok repeatedly discovered
tools and attempted candidate file/provenance reads instead of returning an early
blocker. Codex stopped the workflow after about182s of review rather than waiting
for the whole deadline. The terminal result is cancelled, with Qwen's successful
output retained and no independent review verdict. This was an operator-requested
cancellation (the API records `user_cancelled`), not a spontaneous model timeout.

The final audit verifies90 events and26 artifacts, no missing operation. Native
pool observation confirms healthy generation5, four free16K slots, zero active
inference requests and no cleanup debt. Source411 and its existing source hashes
remain unchanged. Both new issues are recorded in the main scorecard.

## Conclusion and next boundary

Grok demonstrated accurate source inspection; Qwen demonstrated useful source
work and found a real UI defect once its existing reasoning budget was bounded.
Neither this operator-prepared trial nor the cancelled review qualifies autonomous
orchestration or general code authorship. Correct the narrow reviewer evidence
path and early-blocker behavior before another team trial, then use the confirmed
focus issue as a small coding task. No speculative label-change candidate, broad
test suite or unrelated application work was dispatched. Codex made no harness
source changes during this trial; the only runtime configuration change is the
existing model reasoning-budget setting. Keep it portable and retain the healthy
pool instead of reloading merely to resume.

Evidence lives under `artifacts/qa/harness-readiness-20260907/`: capabilities412
issued/action/observation files, `operation-audit-capabilities412.json`, source
output receipt, native screenshots, and pool397 release/reload414 receipts.
Do not replay issued mutations or reuse a blocked workflow as a fresh test.

## Model identity check416

At the user's request, AR's native Models/Library/Search Hugging Face controls
searched Qwen3.8-27B and opened bartowski's exact GGUF file list. The resident
Q4_K_M file is already the dense27B variant: its own GGUF metadata reports
general.name=Qwen3.8 27B, general.basename=Qwen3.8, general.size_label=27B and
general.architecture=qwen35. Only416 header bytes were needed; no large-file
rehash, model reload or inference was performed. The official
[Qwen model card](https://huggingface.co/Qwen/Qwen3.8-27B) explicitly calls it dense.

Current Hub revision125a02af4987b57c7deb88d7f2ec58a5725c07c0 shows a16.2GiB
Q4_K_M file with SHA880a52af8317974f7b4b064a6bc29ff49e188b91aa218e08eea3078b6b1cc673;
the resident reviewed revision/file SHA remain those recorded above. These are
different file revisions, not evidence that the resident27B model is MoE. The
conditional request to download a dense variant therefore did not require a new
download. Native search/file screenshots and identity comparison are saved as
dense416-ui-*.json/png and dense416-loaded-gguf-metadata.json. AR remains on the
actual Hub file card. The initial checksum-equality QA assumption failed and was
corrected to report both identities explicitly; it was not an AR download failure.
