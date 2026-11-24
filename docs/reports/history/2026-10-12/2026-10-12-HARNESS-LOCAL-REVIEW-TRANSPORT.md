# C999: local reviewer transport, first trial and correction

The first Grok-led local-reviewer trial did not qualify Qwen's review ability.
Grok created and ran the workflow from one UI message. Sol handed off the exact
302-byte release note unchanged (SHA-256
`6ad250bddeb6d77399e93f080944d346c3a18a61f63dd04c9369e93be97242fe`).
Qwen's first request failed with HTTP 400 before inference: the pinned llama.cpp
engine log records an empty grammar root and sampler initialization failure.
Grok automatically received the result and reported an uncompleted review.
There were no follow-up prompts, file edits, test permissions or false approval.

## Transport correction

The request encoder previously sent `response_format: json_object` together
with tools for Rocko-owned local routes. LM Studio already omitted that conflicting
combination. Rocko-owned local tool calls now follow that treatment. Tool-free
JSON requests still use the explicit object schema, and other provider payloads
retain their prior bytes. The original request's JSON requirement is unchanged:
tool calls are parsed normally, and final answers still pass strict JSON and the
workflow's independent review validation. No tools, permissions or limits change.

The HTTP compatibility regression first failed with the observed HTTP 400. On
the corrected final source, **87 targeted tests pass** across request encoding,
provider transport, tool-failure validation and the new reviewer test. The latter
allows a real parsed tool call, rejects a Markdown-wrapped final verdict, and
accepts a plain JSON verdict. This is a bounded local-server fixture, not a claim
that every engine version is live-qualified.

One first edit script assumed CRLF for an LF block and refused before editing.
The accidentally launched old-source suite therefore had 86 passes and the new
failure. Exact newline-aware replacement then succeeded; the final 87-case run
was after all production/test edits. Unchanged line endings are byte-identical.

## Evidence and next step

The immutable incremental export validates 3,761 earlier events as exact prefixes,
191 new events, and 59 new blobs with no unresolved references. The two fixture
files and acceptance criteria were frozen before any model call; the expected
errors were not shown to the models. The operator explicitly chose Grok to lead,
Sol to hand over the note and Qwen to review. This does not prove autonomous role
selection. Local route: dense Qwen3.8 27B, two actual 32K slots, Q8 cache, two GPUs.

The C997 source app shut down through its UI; exact source/model process identity
and both listeners were checked absent. The corrected source server has restarted
without building or activating a distro. One justified continuation will reuse
Sol's saved note and retry the independent review. That retry remains separate
from this failed initial trial.

The load-form helper initially used the wrong command key and failed before any
effect. During restart setup, replacing the previously working GPU checkbox
click with Playwright `check` timed out twice and retired its browser sessions;
ordinary clicks succeeded. No retry model prompt had been sent. These are recorded
operator setup failures, not model-quality results. Only one visible browser is
maintained; each retired controller reported clean cleanup.

References:

- `src/agent_rocko/model_request_context.py`
- `tests/foundation/test_model_request_context.py`
- `tests/foundation/test_local_reviewer_tool_grammar.py`
- `artifacts/maintenance/harness-swarms-20261012/tool-grammar/`
- `artifacts/maintenance/harness-swarms-20261012/tool-grammar-before.txt`
- `artifacts/maintenance/harness-swarms-20261012/tool-grammar-fixed.txt`
- `artifacts/maintenance/harness-swarms-20261012/s6-review-qualification.json`
- `artifacts/maintenance/harness-swarms-20261012/s6-review-export/`
- `artifacts/maintenance/harness-swarms-20261012/s6-review-engine-rejection.log`
- `artifacts/maintenance/harness-swarms-20261012/s6-review-cleanup.json`

This is source qualification. Installed-app acceptance, local-review quality,
live steering/Stop and the broader efficiency/autonomy score remain separate.

Retry setup also exposed an operator readiness race: the first load was still
being admitted when the helper read its previous stopped state. An unnecessary
second-instance load was correctly refused by the pending-load guard. The first
instance subsequently became ready (generation 2, two 32K slots); no broker gate
was bypassed. The reviewer continuation was sent only after this was confirmed.
The second failed instance has no live child; its failure is not a model-quality
result. These setup records belong to the later continuation evidence.
