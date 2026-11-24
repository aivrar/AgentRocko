# AnyGPT Chat native protocol: C847

Before a weighted call, source review found that the text-only AnyGPT adapter passed raw user text to its instruction-tuned Chat checkpoint. Both plain and streaming paths now use the upstream MMGPT Text-Instruction conversation format and terminate on the checkpoint's trained turn-end token as well as its normal EOS. Base content keeps its raw-completion behavior. Missing Chat control tokens are refused before generation. There is no codec/multimodal capability expansion, remote-code enabling, permission change or global chat-policy change.

Reference: OpenMOSS/AnyGPT at fc3bcc4e9dd76edec8a63300b7ae163a9ecec3d4, conversation.py, prompter.py and cli_infer_chat_model.py; exact snapshots/hashes retained. The installed pack's pinned tokenizer metadata independently provides the control-token IDs. These are source checks, not proof of converted-tokenizer parity or answer quality.

Seventeen targeted actual-entry-point/loader cases pass, including both inference modes, trained termination, unchanged Base behavior and invalid-token refusal. Ruff is clean and unchanged line bytes are exact. No model was called. The source app stays running while AnyGPT downloads through the visible UI; its first new native worker will read this changed worker file. No package build or installed activation.

Next: complete UI acquisition, inspect tokenizer parity and one bounded Chat/stream/cancel case under actual resource headroom. Full26-row creative operation remains OPEN.

Evidence: artifacts/maintenance/creative-anygpt-chat-protocol-20261009/manifest.json.

