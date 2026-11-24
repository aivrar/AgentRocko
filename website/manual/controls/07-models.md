# Models controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/models/connect

File: `src/agent_rocko/ui/first-connection.js`

### `createFirstConnectionRenderer` · line 26

**Buttons**

- Save API key
- Find available models
- Check connection
- Save and use for chat
- Refresh saved status
- Open chat
- Advanced connections and CLI settings

**Fields**

- Connection path
- Connection to use
- Connection type
- Provider name
- API base URL
- API Windows Python path
- Cloudflare account ID
- Account usage
- Model ID
- Context size
- API key choice
- New API key
- Advertised model

**Headings**

- Connect your first model

**Client calls**

- invoke

## #/models/library

File: `src/agent_rocko/ui/model-workspaces.js`

### `createLibraryRenderer` · line 1853

**Buttons**

- Retry
- Save token
- Remove token
- Review required file
- Review link
- Browse exact files
- Browse revision
- Filter files
- Review download
- Cancel
- Use in Load & Place
- Use as projector

**Fields**

- HF token
- Search
- Model format
- Sort
- Revision (optional)
- File name

**Headings**

- Hugging Face access
- Hugging Face
- Model required by a workflow
- Download from a link
- Library status
- Your models

**Accessible names**

- Live Hugging Face search results
- Callable model identifiers

**Client calls**

- hubCredentialSave
- hubCredentialClear
- hubCredentialStatus
- hubSearch
- hubInfo
- hubModelCard
- hubUrlReview
- hubDownloadReview
- hubDownloadStart
- hubDownloadCancel
- hubDownloads
- hubInventory
- catalog
- presets

## #/models/install

File: `src/agent_rocko/ui/app.js`

### `renderModelsInstall` · line 4224

**Client calls**

- packAcquisitionProgress
- setupList
- setupAction
- startSetup
- packInstallationStatus
- firstRun
- capabilities
- plan
- reviewPack
- reviewNative
- uploadPackFile
- installPack
- request
- recoverPacks
- verifyPack
- setPackEnabled
- reviewNativeRelease
- releasePack
- releaseNative


### `renderModelsInstallSnapshot` · line 3876

**Headings**

- Add engines and libraries
- Find a package
- Available packages
- Background package setup

**Accessible names**

- Lean installation contract
- Optional packages


### `renderComponentManagement` · line 3258

**Headings**

- Removal details
- Use local files
- Review details
- View last exact receipt

**Accessible names**

- Package file


### `renderComponentOfferDetail` · line 3681

**Headings**

- Package details and requirements
- License, hardware & cost
- Dependencies and disk use

**Accessible names**

- Selected capability estimates

## #/models/load

File: `src/agent_rocko/ui/model-workspaces.js`

### `createLoadRenderer` · line 4023

**Buttons**

- Show saved setups
- Apply setup
- Delete saved setup
- Save current setup
- Use tested Strata model recipe
- Use tested Qwen draft identities

**Fields**

- Saved setup
- Setup name
- Engine preset
- Instance ID
- Served model ID
- Private worker port
- Concurrent capacity
- Repository ID
- Exact commit revision
- Repository filename
- Verified file SHA-256
- GGUF artifact identity
- Second shard filename
- Second shard SHA-256
- Projector source
- Projector artifact identity
- CPU millicores
- RAM MiB
- Process slots
- Disk read MiB/s
- Disk write MiB/s
- Network receive MiB/s
- Network send MiB/s
- Stable GPU reservations (one GPU-ID=MiB per line)
- Thinking
- Reasoning token budget
- Engine reply ceiling
- Model load deadline (seconds)
- GPU free reserve MiB
- Prefill tokens (0 = auto)
- MTP speculation tokens
- Strata reasoning effort
- Chunk size
- Prefill chunk
- Host KV MiB
- GPU memory utilization (basis points)
- Dtype
- Quantization
- KV cache dtype
- Chunked prefill size
- SGLang watchdog seconds
- Shared token pool limit
- GPU utilization basis points
- Tool parser
- Reasoning parser
- Media processor options
- Draft repository ID
- Draft exact commit revision
- DFlash tokens
- Remote-code review SHA-256
- Value cache
- Threads
- Batch size
- Physical batch size
- Flash Attention
- GPU layers
- GPU offload
- GPU split mode
- Main GPU
- Exact KV tail (tokens)
- Speculative decoding
- GPU expert cache slots per layer
- VBR codec
- VBR entry tier
- VBR memory (MiB)
- VBR quality floor
- VBR reclaim threshold
- VBR prefix reuse threshold
- Reasoning mode
- Reasoning budget
- Native reasoning effort
- Tensor split

