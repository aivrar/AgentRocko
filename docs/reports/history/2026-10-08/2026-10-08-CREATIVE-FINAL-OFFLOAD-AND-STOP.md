# C772: final Qwen CPU-offload qualification and clean-stop UI

The final C771 placement validator passed a real Qwen3B CPU-offload run through the visible source UI. The model answered 12 to the predeclared three-scenes/four-seconds question. The durable operation took 4.995 seconds. Actual placement was 6,479,976,752 GPU bytes and 5,500,058,624 CPU bytes; known native Accelerate backing was accepted. This is a small functional and placement check, not an accuracy benchmark or autonomous orchestration proof.

The kernel RSS high-water mark was 14,956,444 KiB. At the largest sampled RSS, 10,305,372 KiB was file-backed; maximum sampled anonymous memory was 5,029,224 KiB, with no swap. These 24 samples do not establish the exact anonymous peak. They do not demonstrate anonymous memory exceeding the 8 GiB reservation, so no speculative blanket RAM-reservation increase was made. The observer raced process exit while reading smaps; raw samples are retained and independent exact-process/offload-path checks establish cleanup.

The UI exposed one C771 regression: stop really cleaned up, but its extra offload_clean response field violated the strict browser DTO. C772 restores the existing public response shape. Internal clean still requires staging cleanup. The regression test now passes the actual Python stop receipt through the real JavaScript OmniClient; 22 final Python cases pass. A subsequent visible UI idle-worker start/stop accepts the clean receipt. No additional weighted generation was needed to check the response repair.

All owned model workers and the one visible browser are stopped. Source remains running for the next engine batch. The two unchanged-lines checks pass. No application build, package, activation, permission expansion, catalog change or new model download. Earlier successful C771 comparisons are not rerun. R08/R10/R11 gain selected evidence; other engines, mode combinations, final products, orchestration checks and installed acceptance remain open in the full checklist.

Evidence: artifacts/maintenance/creative-omni-memory-admission-20261008/manifest.json. Exact operation: omni-visual-operation-a6138ecf-06d0-4190-ba1b-18e4dc99169a, SHA-256 8e684ead02baff385d32ec82bc221db2e467fefd15d622b01446d6e834e6cfad. UI command019 records the final accepted stop; command020 records browser cleanup.

