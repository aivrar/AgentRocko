# C1070: focused local-worker research, bounded failure

The supplied-document comparison is **not an autonomous completion pass**. Qwen read all five exact files and wrote a useful comparison, but the original Sol review failed its response protocol twice. Grok independently started a continuation with shortened evidence and an exact-copy worker assignment. Sol rejected that answer twice; the repair copied the same answer again. No accepted recommendation was delivered.

Packet: `artifacts/maintenance/harness-focused-model-research-20261013/`. Production source is unchanged from C1069. The research notes below are compatibility leads, not new engine or model qualifications.

## What ran and what failed

- One visible Edge UI prompt, Full auto with 32 effects, no operator follow-up, edit, test grant, or manual retry. The operator prepared five source excerpts, selected the existing Qwen/Sol routes, and restricted the lead to five research/delegation capabilities. These are disclosed test assistance, not model discoveries.
- Qwen's existing two-slot, 32K stock profile was prepared before Send. Plan and load each took about 225 seconds. These are separate setup costs, not model-issued actions or evidence of fast cold startup.
- Grok read the five files and called Run after **412.29 seconds**. Qwen read every file in full, with exact fixture fingerprints. The original Sol reviewer also read all five in full.
- At 629.57 seconds AR rejected the first malformed final reviewer response; its single retry failed at 671.23 seconds. Both were `invalid_tool_protocol`, unsupported outer response type, with successful CLI process exits. Rejected response fingerprints and sizes are retained, but the rejected text is not. The precise model response and cause cannot be reconstructed.
- Grok started a linked continuation at 1019.78 seconds, using the saved Qwen output. The instruction told Qwen to copy it exactly. Sol was told not to use tools and that a shortened summary was complete evidence. Two Qwen calls copied the original output unchanged, including after Sol requested repairs.
- Both continuation reviews rejected that exact answer. Some missing-evidence findings concern facts present in the original source files but omitted from the lead's new summary. The reviewer was right that its own evidence did not establish those facts; this does not prove Qwen invented them. The comparative runtime-memory ranking was insufficiently supported by the original sources too.
- The external observer's 1200-second budget expired; it is not AR's failure-detection interval. Both workflows were blocked by the final snapshot. The first failure notification was delivered; the second notification was still delivering and normal app shutdown cancelled that final lead call. That second delivery is not qualified.

## Quality assessment

Qwen distinguished upstream claims from AR measurements, retained the 3060 and 3090 hardware facts, identified Maya's WSL exclusion, kept Strata's expert-RAM reserve and low-RAM exception, and separated MiniCPM phone numbers from desktop compatibility. The original file-read receipts support its claim that all five files were read, although those receipts were absent from the continuation review.

Its phrases "best memory fit" and "smallest footprint" go beyond comparable desktop runtime-memory evidence. File sizes and upstream fitting advice do not establish a measured RAM/VRAM ranking for this host. Some line references are approximate. This is useful draft research, not an approved deployment recommendation.

The original nested-JSON transport has a contract clarity gap: tool-enabled requests disclose an assistant/tool-call envelope but do not explicitly project the separate requirement that the assistant's content must itself be a JSON object. This is a plausible contributor to the failure, not a proven explanation of discarded response text. Any fix must preserve strict rejection and ordinary requests.

The continuation separately demonstrates a planning failure: a read-only reviewer cannot verify source claims omitted from its supplied summary, and a copy-exactly assignment cannot carry out substantive repairs. Fixing response format alone does not fix either planning choice.

## Integrity, cost and cleanup

- 9466 previous events remain exact prefixes; 314 new events, 602 streams and 87 new blobs verify. No unresolved artifact reference. Five fixture files and seven source/config pins are unchanged.
- All 46 model tool attempts were classified: 40 read/plan attempts and six requested delegation effects. The recorded five-capability profile excludes fleet, install, settings and workspace-management tools. No model-issued load, download, install, file edit or test occurred.
- Completed calls: 19 Grok, five local Qwen, three Codex. Summed completed-call time was approximately 824.42, 297.15 and 100.35 seconds respectively; these are call totals, not an end-to-end speed benchmark. Two failed Sol format calls consumed another 36.74 and 41.45 seconds. The shutdown-cancelled lead call is separate.
- All three completed Codex calls reported zero cached input. No cause, billing interpretation or speed claim follows from that observation.
- `qualification.json` is a trace-integrity grade. Its historical field `user_to_final_answer_seconds` (1073.72) identifies an interim blocked/continuation message, **not a final accepted answer**; `assessment.json` explicitly corrects that interpretation.
- Owned source app, browser and managed Qwen stopped normally. Port closed, no matching app/model processes and all four source broker active counts zero. Original resource configuration is preserved. Omni and global WSL were not stopped. No full app build, install or activation.
- C134's whole shadow letter/report were read, acknowledged and the exact letter archived. No source change was made merely to satisfy an unconfirmed suggestion.

## Current research leads

- [MiniCPM mixed-Q3](side_auditor/2026-10-13-minicpm-q3-candidate.md): official matching GGUF/projector and newer llama.cpp support are needed; AR's stock-next pin predates the support merge. Artifact size is not loaded VRAM. No model download or vision qualification here.
- [3060 Qwen35B recipe](side_auditor/2026-10-13-qwen35b-3060-candidate.md): user-reported lead, not an exact reproduced recipe or occupied-262K result.
- [HyperQwen performance lead](side_auditor/2026-10-13-hyperqwen-performance-lead.md): redirects to the existing experimental runtime, with newer upstream fixes. Document reproduction, general decode and short-request aggregate concurrency are different measurements. No retry of the earlier resource-blocked setup here.

## Next, bounded work

Clarify and test the native CLI's nested response contract. Then, if a live check is warranted, use the saved answer and complete source evidence in one short reviewer-only test. Do not reload Qwen or rerun the full lead/worker chain to diagnose the reviewer format. Keep the original workflows failed and do not award autonomy or efficiency credit for assisted review.
