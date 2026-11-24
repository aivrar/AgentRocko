# C868: prepare AnyGPT text controls before weight allocation

The exact loaded tokenizer now prepares and validates its text-only decoding and generation options once, before the model loader can allocate weights. Both plain and streaming calls reuse that load's immutable token tuples and receive fresh lists for generation. Reloading recomputes the preparation. Base checkpoints retain their raw prompt and unmodified decoder. Unknown token APIs and vocabulary changes fail before weights, rather than after the long load. No tokens or embedding rows are added.

16 targeted cases exercise the actual loader and both inference functions: current/legacy API, unknown/mutating tokenizer refusal, Chat versus Base, preparation before model construction, repeated plain/stream calls without registration, request-option mutation isolation and reload preparation. Ruff and unchanged-line byte checks pass. The C866 installed-tokenizer proof qualifies the identical registration logic on Transformers 5.15.1; moving it earlier is covered by these loader tests, not represented as another installed-tokenizer run.

This addresses shadow CL109's repeated preparation. It does not claim a tokenizer borrow race existed. Existing inference locking and stream cleanup remain unchanged. Weighted live qualification follows on the next ordinary source launch.

