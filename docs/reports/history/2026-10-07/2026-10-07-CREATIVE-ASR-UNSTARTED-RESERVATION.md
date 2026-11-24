# Exact unstarted Speech reservation cleanup: C667

CL08's recoverable pre-dispatch subset is fixed. A retained ASR upload now snapshots the original registered busy reservation identity before its first OS process observation. If that observation fails but the durable receipt later confirms asr.not_dispatched, cleanup can recheck that original digest and release the exact same live reservation. It does not mark a worker ready on exception alone. The snapshot includes worker ID, PID, process-start token, port and submission. Full identity verification rechecks the snapshot after observing the OS.

A transient/inconclusive first observation now returns the original error, saves the known never-dispatched failure and cleans the worker/input without inference. Persistently unobservable, dead, replaced-process/start/port or replacement-registry cases keep the worker busy. A failed durable outcome note retains worker and staged input. Post-dispatch uncertainty still retains the existing fence; no timeout/HTTP500/response-loss settlement is added. No redispatch, model loading, cancellation, protocol/schema/grant/catalog changes or broader worker-ready path. Legacy caller compatibility is retained via the optional snapshot callback.

Final targeted tests:53 passed in10.47s, Ruff clean. Eight new cases exercise actual private route functions, the real temporary receipt store and exact registry fixtures. Saved exact old gateway/route methods fail both transient identity cases because the worker remains busy. Related dispatch/response-loss/parser/cancellation/cleanup/replay/legacy controls pass. All prior changed-file originals match ledger predecessors and unchanged lines retain exact bytes.

No live app, model/GPU, build/install/activation. Speech engine source changed, so subsequent source launch/component identity must use these final files. CL08 cases without any valid reservation snapshot remain conservative; CL01 positive terminal failure proof and CL02 older unknown capacity are still open. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-asr-unstarted-reservation-20261007/manifest.json.
