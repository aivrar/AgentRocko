# Creative chat setup failure cleanup

C571, 2026-10-06. Source correction; no package build, installation or activation.

The shadow auditor's C569/C570 review confirmed profile selection, reservations, historical contexts and action boundaries. It also reproduced a genuine setup-cleanup gap: direct composition failures released their H2 lease but left the durable operation active and its workload running. The new short-lease refusal reached that older path before runner cleanup could run.

The direct failure branch now uses the existing `_finish_chat_resource_operation`, as the notification branch already did. It marks the workload and operation failed and performs exact, idempotent lease release. If cleanup also fails, the original construction failure remains the raised exception, with cleanup attached. No resource or effect authority is widened.

The strengthened short-lease test and generic constructor-refusal test both failed on C570 and pass on final code. Both assert zero model/handler calls, failed saved graph/workload and zero active leases. Ruff passes and unchanged source lines retain their exact endings. Previously passing success-path tests were not repeated.

Qualification correction: C570 checks **nominal lease capacity**, not a guarantee of 900 seconds of remaining lifetime. An aged lease may expire earlier; existing expiry and saved-deadline checks still stop execution. No renewal or new remaining-time policy was added. Historical saved runs retain their deadlines.

The first new Moonbeam Delivery UI send was rejected with `orchestrators.chat.failed` before any grant or user turn was recorded. The complete error screenshot and failed-stream lifecycle receipt are retained. No model or creative job ran. The setup-cleanup bug did not cause that pre-input rejection. The first observer ran too early and found no canonical user input; its failure log is retained and it is not counted as an app/model failure.

The isolated app and governed browser then shut down cleanly. The next source launch includes a temporary diagnostic wrapper that preserves translation behavior and records only exception type and stack file/function/line, never exception prose, credentials, prompt or frame locals. This is operator instrumentation, not autonomous model work or a product change. The pending product request will only be retried once admission is diagnosed or corrected. Lunar Mail and Moonbeam Delivery are not complete.

The incoming audit `shadow_auditor/for_main_coder_20261006_1021.md` was read and archived unchanged under `mail_archive/main_coder_read`, SHA-256 `6d83a08847c7cf221807f45dc9446084346c90936b3c3bba3f1de2e0f6553c0e`. Source evidence: `artifacts/maintenance/creative-chat-setup-failure-cleanup-20261006/manifest.json`. The live diagnostic packet remains unsealed while running.
