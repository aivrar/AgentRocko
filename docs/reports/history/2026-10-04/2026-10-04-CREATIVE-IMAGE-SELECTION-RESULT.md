# C454: assisted image selection and safer recovery guidance

Rocko generated three new 512x512 SD1.5 observatory postcards, imported their outputs, asked the local Qwen 27B vision route to inspect each actual image, and selected postcard 2. The exact selected artifact is `sha256:191f433337f45acf19804d71107b7ebdacc964dab45ac4d4e5275f15d9917f23`. The Media link and Load media button displayed that image in the visible Edge player. The screenshot agrees with the selection: a prominent yellow dome above colorful clouds. This is an assisted completion, not an autonomous four-image pass.

## Live sequence and assistance

The operator prepared the existing Qwen model/projector on the 3090 and Comfy/SD1.5 on the 3060 using the visible Models and Comfy UI. No models were downloaded. These are disclosed runtime setup steps, not model-owned setup. The model wrote short subject-first prompts and selected known nodes, parameters and named connections; AR compiled the executable graph.

1. `chat-3be0985b-71e1-4d13-9655-88cd14995215`: the request asked for four pictures, pixel inspection and selection. Grok made six model calls and 35 tool calls. Three generation submissions were accepted; the fourth was refused for insufficient resources. The five-minute turn expired before collection. Four automatic effect attempts were recorded, with zero human approval clicks. The failed-turn note preserved the three exact job IDs.
2. `chat-b3261805-a31b-4916-8176-8d5351011a33`: a natural-language continuation asked to collect and inspect the existing pictures without regenerating. It made four model calls and 34 tool calls before exhausting the configured 65,536-token context. It repeatedly used the read-only Comfy tool for collection and the read-only browser tool for pixel review; those calls were correctly refused. It also requested unsupported history fields and fetched a large history response. It did run real lookups; the earlier diagnosis that it failed before running was incorrect.
3. `chat-84d65427-2d17-44dd-a3a0-2838b4bb439b`: a second, technically explicit follow-up named the existing jobs and correct effect tools. It completed in 165.921 seconds, with four Grok calls, nine tool calls, three collections and three Qwen pixel reviews. There was one invalid contract lookup, no new generation and no human approval click. The raw observer mistakenly counts one follow-up; `run-summary.json` corrects the cumulative count to two without altering that observation.

Qwen described the selected image's dome, pillars, clouds and composition, and noted distorted small details. Postcard 1 includes a physical card/envelope mockup; postcard 3 is a floating dome rather than a substantial building. The root's final answer accurately attributed the pixel descriptions to the local model. The selected picture is useful stylized artwork, not a claim of architectural or photographic accuracy. No independent worker/reviewer campaign ran in this test.

All three PNG copies verify against their content IDs and recorded dimensions. Embedded Comfy prompts match the submitted compiled graphs. The three accepted operations completed and released their workflow leases/private output copies. The denied fourth activity was released at application shutdown; whether denial should release it sooner remains a targeted resource-lifecycle follow-up. Do not claim four images, one-prompt completion, model-owned placement, model splitting or simultaneous generation/review inference.

## Source fixes and checks

Two narrow diagnostic changes address the observed recovery mistakes:

- A wrong mediated action still fails before an application handler runs, but now suggests matching projections that are registered and not excluded from that session. It explicitly says to inspect the schema and that scopes/approval still apply. It never reroutes a call or grants permission.
- A Comfy request with unsupported fields now names the supported fields for that action, without echoing supplied private IDs or untrusted field names.

There are no changed tool definitions, routing policies, API schemas or permissions. The live server imported its handlers before these edits, so this run does not qualify the new guidance live. The next source launch will load it.

The targeted run produced 47 passing cases and one failure caused by a new test using the wrong browser-effect tool version. After correcting that test to 1.1.0, all six new cases pass on final bytes. This gives 48 distinct passing cases across the saved logs, not a claimed single final 48-case run. Existing successful cases were not rerun. The checks cover refusal before effects, correct targets, excluded targets, malformed actions and Comfy field guidance. The source self-audit confirms unchanged top-level tool-definition builders and preserved line endings against saved originals.

## Cleanup, corrections and next step

Source shutdown reports clean: Qwen and Comfy stopped, listeners were released, zero surviving processes, zero active leases/bindings and zero pending cleanup. The separate governed Edge session also stopped cleanly. Generated Media remains saved. No build, package, installation, activation, paid media, credential copy or download occurred. All code changes are source only.

C453's tracking-note phrase that the saved-production panel "opens its completed record" was too strong: the browser verified that it listed the completed production, not that its detail view opened. This checkpoint corrects that claim; sealed C453 evidence is unchanged.

Helper mistakes are retained as limits: the first new test used an old browser version, the evidence summarizer initially expected a flat approval ID, and the first shutdown request met an expired operator session. The correct version, nested task-grant receipt and refreshed first-party session resolved these without replaying generation. Excessive search output and guessed source paths also cost avoidable operator time; subsequent work uses verified paths and bounded summaries.

Continue with a fresh short narrated-video request using the selected image, the existing durable production recipe, normalized narration, audible music and timed captions. Keep the role permissions, coding grants and resource admission unchanged. The open end-to-end autonomy, paid/weighted video engines, multi-GPU splitting, crash recovery and learned-skill utility remain explicit in the creative plan.

## References

- Plan: `2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md`.
- Evidence, originals/final files, exact operation exports and screenshots: `artifacts/maintenance/creative-auto-image-selection-20261004/manifest.json`.
- Selected image copy: `artifacts/maintenance/creative-auto-image-selection-20261004/products/observatory-postcard-2.png`.
- Source: `src/agent_rocko/mediated_application_services.py`, `src/agent_rocko/comfy_application_services.py`.
- Regression tests: `tests/foundation/test_creative_recovery_guidance.py`.
- Predecessor execution-mode work: `2026-10-04-CREATIVE-EXECUTION-MODES-RESULT.md`, C453 manifest.
- Audit context: `2026-10-04-CLAUDE-CREATIVE-C442-C449-LIVE-AUDIT.md`.

One-time edit, launch, effect and seal scripts are records and must not be blindly rerun.
