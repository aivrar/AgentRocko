# C1051: relevant lead tools and an ordinary UI answer

New mediated runs use context31. The primary orchestrator no longer fills its optional tool page with tools scoring zero against its existing selection rules. Required tools, discovery, promoted tools, recent tools, self-inspection and the archive reader remain available. Workers and contexts1-30 retain their previous behavior. Permissions, tool definitions and routing policy2.88.0/discovery66 are unchanged.

This removes irrelevant filler, not a semantic intent classifier. Positive lexical matches can still be imperfect. A missing optional tool remains discoverable: the new regression follows discovery, promotion and an actual permitted file-hash call. Saved replies still replay without another provider call.

## Evidence

Packet: `artifacts/maintenance/harness-lead-cost-attribution-20261013/`.

- Real request assembly with a stand-in provider: the simple-task probe drops from46,597 to25,993 serialized bytes,44.2%. Research and saved-result probes remain byte-identical. These are AR-visible fixture requests, not reconstructed historical CLI prompts or measured latency/billing savings.
-64 distinct final targeted cases:52 unchanged cases from the63-case run plus12 cases from the final new-file run. F lint passes.90 sampled old-version tool pages and30 reader definitions are exact; reader31 aliases30. Unchanged source lines retain their exact endings.
- One ordinary visible UI Send: “How many minutes and seconds are in two hours and fifteen minutes? Just give the totals.” Grok replies “135 minutes, or8,100 seconds.” One model call, zero tools, workflows or follow-ups. `live-qualification.json` records exact timing, usage and separate response/text hashes. The screenshot was visually inspected: correct answer, Ready, completed activity and usable composer.
- The measured call still took about42seconds. No controlled speed improvement is claimed. The native CLI's hidden base prompt, cache and billing remain outside this attribution.
- Normal UI shutdown and browser closure completed; scoped process inventory is clean. No local model loaded, app distro build, installation or activation.

## Self-audit and evidence corrections

C119's whole letter and linked report were read, hashed and archived; see `audit-C119-ack.json`. C1049's6007dc31... value is the provider-reported response fingerprint, not the UTF8 delivered-text hash. The latter is bdb25c6d65caa2bf6f012ef5fa284210d8a12ffca76b32eec54569178c1d6836. The original research was independently reviewed; that new summary was not. Sealed C1049 evidence stays unchanged.

Helper errors are retained rather than recast as product defects. The first edit helper refused before changing production; its subsequent test run remained on old code. A test prompt/placement mistake was corrected before the final12-case run. Initial measurement JSON serialization was corrected without model calls. The first export appended the C1049 baseline too late, counting its28 events as new; the corrected final export proves the full8,101-event baseline. An intermediate newline-sensitive helper patch refused and an early qualification invocation found the still-pending export; neither sent a model request. Use only `simple-final-export` and the final qualification for this run.

## Remaining

Original R15 autonomous Sol delivery remains failed with an unknown cause. Assisted Grok recovery and this simple answer are distinct narrow passes. Next: bounded timing/error-event diagnostics using already captured CLI data, then the remaining useful-worker/concurrency gates. No global10/10 or competitor-lead claim.
