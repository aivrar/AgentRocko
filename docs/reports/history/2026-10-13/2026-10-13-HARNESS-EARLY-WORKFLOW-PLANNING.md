# C1076: early guidance for a smaller useful workflow

The existing workflow-creation example now advises planning the graph before
creating agents. Related workers can share an independent reviewer, and testing
does not require its own agent when an implementation worker can run the approved
checks after its dependencies finish. Reviewer-to-reviewer dependencies remain
invalid. The final graph still needs the normal preview and all normal checks.

This is one example-note change plus its two generated API files. It does not
change permissions, execution, recovery, deadlines, role instructions, saved tool
catalogs, model selection, or automatic planning. The advice already existed in
the later planning preview; this makes it available at the point where C1062
looked up workflow creation, before it created six agents.

## Evidence and limits

C1062 took 476.88 seconds to request Run and 1372.41 seconds to deliver the final
answer. It created three workers and three reviewers for two helpers. It read the
creation example at about 73 seconds, created agents around 215-218 seconds, then
previewed around 337 seconds. These are saved observations, not a causal timing
benchmark. Its 34 planning tool calls included ten schema reads, six agent creates
and five contract lookups. A simpler graph may reduce preparation and review cost;
this note alone does not prove that it will.

Thirty existing API-contract and example-lookup tests pass on the final files.
The generated package matches its source. No additional tests merely pin the
new wording. Original bytes, final bytes, hashes, unchanged-line comparison,
selected earlier evidence and test log are in
`artifacts/maintenance/harness-early-workflow-planning-20261013/`.

C138's entire auditor letter and linked main report were read, recorded by exact
hash/size, then the letter was archived intact. It found no new material defect
in C1074/C1075. Its limits on fixture versus live qualification are retained.

Next: one distinct, bounded, visible download-queue coding task. Grok leads,
local Qwen 27B workers implement, and Sol 6.1 independently reviews. The operator
selects routes and grants; the prompt does not specify the graph or reviewer
count. Measure adoption and time honestly; different tasks cannot establish a
controlled speedup. No app build, install, or blind retry of the failed research.
