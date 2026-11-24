# C1073: bounded saved-research correction

The correction failed at its 120-second Grok call limit. No corrected answer or independent review was produced. The operation finished in 124.53 seconds and released every owned resource. It was not retried.

This was an operator-selected worker/reviewer operation using AR's real fabric and portable CLI routes, not a fresh autonomous UI request. Grok received the exact saved Qwen answer, Sol's complete C1072 rejection, and all five frozen files with numbered lines. It could rewrite unsupported claims; there was no copy-exactly constraint. Sol 6.1 was scheduled independently but never called because its dependency failed. No local model was loaded.

The retained timeout diagnostic reports 120,006 ms execution, return code -15, and no captured stdout or stderr. There is no evidence identifying why the provider stayed silent. The timeout is not proof of a model-quality failure. An earlier diagnostic collector selected the wrong request-ID form; the corrected collector uses the exact caller identity. This was evidence collection only, with no additional model call.

The 20-minute C1070 observer budget was not AR's failure-detection interval. C1070 detected and rejected malformed responses when they arrived, made one permitted retry, and left the failed workflow blocked. Its lead then tried a continuation. That observer allowance was excessive for a narrow diagnostic; C1072/C1073 instead used 180/240-second operation ceilings and 120-second call ceilings. These are test limits, not a new global product timeout.

Evidence: `artifacts/maintenance/harness-saved-research-correction-20261013/`.

- Fifteen new events preserve all 9,802 earlier events; all event hashes and two new artifact references verify.
- The original C1070 workflows and source files are unchanged. Failed work stays failed.
- No source change in this receipt. Source/resource pins match; process, port and broker cleanup checks pass.
- No accepted research, automatic fallback, new cache-efficiency, GPU, or installed-app claim follows.

Next: keep the draft and grounded rejection as evidence. Do not rerun this research exercise merely to get approval. Continue the independent browser diagnostic and CLI compatibility gaps.
