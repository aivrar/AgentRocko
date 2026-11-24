# C769: MOSS sound effects, remaining recovery checks and narrow source fixes

The complete creative queue remains open. One additional weighted family/mode is now exercised: MOSS SoundEffect v2.0, bf16 on the physical 3090, using the normal visible UI for acquisition, installation, worker start/load, generation, Media playback and worker stop. This is operator qualification, not autonomous lead planning or an independent listening verdict.

## Actual engine result

- The UI acquired the 10.5 GiB optional pack. Attempt one reached its 895-second limit; verified files were retained. Attempt two reused them and completed. The small managed MOSS source view was repaired through the existing reviewed UI path; 38 files verified.
- One SFX installation transaction, `tx-7e397e9968584dbb972efe5127b04ebf`, ran from 18:45:18 to 18:54:43 UTC, completed/cleaned with no error, and the refreshed UI showed Installed. No duplicate install or speculative recovery was dispatched. A separate full integrity scan was not repeated after the transaction's own checks.
- The worker `omni.moss_sfx.engine-census-moss-sfx` used physical cuda:1/3090, internally remapped cuda:0. Existing 3060 use was untouched. No offload or sharding claim: this engine advertises single-device placement.
- Cold request: eight seconds, 100 steps, seed 76901, ocean/pebble-beach prompt, empty negative prompt. It completed in 279.154 seconds, including upstream Torch kernel compilation. The weights were already loaded; this is not total download/install/load time.
- One identical warm request on the same loaded worker completed in 19.305 seconds. This deliberate cold/warm comparison was recorded before the second call; it is not a performance distribution. Observed loaded VRAM was 10,668 MiB, not a measured peak.
- Both WAVs are mono PCM16, 48 kHz, exactly 8 seconds/768,044 bytes, non-silent and without hard-clipped samples. They are not byte-identical: maximum difference 13 PCM units, RMS difference 1.187, correlation 0.999999816. No strict reproducibility guarantee is claimed.
- The first output reached ended at 8 seconds in the real Media player, unmuted, no browser error. Technical waveform/playback checks do not establish subjective sound quality.

Products:

| Run | Operation | Exact output |
| --- | --- | --- |
| Cold | `omni-audio-operation-d6558454-9d9c-4fdd-ac16-3d7b3660958d` | `sha256:14aef7b33dde381016c921057b7f0f84d83fe0abae1551c44bfad5bfee2ab061` |
| Warm | `omni-audio-operation-3866dbec-7058-4303-9b94-72a678ca38fd` | `sha256:96dbc69ee70dda7ff74aea0e86c4e2fc179c74b201ae46a3d912ff6407a2f1fa` |

Exact copies and measurements are in `products/`, `completed/`, `product-checks-*.json` and `moss-cold-warm-comparison.json` under this packet.

## Source and offline qualification

- R14: six cases compose the real strict native JSON normalization boundary with durable workflow recovery. Preamble/duplicate-key reviews, each with no backup, an authorized independent backup, or an author alias, preserve worker output and replay. Only the independent backup can accept. No production recovery change or live CLI call.
- R15: all nine formerly Windows-skipped process/recovery cases passed on actual Linux Python 3.14.7. Existing pure-Python test-runner files were copied into temporary Linux state, removed afterward; no packages downloaded or installed.
- SA763-01/02: Comfy native template export keeps response-listener failures sticky even when browser callbacks swallow exceptions, and passes the remaining shared deadline to navigation, readiness and evaluation, checking again afterward. It does not claim to interrupt arbitrary synchronous JS or a blocked response body. Five new regressions failed before; all 23 exporter cases pass on the final source.
- R17: planning guidance accurately separates requested Codex/Grok output allowance from a hard native token cap, conditional Grok native-turn settings, and Claude's one plain/two formatter response bound. No request enforcement, permission, schema, routing policy or tool catalog changes. Eighteen existing preview cases pass on the final file.
- R16 analysis: 33 discovery calls, 26 distinct queries, seven exact repetitions, all across separate chat operations. This count does not justify treating all 33 as wasted or making a speculative cache change.

Final targeted verification: 47 Windows Python cases (6 recovery, 23 export, 18 preview) plus 9 Linux cases; lint clean. No full suite repeated. Original bytes, current hashes and unchanged-line checks are retained. The running app uses retained C768 source; the Comfy exporter and planning-guidance changes are source-tested and await the next normal source restart.

## Audit, limitations and next work

The 19:08:23 shadow reply, complete joined report and state-route supplement were fully read, hashed and archived. Its 107 independent assertions are separate from our totals. It accepts the bounded repairs and confirms three new follow-ups: preserve installation identity/status and clear old approval after lost transport; avoid redundant large-file verification work without weakening transaction/recovery integrity; classify known-before-effect ACE readiness failures accurately. These are next, before another large optional-pack installation.

Operator mistakes are retained: an incorrect option selector before acquisition, toggling a confirmation after the failed download, trying disabled fields during worker loading, one harmless stale UI reference, and trying to extract an operation ID from collapsed result details. No failed click or helper is counted as a product pass. Navigating away during installation lost its frontend status while the backend transaction continued; the authoritative journal was read before any retry decision.

Cleanup: the exact worker stop reported clean lifecycle/process state, no surviving children and released resources. The owned visible browser closed with zero remaining workers/resources. The 3090 returned to 6 MiB baseline. Source process 8208 intentionally remains available for the next batch; no complete source shutdown is claimed. No application build, installed-app replacement, activation, paid creative service or GPU LLM was used.

Continue the full 26-row checklist. Outstanding weighted families/variants, controlled split/offload, long-render continuation, persisted reviewer task decisions, final caption/listening/product scope, skill and installed/fresh-machine gates are not closed by this one mode.

Evidence: `artifacts/maintenance/creative-remaining-engine-prerequisites-20261008/manifest.json`.

