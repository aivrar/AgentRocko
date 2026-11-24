# Create controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/create/studio

File: `src/agent_rocko/ui/app.js`

### `renderCreateStudio` · line 5300

**Headings**

- Make something new.

## #/create/speech

File: `src/agent_rocko/ui/creative-workspaces.js`

### `createSpeechRenderer` · line 881

**Buttons**

- Generate speech
- Refresh voice choices
- Engine capabilities
- Check status
- Open operation
- Import voices
- Refresh
- Select all
- Clear selection
- Review deletion
- Stop remaining
- Inspect
- Import audio artifact
- Transcribe
- Play
- Stop
- Rename voice
- Delete voice
- Apply filters
- Details
- Manifest
- Verification
- Output info
- Import chunk
- Import job archive
- Recover job
- Delete job
- Previous 50
- Next 50
- Import ZIP to Media
- Delete compatibility project
- Refresh status
- Review action
- Connect for status
- Cancel operation
- Edit chunk
- Rerun chunk
- Generate SRT
- Start transcription
- Open audio
- Load a model

**Fields**

- Speech engine
- Text *
- Reference voice consent
- Audio from Media
- Audio files
- Consent basis
- Consent confirmation
- New voice name
- Delete confirmation
- Engine filter
- Status
- Since
- Until
- Chunk index
- Model
- Action
- Device
- Worker count
- Weight precision
- Wait for load
- Load timeout (s)
- Unload confirmation
- Whisper size
- Task
- Language
- Word timestamps
- Operation ID
- Replacement text
- Words per line
- Source guided
- Input audio artifact

**Headings**

- Latest speech operation
- Import voices
- Speech models
- Speech operation
- Caption generation controls
- Transcribe audio
- Transcript ready
- Audio ready in Media

**Options**

- Choose a style cue
- All statuses

**Client calls**

- makeIdentity
- readSynthesisStatus
- notify
- readModelVoices
- dryRun
- submit
- readModelCapabilities
- readVoices
- importVoice
- deleteVoice
- readVoice
- importVoiceAudio
- transcribeVoice
- renameVoice
- readJobs
- readJob
- readJobManifest
- readJobVerification
- readJobOutputInfo
- importChunkAudio
- importJobArchive
- recoverJob
- deleteJob
- readProject
- importProjectArchive
- deleteProject
- readDevices
- readModelStatus
- readWorkers
- planModelLifecycle
- applyModelLifecycle
- connectGateway
- readSynthesisVerification
- importSynthesisArtifact
- cancelSynthesis
- editChunk
- rerunChunk
- generateSrt
- transcribeArtifact
- navigate
- panel

## #/create/visual

File: `src/agent_rocko/ui/creative-workspaces.js`

### `createOmniRenderer` · line 2629

**Buttons**

- Refresh assets
- Review registration
- Register asset
- Runtime status
- Review load
- Load runtime
- Unload runtime
- Refresh worker status
- Load worker
- Unload worker
- Stop worker
- Abort exact invocation
- Refresh attached LoRAs
- Attach installed LoRA
- Detach exact LoRA
- Check worker start
- Start worker
- Open worker controls
- View status
- Open audio
- Refresh status
- Recover
- Cancel
- Retry saved request

**Fields**

- Asset type
- Downloaded snapshot files
- GPU selection
- GPU index
- GPU UUID
- Unload confirmation
- Worker confirmation
- LM backend
- Invocation ID
- Installed LoRA name
- Multiplier
- Adapter safetensors
- Attach confirmation
- Attached LoRA
- Detach confirmation
- Instance ID
- Variant
- Private port
- Precision
- Placement mode
- Primary device
- Eligible GPU identities
- GPU headroom (MiB)
- CPU placement/offload
- CPU memory budget (MiB)
- Auto placement policy
- Remote model code
- Startup LoRA
- Engine
- Operation
- Worker
- CLAP scoring worker *
- Streaming response
- Timeout seconds

**Headings**

- Custom models and adapters
- Engine runtime and worker lifecycle
- Expert load options
- Expert load request JSON
- Expert placement JSON
- Omni generation runtime is unavailable.
- Engine details
- Streaming and request timeout
- Technical details
- Check details
- Result details

**Options**

- No worker running

**Accessible names**

- Expert load request JSON
- CLAP scoring worker

**Client calls**

- makeIdentity
- schema
- generate
- operation
- assets
- registerAsset
- notify
- removeAsset
- miniMaxRuntimeStatus
- loadMiniMax
- unloadMiniMax
- workerStatus
- loadWorker
- unloadWorker
- stopWorker
- abortWorker
- workerLoras
- attachWorkerLora
- detachWorkerLora
- analyzeWorkerStart
- startWorker
- panel
- dryRun
- navigate
- recover
- cancel

## #/create/audio engines

File: `src/agent_rocko/ui/creative-workspaces.js`

### `createOmniRenderer` · line 2629

**Buttons**

