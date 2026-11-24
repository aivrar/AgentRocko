# Local inference: durable delivery review

Prospective review after C932. **No build, installation, activation, package download or installed-state mutation has been performed.** Evidence is in [the delivery review folder](artifacts/maintenance/local-inference-delivery-review-20261010/).

## Current boundary

The running Linux image is `build-2c8266017044fdb25fad999e6470c0b7dfc5c70883c201c83965a5a07f04549d`. Its immutable request includes the vLLM Python dependency group for creative components, but does **not** select `inference.vllm` as a component. The current installed component row comes from maintenance registration. Normal startup reconciliation derives component truth from the approved immutable selection; changing the maintenance row is not durable delivery.

This review used copied metadata. C935 refreshed the recorded Windows guardian identity and Linux build/component metadata: the build IDs agree and the guest hashes match this review. Native executable/source qualification and an actionable approved request remain separate. No approval object was created. The copied state's catalog transition is prospective and was never applied to installed state.

## Smallest supported proposal

Add `inference.vllm` to the retained, currently installed selection:

- Comfy and creative libraries, Omni core and ComfyUI;
- browser control;
- Edge speech, Kokoro and Whisper;
- FluidSynth and its existing dependency closure.

The earlier image request also named ACE-Step, Chatterbox, F5 and Parler packs that are now absent. **The supported proposal excludes those four packs.** It does not request downloading them again. The initial broader prospective review is retained as an explicitly superseded planning record.

The supported review requires no additional Python groups. All **185 selected root requirements** and **26 reviewed wheel inputs** are identical to the installed build's recorded plan. A fresh metadata-only observation matches all 185 package versions and direct Python 3.14.7; it loads no model/framework. This is version evidence, not a fresh whole-package content verification.

The full graph digest nevertheless differs because the current constraints file contains seven additional pins from earlier creative work. None adds a selected root requirement here. Therefore the old graph/build proof cannot simply be reused as though its bytes were unchanged. The existing dependency-update candidate path must verify the exact resulting request, graph and source. No new dependency installation is inferred merely from the changed constraints hash.

C936 also ran the existing effect-free C native-host receipt validator: the current source inventory, executable and DLL match their tested receipt. Guardian Rust/source qualification and candidate/base proof are not covered; no build or activation began.

## Delivery steps once authorized

1. Refresh the active guardian/Linux identity and component-state snapshot. Regenerate the exact retained selection if either changed.
2. Prepare the existing reviewed rootfs request with explicit approval. Use the existing qualified-base dependency-update path only if its native/source/base checks pass; otherwise report the specific mismatch before choosing a larger build.
3. Produce and qualify a separate candidate. Preserve the current image and data. Verify plugin isolation, the intended installed component projection and exact dependency identity.
4. Check normal candidate startup and one bounded native vLLM load/tool/stop operation. The earlier source-UI run does not prove this restart path.
5. Activation remains a separate reviewed step. Do not launch it from this planning document or imitate its proof by rewriting installed metadata.

No duration estimate is justified yet: the base may be reusable, but import/export and source/native qualification still have real costs. There is no reason to download another model for these checks.

## Other runtime decisions

- Retain installed stock and Buun. Private stock b11429 did not establish a material throughput advantage on the measured fixtures.
- Keep Bonsai's private compatible kernel experimental; its density result does not qualify autonomous coding or its typed/durable integration.
- Do not add SGLang to the shared Python environment. Its compatible isolated-runtime comparison remains conditional.
- C934 source-qualifies the native update/use boundary with durable claims and recovery-aware staging. Deliver the fleet and component lifecycle together; older running code has no such claims. Its isolated real-child tests are not proof of an installed engine update. vLLM shared-Python delivery remains governed by the candidate checks above.

## References

- [Supported prospective review](artifacts/maintenance/local-inference-delivery-review-20261010/supported-review.json)
- [Exact metadata inventory](artifacts/maintenance/local-inference-delivery-review-20261010/inventory.json)
- [Root and wheel-input comparison](artifacts/maintenance/local-inference-delivery-review-20261010/graph-difference.json)
- [Constraint-pin comparison](artifacts/maintenance/local-inference-delivery-review-20261010/constraint-comparison.json)
- [Current package-version observation](artifacts/maintenance/local-inference-delivery-review-20261010/current-graph-observation.json)
- [Operation progress](2026-10-10-LOCAL-INFERENCE-PROGRESS.md)
- [Measured profile guide](2026-10-10-LOCAL-INFERENCE-QUALIFIED-PROFILES.md)
