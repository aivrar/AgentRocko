# Video Maker Editor — exact API comparison

All 159 registered routes have an explicit AR operation or tracked disposition. Six dynamic bridge tool names are separately enumerated in `vme-route-review.json`. This source comparison does not certify installed UI behavior.

## Additional findings

- **D26-C23 — Random procedural composition:** donor mood/energy/brightness (0..1, default0.5), optional genre family and deterministic seed choose among the best three available recipes and return selection provenance. AR has explicit recipes but lacks this chooser. B08-05.
- **D26-C24 — Read-only audio measurement and thumbnail extraction:** donor audio/analyze measures EBU R128 and true peak; AR normalization targets do not report those measured values. Browser previews do not supply a time-selected JPEG artifact. B08-05 tracks exact useful controls rather than a duplicate media server.
- Optional SoundFonts are not all covered by the single default AR pack. Keep licensed acquisition and compatibility explicit under B09-01/B02-05.
- Existing gaps remain: hardware encoding, old-project migration/relink, uncommitted draft recovery, contextual TTS batches, cache/quota/native maintenance, cloud media generation and provider-driven production. No neural model download requirement was reopened.

## Routes

| Route | AR binding / disposition | Work |
|---|---|---|
| `GET /` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /api/ai/codex/install_status` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/codex/status` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/companions` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/credentials/session` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/defaults` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/grok/status` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/media/capabilities` | No equivalent hosted image/video provider facade — missing | B07-08 |
| `GET /api/ai/media/jobs` | No equivalent hosted image/video provider facade — missing | B07-08 |
| `GET /api/ai/media/jobs/{job_id}` | No equivalent hosted image/video provider facade — missing | B07-08 |
| `GET /api/ai/models` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/orchestrator/jobs` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `GET /api/ai/orchestrator/jobs/{job_id}` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `GET /api/ai/orchestrator/tool-jobs` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `GET /api/ai/orchestrator/tool-jobs/{job_id}` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `GET /api/ai/orchestrator/tools` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `GET /api/ai/orchestrator/tools/{tool_id}` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `GET /api/ai/production/capabilities` | vme.projects:production_preview/production_create; shared orchestration — partial | B03-06, B07-08 |
| `GET /api/ai/production/jobs` | vme.projects:production_preview/production_create; shared orchestration — partial | B03-06, B07-08 |
| `GET /api/ai/production/jobs/{job_id}` | vme.projects:production_preview/production_create; shared orchestration — partial | B03-06, B07-08 |
| `GET /api/ai/providers` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/runtime/status` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/ai/skills` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `GET /api/audio/install_status` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `GET /api/audio/setup_status` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `GET /api/audio/soundfonts` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `GET /api/audio/styles` | vme.audio:styles/capabilities/dry_run/generate/operation/recover — adapted |  |
| `GET /api/beats/analyze/jobs` | vme.beats:manual_preview/dry_run/analyze/operation/cancel/recover/events; vme.timeline:beat_markers — adapted_with_limits | B08-05 |
| `GET /api/beats/analyze/jobs/{job_id}` | vme.beats:manual_preview/dry_run/analyze/operation/cancel/recover/events; vme.timeline:beat_markers — adapted_with_limits | B08-05 |
| `GET /api/capabilities` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /api/diagnostics/resources` | AR host resources / operations logs — partial | B03-07, B07-01 |
| `GET /api/exports` | artifacts.content/read and Media library — adapted |  |
| `GET /api/exports/reveal` | artifacts.content/read and Media library — adapted |  |
| `GET /api/gpu/list` | AR host resources / operations logs — partial | B03-07, B07-01 |
| `GET /api/gpu/stats` | AR host resources / operations logs — partial | B03-07, B07-01 |
| `GET /api/live` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /api/media/refs` | artifacts.content/read and Media library — adapted |  |
| `GET /api/models` | components.read/manage — intentional_choice_and_qualification | B09-01 |
| `GET /api/models/download/status` | components.read/manage — intentional_choice_and_qualification | B09-01 |
| `GET /api/models/status` | components.read/manage — intentional_choice_and_qualification | B09-01 |
| `GET /api/openapi.json` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /api/project/catalog` | vme.projects:capabilities/list/load; vme.timeline:render_contract — adapted | B07-02 |
| `GET /api/project/current` | vme.projects:capabilities/list/load; vme.timeline:render_contract — adapted | B07-02 |
| `GET /api/project/files` | vme.projects:capabilities/list/load; vme.timeline:render_contract — adapted | B07-02 |
| `GET /api/project/schema` | vme.projects:capabilities/list/load; vme.timeline:render_contract — adapted | B07-02 |
| `GET /api/ready` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /api/render/jobs` | vme.render:status/events/cancel/recover — adapted |  |
| `GET /api/render/jobs/{job_id}` | vme.render:status/events/cancel/recover — adapted |  |
| `GET /api/routes` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /api/storage` | artifacts.manage retention preview/apply; owned scratch/resource cleanup — partial | B07-07 |
| `GET /api/system` | AR host resources / operations logs — partial | B03-07, B07-01 |
| `GET /api/tool/jobs` | vme.render, vme.timeline:render_contract, media.audio:peaks, artifacts — typed_replacement_with_analysis_gap | B08-05 |
| `GET /api/tts/config` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/defaults` | AR request fields plus project metadata; no equivalent editor TTS defaults scope — partial | B07-06 |
| `GET /api/tts/devices` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/jobs` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `GET /api/tts/jobs/{job_id}` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `GET /api/tts/jobs/{job_id}/diagnostics` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `GET /api/tts/jobs/{job_id}/result` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `GET /api/tts/models` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/models/{model}/capabilities` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/models/{model}/voices` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/providers` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/schema` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/schema/{model}` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/status` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /api/tts/voices` | tts.manage read actions; tts.synthesize schema/dry_run — adapted | B04-01, B04-02, B04-03, B04-04 |
| `GET /exports/{filename}` | artifacts.content/read and Media library — adapted |  |
| `GET /index.html` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /media/{ref}` | artifacts.content/read and Media library — adapted |  |
| `GET /src/{path}` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `GET /style.css` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `POST /api/ai/chat` | AR orchestrator conversations and structured tool routing — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/codex/install` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/codex/install/{job_id}/cancel` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/codex/login` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/codex/login/{job_id}/cancel` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/codex/logout` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/codex/rollback` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/companions/tq_server/probe` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/compatibility/probe` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/credentials/session` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/credentials/session/clear` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/defaults` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/grok/login` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/grok/login/{job_id}/cancel` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/media/generate` | No equivalent hosted image/video provider facade — missing | B07-08 |
| `POST /api/ai/media/jobs/{job_id}/cancel` | No equivalent hosted image/video provider facade — missing | B07-08 |
| `POST /api/ai/orchestrator/apply` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `POST /api/ai/orchestrator/jobs` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `POST /api/ai/orchestrator/jobs/{job_id}/cancel` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `POST /api/ai/orchestrator/plan` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `POST /api/ai/orchestrator/tool-jobs` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `POST /api/ai/orchestrator/tool-jobs/{job_id}/cancel` | orchestrators.manage and work operation/task/review authorities — shared_authority_replacement | B03-01, B09-03 |
| `POST /api/ai/production` | vme.projects:production_preview/production_create; shared orchestration — partial | B03-06, B07-08 |
| `POST /api/ai/production/jobs/{job_id}/cancel` | vme.projects:production_preview/production_create; shared orchestration — partial | B03-06, B07-08 |
| `POST /api/ai/production/jobs/{job_id}/resume` | vme.projects:production_preview/production_create; shared orchestration — partial | B03-06, B07-08 |
| `POST /api/ai/providers/test` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/routing/resolve` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/runtime/status` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/skills/pack` | AR connectors/provider inventory and runtime management — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/ai/structured` | AR orchestrator conversations and structured tool routing — shared_authority_with_routing_review | B03-01, B09-03 |
| `POST /api/audio/generate` | vme.audio:styles/capabilities/dry_run/generate/operation/recover — adapted |  |
| `POST /api/audio/generate_random` | No equivalent mood/energy/brightness random-recipe public mode — missing | B08-05 |
| `POST /api/audio/install` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `POST /api/audio/install/{job_id}/cancel` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `POST /api/audio/install_soundfont` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `POST /api/audio/rollback` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `POST /api/beats/analyze` | vme.beats:manual_preview/dry_run/analyze/operation/cancel/recover/events; vme.timeline:beat_markers — adapted_with_limits | B08-05 |
| `POST /api/beats/analyze/jobs/{job_id}/cancel` | vme.beats:manual_preview/dry_run/analyze/operation/cancel/recover/events; vme.timeline:beat_markers — adapted_with_limits | B08-05 |
| `POST /api/beats/analyze/jobs/{value}/cancel` | vme.beats:manual_preview/dry_run/analyze/operation/cancel/recover/events; vme.timeline:beat_markers — adapted_with_limits | B08-05 |
| `POST /api/beats/manual` | vme.beats:manual_preview/dry_run/analyze/operation/cancel/recover/events; vme.timeline:beat_markers — adapted_with_limits | B08-05 |
| `POST /api/drop/resolve` | vme.media_upload:begin/chunk/finish/abort; vme.timeline:ingest_media — adapted | B07-02 |
| `POST /api/log` | AR host resources / operations logs — partial | B03-07, B07-01 |
| `POST /api/media/audio-analysis` | No read-only EBU R128 measurement binding — missing | B08-05 |
| `POST /api/media/delete` | vme.timeline:preview/apply media removal; artifacts.manage retention — adapted_retention |  |
| `POST /api/media/register` | vme.media_upload:begin/chunk/finish/abort; vme.timeline:ingest_media — adapted | B07-02 |
| `POST /api/media/thumbnail` | Media/browser previews and artifact metadata — different_implementation | B08-05 |
| `POST /api/media/waveform` | media.audio:peaks — adapted |  |
| `POST /api/models/download` | components.read/manage — intentional_choice_and_qualification | B09-01 |
| `POST /api/models/download/{job_id}/cancel` | components.read/manage — intentional_choice_and_qualification | B09-01 |
| `POST /api/models/rollback` | components.read/manage — intentional_choice_and_qualification | B09-01 |
| `POST /api/project/beat_reactors/apply` | vme.timeline:preview/apply beat-source/reactor commands — adapted | B08-05 |
| `POST /api/project/clips/add` | vme.projects:create/replace; vme.timeline:preview/apply — adapted |  |
| `POST /api/project/current` | vme.projects:create/replace; vme.timeline:preview/apply — adapted |  |
| `POST /api/project/delete` | vme.projects:delete — partial | B01-06 |
| `POST /api/project/draft` | Durable AR revisions and in-session UI drafts; no donor draft API — partial | B07-03 |
| `POST /api/project/import` | Existing AR typed create/replace does not import donor path/ref projects — missing_adapter | B07-02 |
| `POST /api/project/load` | vme.projects:capabilities/list/load; vme.timeline:render_contract — adapted | B07-02 |
| `POST /api/project/patch` | vme.projects:create/replace; vme.timeline:preview/apply — adapted |  |
| `POST /api/project/relink` | Existing AR typed create/replace does not import donor path/ref projects — missing_adapter | B07-02 |
| `POST /api/project/render` | vme.timeline:render_preflight; vme.render:analyze/submit — partial | B07-01 |
| `POST /api/project/save` | vme.projects:create/replace; vme.timeline:preview/apply — adapted |  |
| `POST /api/project/subtitles/import` | vme.timeline:import_subtitles; vme.transcription — adapted |  |
| `POST /api/project/validate` | vme.projects:create/replace; vme.timeline:preview/apply — adapted |  |
| `POST /api/render` | vme.timeline:render_preflight; vme.render:analyze/submit — partial | B07-01 |
| `POST /api/render/jobs` | vme.timeline:render_preflight; vme.render:analyze/submit — partial | B07-01 |
| `POST /api/render/jobs/{job_id}/cancel` | vme.render:status/events/cancel/recover — adapted |  |
| `POST /api/render/jobs/{job_id}/retry` | vme.render:status/events/cancel/recover — adapted |  |
| `POST /api/shutdown` | AR host shutdown authority — shared_authority_replacement |  |
| `POST /api/startup/ui-ready` | AR served UI / capability and startup state — shared_authority_replacement |  |
| `POST /api/storage/cleanup/execute` | artifacts.manage retention preview/apply; owned scratch/resource cleanup — partial | B07-07 |
| `POST /api/storage/cleanup/plan` | artifacts.manage retention preview/apply; owned scratch/resource cleanup — partial | B07-07 |
| `POST /api/storage/webview/maintenance` | artifacts.manage retention preview/apply; owned scratch/resource cleanup — partial | B07-07 |
| `POST /api/tool/jobs/{value}/cancel` | vme.render, vme.timeline:render_contract, media.audio:peaks, artifacts — typed_replacement_with_analysis_gap | B08-05 |
| `POST /api/tool/{tool_name}` | vme.render, vme.timeline:render_contract, media.audio:peaks, artifacts — typed_replacement_with_analysis_gap | B08-05 |
| `POST /api/tts/assets/audit` | Artifact retention and owned Speech cleanup — policy_difference | B04-06, B07-07, B01-02 |
| `POST /api/tts/assets/cleanup` | Artifact retention and owned Speech cleanup — policy_difference | B04-06, B07-07, B01-02 |
| `POST /api/tts/cache/audit` | Artifact retention and owned Speech cleanup — policy_difference | B04-06, B07-07, B01-02 |
| `POST /api/tts/cache/cleanup` | Artifact retention and owned Speech cleanup — policy_difference | B04-06, B07-07, B01-02 |
| `POST /api/tts/defaults` | AR request fields plus project metadata; no equivalent editor TTS defaults scope — partial | B07-06 |
| `POST /api/tts/dryrun` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `POST /api/tts/generate` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `POST /api/tts/generate_sync` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `POST /api/tts/generate_timeline` | Speech generation and subtitle/artifact placement primitives exist separately — missing_composition | B07-06, B03-06 |
| `POST /api/tts/generate_timeline_batch` | Speech generation and subtitle/artifact placement primitives exist separately — missing_composition | B07-06, B03-06 |
| `POST /api/tts/install` | components.read/manage; vme.audio:capabilities — partial | B09-01, B02-05 |
| `POST /api/tts/jobs/{job_id}/cancel` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |
| `POST /api/tts/jobs/{job_id}/retry` | tts.synthesize:dry_run/submit/status/cancel/recover — adapted |  |

## Semantic notes

- **shell**: Standalone donor HTML/CSS/source serving, startup-ready handshake, route/OpenAPI listing and health are replaced by AR shared UI/typed capability contracts. This is not a requirement to expose the private donor server. Evidence: `src/agent_rocko/vme_application_services.py`, `src/agent_rocko/served_ui.py`.
- **shutdown**: AR closes owned runtime resources and the host; do not introduce a second editor server shutdown or kill unrelated processes. Existing shutdown findings remain in the reliability/delivery ledger. Evidence: `src/agent_rocko/control_application_services.py`.
- **diagnostics**: Shared resource observation and diagnostics replace duplicate distro system/GPU APIs. GPU visibility is not hardware-encoder execution. Donor client-log submission is not permission to inject unredacted user data into AR audit logs. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/log_application_services.py`.
- **media-content**: CAS identities, validated media metadata and bounded binary range transfer replace raw /media and /exports paths. Reveal-in-host-folder is a separate host boundary; exported content can be saved through AR transfer. Evidence: `src/agent_rocko/product_application_services.py`.
- **media-register**: AR copies verified bytes into immutable storage using declared size/hash and bounded upload sessions rather than registering arbitrary host paths. UI batching can call the existing per-file authority. Source path relinking of an old project is separate. Evidence: `src/agent_rocko/vme_application_services.py:2636-2677`, `src/agent_rocko/vme_media_upload.py`.
- **media-delete**: Donor unregister_ref removes its media registration. AR removes a project reference separately from reclaiming immutable bytes; active/project/run/pinned lineage must remain protected. Evidence: `src/agent_rocko/vme_application_services.py`, `src/agent_rocko/product_application_services.py`.
- **thumbnail**: Donor cached JPEG extraction at requested time/size is not a current typed AR endpoint. Existing native video/image preview is useful but does not supply an agent a thumbnail artifact; explicitly dispose that requirement with media analysis controls. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/ui/vme-live-player.js`.
- **waveform**: Bounded immutable audio artifact peaks replace donor ref/path waveform requests. Bucket count remains bounded; client waveform drawing is not an extra audio analysis authority. Evidence: `src/agent_rocko/media_audio_application_services.py`.
- **loudness**: Donor audio_loudness_analysis measures integrated loudness and true peak. AR offers target-loudness normalization, but its capability matrix explicitly defers two-pass measurement. An output target is not a measured input value. Evidence: `src/agent_rocko/finished_media_contracts.py:673-717`, `src/agent_rocko/media_audio_application_services.py`.
- **project-read**: Versioned project selectors and source schema replace donor current-project global and file listing. AR schema uses artifact IDs, so donor path/ref projects cannot be accepted unchanged. Evidence: `src/agent_rocko/vme_application_services.py:2691-2720`, `src/agent_rocko/vme_application_services.py:2929-2938`.
- **project-write**: AR requires project selector, exact revision/change token, command identity and idempotency. It retains typed inverse/event history; donor free JSON patch/save/overwrite parameters are not accepted verbatim. Evidence: `src/agent_rocko/vme_application_services.py:2721-2825`, `src/agent_rocko/vme_application_services.py:3260-3305`.
- **draft**: Donor write/read/clear accepts draft_id, active_name/find_latest and through_generation; these are distinct from committed project history. Crash recovery for uncommitted drafts needs explicit disposition and must not overwrite newer revisions. Evidence: `src/agent_rocko/vme_application_services.py`, `src/agent_rocko/ui/vme-creator-workspaces.js`.
- **import-relink**: Donor imports a saved file and relinks by ref/path/basename, validates sources, then optionally persists. AR needs explicit migration, acquisition and unambiguous identity mapping; copying donor arbitrary-path guessing would weaken portability and ownership. Evidence: `src/agent_rocko/vme_application_services.py`, `src/agent_rocko/vme_media_upload.py`.
- **project-delete**: Expected revision and confirmation protect concurrent projects. Current AR delete requires a valid readable project, leaving malformed projects without in-app removal; A4/B01-06 remains. Evidence: `src/agent_rocko/vme_application_services.py:2784-2798`.
- **subtitles**: Typed cues/SRT text/SRT artifact yield text clips with exact project revision. Whisper-to-subtitle flow is separate from TTS generation. Raw external subtitle paths are replaced by artifact ingress. Evidence: `src/agent_rocko/vme_application_services.py:2967-3094`, `src/agent_rocko/vme_application_services.py:3456-3582`.
- **render**: Owned immutable project snapshot/assets and deterministic FFmpeg plan replace direct raw timeline execution. CPU encoding exists; donor NVENC/QSV/AMF/VAAPI selection, device index and CPU fallback are not ported. Neural RIFE/upscaling was declined; ordinary GPU encoding was not. Evidence: `src/agent_rocko/vme_application_services.py`, `src/agent_rocko/vme_ffmpeg_compiler.py`, `src/agent_rocko/vme_render_runtime.py`.
- **render-state**: Durable owned operation status and cancellation replace donor in-memory job objects. Recover first checks the same identity/output; an intentional re-render needs a new operation rather than blind retry after an unknown result. Evidence: `src/agent_rocko/vme_render_runtime.py`, `src/agent_rocko/vme_application_services.py`.
- **beats**: Analysis yields verified immutable beat-map/receipt artifacts; timeline mapping checks source identities. Donor audio_track/mix use the first eligible clip, half does not interpolate, smoothing/randomness are normalized but unused. Do not invent missing DSP from those labels. Evidence: `src/agent_rocko/vme_beat_analysis.py`, `src/agent_rocko/vme_beat_markers.py`, `src/agent_rocko/vme_beat_artifacts.py`.
- **beat-reactors**: Exact project revision and typed beat source/reactor patches replace donor mutable project effect expansion. Existing analysis and attached-map identities are retained; advanced control comparison remains separate. Evidence: `src/agent_rocko/vme_application_services.py`, `src/vme_core/manual_beat_reactors.py`.
- **audio-generate**: Explicit style_id,duration_s,key,tempo,seed,finish drive the donated procedural recipes through bounded CPU resources and durable artifacts. AR default seed is0; donor omitted seed chooses time. Arbitrary output name/path is not authoritative. Evidence: `src/agent_rocko/vme_audio_generation.py:200-277`, `src/agent_rocko/vme_audio_generation.py:1131-1192`.
- **audio-random**: Donor generate_random filters available recipes by optional family, scores three 0..1 dials, samples top3 with a seed and returns chosen style/match/recipe provenance. AR explicit style generation lacks this chooser, despite having the recipes. Evidence: `src/agent_rocko/vme_audio_generation.py:200-277`, `src/agent_rocko/ui/creative-workspaces.js:4716`.
- **audio-assets**: AR has a qualified FluidSynth executable and a default General MIDI SoundFont pack. Donor optional licensed SoundFont catalog/manual-source acquisition is not automatically covered by that single pack; retain explicit availability/compatibility and license decisions. Evidence: `src/agent_rocko/component_application_services.py`, `config/product/optional-components.json:1912`.
- **optional-models**: Donor optional AI upscaler/RIFE downloader, job cancel and rollback are not a mandate to download declined models. User accepted CPU frame smoothing and high-quality resize. Other useful optional assets remain managed component qualification, with exact receipt/recovery rather than a parallel updater. Evidence: `src/agent_rocko/component_application_services.py`, `src/agent_rocko/finished_media_contracts.py`.
- **tts-read**: AR full Speech service/catalog replaces the editor-specific TTS gateway bridge and providers/config wrappers. Exact model defaults, fields, voices and runtime gaps are in the completed full-TTS comparison. No second TTS authority is required. Evidence: `src/agent_rocko/tts_application_services.py`, `src/agent_rocko/tts_static_planning.py`.
- **tts-defaults**: Donor global defaults and project overrides resolve together for timeline generation. Direct AR per-request controls do not persist or apply those editor-scoped settings. Evidence: `src/agent_rocko/tts_application_services.py`, `src/agent_rocko/vme_application_services.py`.
- **tts-generate**: Durable operation and artifact import replace sync/async editor bridge wrappers. Retry unknown work by exact status/recovery, not resubmitting synthesis. Full TTS comparison covers bounds and managed references. Evidence: `src/agent_rocko/tts_application_services.py`.
- **tts-timeline**: Donor selected text clips/track/all batch has settings resolution, scoped audio/caption replacement, per-item completion/retry/cancel and project revision checks. AR production_create explicitly performs no provider calls, so paste-artifact placement does not close this flow. Evidence: `src/agent_rocko/vme_application_services.py:2691-2713`, `src/agent_rocko/vme_tts_sidecars.py`.
- **tts-cleanup**: Donor project/cache/reference audits and cleanup have a different filesystem graph. Adapt useful diagnostics without deleting referenced or active AR jobs/artifacts. Shared retention alone does not cover editor caches. Evidence: `src/agent_rocko/tts_application_services.py`, `src/agent_rocko/product_application_services.py`.
- **storage**: Donor storage snapshot, category quotas, plan IDs, active path leases and scheduled WebView safe-cache/reset are broader than Media artifact retention. Add needed owned editor cache/quota/native maintenance controls with identity rechecks; protect active/project/run references. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/artifact_archive.py`.
- **provider**: Codex/Grok installation/update/login/logout and session credentials use AR portable connector/runtime authority. Do not port a duplicate editor CLI installer or credential store. Donor per-surface defaults, structured output, role/skill packing and provider-test behavior still need exact TQ routing/control disposition. Evidence: `src/agent_rocko/connector_application_services.py`, `src/agent_rocko/orchestrator_application_services.py`.
- **ai-chat**: Shared conversations/grants/archive replace isolated editor chat. Donor request/response wrappers and structured-output helper are not automatically identical to native/CLI routes; preserve model-specific qualification and exact provider controls in TQ comparison. Evidence: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/harness_application_services.py`.
- **ai-orchestrator**: Donor plan/apply/job/tool-job contracts are replaced by AR main/sub-orchestrators, governed tasks/reviewers and typed vme actions. Effects remain preview/revision-bound. Research modes and unqualified model roles are not certified by this mapping. Evidence: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/harness_application_services.py`, `src/agent_rocko/vme_application_services.py`.
- **ai-media**: Donor provider image/video generation capabilities/job polling/cancel are not satisfied merely by local Comfy/Omni creation. Keep credentials, explicit provider costs, cancellable job/result import and resource ownership under shared AR authorities. Evidence: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/vme_application_services.py`.
- **ai-production**: AR production builder assembles supplied artifact IDs, explicitly provider_calls=false. Donor production can plan/generate through providers and resume/cancel jobs. A provider-driven resumable brief-to-finished-project flow remains unported. Evidence: `src/agent_rocko/vme_application_services.py:2691-2783`, `src/agent_rocko/vme_production.py`.
- **tools**: Donor video/probe, video/thumbnail, audio/waveform, audio/analyze, video/render and video/transitions dispatch through typed AR authorities where present. Arbitrary tool_name/path dispatch is not copied. Thumbnail artifact and read-only loudness measurement remain explicit gaps. Evidence: `src/agent_rocko/vme_application_services.py`, `src/agent_rocko/product_application_services.py`, `src/agent_rocko/finished_media_contracts.py`, `src/agent_rocko/media_audio_application_services.py`.

No product source, app state, model, build or activation changes.
