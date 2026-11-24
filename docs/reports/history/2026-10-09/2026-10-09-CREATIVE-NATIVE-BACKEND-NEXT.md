# Native backend follow-up boundary: C880

This supplements C879's completed fixes and explicit remaining gates; it changes no production source and runs no models/tests. The current26-row authority remains2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md, with exact C879 dispositions.

The official [Qwen Omni7B GPTQ model](https://huggingface.co/Qwen/Qwen2.5-Omni-7B-GPTQ-Int4) exists and targets lower VRAM. Therefore the current dynamic-NF4 cold-load refusal is not proof that7B cannot work on these GPUs. AR already has a GPTQ variant/loader hint, but a fresh read-only distribution-metadata query found torch2.13.0/Transformers5.15.1/bitsandbytes0.50.2 and no installed GPTQModel, auto-gptq, Optimum, Optimum-Quanto or AutoAWQ. Downloading more weights alone would not provide the missing backend. The official card's legacy Transformers example must not be installed blindly into AR's shared environment, which currently supports the other checked creative engines.

The correct next7B path is to select/pin a backend compatible with AR's current framework and GPU architecture, qualify its dependency/native-kernel closure, then acquire the complete compatible checkpoint through the AR UI and perform one governed full-model check. Do not lower the current NF4 reservation based on the tiny CUDA probe or a different quantized model's published memory table. No such backend was installed or claimed tested here.

[Moshi](https://github.com/kyutai-labs/moshi) is a duplex speech framework. AR has its native loader, but its operation still explicitly returns501 and has no live duplex UI/session protocol. A recorded-audio batch adapter alone would not close that missing live behavior. An optional scope question was sent to the user: include that larger live-voice interface now, or keep it separate while finishing existing engine paths. No user decision was inferred from silence.

Other unchanged gates: two ACE mode-specific adapters remain unidentified in the bounded search; Qwen3/Nemotron need qualified lower-memory backend/content or more capacity, with Nemotron's external vision-code/dependency closure also pending. Installed/native delivery remains a separate permission/environment boundary. The source app/browser are stopped with C877/C878 cleanup proofs. C879's active MiniMax parent-stop patch is source-tested only.

Completed fixes and evidence are in2026-10-09-CREATIVE-REMAINING-WORK-CLOSEOUT.md. Seven optional mode gates and the MiniCPM exact-word spelling caveat remain, not hidden passes. No package build/activation, new download, dependency installation or relaxed guard.

Evidence:artifacts/maintenance/creative-native-backend-next-20261009/manifest.json. observations.json summarizes the returned read-only package metadata; it is not a native backend qualification.

