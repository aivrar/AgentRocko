# C502: native Comfy video import and qualification corrections

Comfy's native SaveVideo emits MP4/WebM references under `images` with an
`animated` hint. AR previously treated every `images` reference as a still image
and rejected the valid video response. The client now classifies only the two
supported video extensions in that collection as video. Safe paths, MIME type,
actual byte signatures, length limits and all authority checks remain unchanged.

The two new MP4/WebM regression cases fail before the fix and pass afterwards.
They exercise both bounded fetching and streaming, including image-header and
forged-signature rejection. The final API/runtime run has 88 passes and one
unrelated model-category analysis failure. That exact failure also occurs with
the saved pre-fix module; it is not caused by this change. No full suite rerun.
Predecessor hashes and unchanged line endings verify; the AST outside the one
descriptor method is identical. Catalogs, contracts and routing were not edited.

## What the live gate actually established

- Three exact Wan5B/VAE/UMT5 weights were downloaded and bound through the visible
  AR UI. The shared cache bindings do not make a second weight copy.
- Grok's first natural request made eight model calls/31 tools, compiled a valid
  11-node plan and then failed with provider cancellation; no effect ran.
- One natural continuation made six model calls/41 tools and timed out at 300.53s
  with no effects. The test capsule omitted both `orchestrators.read` and
  `history.read`. The existing history API retrieves the earlier compile result
  exactly without a model call. Do not credit that operator check as model recovery.
- The operator compiled and submitted Grok's unchanged plan through the visible
  UI. Native generation completed in 168.73s, but the old AR importer refused it.
  The original native clip is preserved at `original-generated-boat.mp4`, SHA-256
  a3b6c2568a639583a723a4d7581fe11ef7e3e5df47b37ceffe19a7e0a5f96d02.
  ffprobe observed H.264, 480x320, 17 frames, 16 fps, 1.0625s. This original is
  preserved evidence, not a successful autonomous Media delivery.

## Operator mistake and correction

An attempted maintenance collector was unnecessarily complex. Constructing a
second private-worker lifecycle authority against live test state demoted the
worker's readiness. Do not run `recover_generated_video.py`: it is a failed
one-time record, not a supported live-attach procedure. Earlier helper guards
also used a wrong document field and assumed an active H2 lease after the failed
import had already released it. None submitted another job or altered weights.

The original clip was preserved with the corrected bounded read client. Only
the exact private test worker was stopped; its stop receipt is clean. The source
app then stopped through its UI and exited zero. A source restart, with no build,
loads the fix and starts that instance normally at generation 3. An earlier
heartbeat lock error during the failed maintenance approach is operator setup
evidence, not evidence that this descriptor fix changed lifecycle code.

A fresh scoped Codex Sol chat now includes the two existing read capabilities.
Its single natural video request is underway. It supplies no node parameters,
runtime IDs or raw graph. This is the live import/delivery check after the source
fix, separately recorded next; it is not yet a pass. No Astra or paid endpoint.

Evidence: artifacts/maintenance/creative-comfy-wan5b-20261005/import-manifest.json.
