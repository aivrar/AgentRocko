# C641: equal native output preserves first provenance and current processing proof

C639's two extraction jobs both failed because the corrected and original videos have the same soundtrack. The media.finish caller now handles only the CAS immutable-metadata collision: it verifies the newly produced native file's stable identity and SHA, verifies the existing stored bytes/type/size, and reuses that immutable binary manifest. It never overwrites or reattributes the original artifact. The separate current processing receipt identifies the actual input, plan, native command and validation, marks binary_content_reused, and receives the existing current-operation references. Other import conflicts, corruption, incompatible media and cancellation still refuse. No global CAS policy change.

One real native regression failed before and passes after. Two damage/type controls pass without healing or adding a reference. All30 targeted binary-reuse and existing media-contract cases pass; no resource leases remain. No model, GPU, creative regeneration, build or activation. Unchanged line bytes are exact. Old failed operation history remains unchanged. Live extraction and ASR recovery still pending; CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-finished-media-binary-reuse-20261006/manifest.json.

