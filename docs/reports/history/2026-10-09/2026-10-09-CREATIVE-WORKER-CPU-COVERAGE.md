# C800: extend CPU launch limits and remove unmanaged Whisper fallback

Comfy, local inference and Speech workers now use the existing bounded CPU-launch helper before Popen. Inference follows the configured CPU reservation, so the two-core llama fixture retains two threads and the one-core vLLM fixture retains one. Comfy follows its existing500millicore claim with the helper's documented one-CPU floor; Speech workers receive a one-CPU envelope. Lower inherited numerical-pool limits remain lower. Linux uses the qualified nice/taskset wrapper; Windows uses pool limits only. Exact process groups, identity, stop and cleanup remain unchanged.

Speech verification no longer responds to a missing/failed managed Whisper worker by silently loading another Whisper model inside the gateway. It reports a clear managed-worker error instead. The unused gateway cache/imports were removed with that path. Normal managed-worker verification remains available, and resource refusal cannot trigger an uncontrolled alternate model load. This deliberately trades an unsafe fallback for an explicit retriable failure.

## Verification

The first focused selection recorded56passes and2failures: one old test required the removed gateway loader; one new assertion incorrectly expected one CPU for the existing two-core llama fixture. Both test expectations were corrected deliberately. The final affected three-file selection passes41cases and Ruff is clean. The other unchanged Comfy and Speech lifecycle tests already passed on their final source. Counts overlap and are not a cumulative total.

A real tiny Comfy stand-in child reports bounded pools despite inherited96-thread settings, and is stopped cleanly. Speech boundary fixtures verify limits before loading and cleanup. Inference lifecycle tests check the actual Popen environment while exercising start, adoption and exact stop. No model weights, real Comfy generation, GPU workload, framework load, stress test, build or installation. All unchanged source line bytes are preserved, including existing mixed line endings.

## Boundaries and next work

These are CPU envelopes, not fractional bandwidth quotas or truthful full lifetime Speech memory booking. Single-CPU floors remain explicit. They can trade peak CPU throughput for responsiveness; no full-model speed claim. Host pending-load bursts, resident/admitted pre-effect checks, bounded sampling and general durable engine waiting remain open. Parent app serves C799; C800 needs a later source restart. TTS component source identity changes at future delivery; nothing was installed.

Read and archived shadow mail041543 and042218 plus their complete reports. Their accepted C797/C798/C799 scope and remaining CL-73 gaps are retained. C799 is now served: source launcher/source fingerprints and visible UI210/211 are in the active creative-minicpm-and-final-checks packet; no heavy workload was run against it. One attempted launcher used an absent interpreter path and stopped before startup; the actual restart used the discovered /usr/local/bin/python3. UI reload209 lacked its required test tag and had no navigation effect;210 succeeded. These are operator setup errors, not product defects.

The full creative queue is still active. Heavy tests remain paused pending the remaining resource controls. Normalization203 must be recovered without duplicate submission; MiniCPM speech quality remains unqualified. Last Beacon caption/30fps and the rest of the26-row checklist remain open.

Evidence: artifacts/maintenance/creative-worker-cpu-coverage-20261009/manifest.json.

