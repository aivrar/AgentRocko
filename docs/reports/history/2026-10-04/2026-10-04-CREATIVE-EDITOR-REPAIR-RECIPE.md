# C462: executable editor repair guidance

Added one native timeline example, vme-timeline-text-layout, covering update_clip text_style/keyframes and set_output in one compound preview/apply. It explicitly says nested objects are replaced, so copy loaded style/curves/output and change only required fields; preserve media and narration times. A corrected project is rendered with vme-project-render-submit, not by reapproving a completed production.

New Full auto requests use policy V3 and a 2,849-byte compact card pointing to this example. V1/V2 cards remain byte-exact, including exact grant replay at the original size cap. Action allowlists, the lifecycle-stop fence, coding grants, tool catalogs, scopes, model/time/action limits and routing policy are unchanged. No editor DSL or extra scheduler.

Verification: 60 distinct targeted cases pass across final-source logs (58 in the main run, two after correcting the generated manifest). The new recipe reaches the real command authority: preview saves nothing; apply edits one revision; exact replay changes nothing further; media and audio remain exact. Both old policy versions replay their original context. Ruff and unchanged-line endings pass.

The initial contract generation used an incomplete scratch schema root, causing two test failures. It was corrected by populating the full existing published contract root; the first output/log is retained. All final public documents regenerate exactly with that complete root. No successful unchanged tests were repeated. The added example brings the total to 223, below the existing 256 cap.

Metric correction: C461's report says 19 example lookups; its saved calls show 18 example attempts and two schema attempts, 20 contracts.read calls total. The substantive failed-run conclusion is unchanged. The sealed C461 packet/report was not rewritten.

Next: one source reload and one natural continuation of the same saved-project request. No IDs/tools in the prompt, no regeneration. If the lead still uses the turn on discovery without editing, keep the failure evidence and seek focused review rather than repeat it. Quality acceptance is still pending; no live success is claimed by this source receipt.

References:

- artifacts/maintenance/creative-editor-repair-recipes-20261004/manifest.json: originals/final bytes, edit_source.py (one-time record), before/after tests, corrected-contract-tests.txt, generator-correction.txt and self-audit.json.
- src/agent_rocko/task_execution_authorization.py: V3 pointer, unchanged old cards and effect authority.
- config/product/api-examples-v1.json: tested native layout example.
- contracts/product/agent-rocko-openapi-v1.json and agent-rocko-api-manifest-v1.json: generated public artifacts; the packet names the actual generated filenames.
- tests/foundation/test_full_auto_lifecycle_safety.py and test_vme_layout_recipe.py: old-context replay and real native edit recipe.
- 2026-10-04-CREATIVE-EDITOR-REPAIR-DISCOVERY-BLOCK.md: failed live run and measured lookup burden.
- 2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md: remaining quality, independent review, weighted engines, multi-GPU and learning work.

No build, installation, activation, download or model call in this source receipt.