- Refresh assets
- Review registration
- Register asset
- Runtime status
- Review load
- Load runtime
- Unload runtime
- Refresh worker status
- Load worker
- Unload worker
- Stop worker
- Abort exact invocation
- Refresh attached LoRAs
- Attach installed LoRA
- Detach exact LoRA
- Check worker start
- Start worker
- Open worker controls
- View status
- Open audio
- Refresh status
- Recover
- Cancel
- Retry saved request

**Fields**

- Asset type
- Downloaded snapshot files
- GPU selection
- GPU index
- GPU UUID
- Unload confirmation
- Worker confirmation
- LM backend
- Invocation ID
- Installed LoRA name
- Multiplier
- Adapter safetensors
- Attach confirmation
- Attached LoRA
- Detach confirmation
- Instance ID
- Variant
- Private port
- Precision
- Placement mode
- Primary device
- Eligible GPU identities
- GPU headroom (MiB)
- CPU placement/offload
- CPU memory budget (MiB)
- Auto placement policy
- Remote model code
- Startup LoRA
- Engine
- Operation
- Worker
- CLAP scoring worker *
- Streaming response
- Timeout seconds

**Headings**

- Custom models and adapters
- Engine runtime and worker lifecycle
- Expert load options
- Expert load request JSON
- Expert placement JSON
- Omni generation runtime is unavailable.
- Engine details
- Streaming and request timeout
- Technical details
- Check details
- Result details

**Options**

- No worker running

**Accessible names**

- Expert load request JSON
- CLAP scoring worker

**Client calls**

- makeIdentity
- schema
- generate
- operation
- assets
- registerAsset
- notify
- removeAsset
- miniMaxRuntimeStatus
- loadMiniMax
- unloadMiniMax
- workerStatus
- loadWorker
- unloadWorker
- stopWorker
- abortWorker
- workerLoras
- attachWorkerLora
- detachWorkerLora
- analyzeWorkerStart
- startWorker
- panel
- dryRun
- navigate
- recover
- cancel


### `createAudioSuiteRenderer` · line 5487

**Accessible names**

- Music and audio tools

**Client calls**

- panel

## #/create/audio composer

File: `src/agent_rocko/ui/vme-creator-workspaces.js`

### `createAudioComposerRenderer` · line 349

**Buttons**

- New seed
- Check composition
- Generate audio
- Open audio
- Recover

**Fields**

- Choose music
- Style
- Duration (seconds)
- Musical key
- Tempo (BPM)
- Seed
- Mix preset
- Family

**Headings**

- Mix finishing

**Options**

- Pick a style
- Match a mood
- All families

**Accessible names**

- Choose music
- Recipe family

**Client calls**

- panel
- previewAudio
- makeIdentity
- audioAction
- notify
- navigate
- audioCapabilities
- audioStyles

## #/create/audio beats

File: `src/agent_rocko/ui/vme-creator-workspaces.js`

### `createBeatRenderer` · line 558

**Buttons**

- Open analysis
- Check analysis
- Analyze beats

**Fields**

- Analysis ID
- Audio source
- Frequency focus
- Sensitivity
- Beat spacing (s)
- Maximum beats
- Duration limit (s)

**Headings**

- Open saved analysis

**Client calls**

- panel
- beatAction
- previewBeats
- makeIdentity
- notify
- beatEvents
- beatCapabilities

## #/create/audio transcription

File: `src/agent_rocko/ui/vme-creator-workspaces.js`

### `createTranscriptionRenderer` · line 707

**Fields**

- Input media artifact
- Whisper size
- Task
- Language hint
- Project
- Expected change token
- Project name
- Expected revision
- Subtitle track
- Start offset (seconds)
- Existing subtitles
- Text style JSON

**Options**

- Transcribe
- Translate
- Current project
- Named project
- Keep existing clips
- Replace existing clips

**Client calls**

- transcriptionAction
- makeIdentity
- notify
- panel

## #/create/text

File: `src/agent_rocko/ui/creative-workspaces.js`

### `createOmniRenderer` · line 2629

**Buttons**

- Refresh assets
- Review registration
- Register asset
- Runtime status
- Review load
- Load runtime
- Unload runtime
- Refresh worker status
- Load worker
- Unload worker
- Stop worker
- Abort exact invocation
- Refresh attached LoRAs
- Attach installed LoRA
- Detach exact LoRA
- Check worker start
- Start worker
- Open worker controls
- View status
- Open audio
- Refresh status
- Recover
- Cancel
- Retry saved request

**Fields**

- Asset type
- Downloaded snapshot files
- GPU selection
- GPU index
- GPU UUID
- Unload confirmation
- Worker confirmation
- LM backend
- Invocation ID
- Installed LoRA name
- Multiplier
- Adapter safetensors
- Attach confirmation
- Attached LoRA
- Detach confirmation
- Instance ID
- Variant
- Private port
- Precision
- Placement mode
- Primary device
- Eligible GPU identities
- GPU headroom (MiB)
- CPU placement/offload
- CPU memory budget (MiB)
- Auto placement policy
- Remote model code
- Startup LoRA
- Engine
- Operation
- Worker
- CLAP scoring worker *
- Streaming response
- Timeout seconds

