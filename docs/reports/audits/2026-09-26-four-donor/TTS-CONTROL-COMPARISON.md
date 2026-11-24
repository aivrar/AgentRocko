# Full TTS Server — exact control comparison

Source review only. Closing these audit tasks does not implement the residuals or qualify installed controls.

The 94-route map, 48 public fields, 19 matching model-default dictionaries and 27 audio effect fields remain the detailed API/parameter evidence. This pass finishes their manual UI binding and workflow dispositions.

<a id="setup"></a>
## setup

| Control/workflow | Disposition and exact difference | Work |
|---|---|---|
| HF token save/status | **adapted** — Shared Models > Hugging Face access saves, checks and clears credentials. AR shows configured/not configured rather than echoing a masked token; secret input is cleared after saving. Source: `E:/tts_server/server/static/tab-setup.js:14-61` → `src/agent_rocko/ui/model-workspaces.js:1511-1610`. |  |
| Install / Remove / Refresh / progress / package-versus-weight state | **adapted_with_qualification** — Models component offer review/acquire/install/verify/enable/release and exact receipts replace donor pip/subprocess installs and toast/log progress. Timeout 1..895 s, licenses and reviewed storage are visible. Source wiring does not prove every library or model installed successfully. Source: `E:/tts_server/server/static/tab-setup.js:63-174` → `src/agent_rocko/ui/app.js:3208-3535`. | B09-01 |
| Install All | **missing_convenience** — Current UI plans one selected offer. No equivalent sequential install-all UI was found. Preserve explicit model/library selection, license and storage review if adding a batch action; do not silently download every model. Source: `E:/tts_server/server/static/tab-setup.js:159-173` → `src/agent_rocko/ui/app.js:4143`. | B02-05 |
| Standalone model directory and automatic first-use downloads | **owned_storage_replacement** — AR managed pack identities and component storage replace a freely selected donor model folder and implicit downloads during inference. Per-model qualification stays separate. Source: `E:/tts_server/server/static/tab-setup.js:69-110` → `src/agent_rocko/ui/app.js:3378-3455`. | B09-01 |

<a id="server-runtime"></a>
## server-runtime

| Control/workflow | Disposition and exact difference | Work |
|---|---|---|
| Model / Device / Spawn | **adapted** — AR model load selects automatic/CPU/reported device, then review/apply. Scale sets 0..16 workers; load wait and 1..900 s timeout are additional bounded controls. Source: `E:/tts_server/server/static/tab-server.js:21-49,133-178` → `src/agent_rocko/ui/creative-workspaces.js:1731-1803`. |  |
| Precision Auto / fp16 / bf16 / fp32 | **missing** — No Speech precision request/control; Omni precision is a different runtime. Source: `E:/tts_server/server/static/tab-server.js:34-40` → `src/agent_rocko/ui/creative-workspaces.js:1694-1710,1731-1898`. | B04-01 |
| Worker table / status / VRAM / Kill / Kill All | **partial** — AR Devices and workers displays read-only structured detail; model-wide unload exists. Individual worker kill/restart/unload and an all-model batch stop are not equivalent to model-wide unload. Source: `E:/tts_server/server/static/tab-server.js:55-203` → `src/agent_rocko/ui/creative-workspaces.js:1756-1762,1836-1839,1894-1896`. | B04-02 |
| Whisper loaded-size registry / size load / size unload | **partial** — The donor Server tab itself excludes Whisper from Spawn; size management is donor API behavior. AR per-transcription size selection and general Whisper model load do not expose exact loaded-size management. Source: `E:/tts_server/server/tts_api_server.py:whisper_info/load_whisper/unload_whisper` → `src/agent_rocko/ui/creative-workspaces.js:1901-1933`. | B04-03 |

<a id="voices"></a>
## voices

| Control/workflow | Disposition and exact difference | Work |
|---|---|---|
| Multiple audio upload / checkboxes / select-all / clear / bulk delete | **partial** — AR single CAS import plus consent, rename and confirmation-protected single deletion are present. Batch selection/upload/delete are missing. Source: `E:/tts_server/server/static/tab-voices.js:22-250` → `src/agent_rocko/ui/creative-workspaces.js:1298-1440`. | B04-05 |
| Name / format / size / transcript / Inspect | **adapted** — AR structured voice metadata and Inspect retain these facts. A prettier table is not a missing data field. The donor tab does not have an inline transcript editor. Source: `E:/tts_server/server/static/tab-voices.js` → `src/agent_rocko/ui/creative-workspaces.js:1298-1440`. |  |
| Play / Stop / Transcribe | **partial** — Transcribe and Import audio to Media exist. Direct audition on a voice card is missing; playback after importing into Media is an extra step. Source: `E:/tts_server/server/static/tab-voices.js` → `src/agent_rocko/ui/creative-workspaces.js:1298-1440`. | B04-05 |

<a id="speech-composer"></a>
## speech-composer

