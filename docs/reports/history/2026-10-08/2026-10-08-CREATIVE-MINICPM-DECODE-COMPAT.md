# C792: MiniCPM generation input compatibility

A CPU-only tiny Qwen2 probe of the pinned MiniCPM prepare_inputs_for_generation function reproduces a TypeError: its4.x override indexes cache_position, but current Transformers5.15.1 no longer supplies it. The native Qwen method runs the same inputs_embeds/mask/cache generation successfully. This caught an imminent inference error while C791 weighted loading was progressing, without a failing heavy model call.

At load completion, the adapter replaces only the instance's legacy hook when it explicitly needs cache_position and the installed model-class hook does not. It binds the installed language model implementation so that model's own cache/positions/embedding logic handles the current API. No fabricated positions, limits, checkpoint edits, global class mutation or sampling change. Older contracts and unmodified models retain their hooks.

13final cases pass (3compatibility contracts,6loader-placement,4source transfer), Ruff clean. The exact final helper passes the real tiny CPU generation, preserving its deterministic three-token result and with CUDA uninitialized. This validates the generation-input boundary only, not full MiniCPM output quality.

Separately C791's actual weighted UI load completed in about four minutes: all17,420,261,384weight bytes verified on the single3090, noCPUoffload. C791 did not include this generation fix, so no inference pass is claimed on that worker. The expired one-hour operator-browser session was stopped cleanly before its replacement. No appbuild/install/activation/download/dependency/permission change. Fresh worker will load this final source for text/audio/speech tests; the full creative queue continues.

Evidence:artifacts/maintenance/creative-minicpm-decode-compat-20261008/manifest.json.