**Headings**

- Custom models and adapters
- Engine runtime and worker lifecycle
- Expert load options
- Expert load request JSON
- Expert placement JSON
- Omni generation runtime is unavailable.
- Engine details
- Streaming and request timeout
- Technical details
- Check details
- Result details

**Options**

- No worker running

**Accessible names**

- Expert load request JSON
- CLAP scoring worker

**Client calls**

- makeIdentity
- schema
- generate
- operation
- assets
- registerAsset
- notify
- removeAsset
- miniMaxRuntimeStatus
- loadMiniMax
- unloadMiniMax
- workerStatus
- loadWorker
- unloadWorker
- stopWorker
- abortWorker
- workerLoras
- attachWorkerLora
- detachWorkerLora
- analyzeWorkerStart
- startWorker
- panel
- dryRun
- navigate
- recover
- cancel

## #/create/finish

File: `src/agent_rocko/ui/finish-workspace.js`

### `createFinishWorkspaceRenderer` · line 1233

**Buttons**

- Try again

**Headings**

- Audio Edit & Finish

**Client calls**

- audioCapabilities
- finishCapabilities


### `createFinishEditor` · line 1012

**Buttons**

- Refresh status
- Read events
- Recover
- Cancel

**Fields**

- Blank keeps the source/default.
- Mode
- Primary artifact ID *
- Secondary audio artifact ID *
- Pixel format
- Replacement duration policy

**Headings**

- Output
- Execution limits
- Loudness report
- Operation details

**Client calls**

- run
- analyzeFinish
- makeIdentity
- submitFinish
- notify
- readFinishStatus
- readFinishEvents
- recoverFinish
- cancelFinish


### `createAudioEditor` · line 503

**Buttons**

- Load waveform
- Add effect
- Clear
- ↑
- ↓
- Remove
- Render new artifact
- Refresh operation
- Recover

**Fields**

- Source artifact ID *
- Output format

**Headings**

- Add an effect

**Client calls**

- run
- readAudioPeaks
- dryRunAudio
- makeIdentity
- renderAudio
- notify
- readAudioOperation
- recoverAudio


### `createCompositionEditor` · line 974

**Buttons**

- Remove
- Add segment

**Fields**

- Title


### `createTypedTransforms` · line 768

**Buttons**

- Add EQ band
- Remove band

**Fields**

- Fit


### `createExpertTransforms` · line 940

**Headings**

- Expert JSON fallback

## #/create/workflows

File: `src/agent_rocko/ui/creative-workspaces.js`

### `createWorkflowsRenderer` · line 4043

**Buttons**

- Save workflow
- History
- Delete workflow
- Add GPU
- Remove GPU
- Show startup options
- Supervisor status
- Check start
- Start Comfy
- Stop selected
- Stop all Comfy
- Refresh
- Search
- Load more
- Unload models
- Refresh inputs
- Analyze graph
- Run workflow
- Check requirements
- Compile plan
- Browse templates
- Inspect template
- Next templates
- Use API graph
- Export native template
- Review model source
- Refresh model files
- Check model file
- Add to Comfy
- Remove binding
- Inspect instance
- Find nodes
- Find models
- Materialize selected workflow
- Browse runs
- Check queue
- Next page
- Read events
- Cancel

**Fields**

- Workflow ID
- Name
- Description
- Tags
- Delete confirmation
- Instance ID *
- Private port *
- CPU memory budget (MB) *
- VRAM mode *
- Precision *
- Preview method *
- VRAM budget (MB) *
- Launch configuration JSON
- Stop-all confirmation
- Search workflows
- Comfy instance
- Workflow JSON
- Symbolic plan
- Downloaded file
- Model category
- Workflow model name
- Node query
- Node result detail
- Model folder
- Model query
- Catalog bindings JSON

**Headings**

- Save & manage
- Comfy runtime
- Launch settings
- Memory, precision and execution
- Managed settings
- Expert exact launch JSON fallback
- Saved workflows
- Visual workflow graph
- Media inputs & masks
- Symbolic workflow compiler
- Installed templates
- Model files
- Node, model, and workflow binding discovery
- Matching nodes
- Saved runs

**Options**

- Automatic
- Choose a downloaded file

**Accessible names**

- Search installed templates
- Installed template
- Template model page

**Client calls**

- makeIdentity
- catalogGet
- catalogSearch
- catalogSave
- catalogEvents
- catalogDelete
- startOptions
- supervisorStatus
- planStart
- start
- stop
- stopAll
- panel
- catalogList
- freeMemory
- notify
- analyze
- placement
- submit
- requirements
- compile
- templateList
- templateGet
- modelAssets
- bindModel
- unbindModel
- discover
- nodeSearch
- modelSearch
- catalogMaterialize
- history
- cancelBatch
- queueState
- clearPending
- forgetHistory
- navigate
- status
- events
- cancel
- wait
- instances
