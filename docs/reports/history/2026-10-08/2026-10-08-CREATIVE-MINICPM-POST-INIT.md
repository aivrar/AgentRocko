# C791: MiniCPM composite metadata compatibility

The next weighted UI load passed C790's quantizer boundary, then failed before weights because the pinned legacy MiniCPMO and ConditionalChatTTS constructors omit post_init. Current Transformers5.15.1 needs that hook for tied-weight and placement metadata. The exact native failure is retained. Worker1262 was stopped through UI; its stop reports clean process/resource release and no survivors.

The adapter resolves already-authorized local model code, temporarily wraps only that model class constructor, and calls missing post_init hooks child-first before from_pretrained reads checkpoint values. Existing hooks are not rerun. The constructor is restored on success or exception; old Transformers or refused remote-code trust leave factory behavior unchanged. All device/memory/offload plans remain unchanged; no global dependency downgrade or whole-model CPU materialization.

The exact final-source helper, through the real AutoModel factory and current libraries, constructs the8.675B-parameter model skeleton with all large parameters still meta. The two missing hooks are now complete, including child no-split metadata; no checkpoint weights are read. The CPU-only final probe disables CUDA visibility and confirms CUDA remains uninitialized. An initial probe did not disable CUDA visibility and its final no-CUDA assertion failed after the model checks passed; that was an operator probe-isolation error, not a qualification pass.

18 final focused tests pass (5hook/trust/restoration,3quantizer,6loader-placement,4transfer); Ruff clean. The five added tests initially failed because the new helper did not exist, so they are not claimed as five independent old-behavior reproductions. The actual captured load is the product reproduction, and the real factory skeleton is the integration check. Unchanged lines retain bytes and worker transfer checksum is current.

No app build, activation, download, dependency change, routing or grant expansion. Fresh worker UI load is next; weighted success, inference and quality remain unqualified. Full creative operation continues. Evidence:artifacts/maintenance/creative-minicpm-post-init-20261008/manifest.json.