**Headings**

- Saved load setups
- Vision projector
- Eligible orchestration roles
- Resource request & placement
- GPU placement
- GPU IDs and manual reservations
- Resolve exact runtime, model, and effects before load
- Memory and concurrency planning
- Confirmed effect sequence
- Review before loading
- Model identity, role, capacity, and resources
- Qualification blockers

**Client calls**

- saveLoadPreset
- deleteLoadPreset
- loadPresets
- presets
- status
- loadPlan
- load

## #/models/lmstudio

File: `src/agent_rocko/ui/lm-studio-workspace.js`

### `createLMStudioRenderer` · line 78

**Buttons**

- Load model
- Refresh
- Find models
- Check recovery
- Release reservation
- Unload
- Recover this instance

**Fields**

- Automatic unload
- Unload after idle (seconds)
- Downloaded model
- Use these settings and resource reservations
- How was the load stopped?
- I confirmed that this remote load stopped

**Headings**

- LM Studio
- Resource reservations
- Advanced load settings
- Load a model
- Active models
- Original failure
- Release after remote stop

**Accessible names**

- Model load progress

**Client calls**

- invoke

## #/models/loaded

File: `src/agent_rocko/ui/model-workspaces.js`

### `createLoadedRenderer` · line 4928

**Buttons**

- Manage in LM Studio

**Headings**

- Local model pool
- Select one owned instance
- Select a route

**Accessible names**

- LM Studio models in the pool

**Client calls**

- routes
- routeStatus
- release

## #/models/routes

File: `src/agent_rocko/ui/app.js`

### `renderModelsRoutes` · line 5278


### `renderModelsRoutesSnapshot` · line 5103

**Headings**

- Two orchestration roles, without secret material

**Accessible names**

- Canonical model routes

## #/models/connections

File: `src/agent_rocko/ui/endpoint-settings.js`

### `createEndpointSettingsRenderer` · line 3

**Buttons**

- Refresh
- Save connection
- Remove saved connection
- Save key
- Remove key
- Save harness settings
- Reload saved harness settings
- Add provider limit

**Fields**

- route_ref
- provider_id
- endpoint
- windows_python
- model
- privacy
- credential_ref
- usage_policy
- context_tokens
- capacity
- timeout_seconds

**Headings**

- API connections
- API keys
- Harness startup
- Shared provider limits
- LM Studio

**Accessible names**

- Saved connection
- Key to manage
- Provider to limit

**Client calls**

- invoke

## #/models/capacity

File: `src/agent_rocko/ui/model-workspaces.js`

### `createCapacityRenderer` · line 2868

**Buttons**

- Open Load & Place

**Fields**

- Team specification
- Team name
- Admission class
- Existing adoption ID
- Seats
- Existing model route
- I reviewed this exact team plan
- Release this owned logical team

**Headings**

- Place model routes into orchestrator roles
- Blockers
- Role capsules
- Admission truth, not a utilization guess

**Accessible names**

- Inference team role bindings
- Configured route capacity

**Client calls**

- status
- teamCatalog
- teamStatus
- teamPlan
- teamApply
- teamRelease

## #/models/engines

File: `src/agent_rocko/ui/model-workspaces.js`

### `createEnginesRenderer` · line 3569

**Buttons**

- Open Install

**Fields**

- Search

**Headings**

- Definitions, installation, loading, and routes remain separate
- Search all optional runtime families
- Review before acquiring anything

**Client calls**

- presets
- firstRun

## #/models/playground

File: `src/agent_rocko/ui/model-workspaces.js`

### `createPlaygroundRenderer` · line 5289

**Buttons**

- Review exact request

**Fields**

- Callable model ID
- System instruction
- Prompt
- Session identity
- Maximum output tokens
- Temperature
- Top-P
- Top-K
- Min-P
- Messages JSON
- Tools JSON

**Headings**

- Review locally, then invoke explicitly
- Exact route and model input
- Local sampling
- Advanced transcript & tools
- Inspect the exact request before inference
- Requested tool calls (not executed)

**Client calls**

- catalog
- infer
