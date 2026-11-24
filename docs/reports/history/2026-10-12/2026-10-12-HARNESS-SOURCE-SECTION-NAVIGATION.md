# C1038: bounded public source navigation

The public reader now includes a compact heading index on first-page results. A worker can use the existing `start_char` argument to reach a relevant section rather than walk every preceding page. R12's failed research run is unchanged; improved live task completion is not yet proven.

The index prioritizes major headings, then displays retained entries in document order. It has at most 32 entries and 2,048 encoded bytes, shares the existing 8,000-byte text allowance, and caps captured candidates and title lengths. Omitted or malformed headings are reported as an incomplete index. Labels are explicitly untrusted navigation hints; they do not establish that the section was read. Nonzero page reads do not repeat the index.

The original text parser, normalized source text, character offsets, content hashes, permissions, action budget, request schema and tool definitions remain unchanged. Fresh first pages can be shorter because navigation consumes part of their allowance; `next_start_char` reflects the actual returned text. Saved results are not rewritten. No cache or permission relaxation was added.

Five new cases verify a late section after over 100,000 characters, duplicate Unicode headings, hidden/malformed markup, article selection, exact offsets, byte limits and complete page reassembly. The first fails before the change. All 35 reader, navigation and reviewer-evidence cases pass on final bytes; F lint passes. A self-audit caught a nested hidden-template closing tag that could end a visible heading early; the final code and duplicate-heading cases cover it. Existing reader and evidence tests cover grant exhaustion, refusal, cleanup and recorded source bindings. Offline comparison also pins the unchanged backend/tool definition and every unchanged line ending. No model, build, installation or network was needed for this qualification.

R12's last saved response (`51ffb2229430c8b3037889748d20ab391d7faa97fdafdfff19a6c44b2a19c0f7`) contains literal XML tool-call text with no native tool calls, on the final answer-only turn. Strict protocol refusal was correct; no parser change is justified. R12 remains blocked and honestly delivered.

C113's whole audit pair was read and its exact letter archived. Its nine scoped open findings remain differentiated: source-navigation improvements do not by themselves close evidence overclaims, Camoufox modality, resource-pressure or measured performance gaps. One fresh, bounded local-worker UI trial can now test navigation without extra answer hints or a larger allowance.

Evidence: `artifacts/maintenance/harness-source-sections-20261012/`, sealed under `checkpoint-C1038/manifest.json`. One-time scripts are evidence, not rerun instructions.