| Control/workflow | Disposition and exact difference | Work |
|---|---|---|
| Worker / model / voice routing | **partial** — AR chooses engine plus built-in/saved/manual voice and routes through owned admission. Donor exact worker_id targeting has no public control. Source: `E:/tts_server/server/static/tab-testing.js:141-151,649-739` → `src/agent_rocko/ui/creative-workspaces.js:954-1054`. | B04-02 |
| Text / file reference / saved reference / transcript / speakers 1..4 | **adapted** — CAS references and consent replace multipart paths. Ordered 1..4 reference_artifact_ids for VibeVoice are validated in tts_static_planning.py:972-1016; textarea is less guided than four selectors but does not remove the parameter. Source: `E:/tts_server/server/static/tab-testing.js:154-198,655-681,732-762` → `src/agent_rocko/ui/creative-workspaces.js:954-1054,1120-1142`. |  |
| Model-native parameters / defaults / profile / postprocessing / verification | **partial** — 48 public fields and all 19 model default dictionaries are already recorded in parameter-detail-review.json. Every accepted field is rendered, with numeric step any (integer 1), booleans, enum selects or reference textarea. Twelve public/private bounds remain incorrect. Donor narrower UI sliders are convenience ranges, not automatic API requirements. Source: `E:/tts_server/server/static/tab-testing.js:252-333,577-612,684-730` → `src/agent_rocko/ui/creative-workspaces.js:636-676,1083-1117`. | B04-04 |
| XTTS language / Higgs and Parler descriptions | **partial** — Donor config supplies 17 labeled XTTS language choices and engine-specific description labels. AR language is free text default en; descriptions remain text fields. Preserve allowed backend languages while adding discoverable choices. Source: `E:/tts_server/server/tts_api_server.py:4464-4471` → `src/agent_rocko/ui/creative-workspaces.js:636-676`. | B04-04 |
| Inline style cues / VoxCPM2 voice design | **confirmed_behavior_gap** — AR inserts every cue at the cursor. Donor VoxCPM2 replaces an existing leading parenthesized design and prepends the new one because the design must lead the text. Inserting mid-sentence or stacking designs is not equivalent. Source: `E:/tts_server/server/static/tab-testing.js:34-75,215-242` → `src/agent_rocko/ui/creative-workspaces.js:1056-1077`. | B04-04 |
| Generate / status / history / play / download | **adapted** — AR dry run, durable operation, cancel/recover, imported output and Media playback/export replace tab-local blob response history. Donor transient history is not a second authoritative archive requirement. Source: `E:/tts_server/server/static/tab-testing.js:643-900` → `src/agent_rocko/ui/creative-workspaces.js:1144-1295,1935-2175`. |  |

<a id="audio-editor"></a>
## audio-editor

| Control/workflow | Disposition and exact difference | Work |
|---|---|---|
| Job search / expand finals-chunks-edits / recover / cancel / delete | **adapted** — AR Speech filters/paging and job details/manifest/verification/import-chunk/import-archive/recover/delete expose jobs. Operations owns cancel; Media owns final and edited artifacts. Shared Media-to-Finish selection replaces the embedded donor library tree. Source: `E:/tts_server/server/static/tab-jobs.js:295-498` → `src/agent_rocko/ui/creative-workspaces.js:1459-1691,1935-2175`. |  |
| Open source / waveform / range / play-pause-stop / seek / zoom | **adapted** — AR uses CAS selection, bounded peaks, transport and range selection. No mutable source path or donor-specific URL is required. Source: `E:/tts_server/server/static/tab-jobs.js:190-242,602-900` → `src/agent_rocko/ui/finish-workspace.js:189-485,493-540`. |  |
| 15 effects / 27 fields / five range edits / render format | **adapted_parameters** — audio-control-review.json records all 27 fields: all defaults match; AR ranges equal or broader. AR also has pad. WAV/FLAC/OGG/MP3 are selected from capabilities; unavailable codecs are disabled. Source: `E:/tts_server/server/static/tab-jobs.js:12-104,252-270` → `src/agent_rocko/ui/media-process-client.js:62`. |  |
| Effect order / remove / clear / edit / bypass | **partial** — AR up/down, remove and clear retain order editing; queued parameter controls and reversible bypass are missing. Immutable rendering and dry-run invalidation already exist. Source: `E:/tts_server/server/static/tab-jobs.js:1154-1240` → `src/agent_rocko/ui/finish-workspace.js:542-662`. | B08-04 |
| Download / delete edit / repeated edit versions | **owned_storage_replacement** — Each AR edit yields an immutable artifact with lineage; Media export and retention replace job-folder download/deletion. Do not copy donor unlink behavior onto referenced artifacts. Source: `E:/tts_server/server/static/tab-jobs.js:476-485` → `src/agent_rocko/ui/finish-workspace.js:647-684`. |  |

<a id="logs"></a>
## logs

| Control/workflow | Disposition and exact difference | Work |
|---|---|---|
| Info / success / error / warning filters / auto-scroll / Clear | **partial** — AR Operations has event-type filtering, refresh, clear-view and structured redacted records, fixed query limit 50. Donor gateway log SSE and per-level toggles are not exposed as equivalent engine diagnostics. Donor Clear only clears local display; do not delete persisted logs. There is no export button in this donor tab. Source: `E:/tts_server/server/static/tab-log.js:5-95` → `src/agent_rocko/ui/app.js:1770-1975`. | B04-02, B01-04 |

## New concrete findings

- **D26-C15:** VoxCPM2 design helper does not preserve the donor leading-design semantics; B04-04 tracks the correction.
- **D26-C16:** No manual sequential Install All equivalent. B02-05 tracks an explicit selected-batch implementation or reasoned disposition; this is not permission to download all models.
- No new runtime test, app change, build, activation or download was performed. Exact parameter records and source fingerprints are in `tts-control-review.json`.
