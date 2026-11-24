# CPU component precision and efficient waits (C718)

CL39/CL40 are addressed with existing controls and discoverable examples. CPU text-encoder guidance exposes text_encoder_precision=fp32 as a host/model-dependent choice while preserving explicit placement and precision defaults. The SD1.5 note covers both CPU VAE and CLIP. No universal CPU fp16/bf16 rejection, automatic fallback, node/device rewrite or CPU-CLIP speed claim.

The wait example uses120s and recommends one suitable bounded observation within remaining request time, followed by honest pending reporting and the existing chat-linked completion notice. Runtime default remains20s, maximum600s, and cancellation responsiveness is unchanged. A completion notice does not guarantee saved output. This guidance is a prospective reduction of repeated full-model polling; C713's37% reported-token subset is not a bill or proof a default change alone fixes it.

Only two of251 examples changed;249 remain exact. Six published outputs reproduce byte-for-byte, schemas/tool definitions/permissions stay unchanged, and26 final startup/API cases pass. A real supervisor command test confirms CPU FP32 VAE/text-encoder choices preserve FP16 UNet and omit forced FP16 CPU component flags. Unchanged source lines retain their original endings. A helper incorrectly expected changed-row order to match dictionary insertion order; a separate final verifier corrected the assertion without re-running the editor or changing valid source. No app build, launch or model run. Native CPU-CLIP and observed wait-cost benefit remain qualification gates. CR01-CR10 remain in progress.

The related source batch C716-C718 has58 final targeted passes across disjoint cancellation/resource, media-search and startup/API selections. Earlier67 cases are separately scoped before final small cancellation edits; no double-counting or whole-suite claim. Latest continuation and CR06 row include C715's actual CPU-VAE result. All coder mail was read/archived after full read; no app build/install/activation, paid media, downloads, Astra or local GPU LLM.

Evidence: artifacts/maintenance/creative-comfy-wait-precision-guidance-20261007/manifest.json.
