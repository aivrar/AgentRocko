# AnyGPT native text and active cancellation: C871

The existing UI-installed AnyGPT Chat pack now passes one plain and one streaming request on the actual BF16 single-3090 worker. Both return the exact same clean lighthouse welcome sentence. Streaming records thirteen text deltas and one terminal event; neither output contains raw end/image token markers. The current loader prepares the installed-tokenizer-compatible text protocol before weights, once per load (C866/C868). Native weight progress took9m21; this is not the complete startup time or a general throughput benchmark.

A separate1024-token long-story request was cancelled through the visible Cancel control while the public worker status confirmed that exact streaming invocation was busy. Its durable operation became cancelled with omni.cancelled_by_request, no result/artifacts, and the worker returned to loaded with no active invocation. The explicit typed Stop then confirmed clean process/lifecycle, released resources and no survivor PIDs. This is active cancellation, unlike the earlier completion race. It does not yet prove music-only cancellation or model-owned cancellation planning.

The normal page reload at918 loaded current C870 JavaScript. The earlier warning during load was old retained feedback, not proof that the native load had stopped; controls were disabled while it ran. No failure was induced solely to repeat C870's tested retry-notice scenario. A read-only operator request at925 used the wrong /omni/manage route and got404 with no effects;928 corrected it to the actual /omni/actions contract before cancellation. That operator mistake is retained.

Three separate real current-source WSL resource observations of the38GiBRAM/22GiBVRAM request admitted in1.55â€“2.00s with fresh Windows/guest/GPU data. These were no-effect guard probes, not reused authorization or measured peaks. The actual load's passive samples and native log are saved. Short CPU samples do not identify a freeze cause. No memory thresholds, freshness windows or productionNF4 estimate were weakened.

No production source change or additional unit suite was needed for this receipt; verification parses the real saved UI/native evidence and checks exact plain/stream text, invocation identity, cancellation and cleanup. Source identities are retained. The source app and single visible browser remain running for the final mixed-audio and selective music-control checks. Full CR01â€“CR10/R01â€“R26 remains open; installed delivery, otherOS and unqualified oversized families are separate gates. No package build, activation, paid service or unrelated process shutdown.

Evidence: artifacts/maintenance/creative-anygpt-live-text-20261009/manifest.json.

