# C625: older completed-stage cleanup reconciles without repeating work

The shadow auditor's conditional AR-C620-04 is fixed in source. The existing four-row old-occurrence cursor also checks cleanup_required entries. It reconstructs their canonical source/notice/request/document identity and requires an already durable model completion before using the existing terminal-only resource reconciliation. It starts no thread/model, reserves no new turn/effect and does not renew authority. Uncertain started work is never retried from a cleanup label. Current production, root, output and grants remain unchanged.

If the original notification resources are still uncleared, the unchanged state/reason returns its existing row. Repeated scans therefore cannot add a revision every five seconds. Once those exact resources are clear, the older occurrence becomes delivered exactly once, even after the current completed occurrence has already delivered. A replaced production root is refused. The actual C620/C624 firefly run had no cleanup leak; this fixes a reproduced conditional recovery boundary.

The new regression fails on C624 source: the older completed cleanup row remains stranded after release. All18 distinct selected cleanup/resume/current-source/terminal/fence cases pass on the changed source. After removing an unused test import flagged by Ruff, only the3 new cases were repeated on final test bytes; all pass, and Ruff is clean. The other15 successful unchanged cases were not repeated. Original red and lint logs are retained. No model, build, download, app launch or installed-state operation in tests. Every unchanged source line retains its bytes.

C624's automatic final return and visible saved-video display remain independently sealed. This source fix is not another live-render or media-quality pass. Next continue actual quality and candidate-reuse boundaries without rerendering the same product or inferring learning from transport completion. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-terminal-cleanup-recovery-20261006/manifest.json.
