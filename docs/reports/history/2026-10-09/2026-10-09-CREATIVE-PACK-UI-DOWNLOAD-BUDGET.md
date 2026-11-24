# Model-pack UI acquisition budget: C849

AnyGPT's visible download failed after895seconds: the UI silently clamped the operator's1800seconds entry. The backend already supports longer acquisitions, but both browser and first-party transport capped requests at15minutes. Six completed small cache blobs remain; the unverified large partial was not retained. No installation or weighted AnyGPT call occurred.

Only component-pack download requests now support a1795-second effect budget plus five seconds for transport and H2 cleanup, fitting the existing1800-second resource lease. Pack UI default/max is1795. Native archives and all other actions retain their existing895/900-second bounds. The server independently checks exact POST path and parsed action before granting the longer budget; scopes, cookie/CSRF, body bounds, cancellation, replay, licenses and confirmations are unchanged. This is still finite synchronous acquisition, not a resumable partial downloader.

Verification:82 distinct Python cases pass across the original82-case run and final49-case bridge/owner run. The unchanged33 acquisition cases were not needlessly rerun.44 UI cases pass on final source. Tests cover1795/1800 boundaries, unrelated action/path/method refusal, CSRF refusal and actual transport cancellation. A pure resource-factory check confirms five seconds remain in the standard H2 lease. Ruff passes; all unchanged lines retain exact original bytes. Line-ending slips from the initial edit were corrected before the final relevant tests.

SourceC845 and the single visible Edge were normally shut down through UI748-750. No package build or activation. A fresh source restart and one UI retry will qualify actual long acquisition separately. Other R01-R26 work remains OPEN. Shadow's new memory/Qwen source findings are independently queued before weighted loads.

Evidence:artifacts/maintenance/creative-pack-ui-timeout-20261009/manifest.json.

