# C862 ? AnyGPT Chat text-only generation boundary

A real UI plain response exposed the checkpoint's literal <eos>; two streamed requests emitted image-code tokens despite the text-only endpoint. The source now marks only the existing trained end token special (verifying vocabulary size and ID remain unchanged), so ordinary and streamed decoding omit it. Generation suppresses the checkpoint's known image/speech/music/audio code tokens and boundaries. It does not post-filter a generated image into a claimed text success. Base checkpoint behavior is unchanged and remains unqualified here.

8 targeted native-path fixture tests pass; both plain and streaming calls carry the same suppression and trained termination, missing stop IDs refuse, unrelated ordinary/speaker tokens are not suppressed. Ruff clean. Running worker used pre-change code; these are source tests, not the final native qualification. The successful plain content and invalid streamed outputs are retained in the open AnyGPT packet. One cancel click raced completion, so active cancellation is NOT proven. No media permissions or catalog changed; no package build/delivery.

