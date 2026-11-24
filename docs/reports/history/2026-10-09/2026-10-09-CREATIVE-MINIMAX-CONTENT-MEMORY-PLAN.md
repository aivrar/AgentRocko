# MiniMax content and precision memory planning: C845

The fixed 16 GiB default and 2 GiB non-offload host claim understated loading memory. Source now reads bounded safetensors headers, converts each tensor inventory to the selected precision, and reserves tensor residency plus 15% workspace and the largest shard for cold staging. That reservation stays for the worker lifetime, including when CPU offload is disabled. A smaller explicit override is refused before worker creation. GPU placement also uses the selected component/dtype estimate; the existing 22 GiB offload workspace floor remains.

The UI leaves RAM blank for the server estimate, documents FP32 cost, and preserves explicit larger estimates. Existing actions, permissions, tool catalogs, API schemas and dependencies are unchanged. This is a conservative admission heuristic, not a hard OS cap or proof of every native peak. Windows pressure remains checked separately.

Header-only verification on the installed nine safetensors files read 112,056 header bytes in 0.048 seconds: BF16 RAM 30,508 MiB, VRAM 22,528 MiB; FP32 RAM 56,263 MiB, VRAM 38,172 MiB. No tensor was read into memory and no model was launched. Malformed, oversized, overlapping, incomplete or linked inventories are refused.

Validation: 47 distinct Python cases and 18 UI cases passed. The initial 46-case run preceded the final helper-only guard/lint cleanup; the final 13-case helper run includes the added unhashable-dtype case. Remaining callers and tests were unchanged after their successful runs. Ruff is clean. Unchanged line bytes and receipt ancestry are recorded. No full-suite repetition, package build, install, activation or new inference.

Earlier native MiniMax generation and playback succeeded, but the run also observed low host headroom and one 100% whole-system CPU sample. That source predates this admission fix; no responsiveness claim is made. Its worker is stopped, output preserved, and its live evidence is recorded separately. The full CR01-CR10 / 26-row creative operation remains OPEN.

Evidence: artifacts/maintenance/creative-minimax-memory-plan-20261009/manifest.json.

