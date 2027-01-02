import {loadingState,errorState} from "./ui-states.js";
import {createPageGuide} from "./page-guides.js";
import {configureAgentPicker, rememberAgentVisit,readAgentVisits,agentPickerRows} from "./agent-picker.js";
import { iconMarkup, applyRockoBrand, decorateAvatar, homeWorkspace, mediaTypeIcon, artifactTitle, artifactTypeLabel, artifactProducerLabel, renderCleanupCandidates } from "./ui-presentation.js";
import { createMediaThumbnails } from "./media-thumbnails.js";
import {createServerAccessPanel} from "./server-access-panel.js";
import {createAppsPanel, APP_ID_PATTERN} from "./apps-panel.js";
import {createEcosystemPacksPanel} from "./ecosystem-packs-panel.js";
import {createModelSwitchDialog} from "./model-switch-dialog.js";
import {createNewAgentDialog} from "./new-agent-dialog.js";
import {createConversationRoutingPreflight} from "./conversation-routing-preflight.js";
import {createChatTokenVault} from "./chat-token-vault.js";
import {revealSelectedTab, observeSelectedTabVisibility} from "./secondary-tab-visibility.js";
import {readProducingOperationInputs, OPERATION_INPUT_PAGE_SIZE} from "./media-operation-inputs.js";
import { createSetupChatBridge } from "./setup-chat-bridge.js";
import {createRuntimeUpdateClient, createRuntimeUpdateMonitor} from "./runtime-update-client.js";
import {createExecutionGrantPanel} from "./execution-grant-panel.js";
import {createWorkspaceTaskPermissions} from "./workspace-task-permissions.js";
import {createHostedMediaPanel} from "./hosted-media-panel.js";
import {createMediaSourceFields, installImageNavigation} from "./media-library-controls.js";
import {createHostStoragePanel, createSpeechCachePanel, createArtifactBudgetPanel} from "./host-storage-panel.js";
import {STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords} from "./storage-panel.js";
import {accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest} from "./connector-accounts.js";
import { FirstPartyApplicationClient, UI_OUTDATED_SEND_ERROR } from "./application-client.js";
import { debugReportButton, formatDebugError, rememberBrowserIncident } from "./debug-report.js";
import { connectionNoticeState } from "./connection-notice.js";
import { renderChatMarkdown } from "./chat-markdown.js";
import { renderChatArtifactActions } from "./chat-artifact-actions.js";
import { activityHistory, conversationWaitState, conversationModelMetadata, conversationSelectedModel, createSavedActivityPanel, createSavedToolCounter, replyModelParts, requestFailureExplanation, requestFailureTitle, savedWorkLines } from "./saved-chat-activity.js";
import { ApiClient } from "./api-client.js";
import { CanvasClient } from "./canvas-client.js";
import { mountChatCanvas } from "./chat-canvas.js";
import {
  DASHBOARD_LEVELS,
  VISIBILITY_CHOICES,
  COMPOSER_BAR_CHOICES,
  CANVAS_LAYOUT_CHOICES,
  DEFAULT_DASHBOARD_PREFS,
  normalizeDashboardPrefs,
  dashboardPreferencesFromSnapshot,
  resolveDashboardLayout,
  dashboardLevelBadgeLabel,
  applyDashboardLayoutToDocument
} from "./dashboard-layout.js";
import {
  CONSENSUS_MODES,
  CONSENSUS_WIDTHS,
  CONSENSUS_POOL_SCOPES,
  CONSENSUS_TIE_BREAKERS,
  CONSENSUS_RETENTION_CHOICES,
  CONSENSUS_MESSAGE_OVERRIDES,
  DEFAULT_CONSENSUS_PREFS,
  normalizeConsensusPrefs,
  consensusSettingsFromSnapshot,
  consensusRequestOverride,
  createConsensusReceiptNode
} from "./consensus-controls.js";
import { chatStartersFromSettings, createChatStarterRow, renderChatStarterSettings } from "./chat-starters.js";
import { renderChatCliAuthCard } from "./chat-cli-auth-card.js";
import { ComfyClient } from "./comfy-client.js";
import { ComponentsClient } from "./components-client.js";
import { nativeInstallTimeoutLimit, nativeInstallDefaultTimeout } from "./native-install-limits.js";
import { PackAcquisitionController } from "./pack-acquisition.js";
import {
  ARTIFACT_CLIENT_LIMITS,
  ArtifactClient,
  artifactBareMediaType,
  artifactMediaFamily,
  describeSkippedMediaItems,
  MEDIA_CLEANED_WORDS,
  watchCleanedMedia
} from "./artifact-client.js";
import {
  CONVERSATION_CLIENT_LIMITS,
  ConversationClient,
  approvalSubject,
  expiredApprovalLine,
  permissionLevelLines,
  personOnlySettingLines,
  personOnlySettingValues,
  restartCutTurn,
  waitingApprovalLine
} from "./conversation-client.js";
import { OrchestratorClient, startNewChat } from "./orchestrator-client.js";
import { GovernanceClient } from "./governance-client.js";
import {
  MEDIA_AUDIO_EFFECTS,
  MEDIA_PROCESS_CLIENT_LIMITS,
  MediaProcessClient
} from "./media-process-client.js";
import { commitMediaSearchQuery, clearMediaPageFilters, previewMediaCurationBatch } from "./media-library-view-model.js";
import { OmniClient } from "./omni-client.js";
import { OperationsClient } from "./operations-client.js";
import { ProductStateClient } from "./product-state-client.js";
import {
  SettingsClient,
  preferencesFromSettingsSnapshot
} from "./settings-client.js";
import { TTS_CLIENT_LIMITS, TTSClient } from "./tts-client.js";
import { VME_CLIENT_LIMITS, VMEClient } from "./vme-client.js";
import {
  buildCapsuleHierarchy,
  capsuleDirectorySignature,
  isActiveOperationState,
  operationSectionSignature,
  WORK_VIEW_LIMITS
} from "./work-view-model.js";
import { WorkspaceRegistry } from "./workspace-registry.js";

"use strict";

const NAVIGATION = [
  {
    label: "Start",
    items: [
      {
        id: "welcome",
        short: "HI",
        label: "Welcome",
        eyebrow: "GETTING STARTED",
        description: "Get connected and start your first task.",
        tabs: [
          {
            id: "start",
            label: "Start Here",
            title: "Get started",
            description: "Connect a CLI, a hosted AI service or a local model. Once Rocko can answer, ask it to help set up the rest of the app. Optional installations show their requirements first.",
            includes: ["Understand the product", "Choose optional capabilities", "Configure a provider or local model", "Meet Rocko"]
          }
        ]
      },
      {
        id: "home",
        short: "AR",
        label: "Home",
        eyebrow: "START",
        description: "Start a chat or jump back into your work.",
        tabs: [
          {
            id: "overview",
            label: "Overview",
            title: "Your workspace",
            description: "Continue in Chat, find running jobs in Work, or open saved creations in Media. System status explains connections and resource availability.",
            includes: ["Current product state", "High-value attention", "Fast workspace entry"]
          }
        ]
      },
      {
        id: "chat",
        short: "CH",
        label: "Chat",
        eyebrow: "YOUR AGENT",
        description: "Talk with your agent and follow its work.",
        tabs: [
          { id: "conversation", label: "Chat", title: "Talk to an agent", description: "Choose Rocko or another agent, then send a request. Choose the execution mode for the control you want. You can steer or stop running work; changing pages keeps the work running.", includes: ["Orchestrator switcher", "Retained conversation stream", "Typed result and approval state"] },
          { id: "canvas", label: "Canvas", title: "Organize and try your work", description: "Select an item to preview it or edit its details. Fit content brings saved items into view. Open an app preview to use its buttons and keyboard shortcuts.", includes: ["Artifact and media nodes", "Preview, source, and revisions", "Stable artifact identity"] },
          { id: "process", label: "Process", title: "Plans and running work", description: "Create a plan or inspect this agent’s jobs. Review a request before running it. Secondary details can load separately while the plan remains editable.", includes: ["Activity and operation stream", "Route, limits, and resource state", "Proven lifecycle controls"] },
          { id: "team", label: "Team", title: "Who is doing the work", description: "See this agent’s team, direct reports and inbox messages. Open a member to view its own conversation and settings.", includes: ["Team and ownership tree", "Mailboxes and assignments", "Review and verification state"] },
          { id: "context", label: "Context", title: "What the agent can remember", description: "Inspect current context, summaries and access. Search saved conversations to retrieve older work; a large archive does not all fit in the model’s active context at once.", includes: ["Context pressure and sources", "History search and recall", "Memory scope and provenance"] },
          { id: "artifacts", label: "Files & results", title: "Files and results", description: "Open files linked to this agent’s Canvas or inbox. Media also lists outputs that have not been linked to this agent.", includes: ["Artifact list and revisions", "Lineage and project links", "Open in Media, Create, or Projects"] },
          { id: "evidence", label: "Checks", title: "Checks and activity", description: "Inspect saved checks, decisions and logs behind a result. Technical details help trace a problem without treating an unverified result as complete.", includes: ["Receipts and checkpoints", "Review and verification", "Trace and correlated logs"] },
          { id: "manage", label: "Manage", title: "Agent settings", description: "Change this agent’s model connection, status or permissions. Detailed IDs and access records are available under Agent details. Running work keeps its current model until its next supported switch point.", includes: ["Resources and tools", "Sharing and permissions", "Recovery and lifecycle"] }
        ]
      },
      {
        id: "work",
        short: "WK",
        label: "Work",
        eyebrow: "JOBS AND AGENTS",
        description: "Follow jobs, manage agents and schedule work.",
        tabs: [
          { id: "active", label: "Active", title: "Running and recent jobs", description: "Open a job to see progress, failures and outputs. You can cancel jobs you own. Refresh reads status; it does not restart a job.", includes: ["Bounded operation page", "Exact lifecycle and job detail", "Owner-checked cancellation"] },
          { id: "orchestrators", label: "Agents", title: "Find an agent", description: "Browse team leaders and their relationships. Opening an agent changes whose work you are viewing; it does not start model work.", includes: ["Bounded ownership tree", "Capsule state and isolation", "Project and capability counts"] },
          { id: "workers", label: "Workers & reviews", title: "Workers and reviews", description: "See worker assignments and independent checks. Open a record to inspect its result and status.", includes: ["Execution ownership", "Review decisions", "Evidence and receipts"] },
          { id: "schedules", label: "Schedules", title: "Schedule work", description: "See saved schedules, their next run and assigned agents. Review changes to a schedule before applying them.", includes: ["Schedule definitions", "Next dispatch", "Goal and owner graph"] },
          { id: "inbox", label: "Inbox", title: "Agent messages", description: "Read the selected agent’s inbox. Use older-message controls to page back. Messages belong to each agent, rather than one shared inbox.", includes: ["Newest selected-capsule page", "Older-message cursor", "Typed payload and artifact references"] },
          { id: "history", label: "History", title: "Find older work", description: "Search saved work you have permission to read, then open a match to recall its contents. An empty search does not mean the history was deleted.", includes: ["Cross-orchestrator search", "Exact evidence recall", "Stream, sequence, and receipt proof"] },
          { id: "role_packs", label: "Role Packs", title: "Distill skills and share role packs", description: "Turn saved agent work into reusable skills, track role readiness, export sanitized packs, or install community roles and skill packs from GitHub.", includes: ["Session-to-skills distiller", "Seasoning and milestone updates", "GitHub and zip role packs"] }
        ]
      }
    ]
  },
  {
    label: "Create",
    items: [
      {
        id: "create",
        short: "CR",
        label: "Create",
        eyebrow: "CREATOR STUDIO",
        description: "Speech, text, image, video, music, audio, and advanced workflows by outcome.",
        tabs: [
          { id: "studio", label: "Studio", title: "Choose what to create", description: "Start with speech, an image or video, music, or editing. Each tool shows the engine and model it needs. You can ask Rocko to do the same work from Chat.", includes: ["Recommended starting workflows", "Recent outputs", "Capability-aware choices"] },
          { id: "speech", label: "Speech", title: "Make or transcribe speech", description: "Choose an engine and voice, enter text, then review the request. Jobs and results remain available while you work elsewhere. Additional controls depend on the engine.", includes: ["Text and voice", "Long form and chunks", "Transcription and captions"] },
          { id: "visual", label: "Image & Video", title: "Make images and video", description: "Choose an engine and its supported action. Check model placement and available GPU memory before loading. Reference inputs and settings depend on the selected engine.", includes: ["Image workflows", "Video workflows", "Reference and comparison"] },
          { id: "audio", label: "Music & Audio", title: "Make music and sounds", description: "Choose an engine or recipe, set its inputs and review the request. Open the finished result in Media or add it to a project.", includes: ["Music generation", "Sound effects", "Engine-specific advanced controls"] },
          { id: "text", label: "Specialist Text", title: "Use a specialist text model", description: "Choose an available text engine, manage its worker and send a text request. This workspace does not accept image, audio or video inputs.", includes: ["Text-chat requests", "Worker and model controls", "Operation status"] },
          { id: "finish", label: "Audio Edit & Finish", title: "Edit and finish audio", description: "Open saved audio, select a range and review the processing settings. Saving creates a new output and preserves the original.", includes: ["Waveform and selected audio", "Effect and finishing chains", "Render, verify, and save as artifact"] },
          { id: "workflows", label: "Workflows", title: "Build a Comfy workflow", description: "Choose a Comfy instance and workflow, fill in its inputs, then validate before running. Advanced controls expose node settings, required models and extension management.", includes: ["Workflow DAG", "Validation and requirements", "Queue, history, and outputs"] }
        ]
      },
      {
        id: "media",
        short: "MD",
        label: "Media",
        eyebrow: "ARTIFACTS",
        description: "One library and player for media created anywhere in Rocko.",
        tabs: [
          { id: "library", label: "Library", title: "Your saved media and files", description: "Search or filter saved outputs, import media, and open an item to inspect or play it. File IDs remain available in technical details.", includes: ["Grid and compact list", "Search, filters, and collections", "Stable artifact identity"] },
          { id: "player", label: "Player", title: "Play and inspect a file", description: "Choose saved media to play it and inspect its sources. Use editing or project links when you want to create a new version.", includes: ["Range-aware playback", "Waveform and captions", "Technical and generation metadata"] },
          { id: "lineage", label: "Sources", title: "Where a file came from", description: "Inspect source files, producing jobs and related outputs. This view explains the saved links; it does not regenerate the media.", includes: ["Parent artifacts", "Producer and operation provenance", "Exact manifest evidence"] }
        ]
      },
      {
        id: "projects",
        short: "PJ",
        label: "Projects",
        eyebrow: "CREATE",
        description: "Create projects, edit video, and review exports.",
        tabs: [
          { id: "all", label: "All Projects", title: "Your projects", description: "Open an existing project or create one, then add media and edit its timeline. Saved renders and source files remain distinct.", includes: ["Project list", "Recent revisions", "Save and recovery status"] },
          { id: "video", label: "Video Editor", title: "Edit a video", description: "Add media to tracks, move the playhead and review a render. Focus editor gives the timeline more space. Live preview is an editing view; the saved render is the exported result.", includes: ["Media bin and preview", "Tracks, clips, transitions, and markers", "Render queue and revisions"] },
          { id: "deliverables", label: "Deliverables", title: "Finished project outputs", description: "Open saved renders and project media. Reports contain technical confirmation; playable media opens in Media.", includes: ["Output versions", "Technical verification", "Export and delivery records"] }
        ]
      },
      {
        id: "apps",
        short: "AP",
        label: "Apps",
        eyebrow: "EXTENSIONS",
        description: "Install, launch, wrap, and share self-contained Rocko Apps.",
        tabs: [
          { id: "installed", label: "Installed", title: "Installed Rocko Apps", description: "Launch self-contained apps inside Canvas or co-drive them with Rocko and sub-orchestrators.", includes: ["Sandboxed Canvas host", "Isolated per-app SQLite", "1-click clean removal"] },
          { id: "discover", label: "Discover", title: "Discover & Wrap GitHub Apps", description: "Search topic:agent-rocko-app repositories, paste a GitHub URL for pre-flight review, or wrap an external repo in an isolated overlay.", includes: ["GitHub topic search", "Pre-flight permission preview", "External repo wrapper"] },
          { id: "publish", label: "Publish", title: "Publish to GitHub", description: "Share an installed Rocko App on GitHub with secret scanning, topic agent-rocko-app, and clean commit attribution.", includes: ["Distributable files only", "Automatic secret scan", "Clean commit attribution"] }
        ]
      }
    ]
  },
  {
    label: "System",
    items: [
      {
        id: "models",
        short: "AI",
        label: "Models",
        eyebrow: "MODELS & ENGINES",
        description: "Find models, manage downloads, and choose how they run.",
        tabs: [
          { id: "connect", label: "Connect AI", title: "Connect your first AI", description: "Choose a CLI login, hosted API or local model. Save and test the connection, then use it for Rocko or another role. Existing connections can be managed without repeating first-time setup.", includes: ["First connection", "Primary chat model", "Guided next steps"] },
          { id: "library", label: "Library", title: "Find a model", description: "Search model repositories or review a direct download link. Choose compatible files and inspect size and requirements before confirming a download. Downloading does not load the model.", includes: ["Model catalog", "Installed and available state", "Capability and license filters"] },
          { id: "install", label: "Install", title: "Install optional tools", description: "Choose an engine or capability pack, inspect its requirements and confirm installation. Models and large downloads remain separate where shown.", includes: ["Install and update review", "Shared-blob acquisition", "Cancellation, receipts, and recovery"] },
          { id: "load", label: "Load local", title: "Load a local model", description: "Choose an engine, model, GPUs, context and parallel requests. Review the resource estimate before loading. An estimate can refuse an unsafe setup without starting a model.", includes: ["Device and placement preflight", "Replicas or qualified sharding", "Warm reuse and unload policy"] },
          { id: "loaded", label: "Loaded", title: "Manage loaded models", description: "Inspect running model connections and release resources when work has finished. A release review checks ownership and active work first.", includes: ["Instance lifecycle", "Warm state and ownership", "Unload, reload, and cleanup"] },
          { id: "lmstudio", label: "LM Studio", title: "Connect to LM Studio", description: "Connect to its running server, list models and review load settings. Agent Rocko shows the options supported by the installed SDK and server. Other apps may also be using those models.", includes: ["Downloaded models", "SDK load settings", "Owned instances and unload"] },
          { id: "routes", label: "Routes", title: "Worker and reviewer connections", description: "See which models handle worker and review requests, along with privacy and connection type. Other services have separate API settings.", includes: ["Endpoint and placement table", "Fallback chain", "Policy and eligibility reasons"] },
          { id: "connections", label: "Saved connections", title: "Saved AI connections", description: "Add or edit hosted services, CLIs and backup choices. Refresh provider information to check models and usage limits; a provider may not expose its balance.", includes: ["Saved API routes", "Context and request limits", "Startup configuration precedence"] },
          { id: "capacity", label: "Capacity", title: "Resources and model teams", description: "Inspect available resources and existing model connections. Assign existing connections to a team or reopen a saved team; this does not install or load models.", includes: ["Resource and context headroom", "Admission forecast", "Placement what-if preview"] },
          { id: "engines", label: "Engines", title: "Inference engines", description: "Inspect optional engines, installed versions and supported model formats. Review updates before preparing or selecting a replacement runtime.", includes: ["Engine readiness", "Optional component state", "Version and qualification evidence"] },
          { id: "playground", label: "Playground", title: "Try a model directly", description: "Select a model connection and write a prompt. Review the request before sending it. Advanced settings let you test messages and tools without creating a Chat conversation.", includes: ["Exact model and route", "Request and response inspector", "No implicit memory or agent identity"] }
        ]
      },
      {
        id: "operations",
        short: "OP",
        label: "Operations",
        eyebrow: "OPERATIONS CENTER",
        description: "Check system health, compare results and investigate problems.",
        tabs: [
          { id: "overview", label: "Overview", title: "System overview", description: "Check health, active work and recent problems. Open a focused status page for details or recovery actions.", includes: ["Service and operation state", "Attention queue", "Freshness and collector health"] },
          { id: "observe", label: "Health", title: "Health and resources", description: "Check CPU, memory, GPUs, queues and model connections. This view reads status and does not load or test models.", includes: ["Private workers and optional components", "Model connections", "Broker leases and host counters"] },
          { id: "evaluate", label: "Compare", title: "Compare results", description: "Inspect recorded evaluations and checks. A successful small test does not by itself prove a full production workflow.", includes: ["Runs and suites", "Candidate comparison", "Regressions and promotion readiness"] },
          { id: "training", label: "Training", title: "Training jobs", description: "Inspect available training tools and jobs. Review resource needs before starting work; availability depends on the installed capabilities.", includes: ["Datasets and recipes", "Runs and checkpoints", "Evaluation, export, and lineage"] },
          { id: "respond", label: "Incidents", title: "Investigate a problem", description: "Open incidents and diagnostic records to see what failed and what recovery is available. Check job status before repeating an action with an unknown result.", includes: ["Incident picture", "Correlated evidence", "Authorized recovery boundaries"] },
          { id: "govern", label: "Rules & approvals", title: "Rules, access and app updates", description: "Review permissions and controlled changes. Advanced update actions prepare and check a separate candidate before it can replace the running app.", includes: ["Tools and approvals", "Changes and drift", "Data, retention, and audit"] },
          { id: "investigate", label: "Investigate", title: "Logs and failures", description: "Review what happened across the app: every failure with its reason, counted by kind, code, event type and component, and every log row with search filters. Reading here changes nothing.", includes: ["Failures counted for a time span", "Every log row, page by page", "App and guardian logs"] }
        ]
      },
      {
        id: "api",
        short: "AP",
        label: "API",
        eyebrow: "REMOTE ACCESS",
        description: "Connect other apps to Agent Rocko and explore its API.",
        tabs: [
          { id: "server", label: "Server", title: "Let another app use Agent Rocko", description: "Review server access, credentials and exposed model connections. Remote clients use the shared gateway with the permissions you give them.", includes: ["Ingress health", "Runtime identity", "Private worker summary"] },
          { id: "routes", label: "Routes", title: "Find an API", description: "Search installed APIs and inspect their required permissions, request fields and supported actions. API identifiers are kept verbatim for integration work.", includes: ["Capability routes", "Schemas and examples", "Compatibility aliases"] },
          { id: "clients", label: "Clients", title: "Connect another client", description: "Find connection information and examples for apps using Agent Rocko. Copy the address and credentials appropriate to that client’s access.", includes: ["Client identity and scope", "Activity and limits", "Explicit authorization boundaries"] },
          { id: "documentation", label: "Documentation", title: "API documentation", description: "Explore generated schemas and request examples. These are technical definitions used by both the UI and remote clients.", includes: ["OpenAPI reference", "Client examples", "Error and event contracts"] }
        ]
      },
      {
        id: "settings",
        short: "ST",
        label: "Settings",
        eyebrow: "CONFIGURATION",
        description: "Set up your preferences, connections, creative tools and system.",
        tabs: [
          { id: "general", label: "General", title: "General preferences", description: "Adjust personal preferences and saved defaults. Settings indicate when a change applies and whether a restart is needed.", includes: ["Welcome and startup behavior", "Notifications", "Default workspace choices"] },
          { id: "appearance", label: "Appearance", title: "Make the app comfortable", description: "Choose a theme, density, text size and motion preference. Compact density saves space; larger text improves readability.", includes: ["Semantic themes", "Comfortable or compact density", "Full or reduced motion"] },
          { id: "intelligence", label: "Intelligence", title: "AI preferences", description: "Review model and agent defaults, reasoning options and related settings. Options depend on the selected provider or engine.", includes: ["Agents and orchestration", "Models, providers, and accounts", "Memory, permissions, and quality"] },
          { id: "creation", label: "Creation", title: "Creative defaults", description: "Review speech, image, video and audio preferences. Engine-specific controls remain in their creative workspaces.", includes: ["Speech and transcription defaults", "Image, video, music, and audio defaults", "Video Editor defaults"] },
          { id: "system", label: "System", title: "System and updates", description: "Inspect runtime health, storage, source updates and restart controls. Preparing a runtime update can take time; activation waits for the required conditions.", includes: ["Components and updates", "Storage and retention", "API, remote access, diagnostics, and recovery"] },
          { id: "advanced", label: "Advanced", title: "Advanced settings", description: "Inspect lower-level configuration and diagnostics. Read the explanation for each setting before changing it; technical keys are retained for precision.", includes: ["Runtime limits and compatibility", "Developer tools and contracts", "Diagnostic policy and export"] }
        ]
      }
    ]
  }
];

const THEMES = [
  { id: "midnight", label: "Rocko Midnight", note: "Cool blue accents on a dark background" },
  { id: "mono", label: "Rocko Mono", note: "Quiet monochrome focus" },
  { id: "daylight", label: "Daylight Paper", note: "Purpose-built light mode" },
  { id: "contrast", label: "High Contrast", note: "Reinforced boundaries" },
  { id: "aurora", label: "Aurora Signal", note: "Teal-green night workspace" },
  { id: "ocean", label: "Deep Ocean", note: "Calm navy and cyan" },
  { id: "plum", label: "Electric Plum", note: "Deep violet creative focus" },
  { id: "ember", label: "Warm Ember", note: "Charcoal with warm signal color" },
  { id: "sand", label: "Studio Sand", note: "Warm low-glare light mode" }
];

const workspaceIndex = new Map();
for (const group of NAVIGATION) {
  for (const item of group.items) {
    workspaceIndex.set(item.id, item);
  }
}

const setupChatBridge = createSetupChatBridge(CONVERSATION_CLIENT_LIMITS.maxPromptBytes);

const uiState = {
  route: { workspaceId: "home", tabId: "overview" },
  lastTabs: new Map(),
  showWelcome: true,
  theme: "midnight",
  density: "comfortable",
  motion: "full",
  sidebar: "expanded",
  dashboard: { ...DEFAULT_DASHBOARD_PREFS },
  consensus: { ...DEFAULT_CONSENSUS_PREFS },
  settingsReady: false,
  settingsSaving: false,
  settingsSnapshot: null,
  settingsError: null,
  homeDetailsOpen: false,
  workAgentFilter: "",
  productState: {
    snapshot: null,
    status: "idle",
    error: null,
    transport: "finite-sse",
    updatedAtMs: null
  },
  media: {
    layout: "grid",
    family: "all",
    query: "",
    source: "", subdir: "", prefix: "", promptId: "", since: "", sort: "newest",
    tag: "",
    collection: "",
    pinFilter: "any",
    selectedArtifactId: null,
    pageArtifactIds: []
  },
  api: {
    routeQuery: "",
    routeAvailability: "all",
    routeAuthorization: "all",
    docsQuery: ""
  },
  capsules: [],
  capsuleNames: new Map(),
  capsuleNamesError: false,
  masterCapsuleId: null,
  selectedCapsuleId: null,
  selectedCapsuleIdentity: null,
  rolePacksCapsuleId: null,
  selectedInstallComponent: null,
  selectedAppId: null,
  pendingCanvasFile: null,
  agentLookupDraft: "",
  agentLookupOpen: false,
  workflowToView: null,
  capsuleDirectory: {
    status: "idle",
    truncated: false,
    continuationPages: 0,
    error: false,
    providerHealth: null
  }
};

const NAV_ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const NAV_CAPABILITY_ID = /^[a-z0-9][a-z0-9._-]{0,127}$/;

const elements = {};
const runtime = {
  activeMount: null,
  settingsRefreshPromise: null,
  settingsRefreshRerender: false,
  settingsInitializationFinished: false,
  serverClientsStarted: false,
  orchestratorDiscoveryStarted: false,
  orchestratorDiscoveryTimer: null,
  settingsRecoveryAttempted: false,
  settingsRecoveryAttempts: 0,
  settingsRecoveryNextAtMs: null,
  settingsEverReady: false,
  settingsMutationEpoch: 0,
  pendingSettingsChanges: [],
  pendingSettingsMessage: null,
  pendingSettingsWaiters: [],
  capsuleRefreshEpoch: 0,
  capsuleDirectoryToken: null,
  capsuleNamesToken: null,
  capsuleNamesPromise: null,
  productUnsubscribe: null,
  navigationMedia: null,
  navigationMediaListener: null,
  pendingApprovals: null,
  disposed: false
};
const MAX_FEEDBACK_ENTRIES = 30;
// "Remind me later" folds a notice's text away for this long.
const FEEDBACK_REMINDER_MS = 60 * 60 * 1000;
let feedbackReminder = null;
const SETTINGS_SCOPES = Object.freeze(["app:agent-rocko", "user:user"]);
const USER_SETTINGS_SCOPE = Object.freeze({ kind: "user", scope_id: "user" });
const UPDATE_TIME_FORMATTER = new Intl.DateTimeFormat(undefined, {
  hour: "numeric",
  minute: "2-digit",
  second: "2-digit"
});
const WORK_TIME_FORMATTER = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "medium"
});
const applicationClient = new FirstPartyApplicationClient();
// A tab left open across a server update keeps running its old code, without the newest protections.
const UI_OUTDATED_NOTICE = "Agent Rocko was updated. Reload this page to use the latest interface and protections.";
let uiOutdatedNotice = null;
const apiClient = new ApiClient(applicationClient);
const comfyClient = new ComfyClient(applicationClient);
const omniClient = new OmniClient(applicationClient);
const ttsClient = new TTSClient(applicationClient);
const mediaProcessClient = new MediaProcessClient(applicationClient);
const vmeClient = new VMEClient(applicationClient);
const productStateClient = new ProductStateClient(applicationClient, {
  supplementalProvider: "orchestrator-graph",
  onSubscriberError: (error) => reportBrowserError("product-state subscriber", error)
});
const settingsClient = new SettingsClient(applicationClient);
const orchestratorClient = new OrchestratorClient(applicationClient);
const governanceClient = new GovernanceClient(applicationClient);
const operationsClient = new OperationsClient(applicationClient);
const conversationClient = new ConversationClient({
  applicationClient,
  orchestratorClient
});
const canvasClient = new CanvasClient(applicationClient);
const componentsClient = new ComponentsClient(applicationClient);
const runtimeUpdateClient = createRuntimeUpdateClient(applicationClient);
const runtimeUpdateMonitor = createRuntimeUpdateMonitor({client: runtimeUpdateClient, notify: recordFeedback,
  storage: (() => {try {return window.sessionStorage;} catch {return null;}})()});
const packAcquisition = new PackAcquisitionController(componentsClient);
const artifactClient = new ArtifactClient(applicationClient);
watchCleanedMedia(artifactClient);  // storage-keep: cleaned media of finished work reads "Media cleaned".
const workspaceRegistry = new WorkspaceRegistry({
  applicationClient,
  orchestratorClient,
  canvasClient
});

function element(tagName, className, text) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function safeStorageGet(key, fallback) {
  try {
    return localStorage.getItem(key) || fallback;
  } catch (_error) {
    return fallback;
  }
}

function currentTheme() {
  const selected = uiState.theme;
  return THEMES.some((theme) => theme.id === selected) ? selected : "midnight";
}

function saveConsensusPref(settingKey, stateField, value, feedbackMessage) {
  uiState.consensus = { ...normalizeConsensusPrefs({ ...uiState.consensus, [stateField]: value }) };
  if (uiState.settingsReady) {
    void writeSettingsChanges([{ operation: "set", key: settingKey, value }], feedbackMessage);
  }
}

function saveDashboardPref(settingKey, stateField, value, feedbackMessage) {
  uiState.dashboard = { ...normalizeDashboardPrefs({ ...uiState.dashboard, [stateField]: value }) };
  try { localStorage.setItem(`ar.dashboard.${stateField}`, String(value)); } catch (_error) { /* Local convenience only. */ }
  applyPreferences();
  if (uiState.settingsReady) {
    void writeSettingsChanges([{ operation: "set", key: settingKey, value }], feedbackMessage);
  }
}

function renderDashboardSwitcher(resolved) {
  const label = document.getElementById("dashboard-level-label");
  if (label) label.textContent = dashboardLevelBadgeLabel(resolved);
  const menu = document.getElementById("dashboard-switcher-menu");
  if (!menu) return;
  menu.replaceChildren();
  const quickToggle = element(
    "button",
    "button primary dashboard-quick-toggle",
    resolved.effectiveLevel === "full" ? "Switch to Focus view" : "Expand Full Workbench"
  );
  quickToggle.type = "button";
  quickToggle.addEventListener("click", () => {
    const next = resolved.effectiveLevel === "full" ? "focus" : "full";
    saveDashboardPref("appearance.dashboard_level", "dashboardLevel", next, `Switched to ${next === "full" ? "Full Workbench" : "Focus"} view.`);
    const details = document.getElementById("dashboard-switcher");
    if (details) details.open = false;
  });
  menu.append(quickToggle);

  const levelHeading = element("span", "dashboard-menu-heading", "Dashboard level");
  const levelRow = element("div", "dashboard-menu-row");
  for (const level of DASHBOARD_LEVELS) {
    const btn = element("button", "choice-button dashboard-menu-choice", level.label);
    btn.type = "button";
    btn.title = level.note;
    btn.setAttribute("aria-pressed", String(uiState.dashboard.dashboardLevel === level.id));
    btn.addEventListener("click", () => {
      saveDashboardPref("appearance.dashboard_level", "dashboardLevel", level.id, `Dashboard level set to ${level.label}.`);
    });
    levelRow.append(btn);
  }
  menu.append(levelHeading, levelRow);

  const visHeading = element("span", "dashboard-menu-heading", "Visible panels");
  menu.append(visHeading);
  const toggleSpecs = [
    ["Sidebar", "appearance.show_sidebar", "showSidebar", VISIBILITY_CHOICES],
    ["Page header", "appearance.show_workspace_header", "showWorkspaceHeader", VISIBILITY_CHOICES],
    ["Section tabs", "appearance.show_secondary_tabs", "showSecondaryTabs", VISIBILITY_CHOICES],
    ["Permissions bar", "appearance.compact_composer", "compactComposer", COMPOSER_BAR_CHOICES]
  ];
  for (const [titleText, key, field, choices] of toggleSpecs) {
    const group = element("div", "dashboard-menu-toggle-row");
    group.append(element("span", "dashboard-menu-label", titleText));
    const pills = element("div", "dashboard-menu-pills");
    for (const ch of choices) {
      const btn = element("button", "choice-button dashboard-menu-mini", ch.label);
      btn.type = "button";
      btn.setAttribute("aria-pressed", String(uiState.dashboard[field] === ch.id));
      btn.addEventListener("click", () => saveDashboardPref(key, field, ch.id, `${titleText} updated.`));
      pills.append(btn);
    }
    group.append(pills);
    menu.append(group);
  }

  const moreLink = element("a", "dashboard-menu-link", "All Appearance & Layout settings \u2192");
  moreLink.href = "#/settings/appearance";
  moreLink.addEventListener("click", () => {
    const details = document.getElementById("dashboard-switcher");
    if (details) details.open = false;
  });
  menu.append(moreLink);
}

function applyPreferences() {
  const theme = currentTheme();
  const density = uiState.density === "compact"
    ? "compact"
    : "comfortable";
  const motion = uiState.motion === "reduced"
    ? "reduced"
    : "full";
  const resolved = resolveDashboardLayout(uiState.dashboard, window.innerWidth);
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.density = density;
  document.documentElement.dataset.motion = motion;
  applyDashboardLayoutToDocument(document, resolved);
  const effectiveSidebar = resolved.sidebarMode === "collapsed" ? "collapsed" : uiState.sidebar;
  document.documentElement.dataset.sidebar = effectiveSidebar;
  syncSidebarControl();
  renderDashboardSwitcher(resolved);
  runtime.activeMount?.setAppearance?.({
    theme,
    density,
    dashboardLevel: resolved.effectiveLevel
  });
  const themeColor = document.querySelector('meta[name="theme-color"]');
  if (themeColor) {
    // Match the browser bar to every theme's page background, not only the light ones.
    themeColor.content = getComputedStyle(document.documentElement).getPropertyValue("--canvas").trim() || "#090d14";
  }
}

// Desktop-only rail: collapsed items show their monogram and keep their accessible
// names; the title gives sighted mouse users the label. The narrow drawer is unaffected.
function syncSidebarControl() {
  const collapsed = uiState.sidebar === "collapsed";
  if (elements.sidebarCollapse) {
    const label = collapsed ? "Expand sidebar" : "Collapse sidebar";
    elements.sidebarCollapse.setAttribute("aria-label", label);
    elements.sidebarCollapse.title = label;
  }
  for (const item of elements.primaryNavigation?.querySelectorAll(".nav-item") ?? []) {
    item.title = collapsed ? item.querySelector(".nav-item-label")?.textContent ?? "" : "";
  }
}

function normalizeRoute(workspaceId, tabId) {
  let workspace = workspaceIndex.get(workspaceId) || workspaceIndex.get("home");
  if (workspace.id === "welcome" && !uiState.showWelcome) {
    workspace = workspaceIndex.get("home");
  }
  const tab = workspace.tabs.find((candidate) => candidate.id === tabId) || workspace.tabs[0];
  return { workspaceId: workspace.id, tabId: tab.id };
}

const LAST_ROUTE_KEY = "agent-rocko.last-route";

function rememberedRoute() {
  // Source157: a restart (such as a self-install) reopens the window with no route; come back where the person was.
  const saved = safeStorageGet(LAST_ROUTE_KEY, "");
  return /^[a-z0-9-]{1,64}\/[a-z0-9-]{1,64}$/.test(saved) ? saved : "";
}

function rememberRoute(route) {
  try { localStorage.setItem(LAST_ROUTE_KEY, `${route.workspaceId}/${route.tabId}`); } catch (_error) { /* Per-browser convenience only. */ }
}

function routeFromHash() {
  const raw = window.location.hash.replace(/^#\/?/, "") || rememberedRoute();
  const [workspaceId, tabId] = raw.split("/");
  const defaultWorkspace = uiState.showWelcome ? "welcome" : "home";
  const defaultTab = uiState.showWelcome ? "start" : "overview";
  return normalizeRoute(workspaceId || defaultWorkspace, tabId || defaultTab);
}

function navigate(workspaceId, tabId, context = null) {
  const route = normalizeRoute(workspaceId, tabId);
  let contextChanged = false;
  if (context !== null) {
    if (!context || typeof context !== "object" || Array.isArray(context)) {
      throw new TypeError("navigation context must be an object or null");
    }
    if (Object.hasOwn(context, "artifactId")) {
      const artifactId = String(context.artifactId || "");
      if (!NAV_ARTIFACT_ID.test(artifactId)) throw new TypeError("navigation artifactId is invalid");
      contextChanged = uiState.media.selectedArtifactId !== artifactId;
      uiState.media.selectedArtifactId = artifactId;
    }
    if (Object.hasOwn(context, "capabilityId")) {
      const capabilityId = String(context.capabilityId || "");
      if (!NAV_CAPABILITY_ID.test(capabilityId)) throw new TypeError("navigation capabilityId is invalid");
      contextChanged = uiState.api.docsQuery !== capabilityId || contextChanged;
      uiState.api.docsQuery = capabilityId;
    }
    if (Object.hasOwn(context, "componentId")) {
      const componentId = String(context.componentId || "");
      if (!NAV_CAPABILITY_ID.test(componentId)) throw new TypeError("navigation componentId is invalid");
      contextChanged = uiState.selectedInstallComponent !== componentId || contextChanged;
      uiState.selectedInstallComponent = componentId;
    }
    if (Object.hasOwn(context, "appId")) {
      const appId = String(context.appId || "");
      if (!APP_ID_PATTERN.test(appId)) throw new TypeError("navigation appId is invalid");
      contextChanged = uiState.selectedAppId !== appId || contextChanged;
      uiState.selectedAppId = appId;
    }
    if (Object.hasOwn(context, "modelSearch")) {
      const query = context.modelSearch;
      if (typeof query !== "string" || !query.trim() || query.length > 256 || /[\u0000-\u001f\u007f]/u.test(query)) throw new TypeError("navigation modelSearch is invalid");
      contextChanged = uiState.pendingModelSearch !== query || contextChanged;
      uiState.pendingModelSearch = query;
    }
    if (Object.hasOwn(context, "modelSource")) {
      const source = context.modelSource;
      if (!source || typeof source !== "object" || Array.isArray(source)
          || Object.keys(source).sort().join(',') !== 'filename,repository_id,revision'
          || typeof source.repository_id !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/u.test(source.repository_id)
          || typeof source.revision !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$/u.test(source.revision)
          || typeof source.filename !== "string" || !source.filename || source.filename.length > 1024
          || /[\u0000-\u001f\u007f]/u.test(source.filename)) throw new TypeError("navigation modelSource is invalid");
      uiState.pendingModelSource = {...source}; uiState.pendingModelUrl = null; contextChanged = true;
    }
    if (Object.hasOwn(context, "modelUrl")) {
      const source = context.modelUrl;
      if (!source || typeof source !== 'object' || Object.keys(source).sort().join(',') !== 'filename,url'
          || typeof source.url !== 'string' || !source.url || source.url.length > 4096
          || typeof source.filename !== 'string' || !source.filename || source.filename.length > 255
          || /[\/\\\u0000-\u001f\u007f]/u.test(source.filename)) throw new TypeError('navigation modelUrl is invalid');
      const url = new URL(source.url);
      if (url.protocol !== 'https:' || url.username || url.password || url.hash || (url.port && url.port !== '443')) throw new TypeError('navigation modelUrl must use public HTTPS');
      uiState.pendingModelUrl = {...source}; uiState.pendingModelSource = null; contextChanged = true;
    }
  }
  const target = `#/${route.workspaceId}/${route.tabId}`;
  if (window.location.hash === target) {
    if (contextChanged) activateRoute(route);
  } else {
    window.location.hash = target;
  }
}

function openNavigation() {
  document.body.classList.add("nav-open");
  elements.navToggle.setAttribute("aria-expanded", "true");
  elements.navToggle.setAttribute("aria-label", "Close navigation");
  elements.navScrim.tabIndex = 0;
  syncNavigationAccessibility();
  if (runtime.navigationMedia?.matches) {
    requestAnimationFrame(() => {
      elements.primarySidebar.querySelector(".nav-item:not([disabled])")?.focus();
    });
  }
}

function closeNavigation({ restoreFocus = true } = {}) {
  const wasOpen = document.body.classList.contains("nav-open");
  document.body.classList.remove("nav-open");
  elements.navToggle.setAttribute("aria-expanded", "false");
  elements.navToggle.setAttribute("aria-label", "Open navigation");
  elements.navScrim.tabIndex = -1;
  syncNavigationAccessibility();
  if (wasOpen && restoreFocus && runtime.navigationMedia?.matches) {
    elements.navToggle.focus();
  }
}

function syncNavigationAccessibility() {
  const closedMobile = Boolean(runtime.navigationMedia?.matches) &&
    !document.body.classList.contains("nav-open");
  elements.primarySidebar.inert = closedMobile;
  if (closedMobile) {
    elements.primarySidebar.setAttribute("aria-hidden", "true");
  } else {
    elements.primarySidebar.removeAttribute("aria-hidden");
  }
}

function handleDrawerKeyboard(event) {
  if (
    event.key !== "Tab" ||
    !runtime.navigationMedia?.matches ||
    !document.body.classList.contains("nav-open")
  ) {
    return false;
  }
  const sidebarControls = Array.from(
    elements.primarySidebar.querySelectorAll(
      'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((control) => control.getClientRects().length > 0);
  const controls = [elements.navToggle, ...sidebarControls];
  if (controls.length === 1) return false;
  const currentIndex = controls.indexOf(document.activeElement);
  let nextIndex;
  if (event.shiftKey) {
    nextIndex = currentIndex <= 0 ? controls.length - 1 : currentIndex - 1;
  } else {
    nextIndex = currentIndex < 0 || currentIndex === controls.length - 1
      ? 0
      : currentIndex + 1;
  }
  event.preventDefault();
  controls[nextIndex].focus();
  return true;
}

function renderPrimaryNavigation() {
  elements.primaryNavigation.replaceChildren();
  for (const group of NAVIGATION) {
    const section = element("section", "nav-group");
    const label = element("span", "nav-group-label", group.label);
    section.append(label);
    for (const workspace of group.items) {
      if (workspace.id === "welcome" && !uiState.showWelcome) continue;
      const button = element("button", "nav-item");
      button.type = "button";
      button.dataset.workspaceId = workspace.id;
      button.setAttribute("aria-label", `Open ${workspace.label}`);
      const monogram = element("span", "nav-monogram");
      monogram.innerHTML = iconMarkup(workspace.id);
      monogram.setAttribute("aria-hidden", "true");
      const text = element("span", "nav-item-label", workspace.label);
      button.append(monogram, text);
      button.addEventListener("click", () => {
        const remembered = uiState.lastTabs.get(workspace.id);
        navigate(workspace.id, remembered || workspace.tabs[0].id);
        closeNavigation();
      });
      section.append(button);
    }
    elements.primaryNavigation.append(section);
  }
  syncSidebarControl();
}

function renderSecondaryNavigation(workspace, activeTab) {
  elements.secondaryTabs.replaceChildren();
  elements.secondaryTabs.hidden = workspace.tabs.length === 1;
  elements.secondaryTabs.classList.toggle("model-navigation", workspace.id === "models");
  for (const tab of workspace.tabs) {
    const button = element("button", "secondary-tab", tab.label);
    button.type = "button";
    button.id = `tab-${workspace.id}-${tab.id}`;
    button.dataset.tabId = tab.id;
    if (workspace.id === "models") {
      const group = ["connect", "library", "install", "load", "loaded"].includes(tab.id) ? "Setup & use" : "Manage & inspect";
      button.dataset.modelGroup = group; button.title = `${group}: ${tab.label}`;
      if (tab.id === "connect" || tab.id === "lmstudio") button.dataset.modelGroupStart = group;
    }
    button.setAttribute("role", "tab");
    button.setAttribute("aria-controls", "workspace-panel");
    button.setAttribute("aria-selected", String(tab.id === activeTab.id));
    button.tabIndex = tab.id === activeTab.id ? 0 : -1;
    button.addEventListener("click", () => navigate(workspace.id, tab.id));
    button.addEventListener("keydown", (event) => handleTabKeydown(event, workspace));
    elements.secondaryTabs.append(button);
  }
  requestAnimationFrame(() => revealSelectedTab(elements.secondaryTabs));
}

function handleTabKeydown(event, workspace) {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const currentIndex = workspace.tabs.findIndex((tab) => tab.id === uiState.route.tabId);
  let nextIndex = currentIndex;
  if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + workspace.tabs.length) % workspace.tabs.length;
  if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % workspace.tabs.length;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = workspace.tabs.length - 1;
  const next = workspace.tabs[nextIndex];
  navigate(workspace.id, next.id);
  requestAnimationFrame(() => document.getElementById(`tab-${workspace.id}-${next.id}`)?.focus());
}

function setActiveNavigation(workspaceId) {
  for (const button of elements.primaryNavigation.querySelectorAll(".nav-item")) {
    if (button.dataset.workspaceId === workspaceId) {
      button.setAttribute("aria-current", "page");
    } else {
      button.removeAttribute("aria-current");
    }
  }
}

function metricCard(label, value, note) {
  const card = element("article", "metric-card");
  card.append(
    element("span", "", label),
    element("strong", "", value),
    element("small", "", note)
  );
  return card;
}

// The address this page was served from: a copy of Agent Rocko listens on its own port, not always 10190.
function publicIngressLabel() {
  return formatValue(window.location?.host);
}

function formatValue(value, fallback = "Unavailable") {
  return value === null || value === undefined || value === "" ? fallback : String(value);
}

function productHealthLabel(snapshot) {
  if (uiState.productState.status === "error") return "Unavailable";
  if (uiState.productState.status === "suspended") return "Paused";
  if (
    uiState.productState.status === "refreshing" &&
    uiState.productState.error !== null
  ) return "Recovering";
  if (["loading", "refreshing"].includes(uiState.productState.status) && snapshot === null) {
    return "Connecting";
  }
  const state = snapshot?.health?.state;
  if (state === "available") return "Ready";
  if (state === "partial") return "Degraded";
  if (state === "unavailable") return "Unavailable";
  return "Connecting";
}

function productPresentationStatus(state) {
  if (state?.status === "refreshing" && state.snapshot !== null) {
    return state.error === null ? "ready" : "recovering";
  }
  return state?.status || "idle";
}

function applicationHealthLabel() {
  const product = productHealthLabel(uiState.productState.snapshot);
  if (product !== "Ready" || uiState.settingsReady) return product;
  return uiState.settingsError ? "Settings unavailable" : "Loading settings";
}

function productStateDisplaySignature(state) {
  const snapshot = state?.snapshot;
  const artifacts = snapshot?.artifacts?.artifacts || [];
  return JSON.stringify([
    productPresentationStatus(state),
    state?.transport || "unknown",
    snapshot?.health?.state || null,
    operationSectionSignature(snapshot?.operations),
    snapshot?.artifacts?.health?.state || null,
    artifacts.length,
    Boolean(snapshot?.artifacts?.page?.has_more),
    snapshot?.vector_watermark?.providers?.length || 0
  ]);
}

function productUpdatedText(state) {
  return state?.updatedAtMs === null || state?.updatedAtMs === undefined
    ? "Waiting for the product-state service"
    : `Updated ${UPDATE_TIME_FORMATTER.format(new Date(state.updatedAtMs))}`;
}

function updateProductTimestamp() {
  const target = elements.workspacePanel?.querySelector("[data-product-state-updated]");
  if (target) target.textContent = productUpdatedText(uiState.productState);
}

function capsuleLabel(capsule) {
  if (!capsule) return "Rocko";
  const name = uiState.capsuleNames.get(capsule.capsule_id) || capsule.name;
  if (name) {
    const duplicate = [...uiState.capsuleNames.values()].filter(value => value === name).length > 1 ||
      (name === "Rocko" && capsule.capsule_kind !== "master_orchestrator");
    return duplicate ? `${name} (${capsule.capsule_id})` : name;
  }
  if (capsule.capsule_kind === "master_orchestrator") {
    return "Rocko";
  }
  return capsule.capsule_id;
}

function agentName(capsuleId) {
  return capsuleLabel(uiState.capsules.find(capsule => capsule.capsule_id === capsuleId) || {capsule_id:capsuleId});
}

function selectedCapsuleLabel() {
  const selected = uiState.capsules.find(
    (capsule) => capsule.capsule_id === uiState.selectedCapsuleId
  ) || (uiState.selectedCapsuleIdentity?.capsule_id === uiState.selectedCapsuleId
    ? uiState.selectedCapsuleIdentity : null);
  if (selected) return capsuleLabel(selected);
  if (uiState.selectedCapsuleId && uiState.selectedCapsuleId === uiState.masterCapsuleId) {
    return "Rocko";
  }
  return uiState.selectedCapsuleId || "Loading Rocko…";
}

function reportBrowserError(context, error) {
  if (error?.name === "AbortError") return;
  rememberBrowserIncident(context, error);
  console.error(`[Agent Rocko] ${context}`, error);
}

function browserCommandId(prefix) {
  if (typeof globalThis.crypto?.randomUUID !== "function") {
    throw new Error("Secure browser command identities are unavailable");
  }
  return `${prefix}-${globalThis.crypto.randomUUID()}`;
}

function applySettingsSnapshot(snapshot, { rerender = true } = {}) {
  const preferences = preferencesFromSettingsSnapshot(snapshot);
  uiState.settingsSnapshot = snapshot;
  uiState.settingsReady = true;
  uiState.settingsError = null;
  updateServiceState();
  uiState.showWelcome = preferences.showWelcome;
  uiState.theme = preferences.theme;
  uiState.density = preferences.density;
  uiState.motion = preferences.motion;
  uiState.dashboard = { ...dashboardPreferencesFromSnapshot(snapshot) };
  uiState.consensus = { ...consensusSettingsFromSnapshot(snapshot) };
  applyPreferences();
  renderPrimaryNavigation();
  setActiveNavigation(uiState.route.workspaceId);
  if (!uiState.showWelcome && uiState.route.workspaceId === "welcome") {
    navigate("home", "overview");
  } else if (rerender) {
    rerenderCurrentWorkspace();
  } else if (uiState.route.workspaceId === "chat") {
    invokeActiveMountHook("onProductState", uiState.productState, uiState.productState);
  }
}

function activeWorkspaceNeedsSettingsProjection() {
  return uiState.route.workspaceId === "welcome" ||
    (uiState.route.workspaceId === "settings" &&
      ["general", "appearance"].includes(uiState.route.tabId));
}

function maybeRecoverStartupSettings() {
  if (runtime.disposed) return;
  if (uiState.settingsReady) runtime.settingsEverReady = true;
  const product = uiState.productState;
  const now = performance.now();
  if (!runtime.settingsInitializationFinished || document.hidden ||
      (runtime.settingsRecoveryAttempted && (runtime.settingsRecoveryNextAtMs === null ||
        now < runtime.settingsRecoveryNextAtMs)) ||
      runtime.settingsEverReady || uiState.settingsError?.name === "AbortError" ||
      uiState.settingsError?.code !== "ui.request_timeout" ||
      product.status !== "ready" || product.snapshot == null || product.error != null ||
      runtime.settingsRefreshPromise !== null || uiState.settingsSaving) return;
  // Existing product-state pulses drive at most three serial, read-only retries.
  // No timer, migration replay, overlapping request or background retry loop.
  runtime.settingsRecoveryAttempted = true;
  runtime.settingsRecoveryAttempts += 1;
  runtime.settingsRecoveryNextAtMs = null;
  const refresh = refreshSettings({ rerender: false });
  if (activeWorkspaceNeedsSettingsProjection()) rerenderCurrentWorkspace();
  refresh.catch((error) => {
    if (!runtime.disposed && !runtime.settingsEverReady &&
        error?.name !== "AbortError" && error?.code === "ui.request_timeout" &&
        runtime.settingsRecoveryAttempts < 3) {
      runtime.settingsRecoveryNextAtMs = performance.now() + 10000;
    }
    // Other failures require a manual retry; do not replay settings writes.
  }).finally(() => {
    if (!runtime.disposed && runtime.serverClientsStarted) {
      maybeDiscoverStartupOrchestrator();
      if (uiState.capsuleDirectory.status === "idle" && uiState.productState.snapshot !== null) {
        refreshCapsuleDirectory(uiState.productState.snapshot).catch((error) => {
          if (error?.name !== "AbortError") reportBrowserError("orchestrator directory", error);
        });
      }
    }
    if (!runtime.disposed && activeWorkspaceNeedsSettingsProjection()) {
      rerenderCurrentWorkspace();
    }
  });
}

function refreshSettings({ rerender = true } = {}) {
  if (runtime.settingsRefreshPromise !== null) {
    runtime.settingsRefreshRerender ||= rerender;
    return runtime.settingsRefreshPromise;
  }
  runtime.settingsRefreshRerender = rerender;
  const mutationEpoch = runtime.settingsMutationEpoch;
  const read = settingsClient.readEffective({ scopes: SETTINGS_SCOPES, limit: 100 })
    .then((snapshot) => {
      if (!runtime.disposed && mutationEpoch === runtime.settingsMutationEpoch) {
        runtime.settingsEverReady = true;
        applySettingsSnapshot(snapshot, {
          rerender: runtime.settingsRefreshRerender
        });
      }
      return snapshot;
    })
    .catch((error) => {
      if (!runtime.disposed && mutationEpoch === runtime.settingsMutationEpoch) {
        if (error?.name === "AbortError") {
          // Explicit cancellation consumes automatic recovery, even if an older
          // timeout remains displayed. Manual retries remain available.
          runtime.settingsRecoveryAttempted = true;
          runtime.settingsRecoveryNextAtMs = null;
        } else {
          uiState.settingsError = error;
          updateServiceState();
          reportBrowserError("settings read", error);
          if (runtime.settingsRefreshRerender) rerenderCurrentWorkspace();
        }
      }
      throw error;
    });
  const tracked = read.finally(() => {
    if (runtime.settingsRefreshPromise === tracked) {
      runtime.settingsRefreshPromise = null;
      runtime.settingsRefreshRerender = false;
      // Reconsider a readiness signal that arrived during a manual read.
      maybeRecoverStartupSettings();
    }
  });
  runtime.settingsRefreshPromise = tracked;
  return tracked;
}

async function refreshSettingsAfterMutation() {
  const pending = runtime.settingsRefreshPromise;
  if (pending !== null) {
    try {
      await pending;
    } catch (_error) {
      // The authoritative post-mutation read below supersedes this older read.
    }
  }
  return refreshSettings({ rerender: false });
}

async function initializeSettings() {
  const mutationEpoch = runtime.settingsMutationEpoch;
  let aborted = false;
  try {
    const result = await settingsClient.migrateLegacyPreferences({
      storage: globalThis.localStorage,
      appScope: SETTINGS_SCOPES[0],
      userScope: SETTINGS_SCOPES[1]
    });
    if (!runtime.disposed && mutationEpoch === runtime.settingsMutationEpoch) {
      runtime.settingsEverReady = true;
      applySettingsSnapshot(result.snapshot, {
        rerender: activeWorkspaceNeedsSettingsProjection()
      });
    }
  } catch (migrationError) {
    if (migrationError?.name === "AbortError") {
      aborted = true;
      return;
    }
    if (runtime.disposed || mutationEpoch !== runtime.settingsMutationEpoch) return;
    reportBrowserError("legacy preference migration", migrationError);
    if (migrationError?.code === "ui.request_timeout") {
      // The timed-out read can still be finishing its durable audit. Do not
      // immediately queue another identical read behind that same writer.
      // Bounded recovery runs after Product State becomes ready.
      uiState.settingsReady = false;
      uiState.settingsError = migrationError;
      updateServiceState();
      if (activeWorkspaceNeedsSettingsProjection()) rerenderCurrentWorkspace();
      return;
    }
    try {
      await refreshSettings({ rerender: activeWorkspaceNeedsSettingsProjection() });
    } catch (readError) {
      if (readError?.name === "AbortError") {
        aborted = true;
        return;
      }
      if (!runtime.disposed && mutationEpoch === runtime.settingsMutationEpoch) {
        uiState.settingsReady = false;
        uiState.settingsError = readError;
        updateServiceState();
        rerenderCurrentWorkspace();
      }
    }
  } finally {
    if (!runtime.disposed && !aborted) {
      runtime.settingsInitializationFinished = true;
      maybeRecoverStartupSettings();
    }
  }
}

async function writeSettingsChanges(changes, successMessage) {
  const mergeChanges = (target, incoming) => {
    for (const change of Array.isArray(incoming) ? incoming : []) {
      if (!change || typeof change !== "object") continue;
      const index = typeof change.key === "string"
        ? target.findIndex((item) => item && item.key === change.key && item.operation === change.operation)
        : -1;
      if (index >= 0) target[index] = change;
      else target.push(change);
    }
  };
  if (!uiState.settingsReady || uiState.settingsSnapshot === null) {
    recordFeedback("Settings are still connecting. Try again in a moment.");
    return false;
  }
  if (uiState.settingsSaving) {
    mergeChanges(runtime.pendingSettingsChanges, changes);
    if (successMessage) runtime.pendingSettingsMessage = successMessage;
    runtime.settingsMutationEpoch += 1;
    return new Promise((resolve) => {
      if (runtime.pendingSettingsWaiters.length < 64) {
        runtime.pendingSettingsWaiters.push(resolve);
      } else {
        resolve(false);
      }
    });
  }
  let expectedRevision = uiState.settingsSnapshot.scope_revisions[SETTINGS_SCOPES[1]];
  if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) {
    recordFeedback("The durable Settings revision is unavailable.");
    return false;
  }
  const restoreFocusKey = currentWorkspaceFocusKey();
  const settledWaiters = [];
  let nextChanges = [];
  mergeChanges(nextChanges, changes);
  let latestMessage = successMessage || null;
  uiState.settingsSaving = true;
  runtime.settingsMutationEpoch += 1;
  rerenderCurrentWorkspace({ focusKey: null });
  try {
    while (nextChanges.length > 0) {
      settledWaiters.push(...runtime.pendingSettingsWaiters.splice(0));
      runtime.settingsMutationEpoch += 1;
      const result = await settingsClient.apply({
        scope: USER_SETTINGS_SCOPE,
        expectedRevision,
        idempotencyKey: browserCommandId("ui-setting"),
        changes: nextChanges
      });
      if (Number.isSafeInteger(result?.current_revision) && result.current_revision >= 0) {
        expectedRevision = result.current_revision;
      }
      if (runtime.pendingSettingsChanges.length > 0) {
        nextChanges = runtime.pendingSettingsChanges.splice(0);
        if (runtime.pendingSettingsMessage) {
          latestMessage = runtime.pendingSettingsMessage;
          runtime.pendingSettingsMessage = null;
        }
      } else {
        nextChanges = [];
      }
    }
    await refreshSettingsAfterMutation();
    if (latestMessage) recordFeedback(latestMessage);
    for (const resolve of settledWaiters) resolve(true);
    return true;
  } catch (error) {
    runtime.pendingSettingsChanges.length = 0;
    runtime.pendingSettingsMessage = null;
    settledWaiters.push(...runtime.pendingSettingsWaiters.splice(0));
    reportBrowserError("settings mutation", error);
    if (error?.status === 409) {
      try {
        await refreshSettingsAfterMutation();
      } catch (readError) {
        reportBrowserError("settings conflict refresh", readError);
      }
      recordFeedback("Settings changed elsewhere. The current values were reloaded.");
    } else if (error?.name !== "AbortError") {
      try {
        await refreshSettingsAfterMutation();
      } catch (readError) {
        reportBrowserError("settings failure refresh", readError);
      }
      recordFeedback(error instanceof Error ? error.message : "Settings could not be saved.");
    }
    for (const resolve of settledWaiters) resolve(false);
    return false;
  } finally {
    uiState.settingsSaving = false;
    if (!runtime.disposed) {
      rerenderCurrentWorkspace({ focusKey: restoreFocusKey });
      maybeRecoverStartupSettings();
    }
  }
}

function setWelcomeVisible(visible, options = {}) {
  const selected = Boolean(visible);
  const message = options.announce === false
    ? null
    : selected
      ? "Welcome restored to Start."
      : "Welcome hidden. Restore it from Settings > General.";
  return writeSettingsChanges(
    [{ operation: "set", key: "general.show_welcome", value: selected }],
    message
  );
}

function actionButton(label, workspaceId, tabId, primary = false) {
  const button = element("button", `button${primary ? " primary" : ""}`, label);
  button.type = "button";
  button.dataset.focusKey = `route.${workspaceId}.${tabId}`;
  button.addEventListener("click", () => navigate(workspaceId, tabId));
  return button;
}

function settingsConnectionNotice() {
  if (uiState.settingsError === null) return null;
  const pending = runtime.settingsRefreshPromise !== null;
  const panel = element("article", "settings-panel settings-error-panel");
  panel.append(
    element("span", "panel-kicker", "SETTINGS CONNECTION"),
    element("h2", "", pending ? "Reconnecting settings" : "Settings unavailable"),
    element("p", "", pending
      ? "Reconnecting settings. Your current view remains available."
      : runtime.settingsRecoveryNextAtMs !== null
        ? "Settings timed out. Retrying automatically when the service is ready."
        : "Your current view remains available. Retry to reconnect settings.")
  );
  const retry = element("button", "button primary", pending ? "Reconnecting…" : "Retry Settings");
  retry.type = "button";
  retry.dataset.focusKey = "settings.retry";
  retry.disabled = runtime.settingsRefreshPromise !== null;
  retry.addEventListener("click", async () => {
    const restoreFocusKey = currentWorkspaceFocusKey();
    const refresh = refreshSettings();
    rerenderCurrentWorkspace({ focusKey: null });
    try {
      await refresh;
    } catch (_error) {
      // refreshSettings already reports and displays the connection failure.
    } finally {
      if (!runtime.disposed) {
        rerenderCurrentWorkspace({ focusKey: restoreFocusKey });
      }
    }
  });
  panel.append(retry);
  return panel;
}

function renderGeneralSettings() {
  const stack = element("section", "settings-stack");
  const connectionNotice = settingsConnectionNotice();
  if (connectionNotice !== null) stack.append(connectionNotice);
  const panel = element("article", "settings-panel");
  panel.append(
    element("span", "panel-kicker", "STARTUP & NAVIGATION"),
    element("h2", "", "Welcome guide"),
    element("p", "", "Show the first-use guide in Start, or keep the navigation quiet after you no longer need it.")
  );
  const control = element("div", "settings-control");
  const summary = element("div", "settings-control-copy");
  summary.append(
    element("strong", "", uiState.showWelcome ? "Visible in Start" : "Hidden from Start"),
    element(
      "small",
      "",
      uiState.settingsReady
        ? "Saved for your account and available after restart."
        : "Loading settings…"
    )
  );
  const actions = element("div", "settings-control-actions");
  const toggle = element("button", "button", uiState.showWelcome ? "Hide Welcome" : "Show Welcome");
  toggle.type = "button";
  toggle.dataset.focusKey = "settings.welcome-toggle";
  toggle.setAttribute("aria-pressed", String(uiState.showWelcome));
  toggle.disabled = !uiState.settingsReady || uiState.settingsSaving;
  toggle.addEventListener("click", () => {
    setWelcomeVisible(!uiState.showWelcome);
  });
  actions.append(toggle);
  if (uiState.showWelcome) actions.prepend(actionButton("Open Welcome", "welcome", "start", true));
  control.append(summary, actions);
  panel.append(control);

  const scope = element("article", "settings-panel");
  scope.append(
    element("span", "panel-kicker", "SAVED PREFERENCES"),
    element("h2", "", "Find the right settings"),
    element("p", "", "Use the tabs for AI connections, creative tools, appearance and system settings. A setting can apply to the whole app, your account, a project or one agent; its scope shows which."),
    stateList([
      ["Settings service", uiState.settingsReady
        ? "Connected"
        : uiState.settingsError === null ? "Connecting" : "Unavailable"],
      ["Changes", uiState.settingsSaving ? "Saving…" : "No changes waiting to save"]
    ])
  );
  const technical = element("details", "creator-advanced");
  technical.append(element("summary", "", "Technical details"), stateList([
    ["Effective scopes", "app:agent-rocko → user:user"],
    ["User revision", uiState.settingsSnapshot?.scope_revisions?.[SETTINGS_SCOPES[1]]],
    ["Pending write", uiState.settingsSaving ? "yes" : "no"]
  ]));
  scope.append(technical);
  const starters = renderChatStarterSettings(element, uiState.settingsSnapshot,
    !uiState.settingsReady || uiState.settingsSaving,
    change => writeSettingsChanges([change], "First chat starters saved."));
  stack.append(panel, starters, scope);
  elements.workspacePanel.replaceChildren(stack);
}

function renderHome() {
  const snapshot = uiState.productState.snapshot;
  const root = homeWorkspace(element, snapshot, navigate, id => {
    uiState.media.selectedArtifactId = id; navigate("media", "library");
  });
  const health = productHealthLabel(snapshot);
  if (["Degraded", "Unavailable", "Recovering"].includes(health)) {
    const warning = element("section", "inline-notice");
    warning.setAttribute("role", "status");
    warning.append(element("p", "", `App status: ${health}. Some services may need attention.`), actionButton("Check system status", "operations", "overview"));
    root.prepend(warning);
  }
  const details = element("details", "panel home-status-details");
  details.open = uiState.homeDetailsOpen;
  details.addEventListener("toggle", () => { uiState.homeDetailsOpen = details.open; });
  details.append(element("summary", "", "App status and inventory details"), stateList([
    ["App status", productHealthLabel(snapshot)], ["Updated", productUpdatedText(uiState.productState)],
    ["Jobs in this activity snapshot", snapshot?.operations?.operations?.length ?? "Checking…"],
    ["Agents in this directory view", uiState.capsules.length],
    ["More agents available", uiState.capsuleDirectory.truncated ? "Yes" : "No"],
    ["Files in this activity snapshot", snapshot?.artifacts?.artifacts?.length ?? "Checking…"]
  ]));
  root.append(details); elements.workspacePanel.replaceChildren(root);
}

function stateList(entries) {
  const list = element("dl", "state-list");
  for (const [label, value] of entries) {
    const row = element("div");
    row.append(element("dt", "", label), element("dd", "", formatValue(value)));
    list.append(row);
  }
  return list;
}

function renderOperationsOverview() {
  const snapshot = uiState.productState.snapshot;
  const operations = snapshot?.operations?.operations || [];
  const artifacts = snapshot?.artifacts?.artifacts || [];
  const providerWatermarks = snapshot?.vector_watermark?.providers || [];
  const activeOperations = operations.filter((operation) =>
    isActiveOperationState(operation.state)
  ).length;
  const stack = element("section", "work-stack");
  const grid = element("section", "operations-grid");
  const productPanel = element("article", "panel");
  productPanel.append(
    element("span", "panel-kicker", "CURRENT ACTIVITY"),
    element("h2", "", "Current Agent Rocko state"),
    element("p", "", "A current summary of your app and its work. Open the detailed views below to investigate anything that needs attention."),
    stateList([
      ["Overall health", productHealthLabel(snapshot)],
      ["Live data", humanizeToken(productPresentationStatus(uiState.productState))],
      ["Job status", humanizeToken(snapshot?.operations?.health?.state)],
      ["Jobs running or needing attention on this page", activeOperations],
      ["File library status", humanizeToken(snapshot?.artifacts?.health?.state)]
    ])
  );
  const scopePanel = element("aside", "panel");
  const operationsActions = element("div", "quick-actions");
  operationsActions.append(
    actionButton("Open Job Center", "work", "active", true),
    actionButton("Open Inbox", "work", "inbox"),
    actionButton("Observe workers & resources", "operations", "observe"),
    actionButton("Review logs and failures", "operations", "investigate")
  );
  scopePanel.append(
    element("span", "panel-kicker", "JOB STATUS"),
    element("h2", "", "Find the right details"),
    element("p", "", "Follow jobs, check resources or investigate a problem. Counts describe the current page; logs hide sensitive values."),
    stateList([
      ["Operations on this page", operations.length],
      ["Files on this page", artifacts.length],
      ["Agents listed", uiState.capsules.length]
    ]),
    operationsActions
  );
  grid.append(productPanel, scopePanel);
  const boundary = element("details", "panel");
  boundary.append(element("summary", "", "Technical background"),
    stateList([["Refresh transport",uiState.productState.transport],["Independent watermarks",providerWatermarks.length],["Cross-provider atomic",snapshot?.collection?.cross_provider_atomic]]),
    element("span", "panel-kicker", "FILE ACCESS"),
    element("h2", "", "How these views connect"),
    element("p", "", "These views combine reports from Agent Rocko services. Each service reports its own status and revision; a single snapshot does not mean every service updated at the same instant.")
  );
  stack.append(grid, boundary);
  elements.workspacePanel.replaceChildren(stack);
}

function formatBytes(value) {
  if (!Number.isFinite(value) || value < 0) return "Unavailable";
  if (value < 1024) return `${value} B`;
  const units = ["KiB", "MiB", "GiB", "TiB", "PiB"];
  let amount = value;
  let index = -1;
  do {
    amount /= 1024;
    index += 1;
  } while (amount >= 1024 && index < units.length - 1);
  const digits = amount >= 100 ? 0 : amount >= 10 ? 1 : 2;
  return `${amount.toFixed(digits)} ${units[index]}`;
}

function observeRecordStatus(record) {
  if (record.status === "error") {
    return record.value === null
      ? "unavailable"
      : "refresh failed / last validated retained";
  }
  if (record.status === "suspended") return "suspended / last validated retained";
  return record.status;
}

function observeCardHeader(kicker, title, description, record) {
  const fragment = document.createDocumentFragment();
  const heading = element("div", "operations-card-heading");
  const copy = element("div");
  copy.append(
    element("span", "panel-kicker", kicker),
    element("h2", "", title),
    element("p", "", description)
  );
  const state = element(
    "span",
    `status-chip ${record.status === "error" ? "danger" : record.status === "ready" ? "ready" : "info"}`,
    observeRecordStatus(record)
  );
  heading.append(copy, state);
  fragment.append(heading);
  if (record.error !== null) {
    fragment.append(element(
      "p",
      "operations-inline-warning",
      safeClientError(record.error, "This read failed.")
    ));
  }
  return fragment;
}

function supplementalTruth(section) {
  return stateList([
    ["Source state", section.health.state],
    ["Freshness", section.health.freshness],
    ["Completeness", section.health.completeness],
    ["Rows on this page", section.items.length],
    ["Omitted on this page", section.omitted_item_count],
    ["Additional page", section.page.has_more ? "yes" : "no"],
    ["Safe provider error", section.health.safe_error_code]
  ]);
}

function observeEntityList(items, renderer, emptyText) {
  if (items.length === 0) return workEmptyState("No rows on this page", emptyText);
  const list = element("ol", "operations-entity-list");
  for (const item of items) list.append(renderer(item));
  return list;
}

function renderWorkerObserveCard(record) {
  const card = element("article", "panel operations-observe-card");
  card.append(observeCardHeader(
    "PRIVATE WORKERS",
    "Workers & engines",
    "Background workers managed by Rocko. Some engines do not report every model or resource detail.",
    record
  ));
  const section = record.value?.section;
  if (!section) {
    card.append(record.status === "loading" ? loadingState("Loading background workers…",{element})
      : errorState(record.error instanceof Error?record.error:new Error(record.error||"Could not load background workers"),
          {element,fallback:"Could not read background workers. Use Refresh to try again."}));
    return card;
  }
  card.append(supplementalTruth(section));
  card.append(observeEntityList(section.items, (worker) => {
    const item = element("li", "operations-entity-row");
    const heading = element("div", "operations-entity-heading");
    heading.append(
      element("code", "", worker.worker_id),
      element("span", `status-chip ${worker.state === "ready" || worker.state === "loaded" ? "ready" : worker.has_failure ? "danger" : "info"}`, humanizeToken(worker.state))
    );
    item.append(
      heading,
      workMetadata([
        ["Component", worker.component_id, "work-meta-wide"],
        ["Capability", worker.capability_id, "work-meta-wide"],
        ["Operation", worker.operation_id, "work-meta-wide"],
        ["Generation", worker.generation],
        ["Warm policy", worker.warm_policy],
        ["Cleanup verified", worker.cleanup_verified ? "yes" : "no"],
        ["Updated", formatNanosecondTime(worker.updated_at_ns), "work-meta-wide"]
      ])
    );
    return item;
  }, "No private workers on this page."));
  return card;
}

function renderComponentsObserveCard(record) {
  const card = element("article", "panel operations-observe-card");
  card.append(observeCardHeader(
    "OPTIONAL COMPONENTS",
    "Installed and available engines",
    "Check package and service status here. Manage installations and updates in Models > Install.",
    record
  ));
  const section = record.value?.section;
  if (!section) {
    card.append(record.status === "loading" ? loadingState("Loading installed software…",{element})
      : errorState(record.error instanceof Error?record.error:new Error(record.error||"Could not load installed software"),
          {element,fallback:"Could not read installed software. Use Refresh to try again."}));
    return card;
  }
  card.append(supplementalTruth(section));
  card.append(observeEntityList(section.items, (component) => {
    const item = element("li", "operations-entity-row");
    const heading = element("div", "operations-entity-heading");
    heading.append(
      element("code", "", component.component_id),
      element("span", `status-chip ${component.has_failure ? "danger" : component.update_available ? "warning" : component.installed ? "ready" : ""}`, humanizeToken(component.state))
    );
    item.append(
      heading,
      workMetadata([
        ["Kind", humanizeToken(component.component_kind)],
        ["Installed", component.installed ? "yes" : "no"],
        ["Update available", component.update_available ? "yes" : "no"],
        ["Shared dependency groups", component.shared_dependency_group_count]
      ])
    );
    return item;
  }, "No optional components on this page."));
  return card;
}

function renderRoutesObserveCard(record) {
  const card = element("article", "panel operations-observe-card");
  card.append(observeCardHeader(
    "MODEL ROUTES",
    "Worker and reviewer connections",
    "See each connection’s provider, model, privacy and type. Viewing this list does not test or load a model.",
    record
  ));
  const section = record.value?.section;
  if (!section) {
    card.append(record.status === "loading" ? loadingState("Loading model connections…",{element})
      : errorState(record.error instanceof Error?record.error:new Error(record.error||"Could not load model connections"),
          {element,fallback:"Could not read model connections. Use Refresh to try again."}));
    return card;
  }
  card.append(supplementalTruth(section));
  card.append(observeEntityList(section.items, (route) => {
    const item = element("li", "operations-entity-row");
    const heading = element("div", "operations-entity-heading");
    heading.append(
      element("strong", "", humanizeToken(route.role)),
      element("span", `status-chip ${route.remote_endpoint ? "warning" : "ready"}`, route.remote_endpoint ? "remote endpoint" : "local endpoint")
    );
    item.append(
      heading,
      workMetadata([
        ["Provider", route.provider_id],
        ["Privacy", humanizeToken(route.privacy)],
        ["Model", route.model, "work-meta-wide"]
      ])
    );
    return item;
  }, "No worker or reviewer connections are listed on this page."));
  return card;
}

function renderBrokerObserveCard(record) {
  const card = element("article", "panel operations-observe-card");
  card.append(observeCardHeader(
    "SYSTEM RESOURCES",
    "Resource use",
    "See active work, reserved capacity, and resources awaiting cleanup.",
    record
  ));
  const section = record.value?.section;
  if (!section) {
    card.append(record.status === "loading" ? loadingState("Loading memory and GPU reservations…",{element})
      : errorState(record.error instanceof Error?record.error:new Error(record.error||"Could not load memory and GPU reservations"),
          {element,fallback:"Could not read memory and GPU reservations. Use Refresh to try again."}));
    return card;
  }
  card.append(supplementalTruth(section));
  card.append(observeEntityList(section.items, (resource) => {
    const item = element("li", "operations-entity-row");
    if (resource.entity_kind === "resource_broker") {
      const heading = element("div", "operations-entity-heading");
      heading.append(
        element("code", "", resource.broker_id),
        element("span", "status-chip ready", "broker")
      );
      item.append(
        heading,
        workMetadata([
          ["Revision", resource.revision],
          ["Active", resource.active_count],
          ["Cleanup required", resource.cleanup_required_count],
          ["Processes", resource.active_process_count],
          ["Activities", resource.active_activity_count],
          ["Provider quotas", resource.provider_quota_count],
          ["Quota reservations", resource.provider_quota_reservation_count]
        ])
      );
      return item;
    }
    const heading = element("div", "operations-entity-heading");
    heading.append(
      element("code", "", resource.lease_id),
      element("span", `status-chip ${resource.state === "active" ? "ready" : resource.state === "cleanup_required" ? "danger" : "warning"}`, humanizeToken(resource.state))
    );
    item.append(
      heading,
      workMetadata([
        ["Operation", resource.operation_id, "work-meta-wide"],
        ["Workload", resource.workload_id, "work-meta-wide"],
        ["Kind", resource.workload_kind],
        ["Admission", resource.admission_class],
        ["Preemptible", resource.preemptible ? "yes" : "no"],
        ["Expires", formatNanosecondTime(resource.expires_at_ns), "work-meta-wide"]
      ])
    );
    return item;
  }, "No Agent Rocko resource reservations are listed on this page."));
  return card;
}

function renderHostObserveCard(record) {
  const card = element("article", "panel operations-observe-card");
  card.append(observeCardHeader(
    "HOST OBSERVATION",
    "Host resources",
    "CPU, memory, processes, disk, and network activity. GPU memory appears when available; an unknown reading does not mean zero use.",
    record
  ));
  const host = record.value;
  if (host === null) {
    card.append(record.status === "loading" ? loadingState("Loading this computer's resources…",{element})
      : errorState(record.error instanceof Error?record.error:new Error(record.error||"Could not load this computer's resources"),
          {element,fallback:"Could not read this computer's resources. Use Refresh to try again."}));
    return card;
  }
  if (host.state === "unavailable") {
    card.append(workEmptyState(
      "Host observer unavailable",
      "The source explicitly reported unavailable state and unknown freshness."
    ));
    return card;
  }
  const devices = Object.entries(host.vram_used_bytes_by_device);
  card.append(stateList([
    ["Source state", host.state],
    ["Freshness", host.freshness],
    ["Observed", formatNanosecondTime(host.observed_at_ns)],
    ["Logical CPUs", host.logical_cpu_count],
    ["RAM available", formatBytes(host.ram_available_bytes)],
    ["RAM total", formatBytes(host.ram_total_bytes)],
    ["Process count", host.process_count],
    ["Disk read cumulative", formatBytes(host.disk_read_bytes_cumulative)],
    ["Disk write cumulative", formatBytes(host.disk_write_bytes_cumulative)],
    ["Network receive cumulative", formatBytes(host.network_receive_bytes_cumulative)],
    ["Network send cumulative", formatBytes(host.network_send_bytes_cumulative)]
  ]));
  if (devices.length === 0) {
    card.append(workEmptyState(
      "Live GPU/VRAM observation unavailable",
      "No qualified device rows were supplied. This page does not infer GPU count, total VRAM, utilization, temperature, power, or driver state."
    ));
  } else {
    const list = element("ul", "operations-entity-list");
    for (const [device, usedBytes] of devices) {
      const item = element("li", "operations-entity-row operations-device-row");
      item.append(element("code", "", device), element("strong", "", `${formatBytes(usedBytes)} used`));
      list.append(item);
    }
    card.append(list);
  }
  return card;
}

function renderOperationsObserveSnapshot(observeState, refresh) {
  const stack = element("section", "work-stack operations-observe-stack");
  const header = element("section", "panel operations-observe-header");
  const heading = element("div", "operations-card-heading");
  const copy = element("div");
  copy.append(
    element("span", "panel-kicker", "LIVE UPDATES"),
    element("h2", "", "Operational inventory"),
    element("p", "", "Check running jobs, loaded models and system resources. Status refreshes while this workspace is open.")
  );
  const button = element(
    "button",
    "button secondary",
    observeState.status === "loading" ? "Refreshing..." : "Refresh now"
  );
  button.type = "button";
  button.disabled = observeState.status === "loading";
  button.dataset.focusKey = "operations.observe.refresh";
  button.addEventListener("click", () => refresh({ replaceActive: true }));
  heading.append(copy, button);
  header.append(
    heading,
    stateList([
      ["Workspace state", observeState.status],
      ["Last completed read", observeState.updatedAtMs === null
        ? "not yet"
        : UPDATE_TIME_FORMATTER.format(new Date(observeState.updatedAtMs))],
      ["More results", "Use each section’s page controls"]
    ])
  );
  const grid = element("section", "operations-observe-grid");
  grid.append(
    renderWorkerObserveCard(observeState.providers["private-workers"]),
    renderComponentsObserveCard(observeState.providers["optional-components"]),
    renderRoutesObserveCard(observeState.providers["model-routes"]),
    renderBrokerObserveCard(observeState.providers["global-resources"]),
    renderHostObserveCard(observeState.host)
  );
  stack.append(header, grid);
  elements.workspacePanel.replaceChildren(stack);
}

function renderOperationsObserve() {
  const record = () => ({ status: "idle", value: null, error: null });
  const observeState = {
    status: "loading",
    updatedAtMs: null,
    providers: {
      "private-workers": record(),
      "optional-components": record(),
      "model-routes": record(),
      "global-resources": record()
    },
    host: record()
  };
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let activeController = null;
  let refreshPromise = null;

  const draw = () => {
    if (mounted) renderOperationsObserveSnapshot(observeState, refresh);
  };

  const readRecord = async (target, read, selectedEpoch, controller) => {
    target.status = target.value === null ? "loading" : "refreshing";
    target.error = null;
    try {
      const value = await read();
      if (
        !mounted ||
        suspended ||
        controller.signal.aborted ||
        selectedEpoch !== epoch
      ) return;
      target.value = value;
      target.status = "ready";
      target.error = null;
    } catch (error) {
      if (controller.signal.aborted || !mounted || selectedEpoch !== epoch) return;
      target.status = "error";
      target.error = error;
    }
  };

  // poll2: poll is true for the timer's reload (a timed read's own publication); Refresh, the first read and the tab's
  // return are not.
  function refresh({ replaceActive = false, poll = false } = {}) {
    if (!mounted || suspended) return Promise.resolve(observeState);
    if (refreshPromise !== null && !replaceActive) return refreshPromise;
    if (replaceActive) {
      epoch += 1;
      activeController?.abort();
      refreshPromise = null;
    }
    const selectedEpoch = ++epoch;
    const controller = new AbortController();
    activeController = controller;
    observeState.status = "loading";
    draw();
    const reads = [
      ...Object.entries(observeState.providers).map(([providerId, target]) =>
        readRecord(
          target,
          () => operationsClient.readSupplemental(providerId, {
            limit: 25,
            signal: controller.signal,
            poll: poll === true
          }),
          selectedEpoch,
          controller
        )
      ),
      readRecord(
        observeState.host,
        () => operationsClient.readHostResources({ signal: controller.signal, poll: poll === true }),
        selectedEpoch,
        controller
      )
    ];
    const read = Promise.all(reads).then(() => {
      if (
        !mounted ||
        suspended ||
        controller.signal.aborted ||
        selectedEpoch !== epoch
      ) return observeState;
      const records = [...Object.values(observeState.providers), observeState.host];
      observeState.status = records.some((item) => item.status === "error")
        ? records.some((item) => item.value !== null) ? "partial" : "unavailable"
        : "ready";
      observeState.updatedAtMs = Date.now();
      draw();
      return observeState;
    });
    const tracked = read.finally(() => {
      if (activeController === controller) activeController = null;
      if (refreshPromise === tracked) refreshPromise = null;
    });
    refreshPromise = tracked;
    return tracked;
  }

  draw();
  refresh();
  return {
    dispose() {
      mounted = false;
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
      observeState.status = "suspended";
      for (const item of [...Object.values(observeState.providers), observeState.host]) {
        if (item.value !== null) item.status = "suspended";
      }
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      refresh();
    },
    onProductState(state) {
      if (!mounted || suspended) return;
      refresh({ poll: state?.polled === true });
    }
  };
}

function humanizeToken(value) {
  return formatValue(value).replaceAll("_", " ");
}

function formatNanosecondTime(value) {
  const date = new Date(value / 1_000_000);
  return Number.isNaN(date.getTime()) ? "Unavailable" : WORK_TIME_FORMATTER.format(date);
}

function operationStateTone(state) {
  if (state === "completed") return "ready";
  if (["failed", "cancelled"].includes(state)) return "danger";
  if (["paused", "cancel_requested", "indeterminate"].includes(state)) return "warning";
  return "info";
}

function capsuleStateTone(state) {
  if (state === "active") return "ready";
  if (["failed", "cancelled"].includes(state)) return "danger";
  if (["waiting", "paused", "passivated"].includes(state)) return "warning";
  return "info";
}

function workMetadata(entries) {
  const list = element("dl", "work-card-meta");
  for (const [label, value, className = ""] of entries) {
    const row = element("div", className);
    row.append(element("dt", "", label), element("dd", "", formatValue(value)));
    list.append(row);
  }
  return list;
}

function workEmptyState(title, description) {
  const empty = element("div", "work-empty-state");
  empty.append(element("strong", "", title), element("p", "", description));
  return empty;
}

function safeClientError(error, fallback) {
  return formatDebugError(error, fallback);
}

function jobProgressText(job) {
  if (job.progress.truth !== "known") return humanizeToken(job.progress.truth);
  return `${Math.round(job.progress.fraction * 100)}%`;
}

function renderOperationDetailPanel(detailState, refreshSelected, cancelSelected) {
  const panel = element("section", "panel operation-detail-panel");
  panel.setAttribute("aria-labelledby", "work-operation-detail-title");
  const title = element("h2", "", "Selected operation detail");
  title.id = "work-operation-detail-title";
  panel.append(
    element("span", "panel-kicker", "JOB DETAILS"),
    title,
    element("p", "", "Check one job’s status here. You can cancel it only if you own it.")
  );
  if (detailState.operationId === null) {
    panel.append(workEmptyState(
      "Choose an operation to inspect",
      "Only summaries with at most 100 normalized jobs are opened in this browser tranche."
    ));
    return panel;
  }
  if (detailState.status === "bounded") {
    panel.append(workEmptyState(
      "Exact detail held at the browser boundary",
      `${detailState.jobCount} jobs exceeds this tranche's 100-job detail policy. The page summary remains canonical; bounded server-side job paging is required before this larger snapshot is mounted.`
    ));
    return panel;
  }
  if (detailState.status === "loading" && detailState.value === null) {
    panel.append(workEmptyState(
      "Loading the latest job status…",
      `Loading ${detailState.operationId} through the canonical Operations service.`
    ));
    return panel;
  }
  if (detailState.status === "error" && detailState.value === null) {
    const failure = workEmptyState(
      "Operation detail unavailable",
      safeClientError(detailState.error, "The job status could not be loaded.")
    );
    const retry = element("button", "button secondary", "Retry exact read");
    retry.type = "button";
    retry.dataset.focusKey = "work.operation-detail.retry";
    retry.addEventListener("click", refreshSelected);
    failure.append(retry);
    panel.append(failure);
    return panel;
  }

  const value = detailState.value;
  const snapshot = value?.snapshot;
  if (!snapshot) {
    panel.append(workEmptyState(
      "Operation detail unavailable",
      "No current status was returned for this item."
    ));
    return panel;
  }
  const header = element("div", "operation-detail-header");
  const identity = element("div", "work-card-identity");
  identity.append(
    element("span", "work-card-label", "Operation"),
    element("code", "work-card-id", snapshot.operation_id)
  );
  const actions = element("div", "operation-detail-actions");
  actions.append(
    element(
      "span",
      `status-chip ${operationStateTone(snapshot.state)}`,
      humanizeToken(snapshot.state)
    )
  );
  const refresh = element(
    "button",
    "button secondary",
    detailState.status === "loading" ? "Refreshing..." : "Refresh detail"
  );
  refresh.type = "button";
  refresh.disabled = detailState.status === "loading";
  refresh.dataset.focusKey = "work.operation-detail.refresh";
  refresh.addEventListener("click", refreshSelected);
  actions.append(refresh);
  header.append(identity, actions);
  panel.append(
    header,
    stateList([
      ["Owner", snapshot.owner_id],
      ["Source authority", snapshot.source_authority],
      ["Mode", humanizeToken(snapshot.mode)],
      ["Lifecycle phase", humanizeToken(snapshot.phase)],
      ["Jobs in exact snapshot", snapshot.jobs.length],
      ["Event cursor", snapshot.event_cursor],
      ["Updated", formatNanosecondTime(snapshot.updated_at_ns)],
      ["Read state", detailState.status === "error"
        ? "refresh failed / last validated detail retained"
        : detailState.status]
    ])
  );

  if (isActiveOperationState(snapshot.state)) {
    const control = element("section", "operation-detail-section");
    control.append(element("h3", "", "Owner-checked cancellation"), element("p", "", "Enter the job ID and review the job before cancelling. Repeating the same cancellation will not duplicate it; Agent Rocko checks that you own the job."));
    const confirmation = element("input", "creator-input"); confirmation.placeholder = snapshot.operation_id; confirmation.maxLength = 256;
    confirmation.setAttribute("aria-label", `Exact operation ID to cancel ${snapshot.operation_id}`);
    const reviewCancel = element("button", "button secondary", "Review cancel"); reviewCancel.type = "button";
    const executeCancel = element("button", "button danger", "Cancel reviewed operation"); executeCancel.type = "button"; executeCancel.disabled = true;
    const controlNotice = element("p", "creator-field-help", "No cancellation has been sent.");
    let reviewedOperationId = null;
    confirmation.addEventListener("input", () => { reviewedOperationId = null; executeCancel.disabled = true; controlNotice.textContent = "Confirmation changed. Review cancellation again."; });
    reviewCancel.addEventListener("click", () => {
      if (confirmation.value.trim() !== snapshot.operation_id) { controlNotice.textContent = `Type ${snapshot.operation_id} exactly.`; return; }
      reviewedOperationId = snapshot.operation_id; executeCancel.disabled = false; controlNotice.textContent = `Reviewed exact target ${snapshot.operation_id}. Nothing has been sent yet.`;
    });
    executeCancel.addEventListener("click", async () => {
      if (reviewedOperationId !== snapshot.operation_id || confirmation.value.trim() !== snapshot.operation_id) { executeCancel.disabled = true; controlNotice.textContent = "The reviewed target is stale. Review it again."; return; }
      reviewCancel.disabled = true; executeCancel.disabled = true; confirmation.disabled = true; control.setAttribute("aria-busy", "true"); controlNotice.textContent = "Requesting owner-checked cancellation…";
      try { const result = await cancelSelected(snapshot.operation_id); controlNotice.textContent = `Cancellation ${result.control_receipt?.outcome || "completed"}; state ${result.operation?.state || "updated"}.`; }
      catch (error) { controlNotice.textContent = safeClientError(error, "Cancellation failed."); reviewCancel.disabled = false; confirmation.disabled = false; reportBrowserError("operation cancellation", error); }
      finally { control.removeAttribute("aria-busy"); }
    });
    const controlActions = element("div", "operation-detail-actions"); controlActions.append(reviewCancel, executeCancel);
    control.append(confirmation, controlActions, controlNotice); panel.append(control);
  }

  if (detailState.error !== null && detailState.value !== null) {
    panel.append(element(
      "p",
      "operations-inline-warning",
      `Refresh failed; last validated detail retained. ${safeClientError(detailState.error, "")}`
    ));
  }

  const lifecycle = element("section", "operation-detail-section");
  lifecycle.append(element("h3", "", "Canonical lifecycle"));
  const lifecycleList = element("ol", "operation-lifecycle-list");
  for (const step of snapshot.lifecycle) {
    const item = element("li", "operation-lifecycle-step");
    item.append(
      element("span", `status-chip ${step.state === "completed" ? "ready" : step.state === "failed" ? "danger" : ""}`.trim(), humanizeToken(step.state)),
      element("strong", "", humanizeToken(step.phase)),
      element("small", "", step.reason_code === null
        ? step.observed_at_ns === null ? "Not observed" : formatNanosecondTime(step.observed_at_ns)
        : step.reason_code)
    );
    lifecycleList.append(item);
  }
  lifecycle.append(lifecycleList);

  const jobs = element("section", "operation-detail-section");
  jobs.append(element("h3", "", "Normalized jobs"));
  if (snapshot.jobs.length === 0) {
    jobs.append(workEmptyState(
      "No normalized jobs",
      "No task status is available for this job yet."
    ));
  } else {
    const jobList = element("ol", "work-list operation-job-list");
    for (const job of snapshot.jobs) {
      const item = element("li", "work-card operation-job-card");
      const jobHeader = element("header", "work-card-header");
      const jobIdentity = element("div", "work-card-identity");
      jobIdentity.append(
        element("span", "work-card-label", "Job"),
        element("code", "work-card-id", job.job_id)
      );
      jobHeader.append(
        jobIdentity,
        element("span", `status-chip ${operationStateTone(job.state)}`, job.state === "waiting_children" ? "Waiting for team" : humanizeToken(job.state))
      );
      item.append(
        jobHeader,
        workMetadata([
          ["Phase", humanizeToken(job.phase)],
          ["Attempt", job.attempt],
          ["Progress", jobProgressText(job)],
          ["Timeout truth", humanizeToken(job.timeout_truth)],
          ["Cancellation status", humanizeToken(job.cancellation_truth)],
          ["Cleanup status", humanizeToken(job.cleanup_truth)],
          ["Outputs", job.output_artifact_ids.length],
          ["Owner", job.owner_id, "work-meta-wide"],
          ["Updated", formatNanosecondTime(job.updated_at_ns), "work-meta-wide"]
        ])
      );
      if (job.failure !== null) {
        const failure = element("p", "work-card-failure");
        failure.append(
          element("strong", "", job.failure.code),
          element("span", "", job.failure.message)
        );
        item.append(failure);
      }
      jobList.append(item);
    }
    jobs.append(jobList);
  }

  const events = element("section", "operation-detail-section");
  const eventPage = value.event_page;
  events.append(
    element("h3", "", "First bounded event page"),
    element(
      "p",
      "",
      `${eventPage.events.length} events loaded after cursor ${eventPage.after_cursor}. ${eventPage.has_more ? "More events exist; this panel does not claim a complete history." : "No additional events were reported for this page."}`
    )
  );
  if (eventPage.events.length > 0) {
    const eventList = element("ol", "operation-event-list");
    for (const event of eventPage.events) {
      const item = element("li", "operation-event-row");
      item.append(
        element("code", "", String(event.cursor)),
        element("strong", "", event.event_type),
        element("span", "", humanizeToken(event.phase)),
        element("time", "", formatNanosecondTime(event.occurred_at_ns))
      );
      eventList.append(item);
    }
    events.append(eventList);
  }
  panel.append(lifecycle, jobs, events);
  return panel;
}

function renderWorkActiveSnapshot(detailState, selectOperation, refreshSelected, cancelSelected, inventoryState, navigatePage, suspended) {
  const stack = element("div", "work-stack");
  const section = inventoryState.section;
  const operations = [...(section?.operations || [])].sort((a,b) => Number(b.updated_at_ns)-Number(a.updated_at_ns));
  const omitted = section?.omitted_item_count || 0;
  const activeOnPage = operations.filter((operation) =>
    isActiveOperationState(operation.state)
  ).length;

  const summary = element("section", "panel work-summary-panel");
  summary.setAttribute("aria-labelledby", "work-active-summary-title");
  const summaryTitle = element("h2", "", "Tasks");
  summaryTitle.id = "work-active-summary-title";
  const updated = element("p", "work-updated", inventoryState.updatedAtMs === null
    ? "Waiting for work history"
    : `Page read at ${new Date(inventoryState.updatedAtMs).toLocaleTimeString()}`);
  const readDetails = element("details", "creator-advanced");
  readDetails.open = inventoryState.readDetailsOpen === true;
  readDetails.addEventListener("toggle", () => {
    if (readDetails.isConnected) inventoryState.readDetailsOpen = readDetails.open;
  });
  readDetails.append(element("summary", "", "Read details"));
  summary.append(
    element("span", "panel-kicker", `PAGE ${inventoryState.pageNumber}`),
    summaryTitle,
    element(
      "p",
      "",
      "Browse tasks and open one to see its progress and results."
    ),
    updated,
    element("p", "", `${operations.length} tasks on this page; ${activeOnPage} active or needing attention.`)
  );
  readDetails.append(
    stateList([
      ["Client state", suspended ? "suspended" : inventoryState.loading ? "loading" : inventoryState.error ? "error" : section ? "ready" : "loading"],
      ["Provider health", section?.health?.state],
      ["Provider completeness", section?.health?.completeness],
      ["Summaries on this page", operations.length],
      ["Active or attention states on this page", activeOnPage],
      ["Omitted while reading this page", omitted],
      ["Additional pages", section?.page?.has_more ? "yes" : "no"],
      ["Safe provider error", section?.health?.safe_error_code]
    ])
  );
  summary.append(readDetails);
  const pageActions = element("div", "operation-summary-actions");
  for (const [label, action, unavailable] of [
    ["Previous", "previous", inventoryState.history.length === 0],
    ["Next", "next", !section?.page?.has_more],
    ["First page", "first", inventoryState.pageNumber === 1],
    ["Refresh page", "refresh", false]
  ]) {
    const control = element("button", "button secondary", label);
    control.type = "button";
    control.disabled = unavailable || inventoryState.loading || suspended;
    control.addEventListener("click", () => navigatePage(action));
    pageActions.append(control);
  }
  summary.append(pageActions, element("p", "", "This page shows its most recently updated tasks first. Previous and Next browse pages by task ID, so later pages may also contain recent work."));
  if (inventoryState.loading) summary.append(element("p", "", "Reading page…"));
  if (inventoryState.error) {
    const error = element("p", "inline-error", "Could not load the requested page. The previous page is still shown; try again using the page controls.");
    error.setAttribute("role", "status");
    summary.append(error);
  }
  stack.append(summary);

  const inventory = element("section", "panel work-inventory-panel");
  inventory.setAttribute("aria-labelledby", "work-active-list-title");
  const inventoryTitle = element("h2", "", "Tasks on this page");
  inventoryTitle.id = "work-active-list-title";
  inventory.append(
    element("span", "panel-kicker", "CURRENT PAGE"),
    inventoryTitle,
    element(
      "p",
      "",
      "Open a task to see its progress and results."
    )
  );
  if (section === null) {
    inventory.append(workEmptyState(
      "Connecting to product state",
      "Job summaries will appear when status finishes loading."
    ));
  } else if (operations.length === 0) {
    inventory.append(workEmptyState(
      section.health?.state === "unavailable"
        ? "Task history is unavailable"
        : "No tasks on this page",
      section.health?.state === "unavailable"
        ? "Task status could not be read. Refresh this page to check again."
        : "No items on this page. Older work may appear on other pages."
    ));
  } else {
    const list = element("ol", "work-list");
    list.setAttribute("aria-label", "Tasks on this page");
    for (const operation of operations) {
      const selected = operation.operation_id === detailState.operationId;
      const item = element(
        "li",
        `work-card operation-card${selected ? " selected" : ""}`
      );
      const header = element("header", "work-card-header");
      const identity = element("div", "work-card-identity");
      identity.append(
        element("span", "work-card-label", "Job"),
        element("strong", "work-card-id", operation.title || operation.name || `Task · ${formatNanosecondTime(operation.updated_at_ns)}`)
      );
      identity.title=`Job ID: ${operation.operation_id}`;
      header.append(
        identity,
        element(
          "span",
          `status-chip ${operationStateTone(operation.state)}`,
          humanizeToken(operation.state)
        )
      );
      item.append(
        header,
        workMetadata([
          ["Phase", humanizeToken(operation.phase)],
          ["Jobs", operation.job_count],
          ["Failed jobs", operation.failed_job_count],
          ["Outputs", operation.output_artifact_count],
          ["Updated", formatNanosecondTime(operation.updated_at_ns), "work-meta-wide"]
        ])
      );
      const jobDetails=element("details","wo-details");jobDetails.append(element("summary","","Job IDs and source"),workMetadata([["Job ID",operation.operation_id],["Source",operation.source_authority],["Mode",humanizeToken(operation.mode)]]));item.append(jobDetails);
      if (operation.failure_code !== null) {
        const failure = element("p", "work-card-failure");
        failure.append(element("strong", "", "Failure code"), element("code", "", operation.failure_code));
        item.append(failure);
      }
      const readRow = element("div", "operation-summary-actions");
      if (operation.job_count <= 100) {
        const inspect = element(
          "button",
          selected ? "button primary" : "button secondary",
          selected ? "Selected" : "Open details"
        );
        inspect.type = "button";
        inspect.dataset.focusKey = `work.operation.${operation.operation_id}`;
        inspect.setAttribute("aria-pressed", String(selected));
        inspect.addEventListener("click", () => selectOperation(operation));
        readRow.append(inspect);
      } else {
        readRow.append(element(
          "small",
          "operations-bound-note",
          `${operation.job_count} jobs: exact detail waits for bounded server-side job paging.`
        ));
      }
      item.append(readRow);
      list.append(item);
    }
    inventory.append(list);
  }
  stack.append(inventory);
  stack.append(renderOperationDetailPanel(detailState, refreshSelected, cancelSelected));
  elements.workspacePanel.replaceChildren(stack);
}

function renderWorkActive() {
  const inventoryState = {
    section: uiState.productState.snapshot?.operations || null,
    error: null, loading: false,
    updatedAtMs: uiState.productState.updatedAtMs ?? null,
    pageNumber: 1, cursor: null, history: [], readDetailsOpen: false
  };
  let inventoryController = null;
  let inventoryEpoch = 0;

  function stopInventory() {
    inventoryEpoch += 1;
    inventoryController?.abort();
    inventoryController = null;
    inventoryState.loading = false;
  }

  async function navigatePage(action) {
    if (!mounted || suspended || inventoryState.loading) return;
    let cursor = inventoryState.cursor;
    if (action === "next") {
      if (!inventoryState.section?.page?.has_more) return;
      cursor = inventoryState.section.page.next_operation_id;
    } else if (action === "previous") {
      if (!inventoryState.history.length) return;
      cursor = inventoryState.history[inventoryState.history.length - 1];
    } else if (action === "first") {
      if (inventoryState.pageNumber === 1) return;
      cursor = null;
    } else if (action !== "refresh") return;
    const selectedEpoch = ++inventoryEpoch;
    const controller = new AbortController();
    inventoryController = controller;
    inventoryState.loading = true;
    inventoryState.error = null;
    draw();
    try {
      const section = await operationsClient.readInventory({
        afterOperationId: cursor, limit: 25, signal: controller.signal
      });
      if (!mounted || suspended || controller.signal.aborted || selectedEpoch !== inventoryEpoch) return;
      if (action === "next") {
        inventoryState.history.push(inventoryState.cursor);
        if (inventoryState.history.length > 128) inventoryState.history.shift();
        inventoryState.pageNumber += 1;
      } else if (action === "previous") {
        inventoryState.history.pop();
        inventoryState.pageNumber -= 1;
      } else if (action === "first") {
        inventoryState.history = [];
        inventoryState.pageNumber = 1;
      }
      if (cursor !== inventoryState.cursor) {
        activeController?.abort();
        activeController = null;
        refreshPromise = null;
        epoch += 1;
        Object.assign(detailState, {
          operationId: null, jobCount: 0, status: "idle", value: null, error: null
        });
      }
      inventoryState.cursor = cursor;
      inventoryState.section = section;
      inventoryState.updatedAtMs = Date.now();
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || selectedEpoch !== inventoryEpoch) return;
      inventoryState.error = error;
    } finally {
      if (mounted && selectedEpoch === inventoryEpoch) {
        inventoryController = null;
        inventoryState.loading = false;
        draw();
      }
    }
  }

  const detailState = {
    operationId: null,
    jobCount: 0,
    status: "idle",
    value: null,
    error: null
  };
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let activeController = null;
  let refreshPromise = null;

  const draw = () => {
    if (!mounted) return;
    renderWorkActiveSnapshot(detailState, selectOperation, refreshSelected, cancelSelected, inventoryState, navigatePage, suspended);
  };

  const readSelected = () => {
    if (
      !mounted ||
      suspended ||
      detailState.operationId === null ||
      detailState.status === "bounded"
    ) {
      return Promise.resolve(detailState.value);
    }
    if (refreshPromise !== null) return refreshPromise;
    const selectedEpoch = ++epoch;
    const selectedId = detailState.operationId;
    const controller = new AbortController();
    activeController = controller;
    detailState.status = "loading";
    detailState.error = null;
    draw();
    const read = operationsClient.readOperation(selectedId, {
      afterCursor: 0,
      limit: 100,
      signal: controller.signal
    }).then((value) => {
      if (
        !mounted ||
        suspended ||
        controller.signal.aborted ||
        selectedEpoch !== epoch ||
        detailState.operationId !== selectedId
      ) {
        return detailState.value;
      }
      if (value.snapshot.jobs.length > 100) {
        detailState.jobCount = value.snapshot.jobs.length;
        detailState.value = null;
        detailState.status = "bounded";
        detailState.error = null;
        draw();
        return null;
      }
      detailState.value = value;
      detailState.status = "ready";
      detailState.error = null;
      draw();
      return value;
    }).catch((error) => {
      if (
        controller.signal.aborted ||
        !mounted ||
        selectedEpoch !== epoch ||
        detailState.operationId !== selectedId
      ) {
        return detailState.value;
      }
      detailState.status = "error";
      detailState.error = error;
      draw();
      return detailState.value;
    });
    const tracked = read.finally(() => {
      if (activeController === controller) activeController = null;
      if (refreshPromise === tracked) refreshPromise = null;
    });
    refreshPromise = tracked;
    return tracked;
  };

  function selectOperation(operation) {
    if (!mounted || suspended) return;
    activeController?.abort();
    activeController = null;
    refreshPromise = null;
    epoch += 1;
    const selectedId = operation.operation_id;
    const reveal = () => {
      if (!mounted || suspended || detailState.operationId !== selectedId || selectedEpoch !== epoch) return;
      const panel = elements.workspacePanel.querySelector(".operation-detail-panel");
      if (!panel) return;
      panel.tabIndex = -1;
      panel.focus({ preventScroll: true });
      panel.scrollIntoView({ block: "start", behavior: "instant" });
    };
    detailState.operationId = selectedId;
    detailState.jobCount = operation.job_count;
    detailState.value = null;
    detailState.error = null;
    detailState.status = operation.job_count > 100 ? "bounded" : "loading";
    draw();
    const pending = detailState.status !== "bounded" ? readSelected() : null;
    const selectedEpoch = epoch;
    pending?.then(reveal);
    reveal();
  }

  function refreshSelected() {
    return readSelected();
  }

  async function cancelSelected(operationId) {
    if (!mounted || suspended || operationId !== detailState.operationId) throw new Error("Selected operation changed before cancellation");
    const result = await governanceClient.cancelOperation(operationId, browserCommandId("operation-cancel"));
    await readSelected();
    return result;
  }

  draw();
  return {
    dispose() {
      mounted = false;
      stopInventory();
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      stopInventory();
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
      if (detailState.value !== null) detailState.status = "suspended";
      draw();
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      draw();
      if (detailState.operationId !== null && detailState.status !== "bounded") {
        readSelected();
      }
    },
    onProductState() {
      if (!mounted || suspended || inventoryState.loading || inventoryState.pageNumber !== 1) return;
      const section = uiState.productState.snapshot?.operations;
      if (!section || section.page?.after_operation_id !== null) return;
      inventoryState.section = section;
      inventoryState.updatedAtMs = uiState.productState.updatedAtMs ?? null;
      const summaries = section.operations || [];
      if (detailState.operationId !== null) {
        const summary = summaries.find(
          (operation) => operation.operation_id === detailState.operationId
        );
        if (!summary) {
          activeController?.abort();
          activeController = null;
          refreshPromise = null;
          epoch += 1;
          detailState.operationId = null;
          detailState.jobCount = 0;
          detailState.status = "idle";
          detailState.value = null;
          detailState.error = null;
        } else if (summary.job_count > 100) {
          activeController?.abort();
          activeController = null;
          refreshPromise = null;
          epoch += 1;
          detailState.jobCount = summary.job_count;
          detailState.status = "bounded";
          detailState.value = null;
          detailState.error = null;
        } else {
          detailState.jobCount = summary.job_count;
        }
      }
      draw();
      if (detailState.operationId !== null && detailState.status !== "bounded") {
        readSelected();
      }
    }
  };
}

function capsuleDirectoryStatusText() {
  if (uiState.capsuleDirectory.error) return "Refresh failed; last validated directory retained";
  if (uiState.capsuleDirectory.status === "loading") return "Refreshing agents";
  if (uiState.capsuleDirectory.status === "unavailable") return "Unavailable";
  if (uiState.capsuleDirectory.truncated) return "Showing part of the agent directory; more agents are available";
  if (uiState.capsuleDirectory.status === "ready") return "Agent directory loaded";
  return "Waiting for product state";
}

function renderWorkOrchestrators() {
  const stack = element("div", "work-stack");
  let storage;try{storage=window.localStorage;}catch{storage=null;}
  const ordered=agentPickerRows(uiState.capsules,{masterId:uiState.masterCapsuleId,selectedId:uiState.selectedCapsuleId,
    visits:readAgentVisits(storage),showAll:true,label:capsuleLabel}).flatMap(group=>group.items);
  const rank=new Map(ordered.map((item,index)=>[item.capsule_id,index]));
  const hierarchy = buildCapsuleHierarchy(uiState.capsules,{compare:(a,b)=>rank.get(a.capsule_id)-rank.get(b.capsule_id)});

  const summary = element("section", "panel work-summary-panel");
  summary.setAttribute("aria-labelledby", "work-orchestrator-summary-title");
  const summaryTitle = element("h2", "", "Your agents");
  summaryTitle.id = "work-orchestrator-summary-title";
  const updated = element("p", "work-updated", productUpdatedText(uiState.productState));
  updated.dataset.productStateUpdated = "true";
  summary.append(
    element("span", "panel-kicker", "AGENT DIRECTORY"),
    summaryTitle,
    element(
      "p",
      "",
      "See Rocko and the agents it coordinates. Open Chat to talk to an agent; this directory shows their saved relationships."
    ),
    updated,
    stateList([["Main agent", uiState.masterCapsuleId ? "Rocko" : "Starting…"], ["Other agents on this page", hierarchy.filter(row=>row.capsule.capsule_id!==uiState.masterCapsuleId).length]])
  );
  const directoryDetails = element("details");
  directoryDetails.append(element("summary", "", "Directory status and IDs"), stateList([
      ["Directory state", capsuleDirectoryStatusText()],
      ["Provider health", uiState.capsuleDirectory.providerHealth?.state],
      ["Coordinator", uiState.masterCapsuleId || "Loading…"],
      ["Agent names", uiState.capsuleNamesError ? "Names unavailable; showing IDs. Reload to try again." : "From your authorized agent directory"],
      ["Continuation pages read", uiState.capsuleDirectory.continuationPages],
      ["More capsules may exist", uiState.capsuleDirectory.truncated ? "yes" : "no"],
      ["Safe provider error", uiState.capsuleDirectory.providerHealth?.safe_error_code]
    ])
  );
  summary.append(directoryDetails); stack.append(summary);
  if(uiState.masterCapsuleId&&!hierarchy.some(row=>row.capsule.capsule_id===uiState.masterCapsuleId)) {
    const openRocko=element("button","button secondary","Open Rocko’s chat");openRocko.type="button";
    openRocko.addEventListener("click",()=>{uiState.selectedCapsuleId=uiState.masterCapsuleId;uiState.selectedCapsuleIdentity=null;navigate("chat","conversation");});
    summary.append(openRocko);
  }

  const directory = element("section", "panel work-inventory-panel");
  directory.setAttribute("aria-labelledby", "work-orchestrator-list-title");
  const directoryTitle = element("h2", "", "Agents and their team leaders");
  directoryTitle.id = "work-orchestrator-list-title";
  directory.append(
    element("span", "panel-kicker", "AGENTS"),
    directoryTitle,
    element(
      "p",
      "",
      "Indented agents belong to the team leader above them. Waiting and recent agents appear first within each group. Search by name or ID."
    )
  );
  if (hierarchy.length === 0) {
    directory.append(workEmptyState(
      uiState.capsuleDirectory.status === "unavailable"
        ? "Agent directory unavailable"
        : "No agents shown yet",
      uiState.capsuleDirectory.status === "unavailable"
        ? "The agent list could not be read. Refresh this page to try again."
        : "Agents appear here after their setup is saved. Start in Chat to ask Rocko for help."
    ));
  } else {
    const list = element("ol", "work-list capsule-list");
    list.setAttribute("aria-label", "Agent relationships");
    const filter = element("input", "creator-input"); filter.type = "search";
    filter.setAttribute("aria-label", "Find an agent by name or ID"); filter.placeholder = "Find an agent by name or ID";
    filter.value = uiState.workAgentFilter; filter.maxLength = 128;
    const matches = element("p", "creator-help");
    const applyFilter = () => {
      uiState.workAgentFilter = filter.value;
      const query = filter.value.trim().toLocaleLowerCase(); let count = 0;
      for (const item of list.children) { item.hidden = !item.dataset.searchText.includes(query); if (!item.hidden) count += 1; }
      matches.textContent = `${count} of ${hierarchy.length} agents in this directory view`;
    };
    filter.addEventListener("input", applyFilter); directory.append(filter, matches);
    for (const { capsule, depth, parentLoaded } of hierarchy) {
      const item = element(
        "li",
        `work-card capsule-card capsule-depth-${Math.min(depth, 8)}`
      );
      item.dataset.searchText = `${capsuleLabel(capsule)} ${capsule.capsule_id}`.toLocaleLowerCase();
      const header = element("header", "work-card-header");
      const identity = element("div", "work-card-identity");
      identity.append(
        element(
          "span",
          "work-card-label",
          capsule.capsule_kind === "master_orchestrator" ? "Coordinator" : "Delegated agent"
        ),
        element("strong", "work-card-id", capsuleLabel(capsule))
      );
      header.append(
        identity,
        element(
          "span",
          `status-chip ${capsuleStateTone(capsule.state)}`,
          humanizeToken(capsule.state)
        )
      );
      const parent = capsule.parent_capsule_id === null
        ? "Graph root"
        : parentLoaded
          ? agentName(capsule.parent_capsule_id)
          : `${capsule.parent_capsule_id} (not loaded)`;
      const details = element("details");
      details.append(element("summary", "", "Agent details"), workMetadata([
          ["Agent ID", capsule.capsule_id, "work-meta-wide"],
          ["Parent", parent, "work-meta-wide"],
          ["Isolation", humanizeToken(capsule.isolation_level)],
          ["Projects", capsule.project_count],
          ["Capabilities", capsule.capability_count],
          ["Can create children", capsule.can_create_children ? "yes" : "no"],
          ["Revision", capsule.revision],
          ["Updated", formatNanosecondTime(capsule.updated_at_ns), "work-meta-wide"]
        ]));
      const openAgent=element("button","button secondary","Open chat");openAgent.type="button";
      openAgent.setAttribute("aria-label",`Open chat with ${capsuleLabel(capsule)}`);
      openAgent.addEventListener("click",()=>{uiState.selectedCapsuleId=capsule.capsule_id;uiState.selectedCapsuleIdentity=capsule;navigate("chat","conversation");});
      item.append(header, openAgent, details);
      list.append(item);
    }
    applyFilter(); directory.append(list);
  }
  stack.append(directory);
  elements.workspacePanel.replaceChildren(stack);
}

function formatMillisecondTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Unavailable" : WORK_TIME_FORMATTER.format(date);
}

function mailboxPayloadPreview(payload) {
  let serialized;
  try {
    serialized = JSON.stringify(payload, null, 2);
  } catch (_error) {
    return { text: "Payload could not be rendered as finite JSON.", truncated: false };
  }
  if (serialized.length <= 2048) return { text: serialized, truncated: false };
  return {
    text: `${serialized.slice(0, 2048)}\n…`,
    truncated: true
  };
}

function renderWorkInboxSnapshot(inboxState, actions) {
  const stack = element("section", "orchestrator-workspace-stack");
  stack.append(orchestratorSelector());
  const panel = element("section", "panel inbox-panel");
  panel.setAttribute("aria-labelledby", "work-inbox-title");
  const title = element("h2", "", "Selected agent’s messages");
  title.id = "work-inbox-title";
  const controls = element("div", "inbox-controls");
  const refresh = element(
    "button",
    "button secondary",
    inboxState.status === "loading" ? "Refreshing..." : "Refresh page"
  );
  refresh.type = "button";
  refresh.disabled = inboxState.status === "loading" || uiState.selectedCapsuleId === null;
  refresh.dataset.focusKey = "work.inbox.refresh";
  refresh.addEventListener("click", actions.refresh);
  controls.append(refresh);
  if (inboxState.beforeSequence !== null) {
    const newest = element("button", "button secondary", "Return to newest");
    newest.type = "button";
    newest.disabled = inboxState.status === "loading";
    newest.dataset.focusKey = "work.inbox.newest";
    newest.addEventListener("click", actions.newest);
    controls.append(newest);
  }
  if (inboxState.value?.page?.has_older) {
    const older = element("button", "button secondary", "Read older messages");
    older.type = "button";
    older.disabled = inboxState.status === "loading";
    older.dataset.focusKey = "work.inbox.older";
    older.addEventListener("click", actions.older);
    controls.append(older);
  }
  panel.append(
    element("span", "panel-kicker", "AGENT INBOX · READ ONLY"),
    title,
    element(
      "p",
      "",
      "Read messages sent to this agent. Use the page controls for older messages; other agents have separate inboxes."
    ),
    controls
  );

  if (uiState.selectedCapsuleId === null) {
    panel.append(workEmptyState(
      "Opening Rocko…",
      "Choose an agent to load its inbox."
    ));
    stack.append(panel);
    elements.workspacePanel.replaceChildren(stack);
    return;
  }
  if (inboxState.status === "loading" && inboxState.value === null) {
    panel.append(workEmptyState(
      "Reading the selected mailbox",
      "Loading the newest messages you have permission to read…"
    ));
    stack.append(panel);
    elements.workspacePanel.replaceChildren(stack);
    return;
  }
  if (inboxState.status === "error" && inboxState.value === null) {
    panel.append(workEmptyState(
      "Selected mailbox unavailable",
      safeClientError(inboxState.error, "The inbox could not be loaded.")
    ));
    stack.append(panel);
    elements.workspacePanel.replaceChildren(stack);
    return;
  }

  const inbox = inboxState.value;
  if (inbox === null) {
    panel.append(workEmptyState(
      "No mailbox page loaded",
      "Use Refresh page to load this agent’s information again."
    ));
  } else {
    panel.append(element("p", "", `${agentName(inbox.capsule_id)}'s inbox · ${inbox.messages.length} messages on this page`));
    const inboxDetails = element("details");
    inboxDetails.append(element("summary", "", "Inbox status and IDs"), stateList([
      ["Agent ID", inbox.capsule_id],
      ["Mailbox revision", inbox.mailbox_revision],
      ["Next sequence", inbox.next_sequence],
      ["Messages on this page", inbox.messages.length],
      ["Page cursor", inbox.page.before_sequence ?? "newest"],
      ["Older messages", inbox.page.has_older ? "yes" : "no"],
      ["Read state", inboxState.status === "error"
        ? "refresh failed / last validated page retained"
        : inboxState.status]
    ])); panel.append(inboxDetails);
    if (inboxState.error !== null) {
      panel.append(element(
        "p",
        "operations-inline-warning",
        `Refresh failed; last validated mailbox page retained. ${safeClientError(inboxState.error, "")}`
      ));
    }
    if (inbox.messages.length === 0) {
      panel.append(workEmptyState(
        "No messages on this page",
        inbox.page.before_sequence === null
          ? "No messages on this agent’s newest inbox page."
          : "No messages on this older page."
      ));
    } else {
      const list = element("ol", "work-list inbox-list");
      list.setAttribute("aria-label", "Chronological messages on this mailbox page");
      for (const message of inbox.messages) {
        const item = element("li", "work-card inbox-card");
        const header = element("header", "work-card-header");
        const identity = element("div", "work-card-identity");
        identity.append(
          element("span", "work-card-label", `${humanizeToken(message.message_type)} / sequence ${message.sequence}`),
          element("code", "work-card-id", message.message_id)
        );
        header.append(
          identity,
          element(
            "span",
            `status-chip ${message.state === "acknowledged" ? "ready" : message.state === "rejected" || message.state === "expired" ? "danger" : "info"}`,
            humanizeToken(message.state)
          )
        );
        item.append(
          header,
          workMetadata([
            ["From", agentName(message.sender_agent_id), "work-meta-wide"],
            ["To", agentName(message.recipient_agent_id), "work-meta-wide"],
            ["Visibility", humanizeToken(message.visibility)],
            ["Artifacts", message.artifact_refs.length],
            ["Created", formatMillisecondTime(message.created_at_ms), "work-meta-wide"],
            ["Deadline", message.deadline_at_ms === null
              ? "none"
              : formatMillisecondTime(message.deadline_at_ms), "work-meta-wide"]
          ])
        );
        const preview = mailboxPayloadPreview(message.payload);
        const details = element("details", "inbox-payload");
        details.append(
          element("summary", "", preview.truncated
            ? "View message payload (display truncated)"
            : "View message payload"),
          element("pre", "", preview.text)
        );
        item.append(details);
        list.append(item);
      }
      panel.append(list);
    }
  }
  stack.append(panel);
  elements.workspacePanel.replaceChildren(stack);
}

function renderWorkInbox() {
  const inboxState = {
    beforeSequence: null,
    status: uiState.selectedCapsuleId === null ? "idle" : "loading",
    value: null,
    error: null
  };
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let activeController = null;
  let refreshPromise = null;

  const draw = () => {
    if (!mounted) return;
    renderWorkInboxSnapshot(inboxState, {
      refresh: () => readPage({ replaceActive: true }),
      newest: () => selectPage(null),
      older: () => selectPage(inboxState.value?.page?.next_before_sequence ?? null)
    });
  };

  const readPage = ({ replaceActive = false, poll = false } = {}) => {  // poll2: poll for the timer's reload only.
    const capsuleId = uiState.selectedCapsuleId;
    if (!mounted || suspended || capsuleId === null) {
      return Promise.resolve(inboxState.value);
    }
    if (refreshPromise !== null && !replaceActive) return refreshPromise;
    if (replaceActive) {
      epoch += 1;
      activeController?.abort();
      refreshPromise = null;
    }
    const selectedEpoch = ++epoch;
    const selectedBefore = inboxState.beforeSequence;
    const controller = new AbortController();
    activeController = controller;
    inboxState.status = "loading";
    inboxState.error = null;
    draw();
    const read = operationsClient.readInbox(capsuleId, {
      beforeSequence: selectedBefore,
      limit: 50,
      signal: controller.signal,
      poll: poll === true
    }).then((value) => {
      if (
        !mounted ||
        suspended ||
        controller.signal.aborted ||
        selectedEpoch !== epoch ||
        capsuleId !== uiState.selectedCapsuleId ||
        selectedBefore !== inboxState.beforeSequence
      ) {
        return inboxState.value;
      }
      inboxState.value = value;
      inboxState.status = "ready";
      inboxState.error = null;
      draw();
      return value;
    }).catch((error) => {
      if (controller.signal.aborted || !mounted || selectedEpoch !== epoch) {
        return inboxState.value;
      }
      inboxState.status = "error";
      inboxState.error = error;
      draw();
      return inboxState.value;
    });
    const tracked = read.finally(() => {
      if (activeController === controller) activeController = null;
      if (refreshPromise === tracked) refreshPromise = null;
    });
    refreshPromise = tracked;
    return tracked;
  };

  function selectPage(beforeSequence) {
    if (beforeSequence === null && inboxState.beforeSequence === null) return;
    inboxState.beforeSequence = beforeSequence;
    inboxState.value = null;
    inboxState.error = null;
    readPage({ replaceActive: true });
  }

  draw();
  if (uiState.selectedCapsuleId !== null) readPage();
  return {
    dispose() {
      mounted = false;
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
      if (inboxState.value !== null) inboxState.status = "suspended";
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      readPage();
    },
    onProductState(state) {
      if (!mounted || suspended || uiState.selectedCapsuleId === null) return;
      readPage({ poll: state?.polled === true });
    }
  };
}

const MAX_VISIBLE_PLAN_BLOCKERS = 100;

function formatDurationEstimate(value) {
  if (!Number.isSafeInteger(value) || value < 0) return "Unknown";
  if (value === 0) return "None";
  if (value < 60) return `~${value} sec`;
  if (value < 3600) return `~${Math.ceil(value / 60)} min`;
  const hours = value / 3600;
  return `~${hours >= 10 ? hours.toFixed(0) : hours.toFixed(1)} hr`;
}

function componentOfferState(offer) {
  if (offer.installed_status !== "absent") return humanizeToken(offer.installed_status);
  return offer.installability.status === "ready" ? "available" : "blocked";
}

function componentOfferTone(offer) {
  if (["failed", "removing"].includes(offer.installed_status)) return "danger";
  if (["update_available", "updating"].includes(offer.installed_status)) return "warning";
  if (["installed", "installing"].includes(offer.installed_status)) return "ready";
  return offer.installability.status === "ready" ? "info" : "warning";
}

function componentMatchesFilters(offer, filters) {
  const query = filters.search.trim().toLocaleLowerCase();
  if (query !== "") {
    const haystack = [
      offer.id,
      offer.display_name,
      offer.description,
      offer.kind,
      offer.install_method,
      ...offer.capabilities
    ].join("\n").toLocaleLowerCase();
    if (!haystack.includes(query)) return false;
  }
  if (filters.kind !== "all" && offer.kind !== filters.kind) return false;
  if (filters.state === "installed" && offer.installed_status !== "installed") return false;
  if (
    filters.state === "ready" &&
    !(offer.installed_status === "absent" && offer.installability.status === "ready")
  ) return false;
  if (filters.state === "blocked" && offer.installability.status !== "blocked") return false;
  if (
    filters.state === "update" &&
    !["update_available", "updating"].includes(offer.installed_status)
  ) return false;
  if (filters.expense === "standard" && offer.expensive) return false;
  if (filters.expense === "expensive" && !offer.expensive) return false;
  return true;
}

function modelsDetailList(title, values, emptyText) {
  const section = element("section", "models-detail-section");
  section.append(element("h3", "", title));
  if (values.length === 0) {
    section.append(element("p", "models-detail-empty", emptyText));
    return section;
  }
  const list = element("ul", "models-token-list");
  for (const value of values) list.append(element("li", "", value));
  section.append(list);
  return section;
}

function emptyComponentManagement(componentId = null) {
  return {
    status: "idle",
    action: null,
    componentId,
    reviewKind: null,
    review: null,
    acquisition: null,
    verification: null,
    releasePlan: null,
    receipt: null,
    error: null,
    message: null,
    confirmExpensive: false,
    releaseTarget: "latest",
    confirmed: false,
    acceptedLicenses: {},
    timeoutSeconds: 300,
    cancelSupported: false,
    acquisitionOperationId: null,
    startedAtMs: null
  };
}

function bulkInstallEligible(offer) {
  return offer.installability.lifecycle === "component_pack" &&
    offer.installability.status === "ready" &&
    ["absent", "failed", "update_available"].includes(offer.installed_status);
}

function componentManagementButton(label, handler, { primary = false, danger = false, disabled = false } = {}) {
  const classes = ["button"];
  if (primary) classes.push("primary");
  if (danger) classes.push("danger");
  const control = element("button", classes.join(" "), label);
  control.type = "button";
  control.disabled = disabled;
  control.addEventListener("click", handler);
  return control;
}

function componentConfirmationControl(label, checked, onChange, { disabled = false } = {}) {
  const wrapper = element("label", "models-management-confirmation");
  const input = element("input", "");
  input.type = "checkbox";
  input.checked = checked;
  input.disabled = disabled;
  input.addEventListener("change", () => onChange(input.checked));
  wrapper.append(input, element("span", "", label));
  return wrapper;
}

function renderComponentManagement(offer, management, capabilities, actions) {
  const installed = ["installed", "disabled"].includes(offer.installed_status);
  const selectionLabel = offer.selection_count > 1 ? "selected packages" : "this package";
  const section = element("section", "models-management");
  section.append(
    element("span", "panel-kicker", "INSTALLATION"),
    element("h3", "", installed ? "Manage package" : `Set up ${selectionLabel}`),
    element("p", "", installed ? "Verify files or change package availability." : "Review the requirements, then approve each installation step.")
  );
  const manageActions = new Set(capabilities?.manage_actions || []);
  const packLifecycleAvailable = capabilities?.general_pack_lifecycle_available === true;
  const packAcquisitionAvailable = capabilities?.general_pack_acquisition_available === true;
  const nativeLifecycleAvailable = capabilities?.native_execution_available === true;
  const currentPythonAvailable = (capabilities?.current_python_component_ids || []).includes(offer.id);
  const currentReleaseAvailable = currentPythonAvailable || (capabilities?.current_native_component_ids || []).includes(offer.id);
  const busy = management.status === "working";
  const payloadState = capabilities?.payload_states?.[offer.id];  // Baby step 8 (W2a C5)
  if (payloadState) section.append(element("p", "inline-notice", `Bundled files: ${payloadState.words}`));
  if (!currentReleaseAvailable && (offer.id.startsWith("inference.") || offer.id === "omni.comfyui")) {
    section.append(element("p", "inline-notice", "This engine installs the bundled tested version. Current-source preparation is not yet available for this engine."));
  }
  if (currentReleaseAvailable) {
    const field = element("label", "models-management-timeout");
    const select = element("select", "models-filter-control");
    const bundledAvailable = [...(capabilities?.qualified_native_component_ids || []), ...(capabilities?.qualified_general_pack_ids || [])].includes(offer.id);
    for (const [value, label] of [["latest", "Latest compatible upstream release"], ...(bundledAvailable ? [["bundled", "Bundled tested version"]] : [])]) {
      const option = element("option", "", label); option.value = value; select.append(option);
    }
    if (!bundledAvailable) section.append(element("p", "inline-notice", "The bundled pack is not present in this installation. Use the current upstream release."));
    select.value = management.releaseTarget ?? "latest";
    select.disabled = busy;
    select.addEventListener("change", () => actions.setReleaseTarget(select.value));
    field.append(element("span", "", "Install version"), select);
    section.append(field);
  }
  const controls = element("div", "models-management-actions");
  const lifecycle = offer.installability.lifecycle;
  const installCandidate = ["absent", "failed", "update_available"].includes(offer.installed_status);

  if (lifecycle === "component_pack" && packLifecycleAvailable && manageActions.has("pack_recover")) {
    controls.append(componentManagementButton("Recover", actions.recover, {
      disabled: busy
    }));
  }

  if (installCandidate && lifecycle === "component_pack" && packLifecycleAvailable && manageActions.has("pack_review") && !(currentPythonAvailable && management.releaseTarget !== "bundled")) {
    if (offer.expensive) {
      section.append(componentConfirmationControl(
        `Allow downloads and builds for ${selectionLabel}`,
        management.confirmExpensive,
        actions.setConfirmExpensive,
        { disabled: busy }
      ));
    }
    controls.append(componentManagementButton(
      management.reviewKind === "pack-install" ? "Refresh review" : "Review installation",
      actions.reviewInstall,
      { primary: management.review === null, disabled: busy || offer.installability.status !== "ready" }
    ));
  } else if (installCandidate && (lifecycle === "native_archive" || currentPythonAvailable) && nativeLifecycleAvailable && manageActions.has("native_review")) {
    if (offer.expensive) {
      section.append(componentConfirmationControl(
        "Allow downloads and builds for this package",
        management.confirmExpensive,
        actions.setConfirmExpensive,
        { disabled: busy }
      ));
    }
    controls.append(componentManagementButton(
      management.reviewKind === "native-install" ? "Refresh review" : "Review installation",
      actions.reviewInstall,
      { primary: management.review === null, disabled: busy || (!currentReleaseAvailable && offer.installability.status !== "ready") }
    ));
  }

  if (installed && lifecycle === "component_pack" && packLifecycleAvailable) {
    if (manageActions.has("pack_review")) {
      if (offer.expensive) {
        section.append(componentConfirmationControl(
          "Allow downloads and builds for this package",
          management.confirmExpensive,
          actions.setConfirmExpensive,
          { disabled: busy }
        ));
      }
      controls.append(componentManagementButton(currentPythonAvailable && management.releaseTarget !== "bundled" ? "Review update or repair" : "Review repair", actions.reviewRepair, {
        disabled: busy || (!currentPythonAvailable && offer.installability.status !== "ready")
      }));
    }
    if (manageActions.has("pack_verify")) {
      controls.append(componentManagementButton("Verify files", actions.verify, { disabled: busy }));
    }
    if (offer.installed_status === "installed" && manageActions.has("pack_disable")) {
      controls.append(componentManagementButton("Disable", actions.disable, { disabled: busy || !management.confirmed }));
    }
    if (offer.installed_status === "disabled" && manageActions.has("pack_enable")) {
      controls.append(componentManagementButton("Enable", actions.enable, { disabled: busy || !management.confirmed }));
    }
    section.append(componentConfirmationControl(
      "Allow package changes",
      management.confirmed,
      actions.setConfirmed,
      { disabled: busy }
    ));
    if (management.verification && manageActions.has("pack_release")) {
      const token = `remove:${offer.id}:${management.verification.lock_sha256}`;
      const tokenRow = element("details", "models-management-token");
      tokenRow.append(element("summary", "", "Removal details"), element("code", "", token));
      section.append(tokenRow);
      controls.append(componentManagementButton("Remove", actions.release, {
        danger: true,
        disabled: busy || !management.confirmed
      }));
    }
  } else if (installed && currentPythonAvailable && nativeLifecycleAvailable && manageActions.has("native_review")) {
    if (offer.expensive) section.append(componentConfirmationControl(
      "Allow downloads and builds for this package", management.confirmExpensive,
      actions.setConfirmExpensive, { disabled: busy }
    ));
    controls.append(componentManagementButton("Review update", actions.reviewInstall, { disabled: busy }));
  } else if (installed && lifecycle === "native_archive" && nativeLifecycleAvailable && manageActions.has("native_release_plan")) {
    if (currentReleaseAvailable && manageActions.has("native_review")) {
      if (offer.expensive) section.append(componentConfirmationControl(
        "Allow downloads and builds for this package", management.confirmExpensive,
        actions.setConfirmExpensive, { disabled: busy }
      ));
      controls.append(componentManagementButton("Review update", actions.reviewInstall, { disabled: busy }));
    }
    controls.append(componentManagementButton(
      management.reviewKind === "native-release" ? "Refresh removal plan" : "Review native removal",
      actions.reviewRelease,
      { disabled: busy }
    ));
  }
  if (controls.childElementCount) section.append(controls);

  if (!controls.childElementCount && management.review === null && management.releasePlan === null) {
    section.append(element(
      "p",
      "inline-notice",
      offer.installability.status === "blocked"
        ? "Installation is blocked. Resolve the listed requirements before continuing."
        : "No qualified lifecycle action is advertised for this component state."
    ));
  }

  if (busy) {
    const status = element("div", "models-management-progress");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    status.append(
      element("strong", "", management.action || "Component operation in progress"),
      element("p", "", management.cancelSupported
        ? "Downloading and checking package files. Verified files are kept for a retry; you can cancel."
        : "This operation continues if you leave this page. Refresh its status before trying again." )
    );
    const elapsed = element("span", "models-management-elapsed");
    elapsed.setAttribute("aria-hidden", "true");
    status.append(elapsed);
    const progress = element("p", "models-management-live-progress",
      management.cancelSupported ? "Checking package file progress..." : "");
    if (management.cancelSupported) status.append(progress);
    let progressReadPending = false;
    let progressReadFailures = 0;
    const updateElapsed = () => {
      const seconds = Math.floor(Math.max(0, performance.now() - management.startedAtMs) / 1000);
      elapsed.textContent = `Elapsed ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
      if (!status.isConnected || !management.cancelSupported || seconds % 2 !== 0 || progressReadPending) return;
      progressReadPending = true;
      actions.progress().then((value) => {
        if (!status.isConnected) return;
        progressReadFailures = 0;
        if (value.state === "inactive") return;
        if (value.state === "checking_cache") {
          progress.textContent = "Checking already saved files before downloading.";
        } else if (value.state === "verifying_cached_files") {
          progress.textContent = "All files are already saved; verifying the package.";
        } else if (value.state === "waiting_for_network") {
          progress.textContent = `${value.download_blob_count} files need download; waiting for network capacity.`;
        } else {
          const current = value.verified_bytes + value.current_blob_bytes;
          progress.textContent = `${value.completed_blob_count} of ${value.download_blob_count} files verified` +
            ` · ${formatBytes(current)} of ${formatBytes(value.download_bytes)} downloaded` +
            (value.current_blob_size > 0
              ? ` · file ${value.current_blob_index}: ${formatBytes(value.current_blob_bytes)} of ${formatBytes(value.current_blob_size)}`
              : " · finishing verification");
        }
      }).catch(() => {
        if (status.isConnected && ++progressReadFailures >= 2) {
          progress.textContent = "Live file progress is unavailable; the download is still running.";
        }
      }).finally(() => { progressReadPending = false; });
    };
    updateElapsed();
    const intervalId = window.setInterval(() => {
      if (!status.isConnected) {
        window.clearInterval(intervalId);
        return;
      }
      updateElapsed();
    }, 1000);
    if (management.cancelSupported) {
      status.append(element("p", "", "Use the download controls above to cancel or check its outcome."));
    }
    section.append(status);
  }

  if (management.error) {
    const error = element("p", "operations-inline-warning", safeClientError(management.error, "The component operation failed."));
    error.setAttribute("role", "alert");
    section.append(error);
  }
  if (management.message && !busy) {
    const notice = element("p", "inline-notice", management.message);
    notice.setAttribute("role", "status");
    section.append(notice);
  }

  if (management.reviewKind === "pack-install" && management.review) {
    const review = management.review;
    const storage = review.storage_preflight;
    const summary = element("div", "models-management-review");
    summary.append(stateList([
      ["Ready to install", review.execution_ready ? "Yes" : "Blocked"],
      ["Download", review.acquisition_required ? `${review.https_file_count} files` : "Not needed"],
      ...review.packs.filter((pack) => capabilities?.payload_states?.[pack.entry_id]).map((pack) =>
        [`Bundled files of ${pack.entry_id}`, capabilities.payload_states[pack.entry_id].words]),
      ["Additional disk space", `${formatBytes(storage.best_case_new_disk_bytes)}–${formatBytes(storage.worst_case_new_disk_bytes)}`]
    ]));
    const blockerRows = [
      ...review.blockers.map((item) => `${item.entry_id}: ${humanizeToken(item.code)}`),
      ...review.acquisition_blockers.map((item) => `${item.entry_id}: ${humanizeToken(item.code)} (${item.relative_path})`)
    ];
    summary.append(modelsDetailList("Review blockers", blockerRows, "No review blocker was returned."));
    const requiredLicenses = Object.entries(review.required_license_acceptances);
    if (requiredLicenses.length) {
      const licenses = element("fieldset", "models-management-licenses");
      licenses.append(element("legend", "", "Licenses"));
      for (const [licenseId] of requiredLicenses) {
        licenses.append(componentConfirmationControl(
          `Accept ${licenseId}`,
          management.acceptedLicenses[licenseId] === true,
          (checked) => actions.setLicenseAccepted(licenseId, checked),
          { disabled: busy }
        ));
      }
      summary.append(licenses);
    }
    summary.append(componentConfirmationControl(
      "Approve this step",
      management.confirmed,
      actions.setConfirmed,
      { disabled: busy }
    ));
    const allAccepted = requiredLicenses.every(([licenseId]) => management.acceptedLicenses[licenseId] === true);
    if (manageActions.has("pack_file_upload") && packAcquisitionAvailable) {
      const files = (review.packs || []).flatMap((pack) => pack.files.filter((file) =>
        file.source_origin?.startsWith("https://") && file.size_bytes <= 8 * 1024 ** 3
      ).map((file) => ({ ...file, entryId: pack.entry_id })));
      if (files.length) {
        const local = element("details", "models-management-evidence");
        local.append(element("summary", "", "Use local files"), element("p", "control-hint",
          "Already downloaded? Import the exact package file below. Size and SHA-256 must match. Then check remaining files and approve installation."));
        const label = element("label", "models-management-timeout");
        label.style.maxWidth = "100%";
        const target = element("select", "models-filter-control");
        target.setAttribute("aria-label", "Package file");
        target.style.width = "100%";
        for (const [index, file] of files.entries()) {
          const option = element("option", "", `${file.entryId}: ${file.relative_path} (${formatBytes(file.size_bytes)})`);
          option.value = String(index); target.append(option);
        }
        target.disabled = busy;
        label.append(element("span", "", "Package file"), target);
        const inputLabel = element("label", "models-management-timeout");
        const input = element("input", "models-filter-control"); input.type = "file";
        input.disabled = busy || !review.acquisition_ready || !management.confirmed || !allAccepted;
        inputLabel.append(element("span", "", "File on your computer"), input);
        const importButton = componentManagementButton("Import file", () => {
          const selected = files[Number(target.value)];
          return actions.uploadFile(selected.entryId, selected.file_index, input.files?.[0]);
        }, { disabled: true });
        input.addEventListener("change", () => { importButton.disabled = input.disabled || !input.files?.length; });
        local.append(label, inputLabel, importButton); summary.append(local);
      }
    }
    const timeoutField = element("label", "models-management-timeout");
    const timeout = element("input", "models-filter-control");
    timeout.type = "number";
    timeout.min = "1";
    timeout.max = "1795";
    timeout.step = "1";
    timeout.value = String(management.timeoutSeconds);
    timeout.disabled = busy;
    timeout.addEventListener("change", () => { timeout.value = String(actions.setTimeoutSeconds(Number(timeout.value))); });
    timeoutField.append(element("span", "", "Download timeout (seconds)"), timeout);
    summary.append(timeoutField);
    const effectControls = element("div", "models-management-actions");
    if (review.acquisition_required && packAcquisitionAvailable && manageActions.has("pack_acquire")) {
      effectControls.append(componentManagementButton(
        management.acquisition ? "Download verified" : "Download files",
        actions.acquire,
        {
          primary: !management.acquisition,
          disabled: busy || management.acquisition !== null || !review.acquisition_ready || !management.confirmed || !allAccepted
        }
      ));
    }
    if (manageActions.has("setup_start")) {
      effectControls.append(componentManagementButton("Download and install in background", actions.startSetup, {
        primary: true,
        disabled: busy || !review.execution_ready || !review.acquisition_ready || !management.confirmed || !allAccepted
      }));
      summary.append(element("p", "inline-notice", "Background setup keeps working when you leave this page. It has a one-hour limit and does not load a model. Check progress or cancel below."));
    }
    if (manageActions.has("pack_install")) {
      effectControls.append(componentManagementButton("Install", actions.install, {
        primary: management.acquisition !== null || !review.acquisition_required,
        disabled: busy || !review.execution_ready || !management.confirmed || !allAccepted ||
          (review.acquisition_required && packAcquisitionAvailable && management.acquisition === null)
      }));
    }
    if (review.acquisition_required && !packAcquisitionAvailable) {
      summary.append(element("p", "inline-notice", "The separate HTTPS acquisition authority is not composed. Installation remains available only if the qualified pack provider already holds every reviewed blob."));
    }
    summary.append(effectControls);
    const evidence = element("details", "models-management-evidence");
    evidence.append(element("summary", "", "Review details"), stateList([
      ["Review digest", review.review_sha256],
      ["Plan digest", review.component_plan.plan_digest],
      ["Live Python mutation", review.live_python_mutation ? "unexpected" : "none"],
      ["GPU execution", review.gpu_execution_performed ? "unexpected" : "none"],
      ...requiredLicenses.map(([id, digest]) => [`License: ${id}`, digest])
    ]));
    summary.append(evidence);
    section.append(summary);
  }

  if (management.reviewKind === "native-install" && management.review) {
    const review = management.review;
    const current = review.schema_version === 3 ? review.upstream_review : null;
    const summary = element("div", "models-management-review");
    summary.append(stateList(current ? [
      ["Version", current.resolved_version],
      ["Release channel", humanizeToken(current.source_channel)],
      ["Preparation", current.preparation.recipe === "strata-release-components" ? `Pair Strata engine ${current.preparation.component_version} with its isolated Python control` : current.preparation.recipe === "isolated-python-wheels" ? "Resolve prebuilt Python dependencies" : current.preparation.may_compile ? "Download and compile" : "Download official binary"],
      ["Download", current.preparation.asset && !current.preparation.runtime_asset && current.preparation.recipe !== "strata-release-components" ? formatBytes(current.preparation.asset.bytes) : `Up to ${formatBytes(current.preparation.download_bytes_upper_bound)}`]
    ] : [
      ["Package size", formatBytes(review.artifact.bytes)],
      ["Source", review.artifact.source_origin === "ar-bundled://product" ? "Bundled with this installation" : review.artifact.source_origin],
      ["Ready to install", review.reviewed_plan.execution_ready ? "Yes" : "Blocked"]
    ]));
    if (current) summary.append(element("p", "inline-notice", current.notice));
    summary.append(componentConfirmationControl(
      "Approve this installation",
      management.confirmed,
      actions.setConfirmed,
      { disabled: busy }
    ));
    const timeoutField = element("label", "models-management-timeout");
    const timeout = element("input", "models-filter-control");
    timeout.type = "number";
    timeout.min = "1";
    timeout.max = String(nativeInstallTimeoutLimit(review));
    timeout.step = "1";
    timeout.value = String(management.timeoutSeconds);
    timeout.disabled = busy;
    timeout.addEventListener("change", () => { timeout.value = String(actions.setTimeoutSeconds(Number(timeout.value))); });
    timeoutField.append(element("span", "", "Background installation time limit (seconds)"), timeout);
    const sourceBuildLimit = nativeInstallTimeoutLimit(review);
    if (sourceBuildLimit >= 7200) summary.append(element("p", "inline-notice", `This version needs a source build. Large CUDA builds can take hours on smaller PCs; this build can run for up to ${sourceBuildLimit / 3600} hours. Follow progress or cancel in Settings > System > Runtime updates.`));
    summary.append(timeoutField, element("p", "inline-notice", "The reviewed package installs and verifies in the background. This can take several minutes. Existing routes must be released before replacement; other work can continue. Progress and cancellation are in Settings > System > Runtime updates."));
    summary.append(componentManagementButton("Install in background", actions.install, {
      primary: true,
      disabled: busy || !management.confirmed || (!current && !review.reviewed_plan.execution_ready)
    }));
    const evidence = element("details", "models-management-evidence");
    evidence.append(element("summary", "", "Review details"), stateList([
      ...(current ? [["Exact source commit", current.source_revision], ["Saved review", current.review_reference]] : [
        ["Qualified lock", review.qualified_lock_sha256],
        ["Artifact", review.artifact.file_name],
        ["Plan digest", review.reviewed_plan.plan_digest]]),
      ["Executes during review", review.executes_commands ? "unexpected" : "no"]
    ]));
    summary.append(evidence);
    section.append(summary);
  }

  if (management.reviewKind === "native-release" && management.releasePlan) {
    const plan = management.releasePlan;
    const summary = element("div", "models-management-review");
    summary.append(stateList([
      ["Action", humanizeToken(plan.action)],
      ["Plan digest", plan.plan_digest],
      ["State revision", plan.state_revision],
      ["Estimated reclaim", formatBytes(plan.estimated_reclaim_bytes)],
      ["Blocker", plan.blocked_reason]
    ]));
    summary.append(componentConfirmationControl(
      "I explicitly authorize this exact reviewed native removal",
      management.confirmed,
      actions.setConfirmed,
      { disabled: busy }
    ));
    summary.append(componentManagementButton("Remove component", actions.release, {
      danger: true,
      disabled: busy || !management.confirmed || plan.action === "blocked"
    }));
    section.append(summary);
  }

  if (management.verification) {
    section.append(element(
      "p",
      "inline-notice",
      `${management.verification.verified_files} files verified; ${humanizeToken(management.verification.projection_storage)} storage projection.`
    ));
  }
  if (management.receipt) {
    const receipt = element("details", "models-management-receipt");
    receipt.append(element("summary", "", "View last exact receipt"));
    const payload = element("pre", "creator-json");
    payload.textContent = JSON.stringify(management.receipt, null, 2);
    receipt.append(payload);
    section.append(receipt);
  }
  return section;
}

function renderComponentOfferDetail(offer, snapshot, preflight, management, capabilities, actions) {
  if (offer === null) {
    return workEmptyState(
      "No matching capability",
      "Change or clear the filters to select a capability."
    );
  }
  const detail = element("article", "panel models-install-detail");
  const heading = element("div", "models-detail-heading");
  const copy = element("div");
  copy.append(
    element("span", "panel-kicker", "PACKAGE DETAILS"),
    element("h2", "", offer.display_name),
    element("code", "models-component-id", offer.id)
  );
  heading.append(
    copy,
    element(
      "span",
      `status-chip ${componentOfferTone(offer)}`,
      componentOfferState(offer)
    )
  );
  detail.append(heading, element("p", "models-detail-description", offer.description));
  if (["cli.codex", "cli.grok", "cli.claude", "cli.antigravity"].includes(offer.id)) {
    const open = element("button", "button primary", "Open Runtime updates");
    open.type = "button";
    open.addEventListener("click", () => navigate("settings", "system"));
    detail.append(open);
    return detail;
  }

  const estimates = element("section", "models-estimate-grid");
  estimates.setAttribute("aria-label", "Selected capability estimates");
  estimates.append(
    metricCard(
      "Download size",
      offer.estimate.download_bytes === null ? "Unknown" : formatBytes(offer.estimate.download_bytes),
      offer.expensive ? "Explicit confirmation required" : "No automatic download"
    ),
    metricCard("Install", formatDurationEstimate(offer.estimate.install_seconds), "Estimate only"),
    metricCard("Build", formatDurationEstimate(offer.estimate.build_seconds), offer.requires_build ? "Build required" : "No source build declared")
  );
  detail.append(estimates);

  const target = offer.target;
  const truth = stateList([
    ["Kind", humanizeToken(offer.kind)],
    ["Installed state", humanizeToken(offer.installed_status)],
    ["Install method", humanizeToken(offer.install_method)],
    ["Lifecycle", humanizeToken(offer.installability.lifecycle)],
    ["Installability", humanizeToken(offer.installability.status)],
    ["Target version", target.version],
    ["Target revision", target.ref],
    ["Source", target.source],
    ["Qualification", humanizeToken(target.qualification_status)],
    ["Update policy", humanizeToken(target.update_policy)],
    ["Python", offer.compatibility.python],
    ["Environment", humanizeToken(offer.compatibility.environment)],
    ["Activation", "on demand / never starts automatically"]
  ]);
  truth.classList.add("models-truth-list");
  const technical = element("details", "models-package-details");
  technical.open = preflight.status !== "idle";
  technical.append(element("summary", "", "Package details and requirements"), truth);
  if (["installed", "disabled"].includes(offer.installed_status)) technical.append(estimates);

  const sharedNames = new Map(
    snapshot.shared_dependency_groups.map((group) => [group.id, group.display_name])
  );
  technical.append(
    modelsDetailList("Capabilities", offer.capabilities, "No capabilities declared."),
    modelsDetailList("Dependencies", offer.depends_on, "No component dependencies."),
    modelsDetailList(
      "Shared once",
      offer.shared_dependency_groups.map((id) => `${sharedNames.get(id) || id} (${id})`),
      "No shared dependency group is required."
    )
  );

  const unknowns = element("section", "models-detail-section models-trust-section");
  unknowns.append(
    element("h3", "", "License, hardware & cost"),
    stateList([
      ["License", offer.license.status === "known" ? offer.license.identifier : "Unknown - not accepted implicitly"],
      ["License acceptance", offer.license.acceptance_required === null ? "Unknown" : offer.license.acceptance_required ? "Required" : "Not required"],
      ["Hardware", humanizeToken(offer.hardware.status)],
      ["Hardware requirements", offer.hardware.requirements.join("; ") || "Unknown"],
      ["Cost", humanizeToken(offer.cost.status)],
      ["Compatibility note", offer.compatibility.notes]
    ])
  );
  technical.append(unknowns);

  const currentSourceAvailable = [...(capabilities?.current_python_component_ids || []), ...(capabilities?.current_native_component_ids || [])].includes(offer.id);
  const blockers = offer.installability.blockers.map(
    (item) => `${humanizeToken(item.code)} - ${item.subject_id}`
  );
  if (offer.installability.blockers.some((item) => item.code === "shared_dependency_activation_unavailable" && item.subject_id.startsWith("python."))) {
    const section = element("section", "models-preflight");
    section.append(
      element("h3", "", currentSourceAvailable ? "Bundled version runtime requirements" : "Runtime update required"),
      element("p", "", currentSourceAvailable
        ? "These requirements describe the bundled version. Choose Latest compatible upstream release below to prepare a separate runtime without rebuilding the app."
        : "This package needs libraries in a rebuilt Agent Rocko runtime. Activate a qualified rebuilt runtime, then review remaining installation requirements. This screen does not perform that runtime update.")
    );
    detail.append(section);
  }
  if (offer.installability.omitted_blocker_count > 0) {
    blockers.push(`${offer.installability.omitted_blocker_count} additional blockers omitted by the authority`);
  }
  if (blockers.length || !["installed", "disabled"].includes(offer.installed_status)) detail.append(modelsDetailList(
    currentSourceAvailable ? "Bundled version requirements" : "Installation requirements",
    blockers,
    offer.installability.status === "ready"
      ? "Ready to review."
      : "No blocker details were supplied."
  ));

  const preflightPanel = element("section", "models-preflight");
  preflightPanel.setAttribute("aria-busy", String(preflight.status === "loading"));
  preflightPanel.append(
    element("span", "panel-kicker", "PREVIEW"),
    element("h3", "", "Dependencies and disk use"),
    element("p", "", "Check requirements and estimates before installation.")
  );
  const button = element(
    "button",
    "button primary",
    preflight.status === "loading" ? "Reviewing impact..." : "Review selected impact"
  );
  button.type = "button";
  button.dataset.focusKey = "models.install.preflight";
  button.setAttribute("aria-controls", "models-install-preflight-status");
  button.setAttribute("aria-busy", String(preflight.status === "loading"));
  button.disabled = preflight.status === "loading" || management.status === "working";
  button.addEventListener("click", actions.reviewImpact);
  preflightPanel.append(button);

  if (preflight.status === "loading") {
    const loading = element(
      "p",
      "models-preflight-status",
      "Resolving the selected capability without executing work."
    );
    loading.id = "models-install-preflight-status";
    loading.setAttribute("role", "status");
    loading.setAttribute("aria-live", "polite");
    preflightPanel.append(loading);
  } else if (preflight.status === "error") {
    const error = element(
      "p",
      "operations-inline-warning",
      safeClientError(preflight.error, "The no-effect preflight could not be read.")
    );
    error.id = "models-install-preflight-status";
    error.setAttribute("role", "alert");
    preflightPanel.append(error);
  } else if (preflight.status === "ready" && preflight.value !== null) {
    const plan = preflight.value;
    const totals = plan.estimated_cost.known_totals;
    const unknown = plan.estimated_cost.unknown_counts;
    const result = element("div", "models-preflight-result");
    result.id = "models-install-preflight-status";
    result.setAttribute("role", "status");
    result.setAttribute("aria-live", "polite");
    result.append(stateList([
      ["Executes commands", plan.executes_commands ? "Unsafe response rejected" : "No"],
      ["Selected / resolved", `${plan.selected_components.length} / ${plan.resolved_components.length}`],
      ["Shared groups", plan.shared_dependency_groups.length],
      ["Known download", formatBytes(totals.download_bytes)],
      ["Known install", formatDurationEstimate(totals.install_seconds)],
      ["Known build", formatDurationEstimate(totals.build_seconds)],
      ["Unknown estimates", unknown.download_bytes + unknown.install_seconds + unknown.build_seconds],
      ["Selection ready", plan.selection_ready ? "yes" : "no"],
      ["Install path ready", plan.installation.ready ? "yes" : "no"],
      ["Confirmation required", plan.confirmation.required ? "yes" : "no"],
      ["Plan digest", plan.plan_digest]
    ]));
    const planBlockers = plan.installation.blockers.slice(0, MAX_VISIBLE_PLAN_BLOCKERS).map(
      (item) => `${item.component_id}: ${humanizeToken(item.code)} - ${item.subject_id}`
    );
    const hiddenBlockers = plan.installation.blockers.length - planBlockers.length +
      plan.installation.omitted_blocker_count;
    if (hiddenBlockers > 0) {
      planBlockers.push(`${hiddenBlockers} additional blockers remain in the bounded response`);
    }
    result.append(modelsDetailList(
      "Resolved blockers",
      planBlockers,
      "No installation blockers were returned."
    ));
    preflightPanel.append(result);
  }
  technical.append(preflightPanel);
  detail.append(renderComponentManagement(offer, management, capabilities, actions), technical);
  return detail;
}

function renderModelsInstallSnapshot(modelsState, actions, ecosystemHost = null) {
  const stack = element("section", "models-install-stack");
  const snapshot = modelsState.value;
  const summary = element("article", "panel models-install-summary");
  const summaryHeading = element("div", "models-summary-heading");
  const summaryCopy = element("div");
  summaryCopy.append(
    element("span", "panel-kicker", "OPTIONAL CAPABILITIES"),
    element("h2", "", "Add engines and libraries"),
    element("p", "", "Choose a package to review its requirements, download size, and installation options.")
  );
  const refresh = element(
    "button",
    "button",
    modelsState.status === "loading" ? "Refreshing..." : "Refresh"
  );
  refresh.type = "button";
  refresh.dataset.focusKey = "models.install.refresh";
  refresh.setAttribute("aria-busy", String(modelsState.status === "loading"));
  refresh.disabled = modelsState.status === "loading" || modelsState.management.status === "working";
  refresh.addEventListener("click", actions.refresh);
  summaryHeading.append(summaryCopy, refresh);
  summary.append(summaryHeading);
  if (modelsState.installationNotice) {
    const notice = element("p", "inline-notice", modelsState.installationNotice);
    notice.setAttribute("role", "status");
    summary.append(notice);
  }
  if (snapshot?.restart_needed === true) {
    const restart = element("p", "inline-notice",
      "Restart AR to use the Python packages just installed. Until then AR keeps the packages it started with.");
    restart.setAttribute("role", "status");
    summary.append(restart);
  }
  if (modelsState.acquisitionStatus?.pending) {
    const operation = modelsState.acquisitionStatus;
    const pending = element("section", "operations-inline-warning");
    pending.setAttribute("role", "status"); pending.setAttribute("aria-live", "polite");
    pending.append(element("p", "", operation.phase === "cancelling"
      ? "Cancellation requested. Waiting for confirmed cleanup; verified files are kept."
      : operation.phase === "unconfirmed"
      ? "Download outcome is not confirmed. Keep this request while checking its status; no duplicate download will start."
      : "Package download is active. Leaving this page does not cancel it."));
    pending.append(element("code", "", operation.pending.operationId));
    pending.append(componentManagementButton("Check download status", actions.reconcileAcquisition, { disabled: operation.checking }));
    pending.append(componentManagementButton(operation.cancelling ? "Sending cancellation..." : "Cancel download", actions.cancel, { danger: true, disabled: operation.cancelling }));
    if (operation.error) pending.append(element("p", "", safeClientError(operation.error, "Download status is unavailable.")));
    summary.append(pending);
  }
  if (modelsState.pendingInstallation) {
    const pending = element("section", "operations-inline-warning");
    pending.setAttribute("role", "status");
    pending.setAttribute("aria-live", "polite");
    const observed = modelsState.installationStatus;
    const sameInstallation = observed?.operation_id === modelsState.pendingInstallation.operationId
      && observed?.plan_digest === modelsState.pendingInstallation.planDigest;
    const phase = sameInstallation ? observed.phase : null;
    pending.append(element("p", "", phase && phase !== "unknown"
      ? `Installation: ${humanizeToken(phase)}. ${modelsState.installationStatus.steps_completed} of ${modelsState.installationStatus.steps_total} package steps verified.`
      : "Installation outcome is not confirmed yet. Leaving this page does not cancel it. Further package changes are paused until its original transaction is checked."));
    pending.append(element("code", "", modelsState.pendingInstallation.operationId));
    if (phase === "recovery_required") pending.append(componentManagementButton("Recover interrupted installation", actions.recover, { disabled: modelsState.management.status === "working" }));
    pending.append(componentManagementButton(modelsState.checkingInstallation ? "Checking installation..." : "Check installation status", actions.reconcileInstallation, { disabled: modelsState.checkingInstallation }));
    if (modelsState.installationError) pending.append(element("p", "", safeClientError(modelsState.installationError, "Installation status is unavailable; no retry was sent.")));
    summary.append(pending);
  }

  if (snapshot !== null) {
    const installed = snapshot.offers.filter((offer) => offer.installed_status === "installed").length;
    const ready = snapshot.offers.filter(
      (offer) => offer.installed_status === "absent" && offer.installability.status === "ready"
    ).length;
    const contract = element("section", "models-base-contract");
    contract.setAttribute("aria-label", "Lean installation contract");
    contract.append(
      metricCard("Catalog", snapshot.offers.length, `${installed} installed / ${ready} ready to review`),
      metricCard("Python", snapshot.python.version, `${humanizeToken(snapshot.python.installation_mode)} installation`),
      metricCard("Isolation", "No default venv", "Shared once when compatible"),
      metricCard("Automatic work", "None", "Nothing unselected downloads or starts")
    );
    summary.append(contract);
    if (modelsState.capabilities === null) {
      summary.append(element(
        "p",
        "operations-inline-warning",
        "The component catalog is readable, but lifecycle capability discovery is unavailable. Effects remain disabled."
      ));
    }
  }
  if (modelsState.status === "stale") {
    summary.append(element(
      "p",
      "operations-inline-warning",
      "This validated snapshot was retained while the page was hidden. Refresh explicitly when current component state is needed."
    ));
  }
  if (modelsState.error !== null) {
    summary.append(element(
      "p",
      "operations-inline-warning",
      `${safeClientError(modelsState.error, "Optional component state is unavailable.")} ${snapshot === null ? "" : "The last validated snapshot remains visible."}`.trim()
    ));
  }
  stack.append(summary);

  if (snapshot === null) {
    stack.append(workEmptyState(
      modelsState.status === "loading" ? "Reading optional capabilities" : "Optional capabilities unavailable",
      modelsState.status === "loading"
        ? "Loading installed components…"
        : "Use Refresh to retry."
    ));
    elements.workspacePanel.replaceChildren(stack);
    return;
  }

  const kinds = [...new Set(snapshot.offers.map((offer) => offer.kind))].sort();
  const filters = element("section", "panel models-filter-panel");
  filters.append(
    element("span", "panel-kicker", "FIND PACKAGES"),
    element("h2", "", "Find a package")
  );
  const filterGrid = element("div", "models-filter-grid");
  const filterField = (label, control) => {
    const field = element("label", "models-filter-field");
    field.append(element("span", "", label), control);
    return field;
  };
  const search = element("input", "models-filter-control");
  search.type = "search";
  search.value = modelsState.filters.search;
  search.placeholder = "Name, ID, description, capability...";
  search.dataset.focusKey = "models.install.search";
  search.disabled = modelsState.management.status === "working";
  search.addEventListener("input", () => actions.setFilter("search", search.value, {
    focusKey: search.dataset.focusKey,
    selection: search.selectionStart
  }));

  const selectControl = (key, options) => {
    const select = element("select", "models-filter-control");
    select.dataset.focusKey = `models.install.filter.${key}`;
    for (const [value, label] of options) {
      const option = element("option", "", label);
      option.value = value;
      option.selected = modelsState.filters[key] === value;
      select.append(option);
    }
    select.disabled = modelsState.management.status === "working";
    select.addEventListener("change", () => actions.setFilter(key, select.value, {
      focusKey: select.dataset.focusKey
    }));
    return select;
  };
  filterGrid.append(
    filterField("Search", search),
    filterField("Kind", selectControl("kind", [
      ["all", "All kinds"],
      ...kinds.map((kind) => [kind, humanizeToken(kind)])
    ])),
    filterField("State", selectControl("state", [
      ["all", "All states"],
      ["installed", "Installed"],
      ["ready", "Ready to review"],
      ["blocked", "Blocked"],
      ["update", "Update available"]
    ])),
    filterField("Expense", selectControl("expense", [
      ["all", "All costs"],
      ["standard", "Not marked expensive"],
      ["expensive", "Expensive"]
    ]))
  );
  filters.append(filterGrid);

  const filtered = snapshot.offers.filter(
    (offer) => componentMatchesFilters(offer, modelsState.filters)
  );
  if (!filtered.some((offer) => offer.id === modelsState.selectedId)) {
    modelsState.selectedId = filtered[0]?.id ?? null;
    if (modelsState.preflight.componentId !== modelsState.selectedId) {
      modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
    }
  }
  if (modelsState.management.componentId !== modelsState.selectedId) {
    modelsState.management = emptyComponentManagement(modelsState.selectedId);
  }
  const resultStatus = element(
    "p",
    "models-filter-result",
    `${filtered.length} of ${snapshot.offers.length} packages shown`
  );
  resultStatus.setAttribute("role", "status");
  resultStatus.setAttribute("aria-live", "polite");
  filters.append(resultStatus);
  const bulkOffers = snapshot.offers.filter((offer) => modelsState.bulkIds.includes(offer.id));
  if (modelsState.capabilities?.general_pack_lifecycle_available === true &&
      modelsState.capabilities.manage_actions.includes("pack_review")) {
    const eligible = filtered.filter(bulkInstallEligible);
    const bulk = element("details", "creator-advanced");
    bulk.open = modelsState.bulkIds.length > 0;
    bulk.append(element("summary", "", `Install bundled packages (${modelsState.bulkIds.length} selected)`));
    bulk.append(element("p", "creator-field-help", "This combined installer uses the bundled tested versions. For a latest compatible engine or ComfyUI release, use its individual installation controls. Review combined disk use and licenses before installing."));
    const controls = element("div", "models-management-actions");
    const busy = modelsState.management.status === "working";
    controls.append(
      componentManagementButton("Select all shown", () => actions.selectBulk(eligible.map((offer) => offer.id)), { disabled: busy || !eligible.length }),
      componentManagementButton("Clear selection", () => actions.selectBulk([]), { disabled: busy || !modelsState.bulkIds.length })
    );
    bulk.append(controls);
    for (const offer of eligible) {
      bulk.append(componentConfirmationControl(
        offer.display_name,
        modelsState.bulkIds.includes(offer.id),
        (checked) => actions.selectBulk(checked ? [...modelsState.bulkIds, offer.id] : modelsState.bulkIds.filter((id) => id !== offer.id)),
        { disabled: busy }
      ));
    }
    if (!eligible.length) bulk.append(element("p", "creator-field-help", "No packages in this view are ready for a new installation."));
    filters.append(bulk);
  }
  stack.append(filters);

  if (bulkOffers.length) {
    const detail = element("article", "panel models-install-detail");
    detail.append(element("h2", "", `${bulkOffers.length} selected packages`),
      modelsDetailList("Selection", bulkOffers.map((offer) => offer.display_name), ""));
    // Reuse the exact bundle review, acquisition and transaction controls.
    // This synthetic presentation never becomes a catalog component identity.
    detail.append(renderComponentManagement({
      ...bulkOffers[0], installed_status: "absent",
      selection_count: bulkOffers.length,
      expensive: bulkOffers.some((offer) => offer.expensive)
    }, modelsState.management, modelsState.capabilities, actions));
    stack.append(detail);
    elements.workspacePanel.replaceChildren(stack);
    return;
  }

  const content = element("section", "models-install-layout");
  const catalog = element("article", "panel models-catalog-panel");
  catalog.append(
    element("span", "panel-kicker", "CATALOG"),
    element("h2", "", "Available packages")
  );
  if (filtered.length === 0) {
    catalog.append(workEmptyState(
      "No packages match",
      "Try a different search or filter. The full list has not changed."
    ));
  } else {
    const list = element("div", "models-component-list");
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Optional packages");
    for (const offer of filtered) {
      const row = element("button", "models-component-row");
      row.type = "button";
      row.dataset.focusKey = `models.install.offer.${offer.id}`;
      row.disabled = modelsState.management.status === "working";
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", String(offer.id === modelsState.selectedId));
      row.tabIndex = offer.id === modelsState.selectedId ? 0 : -1;
      const identity = element("span", "models-component-copy");
      identity.append(
        element("strong", "", offer.display_name),
        element("code", "", offer.id),
        element("small", "", offer.description)
      );
      const state = element("span", "models-component-state");
      state.append(
        element("span", `status-chip ${componentOfferTone(offer)}`, componentOfferState(offer)),
        element("small", "", offer.expensive ? "Review required" : humanizeToken(offer.kind))
      );
      row.append(identity, state);
      row.addEventListener("click", () => actions.select(offer.id, row.dataset.focusKey));
      row.addEventListener("keydown", (event) => {
        const currentIndex = filtered.findIndex((item) => item.id === offer.id);
        let nextIndex = currentIndex;
        if (event.key === "ArrowUp") nextIndex = Math.max(0, currentIndex - 1);
        else if (event.key === "ArrowDown") nextIndex = Math.min(filtered.length - 1, currentIndex + 1);
        else if (event.key === "Home") nextIndex = 0;
        else if (event.key === "End") nextIndex = filtered.length - 1;
        else return;
        event.preventDefault();
        const next = filtered[nextIndex];
        actions.select(next.id, `models.install.offer.${next.id}`);
      });
      list.append(row);
    }
    catalog.append(list);
  }
  const selected = snapshot.offers.find((offer) => offer.id === modelsState.selectedId) || null;
  if (filtered.length !== 1) content.append(catalog);
  else content.classList.add("models-install-single");
  content.append(
    renderComponentOfferDetail(
      selected,
      snapshot,
      modelsState.preflight,
      modelsState.management,
      (modelsState.pendingInstallation || modelsState.acquisitionStatus?.pending) ? { ...modelsState.capabilities, manage_actions: [] } : modelsState.capabilities,
      actions
    )
  );
  stack.append(content);
  const setups = element("section", "panel models-management");
  setups.append(element("h2", "", "Background package setup"));
  setups.append(componentManagementButton(modelsState.setupBusy ? "Checking setup..." : "Refresh setup jobs", actions.refreshSetups, { disabled: modelsState.setupBusy }));
  if (modelsState.setupError) setups.append(element("p", "inline-notice", safeClientError(modelsState.setupError, "Could not read setup jobs.")));
  for (const job of modelsState.setupJobs) {
    const row = element("div", "models-management-review");
    row.append(element("strong", "", job.component_ids.join(", ")),
      element("p", "", `${job.state}${job.active ? " - working; refreshes every 15 seconds" : ""}${job.inspection_required ? " - inspect recovery before retrying" : ""}`),
      element("code", "", job.job_id));
    if (job.message) row.append(element("p", "", job.message));
    if (job.active) {
      const progress = element("progress", "models-setup-progress");
      progress.setAttribute("aria-label", `Package setup ${job.state}`);
      row.append(progress, componentManagementButton("Cancel setup", () => actions.cancelSetup(job), { disabled: modelsState.setupBusy }));
    }
    else row.append(componentManagementButton("Remove setup record", () => actions.removeSetup(job), { disabled: modelsState.setupBusy }));
    setups.append(row);
  }
  if (!modelsState.setupJobs.length && !modelsState.setupBusy) setups.append(element("p", "", "No saved background setup jobs."));
  stack.append(setups);
  if (ecosystemHost) stack.append(ecosystemHost);
  elements.workspacePanel.replaceChildren(stack);
}

function pendingComponentInstallation(value = undefined) {
  // One unresolved installation per browser tab; store identifiers only, never
  // a review, license acceptance or confirmation. Navigation/reload grants nothing.
  const key = "ar.pending-component-install.v1";
  if (value !== undefined) {
    uiState.pendingComponentInstall = value;
    try {
      if (value === null) globalThis.sessionStorage?.removeItem(key);
      else globalThis.sessionStorage?.setItem(key, JSON.stringify(value));
    } catch { /* In-memory identity still survives workspace navigation. */ }
    return value;
  }
  if (Object.hasOwn(uiState, "pendingComponentInstall")) return uiState.pendingComponentInstall;
  try {
    const raw = globalThis.sessionStorage?.getItem(key);
    if (!raw || raw.length > 1024) return null;
    const saved = JSON.parse(raw);
    if (!saved || typeof saved.operationId !== "string" || typeof saved.planDigest !== "string" ||
        Object.keys(saved).sort().join(",") !== "operationId,planDigest" ||
        !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(saved.operationId) ||
        !/^sha256:[0-9a-f]{64}$/.test(saved.planDigest)) return null;
    uiState.pendingComponentInstall = saved;
    return saved;
  } catch { return null; }
}

function renderModelsInstall() {
  const preselectedComponent = uiState.selectedInstallComponent || null;
  uiState.selectedInstallComponent = null;
  const modelsState = {
    status: "idle",
    value: null,
    capabilities: null,
    error: null,
    selectedId: preselectedComponent,
    bulkIds: [],
    filters: { search: preselectedComponent || "", kind: "all", state: "all", expense: "all" },
    preflight: { status: "idle", value: null, error: null, componentId: null },
    management: emptyComponentManagement(),
    pendingInstallation: pendingComponentInstallation(),
    acquisitionStatus: packAcquisition.snapshot(),
    setupJobs: [], setupBusy: false, setupError: null,
    installationStatus: null,
    installationNotice: null,
    checkingInstallation: false,
    installationError: null
  };
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let activeController = null;
  let refreshPromise = null;
  let planController = null;
  let planEpoch = 0;
  let managementController = null;
  let managementEpoch = 0;
  let ecosystemHost = null;
  let ecosystemPanel = null;
  if (typeof createEcosystemPacksPanel === "function" && typeof applicationClient === "object" && applicationClient !== null && typeof document !== "undefined") {
    ecosystemHost = document.createElement("div");
    ecosystemHost.className = "ecosystem-packs-mount";
    ecosystemPanel = createEcosystemPacksPanel({
      panel: () => ecosystemHost,
      applicationClient
    })();
  }

  const draw = () => {
    if (!mounted) return;
    renderModelsInstallSnapshot(modelsState, {
      refresh: () => readCatalog({ replaceActive: true }).then(() => reconcileInstallation()),
      reconcileInstallation: () => reconcileInstallation(),
      setFilter(key, value, restore = {}) {
        if (modelsState.management.status === "working") return;
        modelsState.filters[key] = value;
        modelsState.bulkIds = [];
        managementEpoch += 1;
        managementController?.abort();
        managementController = null;
        modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
        modelsState.management = emptyComponentManagement(modelsState.selectedId);
        draw();
        requestAnimationFrame(() => {
          if (!mounted) return;
          const target = Array.from(elements.workspacePanel.querySelectorAll("[data-focus-key]")).find(
            (candidate) => candidate.dataset.focusKey === restore.focusKey
          );
          target?.focus();
          if (
            Number.isSafeInteger(restore.selection) &&
            typeof target?.setSelectionRange === "function"
          ) target.setSelectionRange(restore.selection, restore.selection);
        });
      },
      select(componentId, focusKey) {
        if (modelsState.management.status === "working") return;
        if (modelsState.selectedId === componentId) return;
        modelsState.bulkIds = [];
        modelsState.selectedId = componentId;
        planController?.abort();
        planController = null;
        managementEpoch += 1;
        managementController?.abort();
        managementController = null;
        modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
        modelsState.management = emptyComponentManagement(componentId);
        draw();
        requestAnimationFrame(() => {
          if (!mounted) return;
          Array.from(elements.workspacePanel.querySelectorAll("[data-focus-key]")).find(
            (candidate) => candidate.dataset.focusKey === focusKey
          )?.focus();
        });
      },
      selectBulk(componentIds) {
        if (modelsState.management.status === "working") return;
        const requested = new Set(componentIds);
        modelsState.bulkIds = (modelsState.value?.offers || []).filter((offer) =>
          requested.has(offer.id) && bulkInstallEligible(offer) && componentMatchesFilters(offer, modelsState.filters)
        ).map((offer) => offer.id);
        planEpoch += 1;
        planController?.abort();
        managementEpoch += 1;
        managementController?.abort();
        modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
        modelsState.management = emptyComponentManagement(modelsState.selectedId);
        drawPreservingFocus();
      },
      reviewImpact: () => reviewImpact(),
      reviewInstall: () => reviewInstall(),
      reviewRepair: () => reviewInstall({ repair: true }),
      reviewRelease: () => reviewRelease(),
      acquire: () => acquirePack(),
      uploadFile: (entryId, fileIndex, file) => uploadPackFile(entryId, fileIndex, file),
      progress: () => {
        const management = modelsState.management;
        if (!management.acquisitionOperationId || !management.review) return Promise.resolve({ state: "inactive" });
        return componentsClient.packAcquisitionProgress({
          reviewSha256: management.review.review_sha256,
          operationId: management.acquisitionOperationId
        });
      },
      install: () => installReviewed(),
      startSetup: () => startBackgroundSetup(),
      refreshSetups: () => refreshSetups(),
      cancelSetup: (job) => setupAction("setup_cancel", job),
      removeSetup: (job) => setupAction("setup_remove", job),
      recover: () => recoverPacks(),
      verify: () => verifyPack(),
      enable: () => setPackEnabled(true),
      disable: () => setPackEnabled(false),
      release: () => releaseReviewed(),
      cancel: () => packAcquisition.cancel(),
      reconcileAcquisition: () => packAcquisition.reconcile(),
      setReleaseTarget(value) {
        if (!["latest", "bundled"].includes(value)) return;
        modelsState.management = { ...emptyComponentManagement(modelsState.management.componentId),
          confirmExpensive: modelsState.management.confirmExpensive, releaseTarget: value };
        drawPreservingFocus();
      },
      setConfirmExpensive(value) {
        modelsState.management.confirmExpensive = value;
        modelsState.management.reviewKind = null;
        modelsState.management.review = null;
        modelsState.management.acquisition = null;
        modelsState.management.receipt = null;
        modelsState.management.error = null;
        modelsState.management.confirmed = false;
        modelsState.management.acceptedLicenses = {};
        drawPreservingFocus();
      },
      setConfirmed(value) {
        modelsState.management.confirmed = value;
        drawPreservingFocus();
      },
      setLicenseAccepted(licenseId, value) {
        modelsState.management.acceptedLicenses = {
          ...modelsState.management.acceptedLicenses,
          [licenseId]: value
        };
        drawPreservingFocus();
      },
      setTimeoutSeconds(value) {
        const maximum = modelsState.management.reviewKind === "pack-install" ? 1795 : nativeInstallTimeoutLimit(modelsState.management.review);
        if (Number.isFinite(value)) modelsState.management.timeoutSeconds = Math.max(1, Math.min(maximum, Math.round(value)));
        // Keep the button mounted when this change fires during its click.
        return modelsState.management.timeoutSeconds;
      }
    }, ecosystemHost);
  };

  const drawPreservingFocus = (focusKey = currentWorkspaceFocusKey()) => {
    draw();
    restoreWorkspaceFocus(focusKey);
  };

  let setupTimer = null;
  async function refreshSetups() {
    if (!mounted || suspended || modelsState.setupBusy) return;
    clearTimeout(setupTimer); setupTimer = null;
    modelsState.setupBusy = true;
    try {
      const result = await componentsClient.setupList();
      if (!mounted || suspended) return;
      const activeIds = new Set(modelsState.setupJobs.filter(job => job.active).map(job => job.job_id));
      modelsState.setupJobs = result.jobs; modelsState.setupError = null;
      if (result.jobs.some(job => activeIds.has(job.job_id) && !job.active)) void readCatalog();
    } catch (error) { if (mounted && !suspended) modelsState.setupError = error; }
    finally {
      modelsState.setupBusy = false;
      if (mounted && !suspended) {
        drawPreservingFocus();
        if (modelsState.setupJobs.some(job => job.active)) setupTimer = setTimeout(refreshSetups, 15000);
      }
    }
  }
  async function setupAction(action, job) {
    if (!mounted || suspended || modelsState.setupBusy) return;
    modelsState.setupBusy = true; drawPreservingFocus();
    try {
      await componentsClient.setupAction(action, { job_id: job.job_id, ...(action === "setup_remove" ? { revision: job.revision } : {}) });
      modelsState.setupError = null;
    } catch (error) { modelsState.setupError = error; }
    finally { modelsState.setupBusy = false; if (mounted && !suspended) drawPreservingFocus(); }
    if (!modelsState.setupError) await refreshSetups();
  }
  function startBackgroundSetup() {
    const management = modelsState.management;
    if (!management.review || management.reviewKind !== "pack-install" || !management.confirmed) return Promise.resolve(null);
    let accepted;
    try { accepted = acceptedLicenseDigests(); } catch (error) { management.error = error; drawPreservingFocus(); return Promise.resolve(null); }
    return runManagement("Starting reviewed background setup", signal => componentsClient.startSetup({
      review: management.review, acceptedLicenses: accepted, confirmed: true,
      operationId: browserCommandId("component-setup"), confirmExpensive: management.confirmExpensive,
      repairComponents: management.review.component_plan.repair_components || [], signal
    }), job => {
      management.confirmed = false;
      management.message = `Setup admitted: ${job.job_id}. It continues in the background; check the setup panel.`;
    }).finally(() => refreshSetups());
  }

  async function reconcileInstallation() {
    const pending = pendingComponentInstallation();
    if (!mounted || suspended || modelsState.checkingInstallation) return null;
    modelsState.pendingInstallation = pending;
    if (!pending) {
      modelsState.pendingInstallation = null;
      drawPreservingFocus();
      return null;
    }
    modelsState.checkingInstallation = true;
    modelsState.installationError = null;
    drawPreservingFocus();
    try {
      const observed = await componentsClient.packInstallationStatus(pending);
      const current = pendingComponentInstallation();
      if (!mounted || suspended || current?.operationId !== pending.operationId || current?.planDigest !== pending.planDigest) return null;
      modelsState.installationStatus = observed;
      if (["completed", "rolled_back"].includes(observed.phase)) {
        pendingComponentInstallation(null);
        modelsState.pendingInstallation = null;
        modelsState.management = emptyComponentManagement(modelsState.selectedId);
        modelsState.installationNotice = observed.phase === "completed"
          ? "Installation completed. Its original transaction was verified; no installation was repeated."
          : "Installation rolled back. Review and approve a new request before retrying.";
        await readCatalog({ replaceActive: true, preserveManagement: true });
      }
      return observed;
    } catch (error) {
      if (mounted && !suspended) modelsState.installationError = error;
      return null;
    } finally {
      modelsState.checkingInstallation = false;
      if (mounted && !suspended) drawPreservingFocus();
    }
  }

  function readCatalog({ replaceActive = false, preserveManagement = false } = {}) {
    if (!mounted || suspended) return Promise.resolve(modelsState.value);
    if (modelsState.management.status === "working") return Promise.resolve(modelsState.value);
    if (refreshPromise !== null && !replaceActive) return refreshPromise;
    if (replaceActive) {
      epoch += 1;
      activeController?.abort();
      refreshPromise = null;
    }
    const selectedEpoch = ++epoch;
    planEpoch += 1;
    planController?.abort();
    planController = null;
    modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
    const controller = new AbortController();
    activeController = controller;
    modelsState.status = "loading";
    modelsState.error = null;
    drawPreservingFocus();
    const read = Promise.all([
      componentsClient.firstRun({ signal: controller.signal }),
      componentsClient.capabilities({ signal: controller.signal })
    ]).then(([value, capabilities]) => {
      if (!mounted || suspended || controller.signal.aborted || selectedEpoch !== epoch) {
        return modelsState.value;
      }
      modelsState.value = value;
      modelsState.capabilities = capabilities;
      modelsState.bulkIds = modelsState.bulkIds.filter((id) =>
        value.offers.some((offer) => offer.id === id && bulkInstallEligible(offer))
      );
      modelsState.status = "ready";
      modelsState.error = null;
      if (!value.offers.some((offer) => offer.id === modelsState.selectedId)) {
        modelsState.selectedId = value.offers[0]?.id ?? null;
      }
      modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
      if (!preserveManagement || modelsState.management.componentId !== modelsState.selectedId) {
        modelsState.management = emptyComponentManagement(modelsState.selectedId);
      }
      drawPreservingFocus();
      return value;
    }).catch((error) => {
      if (controller.signal.aborted || !mounted || selectedEpoch !== epoch) {
        return modelsState.value;
      }
      modelsState.status = "error";
      modelsState.error = error;
      drawPreservingFocus();
      return modelsState.value;
    });
    const tracked = read.finally(() => {
      if (activeController === controller) activeController = null;
      if (refreshPromise === tracked) refreshPromise = null;
    });
    refreshPromise = tracked;
    return tracked;
  }

  function reviewImpact() {
    const componentId = modelsState.selectedId;
    if (!mounted || suspended || componentId === null) return Promise.resolve(null);
    const stateRevision = modelsState.value?.state_revision;
    if (!Number.isSafeInteger(stateRevision)) return Promise.resolve(null);
    planController?.abort();
    const selectedPlanEpoch = ++planEpoch;
    const controller = new AbortController();
    planController = controller;
    modelsState.preflight = {
      status: "loading",
      value: null,
      error: null,
      componentId
    };
    drawPreservingFocus("models.install.preflight");
    return componentsClient.plan([componentId], {
      confirmExpensive: false,
      signal: controller.signal
    }).then((value) => {
      if (
        !mounted ||
        suspended ||
        controller.signal.aborted ||
        selectedPlanEpoch !== planEpoch ||
        modelsState.selectedId !== componentId
      ) {
        return null;
      }
      if (value.state_revision !== stateRevision || modelsState.value?.state_revision !== stateRevision) {
        throw new Error("Component state changed during preflight; refresh and review the current impact again");
      }
      if (value.executes_commands !== false) {
        throw new Error("Component preflight unexpectedly reported command execution");
      }
      modelsState.preflight = { status: "ready", value, error: null, componentId };
      drawPreservingFocus("models.install.preflight");
      return value;
    }).catch((error) => {
      if (
        controller.signal.aborted ||
        !mounted ||
        selectedPlanEpoch !== planEpoch ||
        modelsState.selectedId !== componentId
      ) return null;
      modelsState.preflight = { status: "error", value: null, error, componentId };
      drawPreservingFocus("models.install.preflight");
      return null;
    }).finally(() => {
      if (planController === controller) planController = null;
    });
  }

  function selectedOffer() {
    return modelsState.value?.offers.find((offer) => offer.id === modelsState.selectedId) || null;
  }

  function acceptedLicenseDigests() {
    const review = modelsState.management.review;
    if (!review || modelsState.management.reviewKind !== "pack-install") {
      throw new Error("Review this add-on pack first.");
    }
    const accepted = {};
    for (const [licenseId, digest] of Object.entries(review.required_license_acceptances)) {
      if (modelsState.management.acceptedLicenses[licenseId] !== true) {
        throw new Error(`Accept the exact ${licenseId} license digest before continuing`);
      }
      accepted[licenseId] = digest;
    }
    return accepted;
  }

  function runManagement(action, operation, onSuccess, { cancelSupported = false, allowPending = false } = {}) {
    const componentId = modelsState.selectedId;
    if (!mounted || suspended || componentId === null || modelsState.management.status === "working" || (!allowPending && (pendingComponentInstallation() || packAcquisition.snapshot().pending))) {
      return Promise.resolve(null);
    }
    managementController?.abort();
    const selectedManagementEpoch = ++managementEpoch;
    const controller = new AbortController();
    managementController = controller;
    modelsState.management.status = "working";
    modelsState.management.action = action;
    modelsState.management.startedAtMs = performance.now();
    modelsState.management.error = null;
    modelsState.management.cancelSupported = cancelSupported;
    modelsState.management.message = null;
    drawPreservingFocus();
    return operation(controller.signal).then((value) => {
      if (!mounted || suspended || controller.signal.aborted ||
          selectedManagementEpoch !== managementEpoch || modelsState.selectedId !== componentId) {
        return null;
      }
      modelsState.management.status = "ready";
      modelsState.management.action = null;
      modelsState.management.startedAtMs = null;
      modelsState.management.cancelSupported = false;
      onSuccess(value);
      drawPreservingFocus();
      if (modelsState.status === "stale") {
        return readCatalog({ replaceActive: true, preserveManagement: true }).then(() => value);
      }
      return value;
    }).catch((error) => {
      if (!mounted || selectedManagementEpoch !== managementEpoch || modelsState.selectedId !== componentId) {
        return null;
      }
      modelsState.management.status = "ready";
      modelsState.management.action = null;
      modelsState.management.startedAtMs = null;
      modelsState.management.cancelSupported = false;
      if (controller.signal.aborted) {
        modelsState.management.confirmed = false;
        modelsState.management.error = new Error(
          cancelSupported
            ? "Cancellation requested. Refresh the status before trying again."
            : "The request ended. Refresh its status before trying again."
        );
      } else {
        modelsState.management.error = error;
      }
      if (!suspended) drawPreservingFocus();
      return null;
    }).finally(() => {
      if (managementController === controller) managementController = null;
    });
  }

  function reviewInstall({ repair = false } = {}) {
    const offer = selectedOffer();
    if (!offer) return Promise.resolve(null);
    if (repair && (offer.installability.lifecycle !== "component_pack" ||
        !["installed", "disabled"].includes(offer.installed_status))) return Promise.resolve(null);
    const selected = !repair && modelsState.bulkIds.length
      ? modelsState.value.offers.filter((item) => modelsState.bulkIds.includes(item.id)) : [offer];
    const repairComponents = selected.filter((item) => repair || item.installed_status === "failed").map((item) => item.id);
    const confirmExpensive = modelsState.management.confirmExpensive;
    const currentPython = (modelsState.capabilities?.current_python_component_ids || []).includes(offer.id);
    const currentRelease = currentPython || (modelsState.capabilities?.current_native_component_ids || []).includes(offer.id);
    if (modelsState.bulkIds.length || (offer.installability.lifecycle === "component_pack" && !(currentPython && modelsState.management.releaseTarget !== "bundled"))) {
      return runManagement(
        "Reviewing this add-on pack…",
        (signal) => componentsClient.reviewPack(selected.map((item) => item.id), {
          confirmExpensive,
          repairComponents,
          signal
        }),
        (review) => {
          if (modelsState.management.reviewKind !== "pack-install") {
            modelsState.management.timeoutSeconds = 1795;
          }
          modelsState.management.reviewKind = "pack-install";
          modelsState.management.review = review;
          modelsState.management.acquisition = null;
          modelsState.management.verification = null;
          modelsState.management.releasePlan = null;
          modelsState.management.receipt = null;
          modelsState.management.confirmed = false;
          modelsState.management.acceptedLicenses = {};
        }
      );
    }
    if (offer.installability.lifecycle === "native_archive" || currentPython) {
      return runManagement(
        "Reviewing this component…",
        (signal) => componentsClient.reviewNative(offer.id, {
          confirmExpensive,
          releaseTarget: currentRelease ? modelsState.management.releaseTarget : "bundled",
          signal
        }),
        (review) => {
          modelsState.management.reviewKind = "native-install";
          modelsState.management.timeoutSeconds = nativeInstallDefaultTimeout(review);
          modelsState.management.review = review;
          modelsState.management.nativeUpdateOperationId = null;
          modelsState.management.acquisition = null;
          modelsState.management.verification = null;
          modelsState.management.releasePlan = null;
          modelsState.management.receipt = null;
          modelsState.management.confirmed = false;
          modelsState.management.acceptedLicenses = {};
        }
      );
    }
    return Promise.resolve(null);
  }

  function acquirePack() {
    const management = modelsState.management;
    if (!management.review || management.reviewKind !== "pack-install" || !management.confirmed ||
        management.status === "working") {
      return Promise.resolve(null);
    }
    let accepted;
    try {
      accepted = acceptedLicenseDigests();
    } catch (error) {
      management.error = error;
      drawPreservingFocus();
      return Promise.resolve(null);
    }
    const operationId = browserCommandId("components-pack-acquire");
    management.acquisitionOperationId = operationId;
    return runManagement(
      "Downloading and checking files",
      () => packAcquisition.start({
        review: management.review,
        acceptedLicenses: accepted,
        confirmed: true,
        operationId,
        timeoutSeconds: management.timeoutSeconds
      }),
      (receipt) => {
        management.acquisition = receipt;
        management.receipt = receipt;
        management.confirmed = false;
        management.message = "Files verified. Approve installation to finish setup.";
        recordFeedback("Reviewed component files were acquired and verified. Confirm again to install them.");
      },
      { cancelSupported: true }
    ).finally(() => {
      if (!packAcquisition.snapshot().pending && management.acquisitionOperationId === operationId) management.acquisitionOperationId = null;
    });
  }

  function uploadPackFile(entryId, fileIndex, file) {
    const management = modelsState.management;
    if (!file || !management.review || management.reviewKind !== "pack-install" ||
        !management.confirmed || management.status === "working") return Promise.resolve(null);
    let accepted;
    try { accepted = acceptedLicenseDigests(); } catch (error) {
      management.error = error; drawPreservingFocus(); return Promise.resolve(null);
    }
    let lastUpdate = 0;
    return runManagement("Importing local file", (signal) => componentsClient.uploadPackFile({
      review: management.review, entryId, fileIndex, file, acceptedLicenses: accepted,
      confirmed: true, signal, onProgress(received, total) {
        if (performance.now() - lastUpdate < 500 && received !== total) return;
        lastUpdate = performance.now();
        management.message = `Importing local file: ${Math.round(received * 100 / total)}%`;
        drawPreservingFocus();
      }
    }), (receipt) => {
      management.receipt = receipt;
      management.acquisition = null;
      management.confirmed = false;
      management.message = "Local file verified. Approve Download files to check the cache and fetch only missing files, then approve installation.";
    }, { cancelSupported: true });
  }

  function installReviewed() {
    const offer = selectedOffer();
    const management = modelsState.management;
    if (!offer || !management.review || !management.confirmed) return Promise.resolve(null);
    if (management.reviewKind === "pack-install") {
      let accepted;
      try {
        accepted = acceptedLicenseDigests();
      } catch (error) {
        management.error = error;
        drawPreservingFocus();
        return Promise.resolve(null);
      }
      return runManagement(
        "Installing the reviewed add-on pack…",
        async (signal) => {
          const pending = { operationId: browserCommandId("components-pack-install"), planDigest: management.review.component_plan.plan_digest };
          pendingComponentInstallation(pending);
          modelsState.pendingInstallation = pending;
          modelsState.installationStatus = null;
          modelsState.installationError = null;
          modelsState.installationNotice = null;
          management.confirmed = false;
          drawPreservingFocus();
          try {
            const receipt = await componentsClient.installPack({
              review: management.review, acceptedLicenses: accepted, confirmed: true,
              operationId: pending.operationId, signal
            });
            // Retain a received terminal result even if the original panel was disposed.
            const current = pendingComponentInstallation();
            if (current?.operationId === pending.operationId && current?.planDigest === pending.planDigest) {
              pendingComponentInstallation(null);
              modelsState.pendingInstallation = null;
            }
            return receipt;
          } catch (error) {
            // Abort/transport loss does not cancel a server-side transaction.
            management.confirmed = false;
            throw error;
          }
        },
        (receipt) => {
          management.receipt = receipt;
          management.review = null;
          management.acquisition = null;
          management.reviewKind = null;
          management.confirmed = false;
          management.acceptedLicenses = {};
          modelsState.bulkIds = [];
          modelsState.status = "stale";
          management.message = "Installed. You can verify the files below.";
          recordFeedback("Package installed.");
        }
      );
    }
    if (management.reviewKind === "native-install") {
      const operationId = management.nativeUpdateOperationId ??= browserCommandId("components-native-install");
      return runManagement(
        "Starting the reviewed native component installation in the background",
        (signal) => runtimeUpdateClient.request("runtime_native_install", {
          component_id: offer.id, reviewed_bundle: management.review, confirmed: true,
          operation_id: operationId,
          timeout_seconds: management.timeoutSeconds
        }, signal),
        (job) => {
          management.receipt = null;
          management.review = null;
          management.reviewKind = null;
          management.nativeUpdateOperationId = null;
          management.confirmed = false;
          modelsState.status = "stale";
          management.message = `Installation admitted: ${job.job_id}. Other work can continue. Settings > System > Runtime updates shows progress and cancellation.`;
          runtimeUpdateMonitor.refresh().catch(() => {});
          recordFeedback("Native installation started in the background; completion will appear in App notices.");
        }
      );
    }
    return Promise.resolve(null);
  }

  function recoverPacks() {
    if (pendingComponentInstallation() && modelsState.installationStatus?.phase !== "recovery_required") return Promise.resolve(null);
    return runManagement(
      "Recovering interrupted component-pack journals",
      (signal) => componentsClient.recoverPacks({ signal }),
      (receipt) => {
        modelsState.management.receipt = receipt;
        modelsState.management.confirmed = false;
        if (receipt.recoveries.length) modelsState.status = "stale";
        recordFeedback(receipt.recoveries.length
          ? `${receipt.recoveries.length} interrupted component transactions recovered.`
          : "No interrupted component transaction required recovery.");
      },
      { allowPending: true }
    ).then(() => reconcileInstallation());
  }

  function verifyPack() {
    const offer = selectedOffer();
    if (!offer) return Promise.resolve(null);
    return runManagement(
      "Verifying installed component-pack integrity",
      (signal) => componentsClient.verifyPack(offer.id, { signal }),
      (verification) => {
        modelsState.management.verification = verification;
        modelsState.management.receipt = verification;
        modelsState.management.confirmed = false;
        recordFeedback("Installed files passed integrity checks.");
      }
    );
  }

  function setPackEnabled(enabled) {
    const offer = selectedOffer();
    if (!offer || !modelsState.management.confirmed) return Promise.resolve(null);
    return runManagement(
      enabled ? "Enabling the selected component pack" : "Disabling the selected component pack",
      (signal) => componentsClient.setPackEnabled(offer.id, {
        enabled,
        operationId: browserCommandId(enabled ? "components-pack-enable" : "components-pack-disable"),
        signal
      }),
      (receipt) => {
        modelsState.management.confirmed = false;
        if (receipt.job_id) {
          modelsState.setupJobs = [receipt, ...modelsState.setupJobs.filter(job => job.job_id !== receipt.job_id)];
          modelsState.management.message = "Enable queued. See background setup jobs for progress or cancellation.";
          void refreshSetups();
          return;
        }
        modelsState.management.receipt = receipt;
        modelsState.status = "stale";
        modelsState.management.message = enabled ? "Enabled." : "Disabled.";
        recordFeedback(`Package ${enabled ? "enabled" : "disabled"}.`);
      }
    );
  }

  function reviewRelease() {
    const offer = selectedOffer();
    if (!offer) return Promise.resolve(null);
    return runManagement(
      "Checking the removal plan…",
      (signal) => componentsClient.reviewNativeRelease(offer.id, { signal }),
      (plan) => {
        modelsState.management.reviewKind = "native-release";
        modelsState.management.review = null;
        modelsState.management.releasePlan = plan;
        modelsState.management.receipt = null;
        modelsState.management.confirmed = false;
      }
    );
  }

  function releaseReviewed() {
    const offer = selectedOffer();
    const management = modelsState.management;
    if (!offer || !management.confirmed) return Promise.resolve(null);
    if (offer.installability.lifecycle === "component_pack" && management.verification) {
      const operationId = browserCommandId("components-pack-release");
      const lockSha256 = management.verification.lock_sha256;
      return runManagement(
        "Removing the checked add-on pack…",
        (signal) => componentsClient.releasePack(offer.id, {
          lockSha256,
          confirmation: `remove:${offer.id}:${lockSha256}`,
          operationId,
          signal
        }),
        (receipt) => {
          management.receipt = receipt;
          management.verification = null;
          management.confirmed = false;
          modelsState.status = "stale";
          management.message = "Removed. Shared files still in use were retained.";
          recordFeedback("Package removed.");
        }
      );
    }
    if (management.reviewKind === "native-release" && management.releasePlan) {
      return runManagement(
        "Removing the reviewed component…",
        (signal) => componentsClient.releaseNative(offer.id, {
          plan: management.releasePlan,
          confirmed: true,
          operationId: browserCommandId("components-native-release"),
          signal
        }),
        (receipt) => {
          management.receipt = receipt;
          management.releasePlan = null;
          management.reviewKind = null;
          management.confirmed = false;
          modelsState.status = "stale";
          management.message = "Removed.";
          recordFeedback("Native component removed.");
        }
      );
    }
    return Promise.resolve(null);
  }

  const unsubscribeAcquisition = packAcquisition.subscribe(value => {
    modelsState.acquisitionStatus = value;
    if (!mounted || suspended) return;
    if (!value.pending && ["completed", "cancelled", "failed"].includes(value.phase)) {
      modelsState.management.confirmed = false;
      if (!managementController) {
        modelsState.management.message = value.phase === "completed"
          ? "Download completed. Prepare a fresh review to verify and install the saved files."
          : `Download ${value.phase}; cleanup confirmed. Verified files remain available.`;
      }
    }
    drawPreservingFocus();
  });
  draw();
  readCatalog().then(() => reconcileInstallation());
  refreshSetups();
  return {
    dispose() {
      clearTimeout(setupTimer);
      unsubscribeAcquisition();
      ecosystemPanel?.dispose?.();
      modelsState.management.confirmed = false;
      mounted = false;
      epoch += 1;
      planEpoch += 1;
      managementEpoch += 1;
      activeController?.abort();
      planController?.abort();
      managementController?.abort();
      activeController = null;
      planController = null;
      managementController = null;
      refreshPromise = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      clearTimeout(setupTimer);
      modelsState.management.confirmed = false;
      epoch += 1;
      planEpoch += 1;
      managementEpoch += 1;
      activeController?.abort();
      planController?.abort();
      managementController?.abort();
      activeController = null;
      planController = null;
      managementController = null;
      refreshPromise = null;
      modelsState.status = modelsState.value === null ? "idle" : "stale";
      modelsState.preflight = { status: "idle", value: null, error: null, componentId: null };
      if (modelsState.management.status === "working") {
        modelsState.management.status = "ready";
        modelsState.management.action = null;
        modelsState.management.cancelSupported = false;
        modelsState.management.error = new Error(
          "The request stopped when you left this page. Refresh its status before trying again."
        );
      }
      draw();
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      refreshSetups();
      modelsState.acquisitionStatus = packAcquisition.snapshot();
      readCatalog({ replaceActive: true }).then(() => reconcileInstallation());
    },
    onProductState() {
      // Component reads stay finite and explicit; Product State does not poll this page.
    }
  };
}

function modelsRuntimeHeader(viewState, {
  kicker,
  title,
  description,
  refreshLabel,
  focusKey,
  refresh
}) {
  const panel = element("section", "panel models-runtime-header");
  const heading = element("div", "models-summary-heading");
  const copy = element("div");
  copy.append(
    element("span", "panel-kicker", kicker),
    element("h2", "", title),
    element("p", "", description)
  );
  const button = element(
    "button",
    "button secondary",
    ["loading", "refreshing"].includes(viewState.status)
      ? "Checking the latest status…"
      : refreshLabel
  );
  button.type = "button";
  button.dataset.focusKey = focusKey;
  button.setAttribute(
    "aria-busy",
    String(["loading", "refreshing"].includes(viewState.status))
  );
  button.addEventListener("click", () => refresh({ replaceActive: true }));
  heading.append(copy, button);
  panel.append(heading);

  const section = viewState.value?.section || null;
  panel.append(stateList([
    ["Workspace state", viewState.status],
    ["Source state", section?.health?.state],
    ["Freshness", section?.health?.freshness],
    ["Completeness", section?.health?.completeness],
    ["Rows on this page", section?.items?.length],
    ["Additional page", section?.page?.has_more ? "yes" : "no"],
    ["Automatic continuation", "off"],
    ["Last completed read", viewState.updatedAtMs === null
      ? "not yet"
      : UPDATE_TIME_FORMATTER.format(new Date(viewState.updatedAtMs))]
  ]));
  if (viewState.status === "stale") {
    panel.append(element(
      "p",
      "operations-inline-warning",
      "This retained page became stale while hidden. Refresh explicitly for current runtime truth."
    ));
  }
  if (viewState.error !== null) {
    panel.append(element(
      "p",
      "operations-inline-warning",
      safeClientError(viewState.error, "The runtime view could not be read.")
    ));
  }
  return panel;
}

function renderModelsRoutesSnapshot(viewState, refresh) {
  const stack = element("section", "models-runtime-stack");
  stack.append(modelsRuntimeHeader(viewState, {
    kicker: "CANONICAL MODEL ROUTES",
    title: "Worker and reviewer routes",
    description: "See which provider and model each worker or reviewer uses, along with its privacy settings and connection type.",
    refreshLabel: "Refresh model routes",
    focusKey: "models.routes.refresh",
    refresh
  }));
  const section = viewState.value?.section || null;
  if (section === null) {
    stack.append(["loading","refreshing"].includes(viewState.status) ? loadingState("Loading model connections…",{element})
      : errorState(viewState.error instanceof Error?viewState.error:new Error(viewState.error||"Model connections could not be read"),
          {element,fallback:"Model connections could not be read. Try Refresh.",onRetry:refresh}));
    elements.workspacePanel.replaceChildren(stack);
    return;
  }

  const boundary = element("section", "panel models-runtime-boundary");
  boundary.append(
    element("span", "panel-kicker", "AVAILABLE RESOURCES"),
    element("h2", "", "Worker and reviewer connections"),
    element("p", "", "This page shows worker and reviewer connections. Creative engines and the API server have their own settings. Credentials stay private.")
  );
  stack.append(boundary);

  if (section.items.length === 0) {
    stack.append(workEmptyState(
      "No model connections on this page",
      "Open Connect AI to add a connection. This page shows status; it does not test or load a model."
    ));
  } else {
    const grid = element("section", "models-route-grid");
    grid.setAttribute("aria-label", "Model connections");
    for (const route of section.items) {
      const card = element("article", "panel models-route-card");
      const heading = element("div", "models-runtime-card-heading");
      const identity = element("div");
      identity.append(
        element("span", "panel-kicker", "TEAM ROLE"),
        element("h3", "", humanizeToken(route.role)),
        element("code", "", route.item_id)
      );
      heading.append(
        identity,
        element(
          "span",
          `status-chip ${route.remote_endpoint ? "warning" : "ready"}`,
          route.remote_endpoint ? "remote endpoint" : "local endpoint"
        )
      );
      card.append(
        heading,
        stateList([
          ["Provider", route.provider_id],
          ["Model", route.model],
          ["Privacy", humanizeToken(route.privacy)],
          ["Endpoint class", route.remote_endpoint ? "remote" : "local"]
        ]),
        element(
          "p",
          "models-runtime-readonly-note",
          "View model connections and their status. To change a connection or its backups, open Connect AI."
        )
      );
      grid.append(card);
    }
    stack.append(grid);
  }
  elements.workspacePanel.replaceChildren(stack);
}

function mountModelsSupplemental(providerId, renderSnapshot) {
  const viewState = {
    status: "idle",
    value: null,
    error: null,
    updatedAtMs: null
  };
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let activeController = null;
  let refreshPromise = null;

  const draw = () => {
    if (mounted) renderSnapshot(viewState, refresh);
  };
  const drawPreservingFocus = (focusKey = currentWorkspaceFocusKey()) => {
    draw();
    restoreWorkspaceFocus(focusKey);
  };

  function refresh({ replaceActive = false } = {}) {
    if (!mounted || suspended) return Promise.resolve(viewState.value);
    if (refreshPromise !== null && !replaceActive) return refreshPromise;
    if (replaceActive) {
      epoch += 1;
      activeController?.abort();
      refreshPromise = null;
    }
    const selectedEpoch = ++epoch;
    const controller = new AbortController();
    activeController = controller;
    viewState.status = viewState.value === null ? "loading" : "refreshing";
    viewState.error = null;
    drawPreservingFocus();
    const read = operationsClient.readSupplemental(providerId, {
      limit: 99,
      signal: controller.signal
    }).then((value) => {
      if (
        !mounted || suspended || controller.signal.aborted || selectedEpoch !== epoch
      ) return viewState.value;
      viewState.value = value;
      viewState.status = value.section.health.state === "available"
        ? "ready"
        : value.section.health.state;
      viewState.error = null;
      viewState.updatedAtMs = Date.now();
      drawPreservingFocus();
      return value;
    }).catch((error) => {
      if (controller.signal.aborted || !mounted || selectedEpoch !== epoch) {
        return viewState.value;
      }
      viewState.status = "error";
      viewState.error = error;
      drawPreservingFocus();
      return viewState.value;
    });
    const tracked = read.finally(() => {
      if (activeController === controller) activeController = null;
      if (refreshPromise === tracked) refreshPromise = null;
    });
    refreshPromise = tracked;
    return tracked;
  }

  draw();
  refresh();
  return {
    dispose() {
      mounted = false;
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      epoch += 1;
      activeController?.abort();
      activeController = null;
      refreshPromise = null;
      viewState.status = viewState.value === null ? "idle" : "stale";
      draw();
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      if (viewState.value === null) refresh();
      else draw();
    },
    onProductState() {
      // These route-specific providers remain finite and manually refreshed.
    }
  };
}

function renderModelsRoutes() {
  return mountModelsSupplemental("model-routes", renderModelsRoutesSnapshot);
}

function createOutcomeCard({ kicker, title, description, workspace = "create", tab, note }) {
  const card = element("article", "panel create-outcome-card");
  card.append(
    element("span", "panel-kicker", kicker),
    element("h2", "", title),
    element("p", "", description)
  );
  const footer = element("div", "create-outcome-footer");
  footer.append(element("small", "", note));
  const open = element("button", "button secondary", "Open workspace");
  open.type = "button";
  open.dataset.focusKey = `create.outcome.${workspace}.${tab}`;
  open.addEventListener("click", () => navigate(workspace, tab));
  footer.append(open);
  card.append(footer);
  return card;
}

function renderCreateStudio() {
  const snapshot = uiState.productState.snapshot;
  const artifacts = snapshot?.artifacts?.artifacts || [];
  const operations = snapshot?.operations?.operations || [];
  const activeCreative = operations.filter((operation) =>
    isActiveOperationState(operation.state) &&
    ["tts.", "omni.", "comfy.", "media.", "vme."].some((prefix) =>
      String(operation.capability_id || "").startsWith(prefix)
    )
  ).length;
  const stack = element("section", "create-studio-stack");
  const hero = element("section", "hero-panel create-studio-hero");
  const copy = element("div", "hero-copy");
  copy.append(
    element("span", "panel-kicker", "CREATOR STUDIO"),
    element("h2", "", "Make something new."),
    element("p", "", "Create speech, images, video, and music. Choose a workspace to get started; advanced settings are there when you need them.")
  );
  const actions = element("div", "quick-actions");
  actions.append(
    actionButton("Create speech", "create", "speech", true),
    actionButton("Create image or video", "create", "visual"),
    actionButton("Create music or audio", "create", "audio"),
    actionButton("Open Media", "media", "library")
  );
  copy.append(actions);
  hero.append(copy);
  stack.append(hero);

  const metrics = element("section", "metric-grid");
  metrics.append(
    metricCard("Product state", productHealthLabel(snapshot), productUpdatedText(uiState.productState)),
    metricCard("Creative work", activeCreative, "Running jobs and items that need attention on this page"),
    metricCard("Shared artifacts", artifacts.length, snapshot?.artifacts?.page?.has_more ? "More are available" : "Saved outputs"),
    metricCard("Public ingress", publicIngressLabel(), "One authenticated Agent Rocko surface")
  );
  stack.append(metrics);

  const grid = element("section", "create-outcome-grid");
  grid.append(
    createOutcomeCard({ kicker: "VOICE & LANGUAGE", title: "Speech", description: "Create speech, choose voices, transcribe audio and add captions.", tab: "speech", note: "Long scripts, voices and captions in one place" }),
    createOutcomeCard({ kicker: "IMAGE & MOTION", title: "Image & Video", description: "Create and edit images or video with ComfyUI and other supported engines.", tab: "visual", note: "Outputs appear in your Media library" }),
    createOutcomeCard({ kicker: "MUSIC & SOUND", title: "Music & Audio", description: "Make music and sound effects. Each engine shows the options it supports, with advanced settings available when needed.", tab: "audio", note: "Each engine shows only the options it supports" }),
    createOutcomeCard({ kicker: "EDIT & MASTER", title: "Audio Edit & Finish", description: "Open audio from Media, select a section, apply supported processing, check it and save a new file.", tab: "finish", note: "The original remains untouched" }),
    createOutcomeCard({ kicker: "NODE WORK", title: "Comfy Workflows", description: "Open a ComfyUI workflow, check what it needs, then run it and follow its progress.", tab: "workflows", note: "Review models and GPU settings before running" }),
    createOutcomeCard({ kicker: "ALL OUTPUTS", title: "Media and lineage", description: "Find generated files in Media, play them and inspect their sources.", workspace: "media", tab: "library", note: "Your creations, together in one library" })
  );
  stack.append(grid);
  elements.workspacePanel.replaceChildren(stack);
}

const MEDIA_PAGE_LIMIT = 24;
const MEDIA_NATIVE_TYPES = new Set([
  "image/png", "image/jpeg", "image/webp", "image/gif", "image/avif"
]);
const MEDIA_DOWNLOAD_EXTENSIONS = Object.freeze({
  "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov",
  "audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3",
  "audio/flac": "flac", "audio/ogg": "ogg", "audio/mp4": "m4a",
  "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
  "image/gif": "gif", "image/avif": "avif",
  "text/plain": "txt", "application/json": "json", "application/xml": "xml",
  "application/x-subrip": "srt"
});

function mediaPreviewKind(artifact) {
  if (artifact.size_bytes > ARTIFACT_CLIENT_LIMITS.maximumNativePreviewBytes) return "oversize";
  const type = artifactBareMediaType(artifact.media_type);
  if (MEDIA_NATIVE_TYPES.has(type)) return "image";
  if (type.startsWith("audio/")) return "audio";
  if (type.startsWith("video/")) return "video";
  if (
    type.startsWith("text/") ||
    ["application/json", "application/xml", "application/x-subrip"].includes(type) || /^application\/[\w.+-]+\+json$/iu.test(type)
  ) return "text";
  return "unsupported";
}

function mediaArtifactTitle(artifact) {
  return artifactTitle(artifact);
}

function mediaTypeMark(artifact) {
  const family = artifactMediaFamily(artifact.media_type);
  return { image: "IMG", audio: "AUD", video: "VID", text: "TXT", data: "DAT" }[family] || "FILE";
}

function mediaNavigationActions(currentTab, artifact = null) {
  const actions = element("div", "media-destination-actions");
  if (uiState.media.selectedArtifactId !== null) {
    const family = artifact?.media_type ? artifactMediaFamily(artifact.media_type) : null;
    const canUseInVideoEditor = family === null || ["video", "audio", "image"].includes(family);
    const destinations = [["chat", "canvas", "Add on Canvas"]];
    if (canUseInVideoEditor) destinations.push(["projects", "video", "Use in Video Editor"]);
    for (const [workspaceId, tabId, label] of destinations) {
      const destination = element("button", "button secondary", label);
      destination.type = "button";
      destination.addEventListener("click", () => navigate(workspaceId, tabId));
      actions.append(destination);
    }
  }
  return actions;
}

function releaseMediaElement(node) {
  if (!(node instanceof HTMLMediaElement)) {
    if (node instanceof HTMLImageElement) node.removeAttribute("src");
    return;
  }
  try {
    node.pause();
    node.removeAttribute("src");
    node.load();
  } catch (error) {
    reportBrowserError("Media preview cleanup", error);
  }
}

function renderMediaLibrary() {
  let target = element("section", "media-library-stack");
  elements.workspacePanel.replaceChildren(target);

  const thumbnails = createMediaThumbnails({ contentPath: id => artifactClient.nativeContentPath(id) });
  const artifactBudgetPanel = createArtifactBudgetPanel(element, applicationClient);
  const hostedMedia = createHostedMediaPanel(element, applicationClient, {
    selectedArtifact: () => uiState.media.selectedArtifactId,
    onSaved: () => { if (mounted && !suspended) readPage(0, {resetRevision: true}); }
  });

  const pageState = {
    status: "loading",
    section: null,
    error: null,
    cursors: [null],
    pageIndex: 0,
    revision: null,
    curationRevision: null,
    curated: false,
    stale: false
  };
  const detailState = { status: "idle", value: null, error: null };
  const filterDraft = { query: uiState.media.query, tag: uiState.media.tag,
    source: uiState.media.source, subdir: uiState.media.subdir, prefix: uiState.media.prefix, promptId: uiState.media.promptId, since: uiState.media.since,
    collection: uiState.media.collection, pinFilter: uiState.media.pinFilter };
  const extraFilterKeys = ["source", "subdir", "prefix", "promptId", "since"];
  const hasExtraFilters = () => extraFilterKeys.some(key => uiState.media[key]);
  let organizationOpen = Boolean(uiState.media.tag || uiState.media.collection || uiState.media.pinFilter !== "any" || hasExtraFilters());
  const previewState = { status: "idle", artifactId: null, text: null, truncated: false };
  const curationState = {
    status: "idle",
    artifactId: null,
    tags: "",
    collections: "",
    notes: "",
    pinned: false,
    preview: null,
    commandId: null,
    error: null
  };
  const batchState = {
    selected: new Set(),
    open: false,
    progress: null,
    status: "idle",
    tags: "",
    collections: "",
    notes: "",
    pinned: false,
    preview: null,
    commandId: null,
    error: null
  };
  // Omni output archive, adapted: ZIP export of the batch selection and a
  // preview-first cleanup of unreferenced library media / old export bundles.
  const archiveState = {
    status: "idle",
    action: null,
    error: null,
    bundle: null,
    exportName: "",
    exportLimitMiB: "500",
    exportOptionsOpen: false,
    cleanupOpen: false,
    storageCategory: "all",
    storageInventory: null,
    stagingOpen: false,
    stagingPreview: null,
    stagingResult: null,
    olderThanDays: "30",
    maxTotalGb: "",
    plan: null,
    results: null
  };
  let archiveController = null;
  const artifactActionState = {
    busy: null,
    verified: false,
    deleteConfirmed: false,
    error: null
  };
  let pageController = null;
  let detailController = null;
  let contentController = null;
  let curationController = null;
  let batchController = null;
  let artifactActionController = null;
  let previewElement = null;
  let mounted = true;
  let suspended = false;

  function stopPreview() {
    contentController?.abort();
    contentController = null;
    releaseMediaElement(previewElement);
    previewElement = null;
    previewState.status = "idle";
    previewState.artifactId = null;
    previewState.text = null;
    previewState.truncated = false;
  }

  function cancelCuration() {
    curationController?.abort();
    curationController = null;
    if (curationState.status === "loading") curationState.status = "idle";
    curationState.preview = null;
    curationState.commandId = null;
    curationState.error = null;
  }

  function abortReads() {
    pageController?.abort();
    detailController?.abort();
    contentController?.abort();
    curationController?.abort();
    batchController?.abort();
    artifactActionController?.abort();
    archiveController?.abort();
    archiveController = null;
    archiveState.status = "idle";
    pageController = null;
    detailController = null;
    contentController = null;
    curationController = null;
    batchController = null;
    artifactActionController = null;
    batchState.progress = null;
    artifactActionState.busy = null;
  }

  async function verifySelectedArtifact() {
    const detail = detailState.value;
    if (!detail || suspended || artifactActionState.busy !== null) return;
    const controller = new AbortController();
    artifactActionController = controller;
    artifactActionState.busy = "verify";
    artifactActionState.error = null;
    artifactActionState.verified = false;
    draw();
    try {
      const imageCheck = supportsImageCheck(detail.manifest);
      if (imageCheck) await artifactClient.validateImage(detail.manifest.artifact_id, { signal: controller.signal });
      else await artifactClient.verify(detail.manifest.artifact_id, { signal: controller.signal });
      if (!mounted || suspended || controller.signal.aborted || detailState.value !== detail) return;
      artifactActionState.verified = true;
      recordFeedback(imageCheck ? "Image header and saved-file integrity verified." : "Artifact bytes and manifest integrity verified.");
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      artifactActionState.error = error;
    } finally {
      if (artifactActionController === controller) {
        artifactActionController = null;
        artifactActionState.busy = null;
      }
      if (mounted && !suspended && detailState.value === detail) draw();
    }
  }

  function supportsImageCheck(manifest) {
    return manifest.size_bytes <= 20 * 1024 * 1024
      && ["image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"].includes(manifest.media_type);
  }

  async function deleteSelectedArtifact() {
    const detail = detailState.value;
    if (
      !detail ||
      suspended ||
      artifactActionState.busy !== null ||
      !artifactActionState.deleteConfirmed
    ) return;
    const artifactId = detail.manifest.artifact_id;
    const controller = new AbortController();
    artifactActionController = controller;
    artifactActionState.busy = "delete";
    artifactActionState.error = null;
    draw();
    let deleted = false;
    try {
      const result = await artifactClient.deleteArtifact(artifactId, {
        confirmation: `delete:${artifactId}`,
        signal: controller.signal
      });
      if (!mounted || suspended || controller.signal.aborted || detailState.value !== detail) return;
      deleted = result.deleted;
      if (!deleted) {
        artifactActionState.error = new Error("The artifact was not deleted because it is no longer present.");
      }
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      artifactActionState.error = error;
    } finally {
      if (artifactActionController === controller) {
        artifactActionController = null;
        artifactActionState.busy = null;
      }
    }
    if (!mounted || suspended) return;
    if (deleted) {
      stopPreview();
      uiState.media.selectedArtifactId = null;
      detailState.status = "idle";
      detailState.value = null;
      detailState.error = null;
      pageState.section = null;
      pageState.status = "idle";
      recordFeedback("Unreferenced artifact deleted from the shared store.");
      readPage(0, { resetRevision: true });
      return;
    }
    draw();
  }

  async function runArchiveAction(action, operation, onResult) {
    if (suspended || archiveState.status === "loading") return;
    archiveController?.abort();
    const controller = new AbortController();
    archiveController = controller;
    archiveState.status = "loading";
    archiveState.action = action;
    archiveState.error = null;
    draw();
    try {
      const value = await operation(controller.signal);
      if (!mounted || suspended || controller.signal.aborted) return;
      onResult(value);
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      archiveState.error = error;
    } finally {
      if (archiveController === controller) {
        archiveController = null;
        archiveState.status = "idle";
      }
    }
    if (mounted && !suspended) draw();
  }

  function exportBatchSelection() {
    const artifactIds = [...batchState.selected].sort();
    if (!artifactIds.length) return;
    archiveState.bundle = null;
    runArchiveAction("export", (signal) => artifactClient.exportBundle({ artifactIds,
      name: archiveState.exportName.trim() || null,
      maxTotalBytes: Number(archiveState.exportLimitMiB) * 1024 ** 2, signal }), (result) => {
      archiveState.bundle = result;
      recordFeedback(`Export bundle ready: ${result.memberCount} item${result.memberCount === 1 ? "" : "s"}, ${formatBytes(result.memberBytes)}.`);
    });
  }

  function cleanupNumber(text) {
    const value = String(text).trim();
    return value === "" ? null : Number(value);
  }

  function previewRetention() {
    archiveState.plan = null;
    archiveState.results = null;
    runArchiveAction("cleanup-preview", (signal) => artifactClient.retentionPreview({
      olderThanDays: cleanupNumber(archiveState.olderThanDays),
      maxTotalGb: cleanupNumber(archiveState.maxTotalGb),
      category: archiveState.storageCategory,
      signal
    }), (plan) => { archiveState.plan = plan; });
  }

  function applyRetention() {
    const plan = archiveState.plan;
    if (!plan?.candidates.length) return;
    const count = plan.candidates.length;
    if (!globalThis.confirm?.(`Delete ${count} unreferenced item${count === 1 ? "" : "s"}, freeing ${formatBytes(plan.candidate_bytes)}? This cannot be undone.`)) return;
    runArchiveAction("cleanup-apply", (signal) => artifactClient.retentionApply({
      artifactIds: plan.candidates.map((item) => item.artifact_id), signal
    }), (result) => {
      archiveState.plan = null;
      archiveState.results = result;
      archiveState.storageInventory = null;
      const removed = new Set(result.results.filter((item) => item.deleted).map((item) => item.artifact_id));
      for (const artifactId of removed) batchState.selected.delete(artifactId);
      if (removed.has(uiState.media.selectedArtifactId)) {
        stopPreview();
        uiState.media.selectedArtifactId = null;
        detailState.status = "idle";
        detailState.value = null;
        detailState.error = null;
      }
      recordFeedback(`Storage cleanup deleted ${result.deleted_count} item${result.deleted_count === 1 ? "" : "s"} (${formatBytes(result.freed_bytes)}).`);
      pageState.section = null;
      pageState.status = "idle";
      readPage(0, { resetRevision: true });
    });
  }

  function renderStorageCleanup() {
    const cleanup = element("details", "media-batch-panel");
    cleanup.open = archiveState.cleanupOpen;
    cleanup.addEventListener("toggle", () => { if (cleanup.isConnected) archiveState.cleanupOpen = cleanup.open; });
    cleanup.append(element("summary", "", "Storage cleanup"));
    const body = element("div", "media-batch-body");
    body.append(element("p", "media-preview-note",
      "Find unreferenced library media and old export bundles by age or a total-size budget. Pinned items and anything used by a project, run or canvas are never selected. Preview first; nothing is deleted until you confirm."));
    const inspect = element("button", "button secondary", "Inspect storage");
    inspect.type = "button"; inspect.disabled = archiveState.status === "loading";
    inspect.addEventListener("click", () => runArchiveAction("cleanup-inventory", signal => artifactClient.storageCategories({ signal }), value => { archiveState.storageInventory = value; }));
    body.append(inspect);
    if (archiveState.storageInventory) {
      const list = element("ul", "media-cleanup-list");
      for (const row of archiveState.storageInventory.categories) list.append(element("li", "",
        `${row.title}: ${formatBytes(row.bytes)} · ${row.count} items · ${formatBytes(row.reclaimable_bytes)} unreferenced · ${formatBytes(row.protected_bytes)} protected`));
      body.append(list);
    }
    const fields = element("div", "media-curation-editor");
    const numberField = (labelText, key, step, focusKey) => {
      const shell = element("label", "media-filter-field");
      shell.append(element("span", "", labelText));
      const control = element("input", "media-filter-control");
      control.type = "number";
      control.min = "0";
      control.step = step;
      control.value = archiveState[key];
      control.dataset.focusKey = focusKey;
      control.disabled = archiveState.status === "loading";
      control.addEventListener("input", () => {
        archiveState[key] = control.value;
        archiveState.plan = null;
        archiveState.results = null;
        draw();
      });
      shell.append(control);
      return shell;
    };
    const categoryField = element("label", "media-filter-field");
    categoryField.append(element("span", "", "Category"));
    const category = element("select", "media-filter-control"); category.setAttribute("aria-label", "Storage category");
    for (const [id, label] of [["all", "All library media"], ["image", "Images"], ["audio", "Audio and Speech"], ["video", "Video"], ["browser", "Browser screenshots"], ["exports", "Export bundles"]]) {
      const option = element("option", "", label); option.value = id; category.append(option);
    }
    category.value = archiveState.storageCategory; category.disabled = archiveState.status === "loading";
    category.addEventListener("change", () => { archiveState.storageCategory = category.value; archiveState.plan = archiveState.results = null; draw(); });
    categoryField.append(category);
    fields.append(categoryField,
      numberField("Older than (days)", "olderThanDays", "1", "media.cleanup.days"),
      numberField("Category target (GB)", "maxTotalGb", "0.1", "media.cleanup.budget")
    );
    const actions = element("div", "media-destination-actions media-curation-wide");
    const preview = element("button", "button secondary",
      archiveState.status === "loading" && archiveState.action === "cleanup-preview" ? "Checking…" : "Preview cleanup");
    preview.type = "button";
    preview.disabled = archiveState.status === "loading";
    preview.addEventListener("click", previewRetention);
    actions.append(preview);
    const plan = archiveState.plan;
    if (plan?.candidates.length) {
      const apply = element("button", "button danger",
        archiveState.status === "loading" && archiveState.action === "cleanup-apply" ? "Deleting…" : `Delete ${plan.candidates.length} item${plan.candidates.length === 1 ? "" : "s"}`);
      apply.type = "button";
      apply.disabled = archiveState.status === "loading";
      apply.addEventListener("click", applyRetention);
      actions.append(apply);
    }
    fields.append(actions);
    body.append(fields);
    body.append(element("p", "media-preview-note", "Targets apply to this cleanup preview. They do not impose a write quota or delete generated output automatically."));
    if (plan) {
      const summary = element("div", "media-preview-note");
      summary.setAttribute("role", "status");
      summary.append(element("p", "", plan.candidates.length
        ? `${plan.candidates.length} item${plan.candidates.length === 1 ? "" : "s"} · ${formatBytes(plan.candidate_bytes)} to free · library ${formatBytes(plan.media_total_bytes)} → ${formatBytes(plan.total_after_bytes)}`
        : "No unreferenced items match these limits."));
      summary.append(element("p", "", `${plan.kept.referenced} in use or pinned, ${plan.kept.lineage_parent} kept for derived media.`));
      if (!plan.within_budget_after) summary.append(element("p", "", plan.truncated
        ? "The library will remain above budget after this batch; preview again after cleanup."
        : "Items still in use keep the library above this budget."));
      if (plan.truncated) summary.append(element("p", "", "Only the first 1,000 matches are listed; run cleanup again afterwards."));
      summary.append(renderCleanupCandidates(element,plan.candidates,formatBytes,formatNanosecondTime));
      body.append(summary);
    }
    if (archiveState.results) {
      const kept = archiveState.results.results.filter((item) => !item.deleted).length;
      body.append(element("p", "media-preview-note",
        `Deleted ${archiveState.results.deleted_count} (${formatBytes(archiveState.results.freed_bytes)} freed)${kept ? `; ${kept} kept because they are in use again or already gone` : ""}.`));
      // The server's offer to give the freed space back to Windows; the Storage section does it, on request.
      const giveBack = archiveState.results.give_back;
      if (typeof giveBack?.words === "string") {
        const notice = element("p", "media-preview-note", `${giveBack.words} `);
        notice.dataset.giveBack = "true";
        const open = element("button", "button secondary", "Open Storage to give it back");
        open.type = "button";
        open.addEventListener("click", () => navigate("settings", "system"));
        notice.append(open);
        body.append(notice);
      }
    }
    const interrupted = element("details", "media-batch-panel");
    interrupted.open = archiveState.stagingOpen;
    interrupted.addEventListener("toggle", () => { if (interrupted.isConnected) archiveState.stagingOpen = interrupted.open; });
    interrupted.append(element("summary", "", "Interrupted imports"));
    const stagingBody = element("div", "media-batch-body");
    stagingBody.append(element("p", "media-preview-note", "Recover temporary space left by interrupted imports. Active transfers and saved media are preserved."));
    const inspectImports = element("button", "button secondary", "Inspect imports");
    inspectImports.type = "button"; inspectImports.disabled = archiveState.status === "loading";
    inspectImports.addEventListener("click", () => {
      archiveState.stagingPreview = null; archiveState.stagingResult = null;
      runArchiveAction("cleanup-import-preview", signal => artifactClient.stagingPreview({ signal }), value => { archiveState.stagingPreview = value; });
    });
    stagingBody.append(inspectImports);
    const importReview = archiveState.stagingPreview;
    if (importReview) {
      const status = element("p", "media-preview-note", `${importReview.candidate_count} interrupted imports · ${formatBytes(importReview.reclaimable_bytes)} to free · ${importReview.active_imports} active transfers preserved.`);
      status.setAttribute("role", "status"); stagingBody.append(status);
      if (importReview.unreviewed_entries) stagingBody.append(element("p", "media-preview-note", `${importReview.unreviewed_entries} older or unverified entries were left untouched. They require a separate review.`));
      if (importReview.candidate_count) {
        const clear = element("button", "button secondary", "Clear interrupted imports");
        clear.type = "button"; clear.disabled = archiveState.status === "loading";
        clear.addEventListener("click", () => {
          if (!globalThis.confirm?.(`Clear ${importReview.candidate_count} interrupted imports and free ${formatBytes(importReview.reclaimable_bytes)}?`)) return;
          runArchiveAction("cleanup-import-clear", signal => artifactClient.stagingClear({ reviewSha256: importReview.review_sha256, signal }), value => {
            archiveState.stagingPreview = null; archiveState.stagingResult = value;
          });
        });
        stagingBody.append(clear);
      }
    }
    if (archiveState.stagingResult) stagingBody.append(element("p", "media-preview-note", `Interrupted imports cleared · ${formatBytes(archiveState.stagingResult.freed_bytes)} freed.`));
    if (archiveState.status === "loading" && archiveState.action?.startsWith("cleanup-import")) {
      const progress = element("p", "media-preview-note", archiveState.action.endsWith("clear") ? "Clearing reviewed imports…" : "Checking import ownership…");
      progress.setAttribute("role", "status"); stagingBody.append(progress);
    }
    interrupted.append(stagingBody); body.append(interrupted);
    if (archiveState.error && archiveState.action?.startsWith("cleanup")) {
      body.append(element("p", "inline-error", archiveState.error.message || "Storage cleanup failed."));
    }
    cleanup.append(body);
    return cleanup;
  }

  function curationTerms(value) {
    return value.split(/[\r\n]+/u).map((item) => item.trim()).filter(Boolean);
  }

  function serverFilter() {
    const tag = uiState.media.tag.trim();
    const collection = uiState.media.collection.trim();
    const pinned = uiState.media.pinFilter === "pinned"
      ? true
      : uiState.media.pinFilter === "not-pinned"
        ? false
        : null;
    return {
      active: tag.length > 0 || collection.length > 0 || pinned !== null,
      tag: tag || null,
      collection: collection || null,
      pinned
    };
  }

  function curationDesired() {
    return {
      tags: curationTerms(curationState.tags),
      collections: curationTerms(curationState.collections),
      notes: curationState.notes,
      pinned: curationState.pinned
    };
  }

  function initializeCuration(curation) {
    curationState.status = "idle";
    curationState.artifactId = curation.artifact_id;
    curationState.tags = curation.tags.join("\n");
    curationState.collections = curation.collections.join("\n");
    curationState.notes = curation.notes;
    curationState.pinned = curation.pinned;
    curationState.preview = null;
    curationState.commandId = null;
    curationState.error = null;
  }

  function invalidateCuration() {
    curationState.preview = null;
    curationState.commandId = null;
    curationState.error = null;
    if (curationState.status !== "loading") curationState.status = "idle";
  }

  async function previewCuration() {
    const detail = detailState.value;
    if (!detail || suspended || curationState.status === "loading") return;
    curationController?.abort();
    const controller = new AbortController();
    curationController = controller;
    curationState.preview = null;
    curationState.commandId = null;
    curationState.status = "loading";
    curationState.error = null;
    draw();
    try {
      const preview = await artifactClient.previewCuration({
        items: [{
          artifactId: detail.curation.artifact_id,
          expectedRevision: detail.curation.revision,
          expectedChangeToken: detail.curation.change_token,
          desired: curationDesired()
        }],
        signal: controller.signal
      });
      if (!mounted || suspended || controller.signal.aborted || detailState.value !== detail) return;
      curationState.preview = preview;
      curationState.status = "reviewed";
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      curationState.status = "error";
      curationState.error = error;
    } finally {
      if (curationController === controller) curationController = null;
      if (mounted && !suspended && detailState.value === detail) draw();
    }
  }

  async function applyCuration() {
    const detail = detailState.value;
    const proof = curationState.preview;
    if (!detail || !proof || suspended || curationState.status === "loading") return;
    const controller = new AbortController();
    curationController = controller;
    curationState.status = "loading";
    curationState.error = null;
    curationState.commandId ??= browserCommandId("media-curation");
    draw();
    try {
      const receipt = await artifactClient.applyCuration({
        preview: proof,
        idempotencyKey: curationState.commandId,
        signal: controller.signal
      });
      if (!mounted || suspended || controller.signal.aborted || detailState.value !== detail) return;
      detailState.value = { ...detail, curation: receipt.items[0].state };
      initializeCuration(receipt.items[0].state);
      if (serverFilter().active && !receipt.replayed) pageState.stale = true;
      recordFeedback(receipt.replayed ? "Curation was already applied." : "Artifact organization saved.");
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      curationState.status = "error";
      curationState.error = error;
    } finally {
      if (curationController === controller) curationController = null;
      if (mounted && !suspended && detailState.value?.manifest?.artifact_id === detail.manifest.artifact_id) draw();
    }
  }

  function batchDesired() {
    return {
      tags: curationTerms(batchState.tags),
      collections: curationTerms(batchState.collections),
      notes: batchState.notes,
      pinned: batchState.pinned
    };
  }

  function invalidateBatchPreview() {
    batchState.preview = null;
    batchState.commandId = null;
    batchState.error = null;
    if (batchState.status !== "loading") batchState.status = "idle";
  }

  function toggleBatchArtifact(artifactId, selected) {
    if (selected) {
      if (batchState.selected.size >= ARTIFACT_CLIENT_LIMITS.maximumCurationBatch) {
        recordFeedback(`Batch organization is limited to ${ARTIFACT_CLIENT_LIMITS.maximumCurationBatch} artifacts.`);
        return false;
      }
      batchState.selected.add(artifactId);
      batchState.open = true;
    } else {
      batchState.selected.delete(artifactId);
    }
    invalidateBatchPreview();
    return true;
  }

  async function previewBatchCuration() {
    const artifactIds = [...batchState.selected].sort();
    if (!artifactIds.length || suspended || batchState.status === "loading") return;
    batchController?.abort();
    const controller = new AbortController();
    batchController = controller;
    batchState.status = "loading";
    batchState.error = null;
    batchState.preview = null;
    batchState.commandId = null;
    batchState.progress = { completed: 0, total: artifactIds.length };
    draw();
    try {
      const preview = await previewMediaCurationBatch(artifactClient, artifactIds, batchDesired(), {
        signal: controller.signal,
        onProgress(completed, total) {
          if (!mounted || suspended || controller.signal.aborted || batchController !== controller) return;
          batchState.progress = { completed, total };
          const status = target.querySelector("[data-media-batch-progress]");
          if (status) status.textContent = batchProgressText();
        }
      });
      if (!mounted || suspended || controller.signal.aborted) return;
      batchState.preview = preview;
      batchState.status = "reviewed";
    } catch (error) {
      if (!mounted || suspended || batchController !== controller) return;
      if (controller.signal.aborted) {
        batchState.status = "idle";
        return;
      }
      batchState.status = "error";
      batchState.error = error;
    } finally {
      if (batchController === controller) {
        batchController = null;
        batchState.progress = null;
      }
      if (mounted && !suspended) draw();
    }
  }

  async function applyBatchCuration() {
    const proof = batchState.preview;
    if (!proof || suspended || batchState.status === "loading") return;
    const controller = new AbortController();
    batchController = controller;
    batchState.status = "loading";
    batchState.error = null;
    batchState.commandId ??= browserCommandId("media-batch-curation");
    draw();
    try {
      const receipt = await artifactClient.applyCuration({
        preview: proof,
        idempotencyKey: batchState.commandId,
        signal: controller.signal
      });
      if (!mounted || suspended || controller.signal.aborted) return;
      const selectedReceipt = receipt.items.find((item) => item.state.artifact_id === uiState.media.selectedArtifactId);
      if (selectedReceipt && detailState.value?.manifest?.artifact_id === selectedReceipt.state.artifact_id) {
        detailState.value = { ...detailState.value, curation: selectedReceipt.state };
        initializeCuration(selectedReceipt.state);
      }
      batchState.preview = null;
      batchState.commandId = null;
      batchState.status = "idle";
      if (serverFilter().active && !receipt.replayed) pageState.stale = true;
      recordFeedback(receipt.replayed ? "Batch organization was already applied." : `${receipt.items.length} artifact organization records saved.`);
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      batchState.status = "error";
      batchState.error = error;
    } finally {
      if (batchController === controller) batchController = null;
      if (mounted && !suspended) draw();
    }
  }

  function selectedSummary() {
    return pageState.section?.artifacts.find(
      (artifact) => artifact.artifact_id === uiState.media.selectedArtifactId
    ) || null;
  }

  function batchProgressText() {
    const progress = batchState.progress;
    if (!progress) return "";
    return progress.completed === progress.total
      ? `Reviewing ${progress.total} items…`
      : `Checking ${progress.completed} of ${progress.total} items…`;
  }

  function drawPreview(container, artifact) {
    const preview = element("div", "media-preview-stage");
    const kind = mediaPreviewKind(artifact);
    if (previewState.status === "native") {
      let node = previewElement;
      if (node === null || node.dataset.artifactId !== artifact.artifact_id) {
        releaseMediaElement(node);
        if (kind === "image") {
          node = element("img", "media-preview-image");
          node.alt = `${mediaArtifactTitle(artifact)} preview`;
          node.loading = "eager";
        } else {
          node = element(kind, "media-preview-native");
          node.controls = true;
          node.preload = "metadata";
          node.autoplay = false;
          node.loop = false;
        }
        node.dataset.artifactId = artifact.artifact_id;
        node.src = artifactClient.nativeContentPath(artifact.artifact_id);
        previewElement = node;
      }
      preview.append(node);
    } else if (previewState.status === "text") {
      const text = element("pre", "media-text-preview", previewState.text);
      preview.append(text);
      if (previewState.truncated) {
        preview.append(element("small", "media-preview-note", "Preview stops after the first 64 KiB."));
      }
    } else if (previewState.status === "loading") {
      preview.setAttribute("aria-busy", "true");
      preview.append(mediaTypeIcon(element, artifact.media_type), element("p", "", "Loading bounded preview..."));
    } else {
      preview.append(mediaTypeIcon(element, artifact.media_type));
      const message = kind === "oversize"
        ? "This item is larger than the 64 MiB Library preview boundary."
        : kind === "unsupported"
          ? "This format stays metadata-only in the Library."
          : "Preview loads only when you ask for it.";
      preview.append(element("p", "", message));
    }
    container.append(preview);
  }

  async function startPreview() {
    const artifact = selectedSummary();
    if (artifact === null || suspended || previewState.status === "loading") return;
    stopPreview();
    const kind = mediaPreviewKind(artifact);
    if (["image", "audio", "video"].includes(kind)) {
      previewState.status = "native";
      previewState.artifactId = artifact.artifact_id;
      draw();
      return;
    }
    if (kind !== "text") {
      draw();
      return;
    }
    const controller = new AbortController();
    contentController = controller;
    previewState.status = "loading";
    previewState.artifactId = artifact.artifact_id;
    draw();
    try {
      const result = await artifactClient.readTextPreview(artifact.artifact_id, {
        sizeBytes: artifact.size_bytes,
        signal: controller.signal
      });
      if (
        !mounted || suspended || controller.signal.aborted ||
        contentController !== controller || previewState.artifactId !== artifact.artifact_id
      ) return;
      previewState.status = "text";
      previewState.text = result.text;
      previewState.truncated = result.truncated;
      draw();
    } catch (error) {
      if (
        !mounted || suspended || controller.signal.aborted ||
        contentController !== controller || error?.name === "AbortError"
      ) return;
      previewState.status = "idle";
      previewState.artifactId = null;
      recordFeedback(error instanceof Error ? error.message : "Preview could not be loaded.");
      draw();
    } finally {
      if (contentController === controller) contentController = null;
    }
  }

  function renderInspector(artifact) {
    const inspector = element("aside", "panel media-inspector");
    inspector.setAttribute("aria-label", "Selected item details");
    inspector.tabIndex = 0;
    inspector.dataset.focusKey = "media.inspector";
    inspector.dataset.mediaScrollKey = artifact?.artifact_id || "";
    if (artifact === null) {
      const selectionOutsidePage = uiState.media.selectedArtifactId !== null;
      inspector.append(
        element("span", "panel-kicker", "ITEM DETAILS"),
        element("h2", "", selectionOutsidePage ? "Selection is outside this page" : "Select one item"),
        element(
          "p",
          "",
          selectionOutsidePage
            ? "Your selection is shared with Player and Lineage. Select an item on this page to inspect it here."
            : "Select an item to see its details. Media loads only when you choose Preview."
        )
      );
      if (selectionOutsidePage) inspector.append(mediaNavigationActions("library"));
      return inspector;
    }
    const heading = element("div", "media-inspector-heading");
    const copy = element("div");
    copy.append(element("span", "panel-kicker", "SELECTED ITEM"), element("h2", "", mediaArtifactTitle(artifact)));
    const previewButton = element("button", "button secondary", "Preview");
    previewButton.type = "button";
    previewButton.dataset.focusKey = "media.preview";
    const previewOpen = ["native", "text"].includes(previewState.status);
    const previewUnavailable = ["oversize", "unsupported"].includes(mediaPreviewKind(artifact));
    const previewBusy = previewState.status === "loading";
    previewButton.textContent = previewOpen ? "Close preview" : "Preview";
    previewButton.disabled = previewUnavailable;
    previewButton.setAttribute("aria-disabled", String(previewUnavailable || previewBusy));
    if (previewBusy) previewButton.setAttribute("aria-busy", "true");
    previewButton.addEventListener("click", () => {
      if (previewUnavailable || previewBusy) return;
      if (previewOpen) {
        stopPreview();
        draw();
      } else {
        startPreview();
      }
    });
    heading.append(copy, previewButton);
    inspector.append(heading, mediaNavigationActions("library", artifact));
    drawPreview(inspector, artifact);

    if (detailState.status === "loading") {
      const loading = element("p", "media-detail-status", "Loading item details...");
      loading.setAttribute("role", "status");
      inspector.append(loading);
      return inspector;
    }
    if (detailState.error !== null) {
      inspector.append(element("p", "inline-error", detailState.error.message || "Artifact detail is unavailable."));
      return inspector;
    }
    const detail = detailState.value;
    const manifest = detail?.manifest || artifact;
    const facts = element("details", "media-technical-details");
    facts.append(element("summary", "", "File details and IDs"), stateList([
      ["Type", artifactTypeLabel(manifest)],
      ["Size", formatBytes(manifest.size_bytes)],
      ["Created", formatNanosecondTime(manifest.created_at_ns)],
      ["Created by", artifactProducerLabel(manifest)],
      ["Operation", manifest.operation_id || "None"],
      ["Job", manifest.job_id || "None"],
      ["Parent artifacts", manifest.parent_artifact_ids.length]
    ]));
    const identity = element("code", "media-artifact-id", manifest.artifact_id);
    facts.append(identity);
    const copyId = element("button", "button tertiary", "Copy ID");
    copyId.type = "button";
    copyId.dataset.focusKey = "media.copy-identity";
    copyId.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(manifest.artifact_id);
        recordFeedback("Item ID copied.");
      } catch (_error) {
        recordFeedback("Clipboard unavailable. Copy the ID shown above.");
      }
    });
    facts.append(copyId); inspector.append(facts);

    const integrity = element("section", "media-detail-section media-artifact-actions");
    integrity.append(
      element("h3", "", "File safety"),
      element("p", "media-preview-note", supportsImageCheck(manifest)
        ? "Check the image header and saved fingerprint. Deletion is blocked while saved references protect this file."
        : "Verify checks the file against its saved fingerprint. Deletion is blocked while saved references protect this file.")
    );
    const integrityActions = element("div", "media-destination-actions");
    const verify = element(
      "button",
      "button secondary",
      artifactActionState.busy === "verify" ? "Verifying…" : supportsImageCheck(manifest) ? "Check image" : "Verify integrity"
    );
    verify.type = "button";
    verify.dataset.focusKey = "media.verify";
    verify.disabled = artifactActionState.busy !== null;
    verify.addEventListener("click", verifySelectedArtifact);
    if (artifactActionState.verified) {
      integrityActions.append(element("span", "status-chip ready", "Integrity verified"));
    }
    integrityActions.append(verify);
    const deletionConfirmation = element("label", "media-curation-pin media-delete-confirm");
    const deletionCheckbox = element("input");
    deletionCheckbox.type = "checkbox";
    deletionCheckbox.dataset.focusKey = "media.delete-confirm";
    deletionCheckbox.checked = artifactActionState.deleteConfirmed;
    deletionCheckbox.disabled = artifactActionState.busy !== null;
    deletionCheckbox.addEventListener("change", () => {
      artifactActionState.deleteConfirmed = deletionCheckbox.checked;
      draw();
    });
    deletionConfirmation.append(
      deletionCheckbox,
      document.createTextNode(" Confirm permanent deletion")
    );
    const remove = element(
      "button",
      "button danger",
      artifactActionState.busy === "delete" ? "Deleting…" : "Delete file"
    );
    remove.type = "button";
    remove.dataset.focusKey = "media.delete";
    remove.disabled = artifactActionState.busy !== null || !artifactActionState.deleteConfirmed;
    remove.addEventListener("click", deleteSelectedArtifact);
    integrity.append(integrityActions, deletionConfirmation, remove);
    if (artifactActionState.error) {
      integrity.append(element("p", "inline-error", artifactActionState.error.message || "Artifact action failed."));
    }
    inspector.append(integrity);

    if (detail) {
      const curation = detail.curation;
      const curationPanel = element("section", "media-detail-section");
      curationPanel.append(
        element("h3", "", "Organization"),
        element("p", "media-preview-note", "Tags, collections, notes and pins are saved for your account. Review your changes before saving.")
      );
      const tags = [...curation.tags, ...curation.collections.map((value) => `Collection: ${value}`)];
      if (curation.pinned) tags.unshift("Pinned");
      if (tags.length) {
        const chips = element("div", "media-chip-row");
        tags.forEach((value) => chips.append(element("span", "status-chip", value)));
        curationPanel.append(chips);
      } else {
        curationPanel.append(element("p", "", "You haven't organized this item yet."));
      }
      if (curation.notes) curationPanel.append(element("p", "media-notes", curation.notes));
      const editor = element("div", "media-curation-editor");
      const reviewStatus = element("span", "status-chip ready");
      reviewStatus.hidden = curationState.preview === null;
      const tagsField = element("label", "media-filter-field");
      tagsField.append(element("span", "", "Tags (one per line)"));
      const tagsInput = element("textarea", "media-filter-control");
      tagsInput.rows = 3;
      tagsInput.maxLength = ARTIFACT_CLIENT_LIMITS.maximumCurationTags * (ARTIFACT_CLIENT_LIMITS.maximumCurationLabelCharacters + 1);
      tagsInput.value = curationState.tags;
      tagsInput.dataset.focusKey = "media.curation.tags";
      tagsInput.disabled = curationState.status === "loading";
      tagsInput.addEventListener("input", () => { curationState.tags = tagsInput.value; invalidateCuration(); save.disabled = true; reviewStatus.hidden = true; });
      tagsField.append(tagsInput);
      const collectionsField = element("label", "media-filter-field");
      collectionsField.append(element("span", "", "Collections (one per line)"));
      const collectionsInput = element("textarea", "media-filter-control");
      collectionsInput.rows = 3;
      collectionsInput.maxLength = ARTIFACT_CLIENT_LIMITS.maximumCurationCollections * (ARTIFACT_CLIENT_LIMITS.maximumCurationLabelCharacters + 1);
      collectionsInput.value = curationState.collections;
      collectionsInput.dataset.focusKey = "media.curation.collections";
      collectionsInput.disabled = curationState.status === "loading";
      collectionsInput.addEventListener("input", () => { curationState.collections = collectionsInput.value; invalidateCuration(); save.disabled = true; reviewStatus.hidden = true; });
      collectionsField.append(collectionsInput);
      const notesField = element("label", "media-filter-field media-curation-wide");
      notesField.append(element("span", "", "Notes"));
      const notesInput = element("textarea", "media-filter-control");
      notesInput.rows = 4;
      notesInput.maxLength = 4096;
      notesInput.value = curationState.notes;
      notesInput.dataset.focusKey = "media.curation.notes";
      notesInput.disabled = curationState.status === "loading";
      notesInput.addEventListener("input", () => { curationState.notes = notesInput.value; invalidateCuration(); save.disabled = true; reviewStatus.hidden = true; });
      notesField.append(notesInput);
      const pinField = element("label", "media-curation-pin");
      const pinInput = element("input");
      pinInput.type = "checkbox";
      pinInput.checked = curationState.pinned;
      pinInput.dataset.focusKey = "media.curation.pinned";
      pinInput.disabled = curationState.status === "loading";
      pinInput.addEventListener("change", () => { curationState.pinned = pinInput.checked; invalidateCuration(); save.disabled = true; reviewStatus.hidden = true; });
      pinField.append(pinInput, document.createTextNode(" Pin to keep during cleanup"));
      const curationActions = element("div", "media-destination-actions media-curation-wide");
      const review = element("button", "button secondary", curationState.status === "loading" ? "Working…" : "Review changes");
      review.type = "button";
      review.dataset.focusKey = "media.curation.review";
      review.disabled = curationState.status === "loading";
      review.addEventListener("click", previewCuration);
      const save = element("button", "button primary", "Save changes");
      save.type = "button";
      save.dataset.focusKey = "media.curation.save";
      save.disabled = curationState.status === "loading" || curationState.preview === null;
      save.addEventListener("click", applyCuration);
      curationActions.append(review, save, reviewStatus);
      if (curationState.preview) {
        reviewStatus.textContent = curationState.preview.items[0].would_change ? "Ready to save" : "No changes";
      }
      editor.append(tagsField, collectionsField, notesField, pinField, curationActions);
      if (curationState.error) editor.append(element("p", "inline-error media-curation-wide", curationState.error.message || "Curation request failed."));
      curationPanel.append(editor);
      inspector.append(curationPanel);

      const source = element("details", "media-detail-section");
      source.append(element("summary", "", "Source and technical details"));
      const sourceText = element("pre", "media-json");
      sourceText.textContent = JSON.stringify({ media_type:manifest.media_type,producer:manifest.producer,provenance: manifest.provenance, metadata: manifest.metadata }, null, 2);
      source.append(sourceText);
      inspector.append(source);
    }
    return inspector;
  }

  function renderArtifactCard(artifact) {
    const shell = element("article", `media-artifact-card-shell ${uiState.media.layout === "list" ? "is-list" : ""}`);
    const batch = element("label", "media-batch-select");
    const batchInput = element("input");
    batchInput.type = "checkbox";
    batchInput.checked = batchState.selected.has(artifact.artifact_id);
    batchInput.disabled = batchState.status === "loading";
    batchInput.setAttribute("aria-label", `Select ${mediaArtifactTitle(artifact)} for batch organization`);
    batchInput.addEventListener("change", () => {
      if (!toggleBatchArtifact(artifact.artifact_id, batchInput.checked)) batchInput.checked = false;
      draw();
    });
    batch.append(batchInput, element("span", "", "Select"));
    const card = element("button", `media-artifact-card ${uiState.media.layout === "list" ? "is-list" : ""}`);
    card.type = "button";
    card.dataset.focusKey = `media.artifact.${artifact.artifact_id}`;
    card.setAttribute("aria-pressed", String(artifact.artifact_id === uiState.media.selectedArtifactId));
    const mark = element("span", "media-card-mark");
    mark.innerHTML = iconMarkup(artifact.media_type.split("/")[0]);
    thumbnails.observe(mark, artifact);
    mark.setAttribute("aria-hidden", "true");
    const copy = element("span", "media-card-copy");
    copy.append(
      element("strong", "", mediaArtifactTitle(artifact)),
      element("span", "", artifactTypeLabel(artifact)),
      element("small", "", `${formatBytes(artifact.size_bytes)} · ${artifactProducerLabel(artifact)}`)
    );
    const time = element("time", "", formatNanosecondTime(artifact.created_at_ns));
    copy.append(time);
    card.append(mark, copy);
    card.addEventListener("click", () => selectArtifact(artifact.artifact_id));
    shell.append(batch, card);
    return shell;
  }

  function draw() {
    if (!mounted) return;
    thumbnails.reset();
    const focusKey = currentWorkspaceFocusKey();
    const paneScroll = Array.from(target.querySelectorAll("[data-media-scroll-key]"), pane => ({
      focusKey: pane.dataset.focusKey,
      contentKey: pane.dataset.mediaScrollKey,
      top: pane.scrollTop
    }));
    const active = document.activeElement;
    const selection = focusKey && typeof active?.selectionStart === "number"
      ? { start: active.selectionStart, end: active.selectionEnd, direction: active.selectionDirection }
      : null;
    const stack = element("section", "media-library-stack");
    const header = element("section", "panel media-library-header");
    const heading = element("div", "media-library-heading");
    heading.append(
      element("span", "panel-kicker", "YOUR MEDIA"),
      element("h2", "", "Media Library"),
      element("p", "", "Newest first. Browse and organize your media.")
    );
    const page = pageState.section;
    const libraryDetails = element("details", "media-library-details");
    libraryDetails.append(element("summary", "", "Library details"), stateList([
      ["Collection", pageState.curated ? "Organization index" : "All artifacts"],
      ["Items on this page", page?.artifacts?.length || 0],
      ["Inventory revision", page?.watermark?.revision || "Waiting"],
      ["Organization revision", pageState.curated ? pageState.curationRevision ?? "Waiting" : "Not filtered"],
      ["Continuation", page?.page?.has_more ? "More available" : "Page tail reached"]
    ]));
    header.append(heading, libraryDetails);

    const toolbar = element("section", "panel media-toolbar");
    const searchField = element("label", "media-filter-field");
    searchField.append(element("span", "", "Search library"));
    const search = element("input", "media-filter-control");
    search.type = "search";
    search.value = filterDraft.query;
    search.placeholder = "Name, type, source or job";
    search.maxLength = 512;
    search.dataset.focusKey = "media.filter.query";
    const exactIdentity = () => {
      const value = search.value.trim().toLowerCase();
      return NAV_ARTIFACT_ID.test(value) ? value : null;
    };
    const openIdentity = () => {
      const artifactId = exactIdentity();
      if (artifactId) navigate("media", "player", { artifactId });
    };
    const openId = element("button", "button tertiary media-id-open", exactIdentity() ? "Open ID" : "Search");
    openId.type = "button";
    openId.dataset.focusKey = "media.filter.open-id";
    openId.title = "Search the whole library, or open a full artifact ID.";
    const commitSearch = () => {
      filterDraft.query = search.value;
      openId.textContent = exactIdentity() ? "Open ID" : "Search";
      const changed = commitMediaSearchQuery(uiState.media, search.value);
      clearPageFilters.disabled = filterDraft.query === "" && uiState.media.query === "" && uiState.media.family === "all";
      if (!changed && pageState.status !== "error") return;
      restartFilteredPage();
    };
    openId.addEventListener("click", () => {
      if (exactIdentity() !== null) openIdentity();
      else commitSearch();
    });
    search.addEventListener("input", () => {
      filterDraft.query = search.value;
      openId.textContent = exactIdentity() ? "Open ID" : "Search";
      clearPageFilters.disabled = filterDraft.query === "" && uiState.media.query === "" && uiState.media.family === "all";
    });
    search.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        search.value = "";
        commitSearch();
        return;
      }
      if (event.key !== "Enter") return;
      event.preventDefault();
      if (exactIdentity() !== null) openIdentity();
      else commitSearch();
    });
    searchField.append(search);
    const searchGroup = element("div", "media-search-group");
    searchGroup.append(searchField, openId);
    const familyField = element("label", "media-filter-field");
    familyField.append(element("span", "", "Media family"));
    const family = element("select", "media-filter-control");
    family.dataset.focusKey = "media.filter.family";
    for (const [value, label] of [["all", "All types"], ["image", "Images"], ["video", "Video"], ["audio", "Audio"], ["text", "Text"], ["data", "Data"], ["other", "Other"]]) {
      const option = element("option", "", label);
      option.value = value;
      option.selected = value === uiState.media.family;
      family.append(option);
    }
    family.addEventListener("change", () => {
      if (uiState.media.family === family.value) return;
      uiState.media.family = family.value;
      restartFilteredPage();
    });
    familyField.append(family);
    const clearPageFilters = element("button", "button tertiary", "Clear search");
    clearPageFilters.type = "button";
    clearPageFilters.dataset.focusKey = "media.filter.clear";
    clearPageFilters.disabled = filterDraft.query === "" && uiState.media.query === "" && uiState.media.family === "all";
    clearPageFilters.addEventListener("click", () => {
      const hadDraft = filterDraft.query !== "";
      filterDraft.query = "";
      const changed = clearMediaPageFilters(uiState.media);
      if (!changed && !hadDraft) return;
      if (currentWorkspaceFocusKey() === "media.filter.clear") search.focus();
      if (changed) restartFilteredPage();
      else draw();
    });
    const view = element("div", "media-view-toggle");
    view.setAttribute("aria-label", "Library presentation");
    for (const [value, label] of [["grid", "Grid"], ["list", "List"]]) {
      const button = element("button", "button tertiary", label);
      button.type = "button";
      button.dataset.focusKey = `media.layout.${value}`;
      button.setAttribute("aria-pressed", String(uiState.media.layout === value));
      button.addEventListener("click", () => {
        uiState.media.layout = value;
        stopPreview();
        draw();
      });
      view.append(button);
    }
    const refresh = element("button", "button secondary", "Refresh");
    refresh.type = "button";
    refresh.dataset.focusKey = "media.refresh";
    refresh.setAttribute("aria-disabled", String(pageState.status === "loading"));
    if (pageState.status === "loading") refresh.setAttribute("aria-busy", "true");
    refresh.addEventListener("click", () => {
      if (pageState.status !== "loading") readPage(0, { resetRevision: true });
    });
    const pageActions = element("div", "media-destination-actions");
    pageActions.append(clearPageFilters, refresh);
    const sortField = element("label", "media-filter-field"); sortField.append(element("span", "", "Sort"));
    const sort = element("select", "media-filter-control"); sort.dataset.focusKey = "media.filter.sort";
    for (const [value, label] of [["newest", "Newest"], ["oldest", "Oldest"], ["name", "Name"], ["size", "Largest"]]) {
      const option = element("option", "", label); option.value = value; option.selected = value === uiState.media.sort; sort.append(option);
    }
    sort.addEventListener("change", () => { uiState.media.sort = sort.value; restartFilteredPage(); }); sortField.append(sort);
    toolbar.append(searchGroup, familyField, sortField, view, pageActions);

    const organizationFilters = element("details", "panel media-server-filters");
    organizationFilters.open = organizationOpen;
    organizationFilters.addEventListener("toggle", () => {
      if (organizationFilters.isConnected) organizationOpen = organizationFilters.open;
    });
    organizationFilters.append(element("summary", "", serverFilter().active || hasExtraFilters() ? "Filters · Active" : "Filters"));
    const organizationBody = element("div", "media-server-filter-body");
    const organizationCopy = element("div", "media-server-filter-copy");
    organizationCopy.append(
      element("small", "", "Filter the whole saved library. Folder and prompt filters use retained Comfy provenance; temporary worker files are not included.")
    );
    const tagField = element("label", "media-filter-field");
    tagField.append(element("span", "", "Exact tag"));
    const tag = element("input", "media-filter-control");
    tag.type = "text";
    tag.maxLength = 128;
    tag.value = filterDraft.tag;
    tag.dataset.focusKey = "media.filter.tag";
    tag.addEventListener("input", () => { filterDraft.tag = tag.value; updateOrganizationClear(); });
    tag.placeholder = "Any tag";
    tagField.append(tag);
    const collectionField = element("label", "media-filter-field");
    collectionField.append(element("span", "", "Exact collection"));
    const collection = element("input", "media-filter-control");
    collection.type = "text";
    collection.maxLength = 128;
    collection.value = filterDraft.collection;
    collection.dataset.focusKey = "media.filter.collection";
    collection.addEventListener("input", () => { filterDraft.collection = collection.value; updateOrganizationClear(); });
    collection.placeholder = "Any collection";
    collectionField.append(collection);
    const pinField = element("label", "media-filter-field");
    pinField.append(element("span", "", "Pin state"));
    const pin = element("select", "media-filter-control");
    pin.dataset.focusKey = "media.filter.pin";
    pin.addEventListener("change", () => { filterDraft.pinFilter = pin.value; updateOrganizationClear(); });
    for (const [value, label] of [["any", "Any"], ["pinned", "Pinned"], ["not-pinned", "Curated, not pinned"]]) {
      const option = element("option", "", label);
      option.value = value;
      option.selected = filterDraft.pinFilter === value;
      pin.append(option);
    }
    pinField.append(pin);
    const organizationActions = element("div", "media-destination-actions");
    const applyOrganization = element("button", "button secondary", "Apply filters");
    applyOrganization.type = "button";
    applyOrganization.disabled = pageState.status === "loading";
    applyOrganization.addEventListener("click", () => {
      if (extraControls.some(control => !control.reportValidity())) return;
      for (const key of extraFilterKeys) uiState.media[key] = filterDraft[key];
      uiState.media.tag = filterDraft.tag;
      uiState.media.collection = filterDraft.collection;
      uiState.media.pinFilter = filterDraft.pinFilter;
      readPage(0, { resetRevision: true });
    });
    const clearOrganization = element("button", "button tertiary", "Clear");
    clearOrganization.type = "button";
    function updateOrganizationClear() {
      clearOrganization.disabled = pageState.status === "loading" ||
        (!serverFilter().active && !hasExtraFilters() && !extraFilterKeys.some(key => filterDraft[key]) && !filterDraft.tag && !filterDraft.collection && filterDraft.pinFilter === "any");
    }
    updateOrganizationClear();
    clearOrganization.addEventListener("click", () => {
      for (const key of extraFilterKeys) { uiState.media[key] = ""; filterDraft[key] = ""; }
      uiState.media.tag = "";
      uiState.media.collection = "";
      uiState.media.pinFilter = "any";
      filterDraft.tag = "";
      filterDraft.collection = "";
      filterDraft.pinFilter = "any";
      readPage(0, { resetRevision: true });
    });
    organizationActions.append(applyOrganization, clearOrganization);
    const {fields: extraFields, inputs: extraControls} = createMediaSourceFields(element, filterDraft, updateOrganizationClear);
    organizationBody.append(organizationCopy, ...extraFields, tagField, collectionField, pinField, organizationActions);
    organizationFilters.append(organizationBody);

    if (pageState.status === "loading" && page === null) {
      const loading = element("section", "panel media-empty-state");
      loading.setAttribute("aria-busy", "true");
      loading.append(element("h2", "", "Loading this page..."));
      stack.append(header, toolbar, organizationFilters, loading);
    } else if (pageState.error !== null && page === null) {
      const failed = element("section", "panel media-empty-state");
      failed.append(element("h2", "", "The Media Library is unavailable."), element("p", "inline-error", pageState.error.message));
      stack.append(header, toolbar, organizationFilters, failed);
    } else {
      const layout = element("section", "media-library-layout");
      const catalog = element("section", "panel media-catalog");
      catalog.setAttribute("aria-label", "Media items");
      catalog.tabIndex = 0;
      catalog.dataset.focusKey = "media.catalog";
      catalog.dataset.mediaScrollKey = String(pageState.pageIndex);
      const visible = page?.artifacts || [];
      const catalogHeading = element("div", "media-catalog-heading");
      catalogHeading.append(
        element("div", "", ""),
        element("p", "media-page-truth", `${visible.length} items on page ${pageState.pageIndex + 1}. ${{newest:"Newest first",oldest:"Oldest first",name:"By filename",size:"Largest first"}[uiState.media.sort]}.`)
      );
      catalogHeading.firstChild.append(element("span", "panel-kicker", "CURRENT PAGE"), element("h2", "", "Files"));
      catalog.append(catalogHeading);
      const batch = element("details", "media-batch-panel");
      batch.open = batchState.open;
      batch.addEventListener("toggle", () => {
        if (batch.isConnected) batchState.open = batch.open;
      });
      const batchSummary = element("summary", "", `Batch organize (${batchState.selected.size} selected)`);
      batch.append(batchSummary);
      const batchBody = element("div", "media-batch-body");
      batchBody.append(element("p", "media-preview-note", `Replace your tags, collections, notes, and pin settings on up to ${ARTIFACT_CLIENT_LIMITS.maximumCurationBatch} selected artifacts. Review checks current revisions without saving changes.`));
      const selectionActions = element("div", "media-destination-actions");
      const selectVisible = element("button", "button secondary", "Select visible page items");
      selectVisible.type = "button";
      selectVisible.disabled = batchState.status === "loading" || visible.length === 0;
      selectVisible.addEventListener("click", () => {
        batchState.open = true;
        for (const artifact of visible) {
          if (batchState.selected.size >= ARTIFACT_CLIENT_LIMITS.maximumCurationBatch) break;
          batchState.selected.add(artifact.artifact_id);
        }
        invalidateBatchPreview();
        draw();
      });
      const clearBatch = element("button", "button tertiary", "Clear selection");
      clearBatch.type = "button";
      clearBatch.disabled = batchState.status === "loading" || batchState.selected.size === 0;
      clearBatch.addEventListener("click", () => {
        batchState.selected.clear();
        invalidateBatchPreview();
        draw();
      });
      const exportSelected = element("button", "button secondary",
        archiveState.status === "loading" && archiveState.action === "export" ? "Exporting…" : `Export selected (${batchState.selected.size})`);
      exportSelected.type = "button";
      exportSelected.title = "Bundle the selected items into one ZIP you can download. Originals are unchanged.";
      exportSelected.disabled = archiveState.status === "loading" || batchState.selected.size === 0;
      exportSelected.addEventListener("click", exportBatchSelection);
      selectionActions.append(selectVisible, clearBatch, exportSelected);
      batchBody.append(selectionActions);
      const exportOptions = element("details", "media-library-details");
      exportOptions.open = archiveState.exportOptionsOpen;
      exportOptions.addEventListener("toggle", () => { if (exportOptions.isConnected) archiveState.exportOptionsOpen = exportOptions.open; });
      exportOptions.append(element("summary", "", "Export options"));
      const exportFields = element("div", "media-curation-editor");
      for (const [label, key, type] of [["Archive name", "exportName", "text"], ["Export limit (MiB)", "exportLimitMiB", "number"]]) {
        const shell = element("label", "media-filter-field");
        const input = element("input", "media-filter-control");
        input.type = type;
        input.value = archiveState[key];
        input.dataset.focusKey = `media.export.${key}`;
        input.disabled = archiveState.status === "loading";
        if (type === "number") { input.min = "1"; input.max = "10240"; input.step = "1"; }
        else { input.maxLength = 120; input.placeholder = "Automatic name"; }
        input.addEventListener("input", () => { archiveState[key] = input.value; });
        shell.append(element("span", "", label), input);
        exportFields.append(shell);
      }
      exportOptions.append(exportFields, element("p", "media-preview-note", "Maximum total size of the selected originals: 1–10,240 MiB. Default: 500 MiB."));
      batchBody.append(exportOptions);
      if (archiveState.bundle) {
        const ready = element("div", "media-destination-actions");
        const link = element("a", "button primary", `Download ${archiveState.bundle.fileName}`);
        link.href = artifactClient.nativeContentPath(archiveState.bundle.bundle.artifact_id);
        link.download = archiveState.bundle.fileName;
        link.dataset.focusKey = "media.batch.export.download";
        ready.append(link, element("span", "media-preview-note",
          `${archiveState.bundle.memberCount} item${archiveState.bundle.memberCount === 1 ? "" : "s"} · ${formatBytes(archiveState.bundle.memberBytes)}`));
        batchBody.append(ready);
      }
      if (archiveState.error && archiveState.action === "export") {
        batchBody.append(element("p", "inline-error", archiveState.error.message || "Export failed."));
      }
      const batchGrid = element("div", "media-curation-editor");
      const batchReviewStatus = element("span", "status-chip ready");
      batchReviewStatus.hidden = batchState.preview === null;
      const batchText = (labelText, key, rows, maximum) => {
        const shell = element("label", `media-filter-field${key === "notes" ? " media-curation-wide" : ""}`);
        shell.append(element("span", "", labelText));
        const control = element("textarea", "media-filter-control");
        control.rows = rows;
        control.maxLength = maximum;
        control.value = batchState[key];
        control.dataset.focusKey = `media.batch.${key}`;
        control.disabled = batchState.status === "loading";
        control.addEventListener("input", () => {
          batchState[key] = control.value;
          invalidateBatchPreview();
          saveBatch.disabled = true;
          batchReviewStatus.hidden = true;
        });
        shell.append(control);
        return shell;
      };
      const batchTags = batchText("Replacement tags (one per line)", "tags", 3, ARTIFACT_CLIENT_LIMITS.maximumCurationTags * (ARTIFACT_CLIENT_LIMITS.maximumCurationLabelCharacters + 1));
      const batchCollections = batchText("Replacement collections (one per line)", "collections", 3, ARTIFACT_CLIENT_LIMITS.maximumCurationCollections * (ARTIFACT_CLIENT_LIMITS.maximumCurationLabelCharacters + 1));
      const batchNotes = batchText("Replacement notes", "notes", 3, 4096);
      const batchPin = element("label", "media-curation-pin");
      const batchPinInput = element("input");
      batchPinInput.type = "checkbox";
      batchPinInput.checked = batchState.pinned;
      batchPinInput.dataset.focusKey = "media.batch.pinned";
      batchPinInput.disabled = batchState.status === "loading";
      batchPinInput.addEventListener("change", () => {
        batchState.pinned = batchPinInput.checked;
        invalidateBatchPreview();
        saveBatch.disabled = true;
        batchReviewStatus.hidden = true;
      });
      batchPin.append(batchPinInput, document.createTextNode(" Pin every selected artifact"));
      const batchActions = element("div", "media-destination-actions media-curation-wide");
      const reviewBatch = element("button", "button secondary", batchState.status === "loading" ? "Working…" : "Review exact batch");
      reviewBatch.type = "button";
      reviewBatch.disabled = batchState.status === "loading" || batchState.selected.size === 0;
      reviewBatch.setAttribute("aria-busy", String(batchState.status === "loading"));
      reviewBatch.addEventListener("click", previewBatchCuration);
      const saveBatch = element("button", "button primary", "Apply reviewed batch");
      saveBatch.type = "button";
      saveBatch.disabled = batchState.status === "loading" || batchState.preview === null;
      saveBatch.addEventListener("click", applyBatchCuration);
      batchActions.append(reviewBatch, saveBatch, batchReviewStatus);
      if (batchState.progress) {
        const progress = element("span", "media-preview-note", batchProgressText());
        progress.dataset.mediaBatchProgress = "";
        progress.setAttribute("role", "status");
        const cancel = element("button", "button tertiary", "Cancel review");
        cancel.type = "button";
        cancel.addEventListener("click", () => batchController?.abort());
        batchActions.append(progress, cancel);
      }
      if (batchState.preview) {
        const changeCount = batchState.preview.items.filter((item) => item.would_change).length;
        batchReviewStatus.textContent = `${changeCount}/${batchState.preview.items.length} changes reviewed`;
      }
      batchGrid.append(batchTags, batchCollections, batchNotes, batchPin, batchActions);
      if (batchState.error) batchGrid.append(element("p", "inline-error media-curation-wide", batchState.error.message || "Batch organization failed."));
      batchBody.append(batchGrid);
      batch.append(batchBody);
      catalog.append(batch);
      const cards = element("div", `media-artifact-catalog is-${uiState.media.layout}`);
      if (visible.length === 0) {
        cards.append(element(
          "p",
          "media-empty-message",
          page?.skipped?.length
            ? "None of the items on this page could be shown."
            : pageState.curated || uiState.media.query.trim() || uiState.media.family !== "all"
            ? "No media matches. Try a different search or clear the filters."
            : "No artifacts have been registered yet."
        ));
      } else {
        visible.forEach((artifact) => cards.append(renderArtifactCard(artifact)));
      }
      catalog.append(cards);
      const pagination = element("div", "media-pagination");
      const previous = element("button", "button tertiary", "Previous page");
      previous.type = "button";
      previous.dataset.focusKey = "media.page.previous";
      previous.disabled = pageState.pageIndex === 0;
      previous.setAttribute("aria-disabled", String(previous.disabled || pageState.status === "loading"));
      previous.addEventListener("click", () => {
        if (pageState.status !== "loading" && pageState.pageIndex > 0) {
          readPage(pageState.pageIndex - 1);
        }
      });
      const next = element("button", "button tertiary", "Next page");
      next.type = "button";
      next.dataset.focusKey = "media.page.next";
      next.disabled = !page?.page?.has_more;
      next.setAttribute("aria-disabled", String(next.disabled || pageState.status === "loading"));
      next.addEventListener("click", () => {
        if (pageState.status === "loading" || !page?.page?.has_more) return;
        const nextIndex = pageState.pageIndex + 1;
        readPage(nextIndex, { afterArtifactId: page.page.next_artifact_id });
      });
      pagination.append(previous, element("span", "", `Page ${pageState.pageIndex + 1}`), next);
      catalog.append(pagination);
      const tools = element("details", "media-library-tools");
      tools.append(element("summary", "", "Library tools · imports, storage and cleanup"), hostedMedia.element, renderStorageCleanup(), artifactBudgetPanel, createSpeechCachePanel(element, applicationClient), createHostStoragePanel(element));
      catalog.append(tools);
      layout.append(catalog, renderInspector(selectedSummary()));
      stack.append(header, toolbar, organizationFilters);
      if (pageState.error !== null) {
        stack.append(element("p", "inline-error", pageState.error.message || "The requested Media page could not be read."));
      }
      if (pageState.stale) {
        stack.append(element("p", "inline-notice", "The artifact inventory or caller-scoped organization changed. Refresh to return to a current first page."));
      }
      if (page?.skipped?.length) stack.append(element("p", "inline-notice", describeSkippedMediaItems(page.skipped)));
      stack.append(layout);
    }
    target.replaceWith(stack);
    target = stack;
    for (const pane of target.querySelectorAll("[data-media-scroll-key]")) {
      const previous = paneScroll.find(item => item.focusKey === pane.dataset.focusKey && item.contentKey === pane.dataset.mediaScrollKey);
      if (previous) pane.scrollTop = previous.top;
    }
    restoreWorkspaceFocus(focusKey, selection);
  }

  async function selectArtifact(value) {
    if (
      value === uiState.media.selectedArtifactId &&
      ["loading", "ready"].includes(detailState.status)
    ) return;
    stopPreview();
    cancelCuration();
    curationState.artifactId = null;
    artifactActionController?.abort();
    artifactActionController = null;
    artifactActionState.busy = null;
    artifactActionState.verified = false;
    artifactActionState.deleteConfirmed = false;
    artifactActionState.error = null;
    detailController?.abort();
    uiState.media.selectedArtifactId = value;
    detailState.status = "loading";
    detailState.value = null;
    detailState.error = null;
    const controller = new AbortController();
    detailController = controller;
    draw();
    try {
      const detail = await artifactClient.readDetail(value, { signal: controller.signal });
      if (!mounted || suspended || controller.signal.aborted || detailController !== controller) return;
      detailState.status = "ready";
      detailState.value = detail;
      initializeCuration(detail.curation);
    } catch (error) {
      if (
        !mounted || suspended || controller.signal.aborted ||
        detailController !== controller || error?.name === "AbortError"
      ) return;
      detailState.status = "error";
      detailState.error = error;
    } finally {
      if (detailController === controller) {
        detailController = null;
        if (mounted && !suspended) draw();
      }
    }
  }

  function restartFilteredPage() {
    pageController?.abort();
    pageController = null;
    readPage(0, { resetRevision: true });
  }

  async function readPage(index, { resetRevision = false, afterArtifactId = undefined } = {}) {
    if (!mounted || suspended || pageController !== null) return;
    const requestedIndex = resetRevision ? 0 : index;
    const requestedAfter = resetRevision
      ? null
      : afterArtifactId === undefined
        ? pageState.cursors[requestedIndex]
        : afterArtifactId;
    if (
      !Number.isSafeInteger(requestedIndex) || requestedIndex < 0 ||
      requestedAfter === undefined ||
      (requestedAfter !== null && typeof requestedAfter !== "string")
    ) {
      recordFeedback("That Media Library page is no longer available. Refresh from the first page.");
      return;
    }
    const requestedRevision = resetRevision ? null : pageState.revision;
    const requestedCurationRevision = resetRevision ? null : pageState.curationRevision;
    const requestedFilter = serverFilter();
    stopPreview();
    cancelCuration();
    detailController?.abort();
    const controller = new AbortController();
    pageController = controller;
    pageState.status = "loading";
    pageState.error = null;
    draw();
    try {
      const media = await artifactClient.readMediaPage({
        query: uiState.media.query,
        source: uiState.media.source, subdir: uiState.media.subdir, prefix: uiState.media.prefix, promptId: uiState.media.promptId,
        since: uiState.media.since ? Math.floor(new Date(uiState.media.since).getTime() / 1000) : null, sort: uiState.media.sort,
        family: uiState.media.family,
        afterArtifactId: requestedAfter,
        expectedArtifactInventoryRevision: requestedRevision,
        expectedCurationRevision: requestedFilter.active ? requestedCurationRevision : null,
        limit: MEDIA_PAGE_LIMIT,
        tag: requestedFilter.tag,
        collection: requestedFilter.collection,
        pinned: requestedFilter.pinned,
        signal: controller.signal
      });
      const curationRevision = media.curationRevision;
      const section = {
        provider_id: "product-artifact-store",
        health: { state: "available" },
        artifacts: media.artifacts.map(artifact => ({...artifact, display_name: media.names?.[artifact.artifact_id]})),
        skipped: media.skipped,
        page: { has_more: media.hasMore, next_artifact_id: media.nextAfterArtifactId },
        watermark: { revision: media.artifactInventoryRevision }
      };
      if (!mounted || suspended || controller.signal.aborted || pageController !== controller) return;
      if (resetRevision) pageState.cursors = [null];
      pageState.cursors[requestedIndex] = requestedAfter;
      pageState.section = section;
      uiState.media.pageArtifactIds = section.artifacts.map((artifact) => artifact.artifact_id);
      pageState.pageIndex = requestedIndex;
      pageState.revision = section.watermark.revision;
      pageState.curationRevision = curationRevision;
      pageState.curated = requestedFilter.active;
      pageState.status = "ready";
      pageState.stale = false;
      const sharedSelection = uiState.media.selectedArtifactId;
      const selected = section.artifacts.find(
        (artifact) => artifact.artifact_id === sharedSelection
      ) || null;
      const nextSelection = selected?.artifact_id || (
        sharedSelection === null ? section.artifacts[0]?.artifact_id || null : null
      );
      stopPreview();
      detailController?.abort();
      detailController = null;
      detailState.status = "idle";
      detailState.value = null;
      detailState.error = null;
      if (nextSelection !== null) {
        uiState.media.selectedArtifactId = nextSelection;
        draw();
        if (pageController === controller) pageController = null;
        await selectArtifact(nextSelection);
        return;
      }
    } catch (error) {
      if (
        !mounted || suspended || controller.signal.aborted ||
        pageController !== controller || error?.name === "AbortError"
      ) return;
      pageState.status = "error";
      pageState.error = error;
      if (["artifacts.client_inventory_changed", "artifacts.conflict"].includes(error?.code)) pageState.stale = true;
    } finally {
      if (pageController === controller) {
        pageController = null;
        if (mounted && !suspended) draw();
      }
    }
  }

  readPage(0, { resetRevision: true });
  return {
    dispose() {
      thumbnails.dispose();
      hostedMedia.dispose();
      mounted = false;
      abortReads();
      stopPreview();
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      thumbnails.reset();
      hostedMedia.suspend();
      const pageWasLoading = pageState.status === "loading";
      const detailWasLoading = detailState.status === "loading";
      const batchWasLoading = batchState.status === "loading";
      const curationWasLoading = curationState.status === "loading";
      abortReads();
      stopPreview();
      pageState.stale = pageState.section !== null;
      if (pageWasLoading) pageState.status = pageState.section === null ? "idle" : "stale";
      if (detailWasLoading) {
        detailState.status = "idle";
        detailState.value = null;
        detailState.error = null;
      }
      if (batchWasLoading) batchState.status = batchState.preview === null ? "idle" : "reviewed";
      if (curationWasLoading) curationState.status = curationState.preview === null ? "idle" : "reviewed";
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      hostedMedia.resume();
      if (pageState.section === null) readPage(0, { resetRevision: true });
      else {
        draw();
        if (uiState.media.selectedArtifactId !== null && detailState.status !== "ready") {
          selectArtifact(uiState.media.selectedArtifactId);
        }
      }
    },
    onProductState(state) {
      if (!mounted || suspended || pageState.revision === null) return;
      const revision = state?.snapshot?.artifacts?.watermark?.revision;
      if (Number.isSafeInteger(revision) && revision !== pageState.revision && !pageState.stale) {
        pageState.stale = true;
        draw();
      }
    }
  };
}

function mediaPlayerKind(manifest) {
  const type = artifactBareMediaType(manifest.media_type);
  if (MEDIA_NATIVE_TYPES.has(type)) return "image";
  if (type.startsWith("audio/")) return "audio";
  if (type.startsWith("video/")) return "video";
  if (
    type.startsWith("text/") ||
    ["application/json", "application/xml", "application/x-subrip"].includes(type) || /^application\/[\w.+-]+\+json$/iu.test(type)
  ) return "text";
  return "unsupported";
}

function bindMediaPlaybackControl(button, media, reportError) {
  let active = true;
  let pending = false;
  const sync = () => {
    if (!active) return;
    button.textContent = pending ? "Starting..." : (media.paused || media.ended ? "Play" : "Pause");
    button.disabled = pending;
  };
  const click = async () => {
    if (!active || pending) return;
    if (!media.paused && !media.ended) {
      media.pause();
      sync();
      return;
    }
    pending = true;
    sync();
    try {
      await media.play();
    } catch (error) {
      if (active && error?.name !== "AbortError") {
        reportError(error instanceof Error ? error.message : "The browser could not start playback.");
      }
    } finally {
      pending = false;
      sync();
    }
  };
  const events = ["play", "pause", "ended", "error", "emptied"];
  for (const name of events) media.addEventListener(name, sync);
  button.addEventListener("click", click);
  sync();
  return () => {
    active = false;
    button.removeEventListener("click", click);
    for (const name of events) media.removeEventListener(name, sync);
  };
}

function renderMediaPlayer() {
  let target = element("section", "media-player-stack");
  elements.workspacePanel.replaceChildren(target);

  const detailState = { status: "idle", value: null, error: null };
  const previewState = { status: "idle", text: null, truncated: false, error: null };
  const waveformState = { status: "idle", value: null, error: null };
  const imageState = { fit: true, scale: 1, rotation: 0, x: 0, y: 0 };
  let detailController = null;
  let contentController = null;
  let waveformController = null;
  let previewElement = null;
  let releasePlaybackControl = null;
  let mounted = true;
  let suspended = false;
  let epoch = 0;

  function stopMedia() {
    epoch += 1;
    releasePlaybackControl?.();
    releasePlaybackControl = null;
    contentController?.abort();
    waveformController?.abort();
    contentController = null;
    waveformController = null;
    releaseMediaElement(previewElement);
    previewElement = null;
    previewState.status = "idle";
    previewState.text = null;
    previewState.truncated = false;
    previewState.error = null;
    waveformState.status = "idle";
    waveformState.value = null;
    waveformState.error = null;
    imageState.fit = true;
    imageState.scale = 1;
    imageState.rotation = 0;
    imageState.x = 0; imageState.y = 0;
  }

  function adjacentArtifact(delta) {
    const ids = uiState.media.pageArtifactIds;
    const index = ids.indexOf(uiState.media.selectedArtifactId);
    const nextIndex = index + delta;
    return index >= 0 && nextIndex >= 0 && nextIndex < ids.length ? ids[nextIndex] : null;
  }

  function openAdjacentArtifact(delta) {
    const artifactId = adjacentArtifact(delta);
    if (artifactId === null || detailState.status === "loading") return;
    stopMedia();
    uiState.media.selectedArtifactId = artifactId;
    loadDetail();
  }

  function renderWaveform(value) {
    const waveform = value.waveform;
    const figure = element("figure", "media-waveform");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 1000 180");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `${waveform.duration_sec.toFixed(2)} second audio waveform`);
    const center = document.createElementNS("http://www.w3.org/2000/svg", "line");
    center.setAttribute("x1", "0");
    center.setAttribute("x2", "1000");
    center.setAttribute("y1", "90");
    center.setAttribute("y2", "90");
    center.setAttribute("class", "media-waveform-center");
    svg.append(center);
    if (waveform.peaks.length > 0) {
      const denominator = Math.max(waveform.peaks.length - 1, 1);
      const top = waveform.peaks.map((peak, index) => {
        const x = index / denominator * 1000;
        const y = 90 - Math.max(-1, Math.min(1, peak[1])) * 82;
        return `${x.toFixed(2)},${y.toFixed(2)}`;
      });
      const bottom = [...waveform.peaks].reverse().map((peak, reverseIndex) => {
        const index = waveform.peaks.length - reverseIndex - 1;
        const x = index / denominator * 1000;
        const y = 90 - Math.max(-1, Math.min(1, peak[0])) * 82;
        return `${x.toFixed(2)},${y.toFixed(2)}`;
      });
      const envelope = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
      envelope.setAttribute("points", [...top, ...bottom].join(" "));
      envelope.setAttribute("class", "media-waveform-envelope");
      svg.append(envelope);
    }
    const caption = element("figcaption", "");
    caption.append(
      element("span", "", `${waveform.duration_sec.toFixed(2)} s`),
      element("span", "", `${waveform.sample_rate.toLocaleString()} Hz`),
      element("span", "", `${waveform.buckets.toLocaleString()} bounded buckets`)
    );
    figure.append(svg, caption);
    return figure;
  }

  async function loadWaveform(manifest) {
    if (
      !mounted ||
      suspended ||
      waveformState.status === "loading" ||
      !manifest.media_type.startsWith("audio/")
    ) return;
    waveformController?.abort();
    const controller = new AbortController();
    waveformController = controller;
    waveformState.status = "loading";
    waveformState.value = null;
    waveformState.error = null;
    draw();
    try {
      const value = await mediaProcessClient.readAudioPeaks(manifest.artifact_id, {
        buckets: 512,
        signal: controller.signal
      });
      if (
        !mounted ||
        suspended ||
        controller.signal.aborted ||
        detailState.value?.manifest?.artifact_id !== manifest.artifact_id
      ) return;
      waveformState.status = "ready";
      waveformState.value = value;
    } catch (error) {
      if (!mounted || suspended || controller.signal.aborted || error?.name === "AbortError") return;
      waveformState.status = "error";
      waveformState.error = error;
    } finally {
      if (waveformController === controller) waveformController = null;
      if (mounted && !suspended) draw();
    }
  }

  function applyImageTransform() {
    if (!(previewElement instanceof HTMLImageElement)) return;
    previewElement.classList.toggle("is-fit", imageState.fit);
    previewElement.style.transform = `translate(${imageState.x}px, ${imageState.y}px) rotate(${imageState.rotation}deg) scale(${imageState.scale})`;
  }

  function makeNativeElement(manifest, kind) {
    if (previewElement !== null && previewElement.dataset.artifactId === manifest.artifact_id) {
      return previewElement;
    }
    releaseMediaElement(previewElement);
    let node;
    if (kind === "image") {
      node = element("img", "media-player-image is-fit");
      node.alt = `${mediaArtifactTitle(manifest)} preview`;
    } else {
      node = element(kind, "media-player-native");
      node.controls = true;
      node.preload = "metadata";
      node.autoplay = false;
      node.loop = false;
    }
    node.dataset.artifactId = manifest.artifact_id;
    node.addEventListener("error", async () => {
      if (!mounted || suspended || previewElement !== node) return;
      releaseMediaElement(node);
      previewElement = null;
      contentController?.abort();
      if (typeof artifactClient?.readDetail !== "function") {
        previewState.status = "error";
        previewState.error = "The browser could not decode this artifact. Metadata remains available.";
        draw();
        return;
      }
      const artifactId = manifest.artifact_id;
      const selectedEpoch = ++epoch;
      const controller = new AbortController();
      contentController = controller;
      previewState.status = "loading";
      previewState.error = null;
      draw();
      const stale = () => !mounted || suspended || controller.signal.aborted || selectedEpoch !== epoch ||
        uiState.media.selectedArtifactId !== artifactId || detailState.value?.manifest?.artifact_id !== artifactId;
      try {
        await artifactClient.readDetail(artifactId, { signal: controller.signal });
        if (stale()) return;
        previewState.status = "error";
        previewState.error = "The browser could not decode this artifact. Metadata remains available.";
      } catch (error) {
        if (stale()) return;
        const cleaned = error?.code === "artifacts.cleaned";
        previewState.status = cleaned ? "cleaned" : "error";
        previewState.error = cleaned ? MEDIA_CLEANED_WORDS : "The browser could not decode this artifact. Metadata remains available.";
      } finally {
        if (contentController === controller) contentController = null;
        if (mounted && !suspended && selectedEpoch === epoch && !controller.signal.aborted) draw();
      }
    }, { once: true });
    node.src = artifactClient.nativeContentPath(manifest.artifact_id);
    previewElement = node;
    if (kind === "image") applyImageTransform();
    return node;
  }

  function imageButton(label, focusKey, action, pressed = null) {
    const button = element("button", "button tertiary", label);
    button.type = "button";
    button.dataset.focusKey = focusKey;
    if (pressed !== null) button.setAttribute("aria-pressed", String(pressed));
    button.addEventListener("click", () => {
      action();
      applyImageTransform();
      draw();
    });
    return button;
  }

  function renderPlayerControls(container, manifest, kind) {
    const controls = element("div", "media-player-controls");
    const previous = element("button", "button tertiary", "Previous");
    previous.type = "button";
    previous.dataset.focusKey = "media.player.previous";
    previous.disabled = adjacentArtifact(-1) === null;
    previous.addEventListener("click", () => openAdjacentArtifact(-1));
    const next = element("button", "button tertiary", "Next");
    next.type = "button";
    next.dataset.focusKey = "media.player.next";
    next.disabled = adjacentArtifact(1) === null;
    next.addEventListener("click", () => openAdjacentArtifact(1));
    controls.append(previous, next);
    if (kind === "image") {
      controls.append(
        imageButton("Fit", "media.player.fit", () => {
          imageState.fit = true;
          imageState.scale = 1;
          imageState.x = 0; imageState.y = 0;
        }, imageState.fit),
        imageButton("100%", "media.player.actual", () => {
          imageState.fit = false;
          imageState.scale = 1;
        }, !imageState.fit && imageState.scale === 1),
        imageButton("Zoom out", "media.player.zoom-out", () => {
          imageState.fit = false;
          imageState.scale = Math.max(0.1, Number((imageState.scale / 1.25).toFixed(2)));
        }),
        imageButton("Zoom in", "media.player.zoom-in", () => {
          imageState.fit = false;
          imageState.scale = Math.min(10, Number((imageState.scale * 1.25).toFixed(2)));
        }),
        imageButton("Rotate", "media.player.rotate", () => {
          imageState.rotation = (imageState.rotation + 90) % 360;
        }),
        imageButton("Reset", "media.player.reset", () => {
          imageState.fit = true;
          imageState.scale = 1;
          imageState.rotation = 0;
          imageState.x = 0; imageState.y = 0;
        })
      );
    } else if (["audio", "video"].includes(kind)) {
      const playPause = element("button", "button primary", "Play");
      playPause.type = "button";
      playPause.dataset.focusKey = "media.player.play-pause";
      releasePlaybackControl = bindMediaPlaybackControl(playPause, previewElement, recordFeedback);
      const stop = element("button", "button tertiary", "Stop");
      stop.type = "button";
      stop.dataset.focusKey = "media.player.stop";
      stop.addEventListener("click", () => {
        if (!(previewElement instanceof HTMLMediaElement)) return;
        previewElement.pause();
        try {
          previewElement.currentTime = 0;
        } catch (_error) {
          // Metadata may not be available yet; pause is still complete.
        }
      });
      const retainedMedia = previewElement instanceof HTMLMediaElement ? previewElement : null;
      const retainedLoop = retainedMedia?.loop === true;
      const retainedRate = retainedMedia?.playbackRate ?? 1;
      const loop = element("button", "button tertiary", retainedLoop ? "Loop on" : "Loop off");
      loop.type = "button";
      loop.dataset.focusKey = "media.player.loop";
      loop.setAttribute("aria-pressed", String(retainedLoop));
      loop.addEventListener("click", () => {
        if (!(previewElement instanceof HTMLMediaElement)) return;
        previewElement.loop = !previewElement.loop;
        loop.setAttribute("aria-pressed", String(previewElement.loop));
        loop.textContent = previewElement.loop ? "Loop on" : "Loop off";
      });
      const rateLabel = element("label", "media-player-rate");
      rateLabel.append(element("span", "", "Playback speed"));
      const rate = element("select", "media-filter-control");
      rate.dataset.focusKey = "media.player.rate";
      for (const value of [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2]) {
        const option = element("option", "", `${value}×`);
        option.value = String(value);
        option.selected = value === retainedRate;
        rate.append(option);
      }
      rate.addEventListener("change", () => {
        if (previewElement instanceof HTMLMediaElement) {
          previewElement.playbackRate = Number(rate.value);
        }
      });
      rateLabel.append(rate);
      controls.append(playPause, stop, loop, rateLabel);
      if (kind === "video") {
        const frameDuration = 1 / Math.max(1, Math.min(240, Number(manifest.metadata?.fps) || 30));
        const frameButton = (label, direction, focusKey) => {
          const control = element("button", "button tertiary", label);
          control.type = "button";
          control.dataset.focusKey = focusKey;
          control.addEventListener("click", () => {
            if (!(previewElement instanceof HTMLMediaElement)) return;
            previewElement.pause();
            const duration = Number.isFinite(previewElement.duration) ? previewElement.duration : Number.MAX_SAFE_INTEGER;
            previewElement.currentTime = Math.min(duration, Math.max(0, previewElement.currentTime + direction * frameDuration));
          });
          return control;
        };
        const pictureInPicture = element("button", "button tertiary", "Picture in picture");
        pictureInPicture.type = "button";
        pictureInPicture.dataset.focusKey = "media.player.picture-in-picture";
        pictureInPicture.disabled = document.pictureInPictureEnabled !== true ||
          typeof globalThis.HTMLVideoElement?.prototype?.requestPictureInPicture !== "function";
        if (pictureInPicture.disabled) pictureInPicture.title = "Picture-in-picture is unavailable in this browser.";
        pictureInPicture.addEventListener("click", async () => {
          if (!(previewElement instanceof HTMLVideoElement) || typeof previewElement.requestPictureInPicture !== "function") return;
          try {
            if (document.pictureInPictureElement === previewElement) await document.exitPictureInPicture();
            else await previewElement.requestPictureInPicture();
          } catch (error) {
            recordFeedback(error instanceof Error ? error.message : "Picture-in-picture is unavailable.");
          }
        });
        controls.append(
          frameButton("Previous frame", -1, "media.player.frame-previous"),
          frameButton("Next frame", 1, "media.player.frame-next"),
          pictureInPicture
        );
      }
      if (kind === "audio") {
        const waveform = element(
          "button",
          "button tertiary",
          waveformState.status === "loading"
            ? "Reading waveform…"
            : waveformState.status === "ready"
              ? "Refresh waveform"
              : "Load waveform"
        );
        waveform.type = "button";
        waveform.dataset.focusKey = "media.player.waveform";
        waveform.disabled = waveformState.status === "loading";
        waveform.addEventListener("click", () => loadWaveform(manifest));
        controls.append(waveform);
      }
    }
    const close = element("button", "button secondary", "Unload media");
    close.type = "button";
    close.dataset.focusKey = "media.player.unload";
    close.addEventListener("click", () => {
      stopMedia();
      draw();
    });
    controls.append(close);
    container.append(controls);
  }

  function renderStage(manifest) {
    const stage = element("section", "panel media-player-surface");
    const stageHeading = element("div", "media-inspector-heading");
    const copy = element("div");
    copy.append(
      element("span", "panel-kicker", "SHARED PLAYER"),
      element("h2", "", mediaArtifactTitle(manifest))
    );
    const family = artifactMediaFamily(manifest.media_type);
    let download;
    if (previewState.status === "cleaned") {
      // The file is gone: a link would open the server's raw 410 answer in a new page.
      download = element("button", "button secondary", "File cleaned");
      download.type = "button";
      download.disabled = true;
      download.setAttribute("aria-disabled", "true");
      download.title = "This file was cleaned by the storage keep settings and can no longer be downloaded.";
    } else {
      download = element("a", "button secondary", `Download ${["video", "audio", "image"].includes(family) ? family : "file"}`);
      download.href = artifactClient.nativeContentPath(manifest.artifact_id);
      const extension = MEDIA_DOWNLOAD_EXTENSIONS[artifactBareMediaType(manifest.media_type)];
      download.download = `artifact-${manifest.sha256.slice(0, 16)}${extension ? `.${extension}` : ""}`;
      download.setAttribute("aria-label", `Download ${mediaArtifactTitle(manifest)}`);
      download.dataset.focusKey = "media.player.download";
    }
    stageHeading.append(copy, download);
    stage.append(stageHeading);
    const kind = mediaPlayerKind(manifest);
    if (kind === "audio") stage.classList.add("is-audio");
    if (previewState.status === "idle") {
      const ready = element("div", "media-player-ready");
      ready.append(
        element("span", "media-type-mark", mediaTypeMark(manifest)),
        element("p", "", kind === "unsupported" ? "This format can be downloaded but cannot be previewed here." : kind === "text" ? "Show a text preview without downloading the whole file." : "Load the preview when you’re ready to view or play it.")
      );
      const load = element("button", "button primary", kind === "text" ? "Show contents" : "Load preview");
      load.type = "button";
      load.dataset.focusKey = "media.player.load";
      load.disabled = kind === "unsupported";
      load.addEventListener("click", () => loadMedia());
      ready.append(load);
      stage.append(ready);
    } else if (previewState.status === "loading") {
      const loading = element("div", "media-player-ready");
      loading.setAttribute("aria-busy", "true");
      loading.append(element("span", "media-type-mark", mediaTypeMark(manifest)), element("p", "", kind === "text" ? "Loading a text preview…" : "Checking media availability…"));
      stage.append(loading);
      // While a failed native preview is checked, keep Previous, Next and Unload media (no playback controls).
      if (kind !== "text") renderPlayerControls(stage, manifest, "checking");
    } else if (previewState.status === "cleaned") {
      const cleaned = element("div", "media-player-ready");
      const note = element("span", "media-cleaned", previewState.error || MEDIA_CLEANED_WORDS);
      note.dataset.mediaCleaned = "true";
      note.dataset.focusKey = "media.player.download";
      note.tabIndex = -1;
      note.setAttribute("role", "note");
      cleaned.append(note);
      stage.append(cleaned);
    } else if (previewState.status === "error") {
      const failed = element("div", "media-player-ready");
      failed.append(element("p", "inline-error", previewState.error || "This media could not be opened."));
      const retry = element("button", "button secondary", "Try again");
      retry.type = "button";
      retry.dataset.focusKey = "media.player.retry";
      retry.addEventListener("click", () => loadMedia());
      failed.append(retry);
      stage.append(failed);
    } else if (previewState.status === "text") {
      stage.append(element("pre", "media-text-preview media-player-text", previewState.text));
      if (previewState.truncated) {
        stage.append(element("small", "media-preview-note", "Preview stops after the first 64 KiB."));
      }
      renderPlayerControls(stage, manifest, kind);
    } else if (previewState.status === "native") {
      const viewport = element("div", kind === "image" ? "media-player-image-viewport" : "media-player-native-viewport");
      viewport.append(makeNativeElement(manifest, kind));
      if (kind === "image") {
        installImageNavigation(viewport, previewElement, imageState, applyImageTransform);
      }
      stage.append(viewport);
      if (kind === "audio" && waveformState.status === "ready" && waveformState.value) {
        stage.append(renderWaveform(waveformState.value));
      } else if (kind === "audio" && waveformState.status === "loading") {
        const loading = element("p", "media-preview-note", "Loading the waveform…");
        loading.setAttribute("aria-busy", "true");
        stage.append(loading);
      } else if (kind === "audio" && waveformState.status === "error") {
        stage.append(element("p", "inline-error", waveformState.error?.message || "Waveform analysis failed."));
      }
      renderPlayerControls(stage, manifest, kind);
    }
    return stage;
  }

  function renderPlayerInspector(detail) {
    const manifest = detail.manifest;
    const inspector = element("aside", "panel media-player-inspector");
    inspector.append(
      element("span", "panel-kicker", "ARTIFACT DETAILS"),
      element("h2", "", "File information and sources"),
      stateList([
        ["Type", artifactTypeLabel(manifest)],
        ["Size", formatBytes(manifest.size_bytes)],
        ["Created", formatNanosecondTime(manifest.created_at_ns)],
        ["Created by", artifactProducerLabel(manifest)],
        ["Operation", manifest.operation_id || "None"],
        ["Job", manifest.job_id || "None"],
        ["Parents", manifest.parent_artifact_ids.length]
      ]),
      element("code", "media-artifact-id", manifest.artifact_id)
    );
    const curation = detail.curation;
    const organization = element("section", "media-detail-section");
    organization.append(element("h3", "", "Organization"));
    const labels = [
      ...(curation.pinned ? ["Pinned"] : []),
      ...curation.tags,
      ...curation.collections.map((value) => `Collection: ${value}`)
    ];
    if (labels.length) {
      const chips = element("div", "media-chip-row");
      labels.forEach((value) => chips.append(element("span", "status-chip", value)));
      organization.append(chips);
    } else {
      organization.append(element("p", "", "No caller-scoped organization is set."));
    }
    if (curation.notes) organization.append(element("p", "media-notes", curation.notes));
    inspector.append(organization);
    const technical = element("details", "media-detail-section");
    technical.append(element("summary", "", "Sources and technical details"));
    const metadata = element("pre", "media-json");
    metadata.textContent = JSON.stringify({ media_type:manifest.media_type,producer:manifest.producer,provenance: manifest.provenance, metadata: manifest.metadata }, null, 2);
    technical.append(metadata);
    inspector.append(technical);
    return inspector;
  }

  function draw() {
    if (!mounted) return;
    releasePlaybackControl?.();
    releasePlaybackControl = null;
    const focusKey = currentWorkspaceFocusKey();
    const stack = element("section", "media-player-stack");
    const header = element("section", "panel media-workspace-header");
    const copy = element("div");
    copy.append(
      element("span", "panel-kicker", "AUDIO · VIDEO · IMAGES"),
      element("h2", "", "Media Player"),
      element("p", "", "Play, download, or send media to your canvas or video project.")
    );
    header.append(copy, mediaNavigationActions("player", detailState.value?.manifest || null));
    stack.append(header);
    if (uiState.media.selectedArtifactId === null) {
      const empty = element("section", "panel media-empty-state");
      empty.append(element("h2", "", "Choose an artifact in Library"), element("p", "", "The shared selection follows you from Library to Player and Lineage."));
      const choose = element("button", "button primary", "Open Library");
      choose.type = "button";
      choose.addEventListener("click", () => navigate("media", "library"));
      empty.append(choose);
      stack.append(empty);
    } else if (detailState.status === "loading" || detailState.status === "idle") {
      const loading = element("section", "panel media-empty-state");
      loading.setAttribute("aria-busy", "true");
      loading.append(element("h2", "", "Reading the selected artifact..."));
      stack.append(loading);
    } else if (detailState.status === "error") {
      const failed = element("section", "panel media-empty-state");
      failed.append(element("h2", "", "The selected artifact is unavailable."), element("p", "inline-error", detailState.error?.message || "Artifact detail could not be read."));
      const retry = element("button", "button secondary", "Retry");
      retry.type = "button";
      retry.dataset.focusKey = "media.player.detail-retry";
      retry.addEventListener("click", () => loadDetail());
      failed.append(retry);
      stack.append(failed);
    } else {
      const layout = element("section", "media-player-layout");
      layout.append(renderStage(detailState.value.manifest), renderPlayerInspector(detailState.value));
      stack.append(layout);
    }
    target.replaceWith(stack);
    target = stack;
    restoreWorkspaceFocus(focusKey);
  }

  async function loadMedia() {
    if (!mounted || suspended || detailState.status !== "ready" || previewState.status === "loading") return;
    stopMedia();
    const manifest = detailState.value.manifest;
    const kind = mediaPlayerKind(manifest);
    if (["image", "audio", "video"].includes(kind)) {
      previewState.status = "native";
      draw();
      return;
    }
    if (kind !== "text") {
      draw();
      return;
    }
    const selectedEpoch = ++epoch;
    const artifactId = manifest.artifact_id;
    const controller = new AbortController();
    contentController = controller;
    previewState.status = "loading";
    draw();
    try {
      const result = await artifactClient.readTextPreview(artifactId, {
        sizeBytes: manifest.size_bytes,
        signal: controller.signal
      });
      if (
        !mounted || suspended || controller.signal.aborted || selectedEpoch !== epoch ||
        uiState.media.selectedArtifactId !== artifactId
      ) return;
      previewState.status = "text";
      previewState.text = result.text;
      previewState.truncated = result.truncated;
    } catch (error) {
      if (
        !mounted || suspended || controller.signal.aborted ||
        selectedEpoch !== epoch || error?.name === "AbortError"
      ) return;
      previewState.status = "error";
      previewState.error = error instanceof Error ? error.message : "The text preview could not be loaded.";
    } finally {
      if (contentController === controller) contentController = null;
      if (mounted && !suspended && selectedEpoch === epoch) draw();
    }
  }

  async function loadDetail() {
    const artifactId = uiState.media.selectedArtifactId;
    if (!mounted || suspended || artifactId === null || detailController !== null) return;
    stopMedia();
    const selectedEpoch = ++epoch;
    const controller = new AbortController();
    detailController = controller;
    detailState.status = "loading";
    detailState.value = null;
    detailState.error = null;
    draw();
    try {
      const detail = await artifactClient.readDetail(artifactId, { signal: controller.signal });
      if (
        !mounted || suspended || controller.signal.aborted || selectedEpoch !== epoch ||
        uiState.media.selectedArtifactId !== artifactId
      ) return;
      detailState.status = "ready";
      detailState.value = detail;
    } catch (error) {
      if (
        !mounted || suspended || controller.signal.aborted ||
        selectedEpoch !== epoch || error?.name === "AbortError"
      ) return;
      detailState.status = "error";
      detailState.error = error;
    } finally {
      if (detailController === controller) detailController = null;
      if (mounted && !suspended && selectedEpoch === epoch) draw();
    }
  }

  if (uiState.media.selectedArtifactId === null) draw();
  else loadDetail();
  return {
    dispose() {
      mounted = false;
      epoch += 1;
      detailController?.abort();
      detailController = null;
      stopMedia();
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      epoch += 1;
      const detailWasLoading = detailState.status === "loading";
      detailController?.abort();
      detailController = null;
      stopMedia();
      if (detailWasLoading) detailState.status = "idle";
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      if (detailState.status === "ready") draw();
      else if (uiState.media.selectedArtifactId !== null) loadDetail();
      else draw();
    }
  };
}

function renderMediaLineage() {
  let target = element("section", "media-lineage-stack");
  elements.workspacePanel.replaceChildren(target);
  const detailState = { status: "idle", value: null, error: null };
  const backStack = [];
  let detailController = null;
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let completionFocusKey = null;
  let operationInputs = null;
  let inputPage = 0;

  function draw() {
    if (!mounted) return;
    const focusKey = currentWorkspaceFocusKey();
    const stack = element("section", "media-lineage-stack");
    const header = element("section", "panel media-workspace-header");
    const copy = element("div");
    copy.append(
      element("span", "panel-kicker", "RECORDED SOURCES"),
      element("h2", "", "Artifact Lineage"),
      element("p", "", "See what this file was made from.")
    );
    header.append(copy, mediaNavigationActions("lineage", detailState.value?.manifest || null));
    stack.append(header);
    if (uiState.media.selectedArtifactId === null) {
      const empty = element("section", "panel media-empty-state");
      empty.append(element("h2", "", "Choose an artifact in Library"), element("p", "", "Lineage starts from the same artifact selected for the shared Player."));
      const choose = element("button", "button primary", "Open Library");
      choose.type = "button";
      choose.addEventListener("click", () => navigate("media", "library"));
      empty.append(choose);
      stack.append(empty);
    } else if (detailState.status === "loading" || detailState.status === "idle") {
      const loading = element("section", "panel media-empty-state");
      loading.setAttribute("aria-busy", "true");
      loading.append(element("h2", "", "Loading source history…"));
      stack.append(loading);
    } else if (detailState.status === "error") {
      const failed = element("section", "panel media-empty-state");
      failed.append(element("h2", "", "Lineage is unavailable for this artifact."), element("p", "inline-error", detailState.error?.message || "Artifact detail could not be read."));
      const retry = element("button", "button secondary", "Retry");
      retry.type = "button";
      retry.dataset.focusKey = "media.lineage.retry";
      retry.addEventListener("click", () => loadArtifact(uiState.media.selectedArtifactId));
      failed.append(retry);
      stack.append(failed);
    } else {
      const manifest = detailState.value.manifest;
      const layout = element("section", "media-lineage-layout");
      const graph = element("section", "panel media-lineage-graph");
      const graphHeading = element("div", "media-inspector-heading");
      const graphCopy = element("div");
      graphCopy.append(element("span", "panel-kicker", "CURRENT ARTIFACT"), element("h2", "", mediaArtifactTitle(manifest)));
      const back = element("button", "button tertiary", "Back");
      back.type = "button";
      back.dataset.focusKey = "media.lineage.back";
      back.disabled = backStack.length === 0;
      back.addEventListener("click", () => {
        if (!backStack.length) return;
        const prior = backStack.pop();
        loadArtifact(prior, { focusKey: "media.lineage.back" });
      });
      graphHeading.append(graphCopy, back);
      graph.append(graphHeading, element("code", "media-artifact-id", manifest.artifact_id));
      const parents = element("section", "media-lineage-parents");
      parents.append(element("h3", "", "Direct recorded parents"));
      if (manifest.parent_artifact_ids.length === 0) {
        parents.append(element("p", "media-empty-message", "No direct parents are recorded in this manifest."));
      } else {
        const list = element("ul", "media-lineage-list");
        manifest.parent_artifact_ids.forEach((parentId, index) => {
          const item = element("li");
          const button = element("button", "media-lineage-parent");
          button.type = "button";
          button.dataset.focusKey = `media.lineage.parent.${index}`;
          button.append(element("span", "media-type-mark", "PARENT"), element("code", "", parentId));
          button.addEventListener("click", () => {
            if (detailController !== null) return;
            if (backStack.length === 64) backStack.shift();
            backStack.push(manifest.artifact_id);
            loadArtifact(parentId, { focusKey: "media.lineage.back" });
          });
          item.append(button);
          list.append(item);
        });
        parents.append(list);
      }
      graph.append(parents);
      if (operationInputs !== null) {
        const inputs = element("section", "media-lineage-parents");
        inputs.append(element("h3", "", "Inputs of producing operation"));
        inputs.append(element("p", "", "These are saved inputs of the operation recorded on this artifact. They are not per-output parents; identical files can be shared by later operations."));
        if (operationInputs.status === "unavailable") {
          inputs.append(element("p", "inline-notice", "Operation inputs are unavailable: the saved operation may be missing, inaccessible, or inconsistent. Manifest parents remain shown above."));
        } else if (operationInputs.status === "unrecorded") {
          inputs.append(element("p", "media-empty-message", "This older operation has no saved input-binding evidence."));
        } else if (!operationInputs.inputs.length) {
          inputs.append(element("p", "media-empty-message", "The saved operation records no library input bindings."));
        } else {
          const rows = operationInputs.inputs;
          const list = element("ul", "media-lineage-list");
          const offset = inputPage * OPERATION_INPUT_PAGE_SIZE;
          rows.slice(offset, offset + OPERATION_INPUT_PAGE_SIZE).forEach((row, index) => {
            const item = element("li");
            const button = element("button", "media-lineage-parent");
            button.type = "button";
            button.dataset.focusKey = `media.lineage.input.${offset + index}`;
            button.append(element("span", "", `Node ${row.nodeId} / ${row.inputName}`), element("code", "", row.artifactId));
            button.addEventListener("click", () => {
              if (detailController !== null) return;
              if (backStack.length === 64) backStack.shift();
              backStack.push(manifest.artifact_id);
              loadArtifact(row.artifactId, {focusKey: "media.lineage.back"});
            });
            item.append(button);
            list.append(item);
          });
          inputs.append(list, element("p", "", `Bindings ${offset + 1}-${Math.min(offset + OPERATION_INPUT_PAGE_SIZE, rows.length)} of ${rows.length}`));
          for (const [label, delta] of [["Previous input bindings", -1], ["Next input bindings", 1]]) {
            const page = element("button", "button secondary", label);
            page.type = "button";
            page.dataset.focusKey = `media.lineage.inputs.${delta}`;
            page.disabled = delta < 0 ? inputPage === 0 : offset + OPERATION_INPUT_PAGE_SIZE >= rows.length;
            page.addEventListener("click", () => {
              if (page.disabled) return;
              inputPage += delta;
              draw();
            });
            inputs.append(page);
          }
        }
        graph.append(inputs);
      }
      const limitation = element("aside", "inline-notice");
      limitation.textContent = "Only direct sources and saved production inputs are shown. Open a source to follow its own history.";
      graph.append(limitation);

      const facts = element("aside", "panel media-lineage-facts");
      facts.append(
        element("span", "panel-kicker", "REPRODUCIBILITY FACTS"),
        element("h2", "", "Recorded production context"),
        stateList([
          ["Type", artifactTypeLabel(manifest)],
          ["Size", formatBytes(manifest.size_bytes)],
          ["Created", formatNanosecondTime(manifest.created_at_ns)],
          ["Created by", artifactProducerLabel(manifest)],
          ["Operation", manifest.operation_id || "None recorded"],
          ["Job", manifest.job_id || "None recorded"]
        ])
      );
      const source = element("details", "media-detail-section");
      source.open = false;
      source.append(element("summary", "", "Sources and file details"));
      const sourceText = element("pre", "media-json");
      sourceText.textContent = JSON.stringify({ media_type:manifest.media_type,producer:manifest.producer,provenance: manifest.provenance, metadata: manifest.metadata }, null, 2);
      source.append(sourceText);
      facts.append(source);
      layout.append(graph, facts);
      stack.append(layout);
    }
    target.replaceWith(stack);
    target = stack;
    restoreWorkspaceFocus(completionFocusKey || focusKey);
    if (detailState.status !== "loading") completionFocusKey = null;
  }

  async function loadArtifact(artifactId, { focusKey = null } = {}) {
    if (!mounted || suspended || artifactId === null) return;
    detailController?.abort();
    const selectedEpoch = ++epoch;
    const controller = new AbortController();
    detailController = controller;
    completionFocusKey = focusKey;
    uiState.media.selectedArtifactId = artifactId;
    detailState.status = "loading";
    detailState.value = null;
    operationInputs = null;
    inputPage = 0;
    detailState.error = null;
    draw();
    try {
      const detail = await artifactClient.readDetail(artifactId, { signal: controller.signal });
      let recordedInputs = null;
      if (!controller.signal.aborted) {
        try {
          recordedInputs = await readProducingOperationInputs(detail.manifest, comfyClient, {signal: controller.signal});
        } catch (error) {
          if (controller.signal.aborted || error?.name === "AbortError") return;
          recordedInputs = {status: "unavailable"};
        }
      }
      if (
        !mounted || suspended || controller.signal.aborted || selectedEpoch !== epoch ||
        uiState.media.selectedArtifactId !== artifactId
      ) return;
      detailState.status = "ready";
      detailState.value = detail;
      operationInputs = recordedInputs;
    } catch (error) {
      if (
        !mounted || suspended || controller.signal.aborted ||
        selectedEpoch !== epoch || error?.name === "AbortError"
      ) return;
      detailState.status = "error";
      detailState.error = error;
    } finally {
      if (detailController === controller) detailController = null;
      if (mounted && !suspended && selectedEpoch === epoch) draw();
    }
  }

  if (uiState.media.selectedArtifactId === null) draw();
  else loadArtifact(uiState.media.selectedArtifactId);
  return {
    dispose() {
      mounted = false;
      epoch += 1;
      detailController?.abort();
      detailController = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      epoch += 1;
      const wasLoading = detailState.status === "loading";
      detailController?.abort();
      detailController = null;
      if (wasLoading) detailState.status = "idle";
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      if (detailState.status === "ready") draw();
      else if (uiState.media.selectedArtifactId !== null) loadArtifact(uiState.media.selectedArtifactId);
      else draw();
    }
  };
}

function mountApiSnapshot(load, renderSnapshot) {
  let target = element("section", "api-workspace-stack");
  elements.workspacePanel.replaceChildren(target);
  const viewState = { status: "loading", value: null, error: null };
  let controller = null;
  let mounted = true;
  let suspended = false;
  let epoch = 0;

  function draw() {
    if (!mounted) return;
    const focusKey = currentWorkspaceFocusKey();
    const replacement = renderSnapshot(viewState, { refresh, redraw: draw });
    target.replaceWith(replacement);
    target = replacement;
    restoreWorkspaceFocus(focusKey);
  }

  async function refresh() {
    if (!mounted || suspended || controller !== null) return;
    const selectedEpoch = ++epoch;
    const requestController = new AbortController();
    controller = requestController;
    viewState.status = "loading";
    viewState.error = null;
    draw();
    try {
      const value = await load(requestController.signal);
      if (!mounted || suspended || requestController.signal.aborted || selectedEpoch !== epoch) return;
      viewState.status = "ready";
      viewState.value = value;
    } catch (error) {
      if (
        !mounted || suspended || requestController.signal.aborted ||
        selectedEpoch !== epoch || error?.name === "AbortError"
      ) return;
      viewState.status = "error";
      viewState.error = error;
    } finally {
      if (controller === requestController) controller = null;
      if (mounted && !suspended && selectedEpoch === epoch) draw();
    }
  }

  refresh();
  return {
    dispose() {
      mounted = false;
      epoch += 1;
      controller?.abort();
      controller = null;
    },
    suspend() {
      if (!mounted || suspended) return;
      suspended = true;
      epoch += 1;
      controller?.abort();
      controller = null;
      viewState.status = viewState.value === null ? "idle" : "stale";
    },
    resume() {
      if (!mounted || !suspended) return;
      suspended = false;
      if (viewState.value === null) refresh();
      else draw();
    }
  };
}

function apiWorkspaceHeader(kicker, title, description, refresh, busy) {
  const header = element("section", "panel api-workspace-header");
  const copy = element("div");
  copy.append(element("span", "panel-kicker", kicker), element("h2", "", title), element("p", "", description));
  if (refresh) {
    const button = element("button", "button secondary", "Refresh");
    button.type = "button";
    button.dataset.focusKey = "api.refresh";
    button.setAttribute("aria-disabled", String(busy));
    if (busy) button.setAttribute("aria-busy", "true");
    button.addEventListener("click", () => {
      if (!busy) refresh();
    });
    header.append(copy, button);
  } else {
    header.append(copy);
  }
  return header;
}

function renderApiServer() {
  const stack = element("section", "api-workspace-stack");
  stack.append(apiWorkspaceHeader("ONE PUBLIC GATEWAY", "Agent Rocko Server",
    "Models, CLI inference and creative jobs share the authenticated API. Network access keeps private engines internal and the local app available.", null, false));
  const accessPanel = createServerAccessPanel({client: applicationClient});
  stack.append(accessPanel.element);
  elements.workspacePanel.replaceChildren(stack);
  return { dispose() { accessPanel.dispose(); } };
}

function capabilityTone(capability) {
  if (!capability.authorized) return "warning";
  if (capability.status.availability === "available") return "ready";
  if (capability.status.availability === "unavailable") return "danger";
  return "info";
}

function capabilityMatchesFilters(capability) {
  const query = uiState.api.routeQuery.trim().toLocaleLowerCase();
  if (uiState.api.routeAvailability !== "all" && capability.status.availability !== uiState.api.routeAvailability) return false;
  if (uiState.api.routeAuthorization === "authorized" && !capability.authorized) return false;
  if (uiState.api.routeAuthorization === "unauthorized" && capability.authorized) return false;
  if (!query) return true;
  return [
    capability.capability_id,
    capability.summary,
    ...capability.required_scopes,
    ...capability.routes.flatMap((route) => [route.method, route.path])
  ].some((value) => String(value).toLocaleLowerCase().includes(query));
}

function renderApiRoutesSnapshot(viewState, actions) {
  const stack = element("section", "api-workspace-stack");
  stack.append(apiWorkspaceHeader(
    "LIVE APPLICATION-SERVICE CATALOG",
    "Routes and capabilities",
    "Find an API, check whether it is available, and see its required permissions and supported actions.",
    actions.refresh,
    viewState.status === "loading"
  ));
  if (viewState.status === "loading" && viewState.value === null) {
    const loading = element("section", "panel media-empty-state");
    loading.setAttribute("aria-busy", "true");
    loading.append(element("h2", "", "Reading the capability catalog..."));
    stack.append(loading);
    return stack;
  }
  if (viewState.error !== null && viewState.value === null) {
    const failed = element("section", "panel media-empty-state");
    failed.append(element("h2", "", "The API catalog is unavailable."), element("p", "inline-error", viewState.error.message));
    stack.append(failed);
    return stack;
  }
  const catalog = viewState.value;
  const toolbar = element("section", "panel api-filter-toolbar");
  const queryLabel = element("label", "media-filter-field");
  queryLabel.append(element("span", "", "Search all capabilities"));
  const query = element("input", "media-filter-control");
  query.type = "search";
  query.value = uiState.api.routeQuery;
  query.placeholder = "Capability, route, summary, or scope";
  query.dataset.focusKey = "api.routes.query";
  const applyQuery = () => {
    uiState.api.routeQuery = query.value;
    actions.redraw();
  };
  query.addEventListener("change", applyQuery);
  query.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      applyQuery();
    }
  });
  queryLabel.append(query);
  const availabilityLabel = element("label", "media-filter-field");
  availabilityLabel.append(element("span", "", "Availability"));
  const availability = element("select", "media-filter-control");
  availability.dataset.focusKey = "api.routes.availability";
  for (const value of ["all", "available", "degraded", "unavailable"]) {
    const option = element("option", "", value === "all" ? "All" : humanizeToken(value));
    option.value = value;
    option.selected = uiState.api.routeAvailability === value;
    availability.append(option);
  }
  availability.addEventListener("change", () => {
    uiState.api.routeAvailability = availability.value;
    actions.redraw();
  });
  availabilityLabel.append(availability);
  const authorizationLabel = element("label", "media-filter-field");
  authorizationLabel.append(element("span", "", "This UI session"));
  const authorization = element("select", "media-filter-control");
  authorization.dataset.focusKey = "api.routes.authorization";
  for (const [value, label] of [["all", "All"], ["authorized", "Authorized"], ["unauthorized", "Not authorized"]]) {
    const option = element("option", "", label);
    option.value = value;
    option.selected = uiState.api.routeAuthorization === value;
    authorization.append(option);
  }
  authorization.addEventListener("change", () => {
    uiState.api.routeAuthorization = authorization.value;
    actions.redraw();
  });
  authorizationLabel.append(authorization);
  toolbar.append(queryLabel, availabilityLabel, authorizationLabel);
  stack.append(toolbar);
  if (viewState.error !== null) stack.append(element("p", "inline-error", viewState.error.message));

  const visible = catalog.capabilities.filter(capabilityMatchesFilters);
  const summary = element("p", "api-result-summary", `${visible.length} shown of ${catalog.capabilities.length} bounded capabilities.`);
  stack.append(summary);
  const grid = element("section", "api-capability-grid");
  visible.forEach((capability) => {
    const card = element("article", "panel api-capability-card");
    const heading = element("div", "operations-card-heading");
    const copy = element("div");
    copy.append(element("span", "panel-kicker", capability.routes.map((route) => route.method).join(" · ") || "NO ROUTE"), element("h2", "", capability.capability_id));
    heading.append(copy, element("span", `status-chip ${capabilityTone(capability)}`, capability.authorized ? humanizeToken(capability.status.availability) : "scope required"));
    card.append(heading, element("p", "", capability.summary));
    const routes = element("ul", "api-route-list");
    capability.routes.forEach((route) => {
      const item = element("li");
      item.append(element("strong", "", route.method), element("code", "", route.path));
      routes.append(item);
    });
    const details = element("details", "api-capability-details");
    details.append(element("summary", "", "Routes, limits and permissions"), routes, stateList([
      ["Lifecycle", humanizeToken(capability.status.lifecycle_state)],
      ["Confidence", humanizeToken(capability.status.confidence_grade)],
      ["Request bound", formatBytes(capability.request_max_bytes)],
      ["Response bound", formatBytes(capability.response_max_bytes)],
      ["Scopes", capability.required_scopes.join(", ") || "None"],
      ["Modes", capability.operation_modes.join(", ")]
    ]));
    const traits = element("div", "media-chip-row");
    if (capability.emits_events) traits.append(element("span", "status-chip info", "events"));
    if (capability.supports_cancellation) traits.append(element("span", "status-chip", "cancel"));
    if (capability.supports_dry_run) traits.append(element("span", "status-chip", "dry run"));
    if (capability.supports_idempotency) traits.append(element("span", "status-chip", "idempotent"));
    details.append(traits); card.append(details);
    grid.append(card);
  });
  if (!visible.length) grid.append(element("p", "media-empty-message", "No capability matches these filters."));
  stack.append(grid);
  return stack;
}

function renderApiRoutes() {
  return mountApiSnapshot(
    (signal) => apiClient.discover({ includeUnavailable: true, signal }),
    renderApiRoutesSnapshot
  );
}

function renderApiClientsSnapshot(viewState, actions, accessPanel = null) {
  const stack = element("section", "api-workspace-stack");
  stack.append(apiWorkspaceHeader(
    "SCOPED REMOTE ACCESS",
    "Clients and authorization",
    "See the local session's access, then create or revoke scoped remote clients below. Provider keys stay private; a new Agent Rocko client token is shown once.",
    actions.refresh,
    viewState.status === "loading"
  ));
  if (viewState.status === "loading" && viewState.value === null) {
    const loading = element("section", "panel media-empty-state");
    loading.setAttribute("aria-busy", "true");
    loading.append(element("h2", "", "Reading authorization truth..."));
    stack.append(loading);
    return stack;
  }
  if (viewState.error !== null && viewState.value === null) {
    const failed = element("section", "panel media-empty-state");
    failed.append(element("h2", "", "Client authorization is unavailable."), element("p", "inline-error", viewState.error.message));
    stack.append(failed);
    return stack;
  }
  const catalog = viewState.value;
  const authorized = catalog.capabilities.filter((item) => item.authorized);
  const unavailable = catalog.capabilities.filter((item) => !item.authorized);
  const scopes = [...new Set(authorized.flatMap((item) => item.required_scopes))].sort();
  const grid = element("section", "api-server-grid");
  const local = element("article", "panel");
  local.append(
    element("span", "panel-kicker", "FIRST-PARTY BROWSER"),
    element("h2", "", "Local UI session"),
    element("p", "", "Loopback-only, host-bound, same-origin, CSRF-protected, and intentionally separate from remote Bearer credentials."),
    stateList([
      ["Authorized capabilities", authorized.length],
      ["Capabilities outside this session", unavailable.length],
      ["Effective scopes", scopes.length],
      ["Provider keys displayed", 0]
    ])
  );
  const scopePanel = element("aside", "panel");
  scopePanel.append(element("span", "panel-kicker", "EFFECTIVE UI SCOPES"), element("h2", "", "Capability-derived access"));
  const chips = element("div", "media-chip-row api-scope-chips");
  scopes.forEach((scope) => chips.append(element("span", "status-chip", scope)));
  if (!scopes.length) chips.append(element("span", "status-chip warning", "No discovered scopes"));
  const scopeDetails=element("details","creator-advanced");scopeDetails.append(element("summary","",`${scopes.length} permissions`),chips);
  scopePanel.append(scopeDetails, element("p", "api-client-note", "Remote clients receive only explicitly issued scopes and may use the same documented routes independently of the Agent Rocko harness."));
  const actionsRow = element("div", "quick-actions");
  actionsRow.append(actionButton("Explore API connections", "api", "routes", true), actionButton("Open documentation", "api", "documentation"), actionButton("Security settings", "settings", "system"));
  scopePanel.append(actionsRow);
  grid.append(local, scopePanel);
  stack.append(grid);
  if (viewState.error !== null) stack.append(element("p", "inline-error", viewState.error.message));
  stack.append((accessPanel || createServerAccessPanel({client: applicationClient, mode: "clients"})).element);
  return stack;
}

function renderApiClients() {
  const accessPanel = createServerAccessPanel({client: applicationClient, mode: "clients"});
  const handle = mountApiSnapshot(
    (signal) => apiClient.discover({ includeUnavailable: true, signal }),
    (viewState, actions) => renderApiClientsSnapshot(viewState, actions, accessPanel)
  );
  return {
    ...handle,
    dispose() {
      accessPanel.dispose();
      handle.dispose();
    }
  };
}

function renderApiDocumentationSnapshot(viewState, actions) {
  const stack = element("section", "api-workspace-stack");
  stack.append(apiWorkspaceHeader(
    "GENERATED FROM LIVE SERVICE DEFINITIONS",
    "API documentation",
    "Explore API documentation and examples generated from the same definitions the app uses.",
    actions.refresh,
    viewState.status === "loading"
  ));
  if (viewState.status === "loading" && viewState.value === null) {
    const loading = element("section", "panel media-empty-state");
    loading.setAttribute("aria-busy", "true");
    loading.append(element("h2", "", "Reading generated contracts..."));
    stack.append(loading);
    return stack;
  }
  if (viewState.error !== null && viewState.value === null) {
    const failed = element("section", "panel media-empty-state");
    failed.append(element("h2", "", "Generated API documentation is unavailable."), element("p", "inline-error", viewState.error.message));
    stack.append(failed);
    return stack;
  }
  const { manifest, openapi, examples } = viewState.value;
  const filter = element("section", "panel api-doc-filter");
  const label = element("label", "media-filter-field");
  label.append(element("span", "", "Filter routes and examples"));
  const query = element("input", "media-filter-control");
  query.type = "search";
  query.value = uiState.api.docsQuery;
  query.placeholder = "Path, operation, capability, or example";
  query.dataset.focusKey = "api.docs.query";
  const apply = () => {
    if (uiState.api.docsQuery === query.value) return;
    uiState.api.docsQuery = query.value;
    actions.redraw();
  };
  query.addEventListener("change", apply);
  query.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      apply();
    }
  });
  label.append(query);
  filter.append(label, stateList([
    ["OpenAPI", openapi.openapi],
    ["Public paths", Object.keys(openapi.paths).length],
    ["Request examples", examples.examples.length],
    ["Public schemas", manifest.schemas.length]
  ]));
  stack.append(filter);
  if (viewState.error !== null) stack.append(element("p", "inline-error", viewState.error.message));

  const needle = uiState.api.docsQuery.trim().toLocaleLowerCase();
  const routes = [];
  for (const [path, pathItem] of Object.entries(openapi.paths)) {
    for (const method of ["get", "post"]) {
      const operation = pathItem?.[method];
      if (!operation) continue;
      const capabilityId = operation?.["x-agent-rocko-capability"]?.capability_id || "unknown";
      const record = { path, method: method.toUpperCase(), operationId: operation.operationId, summary: operation.summary, capabilityId };
      if (!needle || Object.values(record).some((value) => String(value || "").toLocaleLowerCase().includes(needle))) routes.push(record);
    }
  }
  const routePanel = element("section", "panel api-doc-section");
  routePanel.append(element("span", "panel-kicker", "OPENAPI 3.1"), element("h2", "", `Routes (${routes.length})`));
  const routeList = element("div", "api-doc-route-list");
  routes.forEach((route) => {
    const row = element("article", "api-doc-route");
    row.append(element("strong", "", route.method), element("code", "", route.path), element("span", "", route.capabilityId), element("small", "", route.summary || route.operationId));
    routeList.append(row);
  });
  if (!routes.length) routeList.append(element("p", "media-empty-message", "No public route matches this filter."));
  const routeDisclosure = element("details", "api-doc-routes");
  routeDisclosure.append(element("summary", "", `Browse ${routes.length} route definitions`), routeList);
  routePanel.append(routeDisclosure);
  stack.append(routePanel);

  const matchingExamples = examples.examples.filter((example) => !needle || [
    example.id, example.title, example.capability_id, example.path, example.method
  ].some((value) => String(value || "").toLocaleLowerCase().includes(needle)));
  const examplePanel = element("section", "panel api-doc-section");
  examplePanel.append(element("span", "panel-kicker", "BOUND AND VERSIONED"), element("h2", "", `Examples (${matchingExamples.length})`));
  const exampleList = element("div", "api-example-list");
  matchingExamples.forEach((example) => {
    const details = element("details", "api-example");
    const summary = element("summary");
    summary.append(element("strong", "", example.title), element("code", "", `${example.method} ${example.path}`));
    details.append(summary);
    const payload = element("pre", "media-json");
    payload.textContent = JSON.stringify({ query: example.query, payload: example.payload }, null, 2);
    details.append(element("p", "", example.notes || example.capability_id), payload);
    exampleList.append(details);
  });
  if (!matchingExamples.length) exampleList.append(element("p", "media-empty-message", "No example matches this filter."));
  const exampleDisclosure = element("details", "api-doc-examples");
  exampleDisclosure.append(element("summary", "", `Browse ${matchingExamples.length} examples`), exampleList);
  examplePanel.append(exampleDisclosure);
  stack.append(examplePanel);

  const integrity = element("details", "panel api-contract-integrity");
  integrity.append(element("summary", "", "Contract versions and integrity"),
    element("span", "panel-kicker", "CONTRACT INTEGRITY"),
    element("h2", "", manifest.package_version),
    stateList([
      ["OpenAPI SHA-256", manifest.openapi.sha256],
      ["Examples SHA-256", manifest.examples.sha256],
      ["OpenAPI bytes", formatBytes(manifest.openapi.size_bytes)],
      ["Examples bytes", formatBytes(manifest.examples.size_bytes)]
    ])
  );
  stack.append(integrity);
  return stack;
}

function renderApiDocumentation() {
  return mountApiSnapshot(
    async (signal) => {
      const [manifest, openapi, examples] = await Promise.all([
        apiClient.manifest({ signal }),
        apiClient.openApi({ signal }),
        apiClient.examples({ signal })
      ]);
      return { manifest, openapi, examples };
    },
    renderApiDocumentationSnapshot
  );
}

function themeCard(theme) {
  const button = element("button", "theme-card");
  button.type = "button";
  button.dataset.focusKey = `settings.theme.${theme.id}`;
  button.dataset.themeChoice = theme.id;
  button.setAttribute("aria-pressed", String(currentTheme() === theme.id));
  button.disabled = !uiState.settingsReady || uiState.settingsSaving;
  const preview = element("span", `theme-preview theme-${theme.id}`);
  preview.setAttribute("aria-hidden", "true");
  const copy = element("span");
  copy.append(element("strong", "", theme.label), element("small", "", theme.note));
  button.append(preview, copy);
  button.addEventListener("click", () => {
    writeSettingsChanges(
      [{ operation: "set", key: "appearance.theme", value: theme.id }],
      `${theme.label} applied.`
    );
  });
  return button;
}

function preferencePanel(kicker, title, description, choices, active, onChoose) {
  const panel = element("article", "appearance-panel");
  panel.append(
    element("span", "panel-kicker", kicker),
    element("h2", "", title),
    element("p", "", description)
  );
  const row = element("div", "choice-row");
  for (const choice of choices) {
    const button = element("button", "choice-button", choice.label);
    button.type = "button";
    button.dataset.focusKey = `settings.${kicker.toLowerCase()}.${choice.id}`;
    button.setAttribute("aria-pressed", String(choice.id === active));
    button.disabled = !uiState.settingsReady || uiState.settingsSaving;
    button.addEventListener("click", () => onChoose(choice.id));
    row.append(button);
  }
  panel.append(row);
  return panel;
}

function renderAppearance() {
  const stack = element("section", "appearance-stack");
  const connectionNotice = settingsConnectionNotice();
  if (connectionNotice !== null) stack.append(connectionNotice);
  const themes = element("article", "appearance-panel");
  themes.append(
    element("span", "panel-kicker", "APPEARANCE"),
    element("h2", "", "Choose a theme"),
    element("p", "", "Pick a look. Your layout and controls stay the same.")
  );
  const themeGrid = element("div", "theme-grid");
  for (const theme of THEMES) themeGrid.append(themeCard(theme));
  themes.append(themeGrid);

  const preferences = element("div", "preference-grid");
  const density = uiState.density;
  preferences.append(
    preferencePanel(
      "DENSITY",
      "Density",
      "Density changes presentation, not what information or controls remain available.",
      [{ id: "comfortable", label: "Comfortable" }, { id: "compact", label: "Compact" }],
      density,
      (choice) => {
        writeSettingsChanges(
          [{ operation: "set", key: "appearance.density", value: choice }],
          "Workspace density updated."
        );
      }
    ),
    preferencePanel(
      "MOTION",
      "Motion",
      "Reduced motion disables decorative transitions while preserving state and navigation. Your system’s reduced-motion preference is also respected.",
      [{ id: "full", label: "Standard" }, { id: "reduced", label: "Reduced" }],
      uiState.motion,
      (choice) => {
        writeSettingsChanges(
          [{ operation: "set", key: "appearance.motion", value: choice }],
          "Motion preference updated."
        );
      }
    )
  );

  const dashboardSection = element("div", "preference-grid");
  dashboardSection.append(
    preferencePanel(
      "DASHBOARD",
      "Dashboard level",
      "Auto switches to Focus in smaller windows and Full Workbench on wide monitors. You can also ask Rocko in chat to change any of these.",
      DASHBOARD_LEVELS.map((l) => ({ id: l.id, label: l.label })),
      uiState.dashboard.dashboardLevel,
      (choice) => saveDashboardPref("appearance.dashboard_level", "dashboardLevel", choice, "Dashboard level updated.")
    ),
    preferencePanel(
      "CANVAS",
      "Canvas / Browser layout",
      "Choose how Canvas and Live Browser share space with Chat (Canvas-first 70/30 gives you a full usable preview + slim Chat rail).",
      CANVAS_LAYOUT_CHOICES.map((c) => ({ id: c.id, label: c.label })),
      uiState.dashboard.canvasLayout,
      (choice) => saveDashboardPref("appearance.canvas_layout", "canvasLayout", choice, "Canvas layout updated.")
    ),
    preferencePanel(
      "SIDEBAR",
      "Navigation sidebar",
      "Show or hide the left workspace sidebar independently of the dashboard level.",
      VISIBILITY_CHOICES,
      uiState.dashboard.showSidebar,
      (choice) => saveDashboardPref("appearance.show_sidebar", "showSidebar", choice, "Sidebar visibility updated.")
    ),
    preferencePanel(
      "HEADER",
      "Workspace header banner",
      "Show or hide the top workspace title and description bar to free vertical space.",
      VISIBILITY_CHOICES,
      uiState.dashboard.showWorkspaceHeader,
      (choice) => saveDashboardPref("appearance.show_workspace_header", "showWorkspaceHeader", choice, "Workspace header visibility updated.")
    ),
    preferencePanel(
      "TABS",
      "Secondary workspace tabs",
      "Hide extra section tabs in Focus mode or keep them visible at all times.",
      VISIBILITY_CHOICES,
      uiState.dashboard.showSecondaryTabs,
      (choice) => saveDashboardPref("appearance.show_secondary_tabs", "showSecondaryTabs", choice, "Secondary tabs visibility updated.")
    ),
    preferencePanel(
      "COMPOSER",
      "Chat permissions & options bar",
      "Collapse the permissions and options controls into a 1-click clickable pill in the composer, or keep them expanded.",
      COMPOSER_BAR_CHOICES,
      uiState.dashboard.compactComposer,
      (choice) => saveDashboardPref("appearance.compact_composer", "compactComposer", choice, "Chat permissions bar updated.")
    ),
    preferencePanel(
      "MULTI-HEAD CONSENSUS",
      "Parallel thinking heads (1 agent, 1 DB)",
      "Fan one agent's turn out across parallel pool slots (Finder + Skeptic or Best-of-N); only the 1 accepted winner writes to the agent's DB.",
      CONSENSUS_MODES.map((m) => ({ id: m.id, label: m.label })),
      uiState.consensus.mode,
      (choice) => saveConsensusPref("consensus.mode", "mode", choice, "Multi-head consensus mode updated.")
    ),
    preferencePanel(
      "CONSENSUS WIDTH",
      "Parallel head count",
      "Number of thinking heads (2–4) fanned out across available parallel model slots; single-slot local endpoints queue sequentially.",
      CONSENSUS_WIDTHS.map((w) => ({ id: String(w.id), label: w.label })),
      String(uiState.consensus.width),
      (choice) => saveConsensusPref("consensus.width", "width", Number(choice), "Consensus head count updated.")
    ),
    preferencePanel(
      "CONSENSUS POOL",
      "Model pool scope",
      "Choose whether heads use any eligible pool route, local-only ($0) routes, or diverse model families.",
      CONSENSUS_POOL_SCOPES.map((p) => ({ id: p.id, label: p.label })),
      uiState.consensus.poolScope,
      (choice) => saveConsensusPref("consensus.pool_scope", "poolScope", choice, "Consensus pool scope updated.")
    ),
    preferencePanel(
      "TIE-BREAKER",
      "Disagreement arbitration",
      "Choose when a tie-breaker/judge head arbitrates across parallel heads.",
      CONSENSUS_TIE_BREAKERS.map((t) => ({ id: t.id, label: t.label })),
      uiState.consensus.tieBreaker,
      (choice) => saveConsensusPref("consensus.tie_breaker", "tieBreaker", choice, "Consensus tie-breaker updated.")
    ),
    preferencePanel(
      "REJECTED DRAFTS",
      "Rejected candidate handling",
      "Keep only a lightweight receipt tag on the winning turn (cleanest) or attach bounded previews in a collapsed drawer (never added to memory/archive).",
      CONSENSUS_RETENTION_CHOICES.map((r) => ({ id: r.id, label: r.label })),
      uiState.consensus.rejectedRetention,
      (choice) => saveConsensusPref("consensus.rejected_retention", "rejectedRetention", choice, "Rejected draft retention updated.")
    )
  );

  const actions = element("div", "appearance-actions");
  const reset = element("button", "button secondary", "Reset appearance");
  reset.type = "button";
  reset.dataset.focusKey = "settings.appearance-reset";
  reset.disabled = !uiState.settingsReady || uiState.settingsSaving;
  reset.addEventListener("click", () => {
    uiState.dashboard = { ...DEFAULT_DASHBOARD_PREFS };
    writeSettingsChanges(
      [
        { operation: "set", key: "appearance.theme", value: "midnight" },
        { operation: "set", key: "appearance.density", value: "comfortable" },
        { operation: "set", key: "appearance.motion", value: "full" },
        { operation: "set", key: "appearance.dashboard_level", value: "auto" },
        { operation: "set", key: "appearance.show_sidebar", value: "auto" },
        { operation: "set", key: "appearance.show_workspace_header", value: "auto" },
        { operation: "set", key: "appearance.show_secondary_tabs", value: "auto" },
        { operation: "set", key: "appearance.compact_composer", value: "auto" },
        { operation: "set", key: "appearance.canvas_layout", value: "canvas_focus" }
      ],
      "Appearance and dashboard layout reset to defaults."
    );
  });
  actions.append(reset);
  stack.append(themes, dashboardSection, preferences, actions);
  elements.workspacePanel.replaceChildren(stack);
}

function reservedPanel(workspace, tab) {
  const panel = element("section", "reserved-panel");
  panel.dataset.workspaceSlot = `${workspace.id}.${tab.id}`;
  const copy = element("div", "reserved-copy");
  copy.append(
    element("span", "panel-kicker", "COMING LATER"),
    element("h2", "", `Not available yet: ${tab.label}`),
    element("p", "", tab.description)
  );
  const identity = element("div", "mount-identity");
  identity.append(
    element("span", "status-chip warning", "Not mounted yet"),
    element("code", "", `${workspace.id}.${tab.id}`)
  );
  copy.append(identity);

  const aside = element("aside", "reserved-aside");
  aside.append(element("h3", "", "Planned contents"));
  const list = element("ul", "reserved-list");
  for (const item of tab.includes) list.append(element("li", "", item));
  aside.append(list);
  panel.append(copy, aside);
  return panel;
}

function renderReserved(workspace, tab) {
  elements.workspacePanel.replaceChildren(reservedPanel(workspace, tab));
}

function selectableOrchestrators() {
  const capsules = [...uiState.capsules];
  const master = uiState.masterCapsuleId;
  if (master && !capsules.some(c => c.capsule_id === master)) {
    capsules.unshift({ capsule_id: master, capsule_kind: "master_orchestrator" });
  }
  const selected = uiState.selectedCapsuleIdentity;
  if (selected?.capsule_id === uiState.selectedCapsuleId && !capsules.some(c => c.capsule_id === selected.capsule_id)) {
    capsules.push(selected);
  }
  return capsules;
}

let newAgentDialog = null;
function orchestratorSelector() {
  const capsules = selectableOrchestrators();
  if (uiState.selectedCapsuleId && uiState.lastViewedAgentId !== uiState.selectedCapsuleId) {
    try { rememberAgentVisit(uiState.selectedCapsuleId, window.localStorage); } catch {}
    uiState.lastViewedAgentId = uiState.selectedCapsuleId;
  }
  const bar = element("section", "orchestrator-bar");
  const copy = element("div", "orchestrator-bar-copy");
  copy.append(element("strong", "", "Agent"), element("small", "", "Choose whose work to view."));
  const choices = element("div", "orchestrator-agent-choices");
  const field = element("label", "orchestrator-select-field");
  field.append(element("span", "visually-hidden", "Selected agent"));
  const select = element("select", "orchestrator-select");
  select.dataset.focusKey = "orchestrator.selector";
  select.setAttribute("aria-label", "Selected agent");
  if (capsules.length === 0) {
    const option = element("option", "", "Starting…");
    option.value = ""; select.append(option); select.disabled = true;
  } else {
    let storage;
    try { storage = window.localStorage; } catch { storage = null; }
    configureAgentPicker({choices, select, items: capsules, masterId: uiState.masterCapsuleId,
      selectedId: uiState.selectedCapsuleId, label: capsuleLabel, storage, viewState: (uiState.agentPicker ||= {}),
      onSelect: (value) => {
        uiState.selectedCapsuleId = value;
        uiState.selectedCapsuleIdentity = capsules.find(c => c.capsule_id === value) || null;
        rerenderCurrentWorkspace();
      }});
  }
  field.append(select);
  const lookup = element("details", "orchestrator-agent-lookup");
  lookup.append(element("summary", "", "Open by ID"));
  lookup.open = uiState.agentLookupOpen === true;
  lookup.addEventListener("toggle", () => {
    if (lookup.isConnected) uiState.agentLookupOpen = lookup.open;
  });
  const form = element("form", "creator-actions");
  const id = element("input", "creator-input");
  id.value = uiState.agentLookupDraft || ""; id.maxLength = 256;
  id.placeholder = "Agent ID"; id.setAttribute("aria-label", "Agent ID");
  id.dataset.focusKey = "orchestrator.lookup";
  id.addEventListener("input", () => { uiState.agentLookupDraft = id.value; });
  const open = element("button", "button secondary", "Open agent"); open.type = "submit";
  const feedback = element("p", "inline-notice"); feedback.setAttribute("role", "status");
  let pending = false;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (pending) return;
    const capsuleId = id.value.trim();
    if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/.test(capsuleId)) {
      feedback.textContent = "Enter a valid agent ID."; id.focus(); return;
    }
    pending = true; open.disabled = id.disabled = true;
    feedback.textContent = "Opening agent...";
    try {
      const resolved = await orchestratorClient.resolveCapsule(capsuleId);
      if (runtime.disposed || !bar.isConnected) return;
      uiState.selectedCapsuleId = resolved.capsuleId;
      uiState.selectedCapsuleIdentity = { capsule_id: resolved.capsuleId,
        capsule_kind: resolved.capsuleKind, name: resolved.name, status: resolved.status };
      rerenderCurrentWorkspace({ focusKey: "orchestrator.selector" });
    } catch (error) {
      if (!runtime.disposed && bar.isConnected) feedback.textContent = error.message || "Agent could not be opened.";
    } finally { pending = false; open.disabled = id.disabled = false; }
  });
  form.append(id, open); lookup.append(form, feedback);
  lookup.hidden = uiState.route?.workspaceId !== "chat" || uiState.route?.tabId !== "manage";
  select.title = "Choose an agent. To open an unlisted agent by ID, use Chat > Manage.";
  choices.append(field, lookup);
  if (uiState.route?.workspaceId === "chat") {
    const add = element("button", "button secondary", "New agent"); add.type = "button";
    add.addEventListener("click", () => {
      newAgentDialog ||= createNewAgentDialog({invoke: (path, options) => applicationClient.invoke(path, options),
        client: governanceClient, makeIdentity: browserCommandId, reportError: reportBrowserError,
        onCreated: identity => { uiState.selectedCapsuleId = identity.capsule_id; uiState.selectedCapsuleIdentity = identity; navigate("chat", "conversation"); rerenderCurrentWorkspace(); }});
      const parentId = uiState.masterCapsuleId || uiState.selectedCapsuleId;
      newAgentDialog.open(parentId, capsuleLabel(capsules.find(c => c.capsule_id === parentId) || {capsule_id: parentId}));
    });
    choices.append(add);
  }
  bar.append(copy, choices);
  return bar;
}

function conversationPhaseLabel(phase, error = null) {
  if (phase === "failed" && error?.code === "orchestrators.chat.routing_policy_rejected") {
    return "Update model routing";
  }

  if (phase === "failed" && error?.code === "orchestrators.chat.system_policy_rejected") {
    return "Session policy blocked";
  }
  const labels = {
    cold: "Not loaded",
    loading: "Loading",
    ready: "Ready",
    working: "Working",
    stopping: "Stopping",
    checking_activity: "Checking activity",
    activity_unavailable: "Activity unavailable",
    streaming: "Responding",
    cancelling: "Stopping",
    reconciling: "Checking reply…",
    waiting_approval: "Waiting for approval",
    unresolved: "Result unconfirmed",
    failed: "Unavailable"
  };
  return labels[phase] || humanizeToken(phase);
}

function conversationPhaseTone(phase) {
  if (phase === "ready") return "ready";
  if (["waiting_approval", "unresolved", "cancelling", "stopping", "activity_unavailable"].includes(phase)) {
    return "warning";
  }
  if (phase === "failed") return "danger";
  return "info";
}

function conversationMessage(role, content, metadata, streaming = false, artifactNavigation = null, modelId = null) {
  const message = element("section", `conversation-message ${role}`);
  message.setAttribute("aria-label", role === "user" ? "You" : "Agent Rocko");
  const avatar = element("span", "conversation-avatar");
  decorateAvatar(avatar, role);
  avatar.setAttribute("aria-hidden", "true");
  const body = element("div", "conversation-message-body");
  // Fold only the exact producer-written connection intake block into a closed
  // note; any other user text, including look-alike markers, renders unchanged.
  let visibleText = content;
  let intakeNote = null;
  if (role === "user" && typeof content === "string") {
    const intakePrefix = "\n\n[Connection intake: keys saved in the encrypted vault before model dispatch. " +
      "Use these credential references, never ask for the key again: ";
    const intakeTerminator = ". Check the connection with endpoints.check before saving it or claiming readiness. " +
      "Use its verified model; on failure follow its diagnosis and official docs instead of guessing. " +
      "Save only the connections requested and preserve the current main model unless asked. " +
      "Account balance is unknown until verified.]";
    const unavailablePrefix = "\nUnavailable providers (not imported): ";
    const isJsonArray = text => {
      if (text.includes("\n") || text.includes("\r") || !text.startsWith("[") || !text.endsWith("]")) return false;
      try {
        return Array.isArray(JSON.parse(text));
      } catch {
        return false;
      }
    };
    const idx = content.lastIndexOf(intakePrefix);
    if (idx >= 0) {
      const intakeText = content.slice(idx + 2);
      const intakeHead = intakePrefix.slice(2);
      const newline = intakeText.indexOf("\n");
      const mainLine = newline >= 0 ? intakeText.slice(0, newline) : intakeText;
      const remainder = newline >= 0 ? intakeText.slice(newline) : "";
      const mainValid = !mainLine.includes("\r") && mainLine.startsWith(intakeHead) &&
        mainLine.endsWith(intakeTerminator) &&
        mainLine.length >= intakeHead.length + intakeTerminator.length &&
        isJsonArray(mainLine.slice(intakeHead.length, mainLine.length - intakeTerminator.length));
      const remainderValid = remainder === "" ||
        (remainder.startsWith(unavailablePrefix) && isJsonArray(remainder.slice(unavailablePrefix.length)));
      if (mainValid && remainderValid) {
        const before = content.slice(0, idx);
        visibleText = before.trim() ? before : "Connection keys saved in the encrypted vault.";
        intakeNote = element("details", "conversation-intake-note");
        intakeNote.append(
          element("summary", "", "Connection intake details (saved in encrypted vault)"),
          element("pre", "history-message", intakeText));
      }
    }
  }
  const messageContent = element("div", "conversation-message-content", visibleText);
  if (role === "assistant" && !streaming) renderChatMarkdown(messageContent, content);
  const meta = element("small", "conversation-message-meta", metadata);
  if (modelId) meta.title = modelId;
  if (intakeNote) body.append(messageContent, intakeNote, meta);
  else body.append(messageContent, meta);
  if (role === "assistant" && !streaming && (!artifactNavigation || artifactNavigation.open)) {
    const actions = renderChatArtifactActions(element, content,
      artifactNavigation?.open ?? (artifactId => navigate("media", "player", {artifactId})),
      artifactNavigation?.destination ?? "Media");
    if (actions) body.append(actions);
  }
  message.append(avatar, body);
  return message;
}

function conversationTurn(turn, remoteRequest = null, onViewWorkflow = null, onDraftFromTurn = null,
  onStartFollowUp = null, onChangeModel = null, onReviewApproval = null) {
  // Workflow output hashes belong to the harness store, not the Media library.
  // Use the host-recorded workflow identity; never infer a route from model text.
  const artifactNavigation = turn.notification?.workflowId && !turn.notification.productionId
    ? {destination: "Workflow", open: onViewWorkflow ? () => onViewWorkflow(turn.notification.workflowId) : null}
    : null;
  const item = element("article", "conversation-turn");
  const savedAcceptedWorkflow = turn.status === "failed" && turn.assistant === null &&
    turn.notification?.status === "accepted" && turn.notification.workflowId &&
    !turn.notification.productionId;
  item.dataset.requestId = turn.requestId;
  if (turn.notification) {
    const notice = element("details", "conversation-team-result");
    const wakeSummary = turn.notification.wakeId
      ? `Mailbox wake: ${turn.notification.messageCount} ${turn.notification.messageCount === 1 ? "message" : "messages"}`
      : null;
    const title = turn.notification.modelBackupId
      ? element("summary", "", turn.notification.line)
      : wakeSummary
        ? element("summary", "", wakeSummary)
        : element("summary", "", `${turn.notification.applicationUpdateId ? "Application update" : turn.notification.productionId ? "Production checkpoint" : "Team result"}: ${humanizeToken(turn.notification.status)}`);
    notice.append(title, element("p", "", turn.notification.wakeId ?? turn.notification.modelBackupId ?? turn.notification.applicationUpdateId ?? turn.notification.productionId ?? turn.notification.workflowId),
      element("pre", "conversation-message-content", turn.notification.content));
    if (turn.notification.applicationUpdateId && turn.notification.status === "completed") {
      const reload = element("button", "button secondary", "Reload updated interface");
      reload.type = "button";
      reload.addEventListener("click", () => globalThis.location.reload());
      notice.append(reload);
    }
    // Untrusted mailbox wake payloads are rendered strictly as text; never infer navigation actions from them.
    const artifactActions = (!turn.notification.wakeId && (!artifactNavigation || artifactNavigation.open))
      ? renderChatArtifactActions(element, turn.notification.content,
        artifactNavigation?.open ?? (artifactId => navigate("media", "player", {artifactId})),
        artifactNavigation?.destination ?? "Media") : null;
    if (artifactActions) notice.append(artifactActions);
    if (onViewWorkflow && turn.notification.workflowId) {
      const view = element("button", "button secondary", "View workflow");
      view.type = "button";
      view.addEventListener("click", () => onViewWorkflow(turn.notification.workflowId));
      notice.append(view);
    }
    item.append(notice);
    // Source323a (Part B): AR's own lines about stopped jobs, from this workflow's notice alone, shown open under the
    // folded result and above Rocko's answer. Rocko's answer is not changed.
    const stopLines = turn.notification.stopLines ?? [];
    if (stopLines.length) {
      const said = element("section", "conversation-team-result");
      said.dataset.jobStops = turn.notification.workflowId;
      said.append(element("strong", "", "From AR's own record of this workflow"),
        ...stopLines.map((line) => element("p", "", line)));
      item.append(said);
    }
  } else {
    if (turn.user) item.append(conversationMessage("user", turn.user.content,
      `You \u00b7 ${formatNanosecondTime(turn.submittedAtNs)}`));
    else item.append(element("p", "execution-history-note", "The original message is not in this loaded history."));
    for (const notice of turn.primaryChanges ?? []) item.append(element("p", "inline-notice", notice));
    if (turn.user?.memoryContext && (turn.user.memoryContext.records.length || turn.user.memoryContext.history?.length || turn.user.memoryContext.unavailable?.length || turn.user.memoryContext.omitted)) {
      const memory = turn.user.memoryContext;
      const history = memory.history ?? [];
      const disclosure = element("details", "conversation-team-result conversation-memory-context");
      disclosure.append(element("summary", "", `${memory.records.length ? `Memory · ${memory.records.length} ${memory.records.length === 1 ? "note" : "notes"} recalled` : "Earlier context"}${history.length ? ` · ${history.length} earlier ${history.length === 1 ? "message" : "messages"}` : ""}${memory.unavailable?.length ? ` · ${memory.unavailable.length} unavailable` : ""}`),
        element("p", "execution-history-note", "Saved context captured for this turn. It grants no new permissions."));
      for (const note of memory.records) {
        disclosure.append(element("strong", "", `${note.title} · Revision ${note.revision}`),
          element("p", "execution-history-note", `${note.memoryId}${note.truncated ? " · Excerpt" : ""}`),
          element("pre", "history-message", note.excerpt));
        if (note.inheritedFrom) disclosure.append(element("p", "execution-history-note",
          `From ${note.inheritedFrom.capsuleId} · ${note.inheritedFrom.memoryId} · Revision ${note.inheritedFrom.revision}`));
      }
      for (const prior of history) disclosure.append(
        element("strong", "", `Earlier message · Sequence ${prior.sequence}`),
        element("p", "execution-history-note", `${prior.streamId}${prior.truncated ? " · Excerpt" : ""}`),
        element("pre", "history-message", prior.excerpt));
      const memoryReasons = { access_denied: "Read access unavailable", not_found: "Source not found", inactive: "Source inactive or expired", not_a_direct_block: "Source must be a direct block" };
      for (const missing of memory.unavailable ?? []) disclosure.append(element("p", "inline-notice", `${missing.memoryId}: ${memoryReasons[missing.reason]}`));
      if (memory.omitted) disclosure.append(element("p", "execution-history-note", "Some matching notes were left out to stay within the context limit."));
      item.append(disclosure);
    }
  }
  if (turn.assistant !== null) {
    const resultParts = ["Agent Rocko", ...replyModelParts(turn.result)];
    if (turn.result?.finishReason && !["stop", "end_turn", "completed"].includes(turn.result.finishReason.toLowerCase())) resultParts.push(humanizeToken(turn.result.finishReason));
    item.append(conversationMessage(
      "assistant",
      turn.assistant.content,
      resultParts.join(" · "),
      false,
      artifactNavigation,
      turn.result?.observedModel
    ));
    const consensusNode = typeof createConsensusReceiptNode === "function"
      ? createConsensusReceiptNode(turn.result?.consensusReceipt, element)
      : null;
    if (consensusNode !== null) item.append(consensusNode);
    if (turn.toolFallback) item.append(element("p", "execution-history-note", turn.toolFallback));
  }
  if (turn.status !== "completed") {
    let tone = "info";
    let reviewCard = false;
    let title = humanizeToken(turn.status);
    let detail = "This canonical turn has no completed assistant message.";
    if (
      remoteRequest?.request_id === turn.requestId &&
      ["working", "stopping"].includes(remoteRequest.status) &&
      ["accepted", "unresolved"].includes(turn.status)
    ) {
      tone = remoteRequest.status === "stopping" || remoteRequest.card === "held" ? "warning" : "info";
      title = remoteRequest.status === "stopping" ? "Stopping"
        : remoteRequest.card === "held" ? "Approval needed" : "Working";
      reviewCard = remoteRequest.card === "held";
      detail = remoteRequest.card === "held"
        ? "Review the request to continue, or Stop to cancel this turn."
        : "Waiting for this request's saved result.";
    } else if (turn.status === "waiting_approval") {
      tone = "warning";
      reviewCard = true;  // Wave 14 (P2-3): a paused card is reviewed from its turn too.
      title = "Waiting for exact approval";
      detail = `Waiting for your approval of ${approvalSubject(turn.pause)}. ${humanizeToken(turn.pause.reason)} · pause ${turn.pause.pauseId}`;
    } else if (turn.status === "unresolved") {
      tone = "warning";
      title = "Durable outcome unresolved";
      detail = "Refresh the retained transcript before deciding what to do next. This prompt will not be replayed automatically.";
    } else if (turn.status === "accepted") {
      tone = "warning";
      title = turn.notification ? "Team result queued" : "Accepted without terminal evidence";
      detail = turn.notification
        ? "The result is saved and waiting for the orchestrator to continue."
        : "The saved conversation confirms the request started. Its final result is not known yet.";
    } else if (turn.status === "failed") {
      tone = "danger";
      title = requestFailureTitle(turn.failure.errorCode, turn.failure.statusCode);
      detail = turn.failure.chatWindowMessage || turn.failure.outputLimitMessage || requestFailureExplanation(turn.failure.errorCode, turn.failure.statusCode) ||
        "This turn stopped before completion. Review saved activity for completed work and failure details before retrying.";
      if (savedAcceptedWorkflow && !turn.failure.chatWindowMessage && !turn.failure.outputLimitMessage) detail =
        "The team's accepted result is saved. Rocko could not finish reporting it here. You can view the saved result without running the work again.";
      if (turn.failure.expiredApproval) {
        title = "Approval expired";
        detail = expiredApprovalLine(turn.failure.expiredApproval);
      }
    } else if (turn.status === "cancelled") {
      title = "Turn cancelled";
      detail = "This request is recorded as cancelled in the saved conversation.";
    }
    const truth = element("div", `conversation-turn-state ${tone}`);
    truth.append(
      element("strong", "", title),
      element("span", "", detail),
      element("code", "", turn.requestId)
    );
    if (reviewCard && onReviewApproval) {
      const reviewInline = element("button", "button primary", "Review request");
      reviewInline.type = "button";
      reviewInline.dataset.focusKey = "conversation.approval.review-inline";
      reviewInline.addEventListener("click", () => onReviewApproval());
      truth.append(reviewInline);
    }
    if (onDraftFromTurn && !turn.notification && typeof turn.user?.content === "string" && ["failed", "cancelled"].includes(turn.status)) {
      const draft = element("button", "button secondary", "Copy message to draft");
      draft.type = "button";
      draft.addEventListener("click", () => onDraftFromTurn(turn.requestId, turn.user.content));
      truth.append(draft, element("p", "execution-history-note",
        "Review earlier actions before sending again: some may have completed or have an unknown outcome. This copies text only; it does not send or reuse an approval. Sending uses your current execution settings."));
    }
    if (onChangeModel && turn.status === "failed" && (
      turn.failure?.errorCode === "provider_rate_limited" ||
      (turn.failure?.errorCode === "upstream_status" && turn.failure?.statusCode === 429)
    )) {
      const switchModel = element("button", "button", "Change model");
      switchModel.type = "button";
      switchModel.addEventListener("click", () => onChangeModel());
      truth.append(switchModel);
    }
    if (onDraftFromTurn && turn.status === "failed" && turn.failure.errorCode === "task_timeout") {
      const carryOn = element("button", "button", "Carry on");
      carryOn.type = "button";
      carryOn.addEventListener("click", () => onDraftFromTurn(turn.requestId, "Carry on from your saved work."));
      truth.append(carryOn);
    }
    if (savedAcceptedWorkflow && onViewWorkflow) {
      const view = element("button", "button secondary", "View saved result");
      view.type = "button";
      view.addEventListener("click", () => onViewWorkflow(turn.notification.workflowId));
      truth.append(view);
    }
    item.append(truth);
    if (turn.savedWork) {
      const saved = element("details", "conversation-team-result");
      const timedOut = turn.status === "failed" && turn.failure.errorCode === "task_timeout";
      const lines = timedOut ? savedWorkLines(turn.savedWork.content) : [];
      saved.open = timedOut;
      saved.append(element("summary", "", "Saved work from this turn"),
        element("p", "execution-history-note", "Verified completed actions may be listed below. Other actions may have partial or unknown outcomes; check their status before retrying."));
      if (lines.length) {
        const list = element("ul");
        list.append(...lines.map((line) => element("li", "", line)));
        saved.append(list);
      } else saved.append(element("pre", "conversation-message-content", turn.savedWork.content));
      item.append(saved);
    }
  }
  for (const followUp of turn.followUps ?? []) {
    // Source309b: follow-up work Rocko suggested while "start follow-up work by itself" is off. One press starts it.
    const card = element("section", "conversation-team-result");
    card.dataset.followUpSuggestion = followUp.suggestionId;
    card.append(element("strong", "", `Follow-up: ${followUp.reason}`),
      element("p", "execution-history-note", followUp.summary));
    if (followUp.state === "started") card.append(element("p", "execution-history-note", "Started"));
    else if (followUp.state === "expired") {
      card.append(element("p", "execution-history-note", "Expired: the request it belongs to has ended."));
    } else {
      if (followUp.detail) card.append(element("p", "execution-history-note", `Can't start: ${followUp.detail}`));
      if (onStartFollowUp) {
        const mode = followUp.mode === "full_auto" ? "Full auto" : "Guided";
        const start = element("button", "button secondary",
          followUp.state === "pressed" ? "Starting…" : `Start it (${mode})`);
        start.type = "button";
        start.addEventListener("click", () => { start.disabled = true; onStartFollowUp(followUp.suggestionId); });
        card.append(start);
      }
    }
    item.append(card);
  }
  for (const notice of turn.runtimeResults ?? []) {
    if (notice.value.kind === "cli.sign_in") {
      item.append(renderChatCliAuthCard({ element, notice, applicationClient, navigate, documentRef: document }));
      continue;
    }
    const card = element("section", "conversation-team-result");
    if (notice.value.kind === "workflow.delivery" && notice.value.state === "undecided") {
      // Source302: the review's suggestions the lead left undecided, so none is hidden.
      card.dataset.workflowSuggestionsUndecided = notice.value.job_id;
      card.append(element("strong", "", "Suggestions not decided"),
        element("p", "execution-history-note", `${notice.value.job_id} | ${notice.value.reason}`));
      item.append(card);
      continue;
    }
    if (notice.value.kind === "workflow.delivery" && notice.value.state === "decided") {
      // Source312a: every reviewer recommendation of the job with its decision and reason, one per line.
      card.dataset.workflowRecommendations = notice.value.job_id;
      const list = element("ul", "execution-history-note");
      for (const line of notice.value.reason.split("\n")) list.append(element("li", "", line));
      card.append(element("strong", "", `Reviewers' recommendations | ${notice.value.job_id}`), list);
      item.append(card);
      continue;
    }
    if (notice.value.kind === "workflow.delivery") {
      // Source295: the workflow finished, but its result couldn't be posted to this chat.
      card.dataset.workflowDeliveryFailed = notice.value.job_id;
      card.append(element("strong", "", "This result couldn't be delivered"),
        element("p", "execution-history-note", `${notice.value.job_id} | ${notice.value.reason}`),
        element("p", "execution-history-note", "The workflow's saved outputs are kept. Open the workflow to see them."));
      item.append(card);
      continue;
    }
    card.dataset.runtimeCompletion = notice.value.job_id;
    card.append(element("strong", "", notice.value.state === "completed" ? "Background runtime request finished" : "Background runtime request needs attention"),
      element("p", "execution-history-note", `${notice.value.job_id} | ${humanizeToken(notice.value.state)}`),
      element("p", "execution-history-note", notice.value.cleanup_required
        ? "Installation recovery needs inspection before retrying."
        : "Open Runtime updates for the saved result. This notice grants no additional permissions."));
    const view = element("button", "button secondary", "View runtime updates");
    view.type = "button"; view.addEventListener("click", () => navigate("settings", "system"));
    card.append(view); item.append(card);
  }
  for (const notice of turn.mediaResults ?? []) {
    const card = element("section", "conversation-team-result");
    const nativeComfy = notice.value.kind === "comfy.workflow";
    if (nativeComfy) card.dataset.comfyCompletion = notice.value.operation_id;
    else card.dataset.renderCompletion = notice.value.operation_id;
    card.append(element("strong", "", nativeComfy
      ? (notice.value.state === "completed" ? "Creative job finished" : "Creative job needs attention")
      : (notice.value.state === "completed" ? "Finished video" : "Render needs attention")),
      element("p", "execution-history-note", nativeComfy
        ? `${notice.value.operation_id} | ${notice.value.output_count} saved outputs | ${humanizeToken(notice.value.state)}`
        : `${notice.value.operation_id} | Project revision ${notice.value.project_revision} | ${humanizeToken(notice.value.state)}`),
      element("p", "execution-history-note", nativeComfy
        ? "Saved by the creative service. This notice does not certify creative quality."
        : "Saved by the render service. This notice does not certify creative quality."));
    const actions = renderChatArtifactActions(element, notice.value.output_artifact_id ?? "",
      artifactId => navigate("media", "player", {artifactId}));
    if (actions) card.append(actions);
    item.append(card);
  }
  return item;
}

function sameConversationTurns(left, right) {
  return left !== null &&
    left.length === right.length &&
    left.every((turn, index) => turn === right[index]);
}

function conversationInspector(title, className) {
  const dialog = element("dialog", `conversation-inspector ${className}`);
  dialog.setAttribute("aria-label", title);
  const header = element("header", "inspector-header");
  const close = element("button", "button secondary", "Close");
  close.type = "button";
  close.autofocus = true;
  close.setAttribute("aria-label", `Close ${title.toLowerCase()}`);
  close.addEventListener("click", () => dialog.close());
  header.append(element("h2", "", title), close);
  const body = element("div", "inspector-body");
  const error = element("p", "inline-error");
  error.hidden = true;
  error.setAttribute("role", "alert");
  dialog.append(header, body, error);
  return {
    dialog, body, error,
    open: () => { if (!dialog.open) dialog.showModal(); },
    close: () => { if (dialog.open) dialog.close(); }
  };
}

function conversationTeamLabel(snapshot) {
  const work = snapshot.delegatedWork;
  if (!work) return "";
  if (work.state !== "available") return work.workflows?.length || snapshot.remoteRequests?.length ? "Could not check helpers; use Refresh to try again" : "";
  if (!work.workflows.length) return "";
  const labels = { queued: "Queued", working: "Team working", returning: "Returning results", finishing: "Finishing", cleanup_required: "Cleanup needed" };
  const states = [...new Set(work.workflows.map(row => row.state))];
  return states.map(state => labels[state]).join(" · ");
}

function conversationActivity(isMounted, onApprovalNeeded = null) {
  const panel = element("section", "conversation-activity");
  panel.hidden = true;
  const summary = element("button", "activity-summary");
  summary.type = "button";
  summary.setAttribute("aria-haspopup", "dialog");
  const inspector = conversationInspector("Turn activity", "activity-inspector");
  const savedActivity = createSavedActivityPanel(applicationClient);
  summary.addEventListener("click", () => {
    // A held approval opens its review, not the activity log.
    if (panel.dataset.status === "waiting_approval" && onApprovalNeeded?.() === true) return;
    inspector.open();
    savedActivity.setVisible(true, current?.saved === true);
  });
  inspector.dialog.addEventListener("close", () => savedActivity.setVisible(false));
  const dot = element("span", "activity-indicator");
  dot.setAttribute("aria-hidden", "true");
  const label = element("span", "activity-current", "Ready");
  label.setAttribute("role", "status");
  label.setAttribute("aria-live", "polite");
  const timing = element("span", "activity-timing");
  const hint = element("span", "activity-expand-hint", "Details");
  summary.append(dot, label, timing, hint);
  const body = inspector.body;
  body.classList.add("activity-body");
  const controls = element("div", "activity-controls");
  const history = element("select", "activity-history");
  history.setAttribute("aria-label", "Turn activity history");
  const issues = element("button", "button secondary", "Issues only");
  issues.type = "button";
  issues.setAttribute("aria-pressed", "false");
  const evidence = element("button", "button secondary", "Saved evidence");
  evidence.type = "button";
  evidence.addEventListener("click", () => navigate("chat", "evidence"));
  const debugContext = () => ({ ...savedActivity.debugContext(), requestId: current?.requestId,
    capsuleId: latest?.capsule?.capsuleId, sessionId: latest?.capsule?.sessionId,
    status: current?.status, steps: current?.saved ? savedActivity.debugContext().steps : current?.entries ?? [],
    omittedCount: current?.omittedCount ?? 0 });
  controls.append(history, issues, evidence,
    debugReportButton(applicationClient, debugContext),
    debugReportButton(applicationClient, debugContext, { download: true }));
  const list = element("ol", "activity-list");
  list.setAttribute("aria-label", "Model and tool activity");
  const note = element("p", "activity-note", "Recent activity stays here while this conversation is open. Tool details include arguments and result references; sensitive fields are redacted.");
  body.append(controls, list, note, savedActivity.element);
  panel.append(summary, inspector.dialog);
  let latest = null;
  let selectedId = null;
  let followLatest = true;
  let signature = "";
  let onlyIssues = false;
  let timer = null;
  let current = null;
  let activeRequestId = null;
  const rows = new Map();
  const toolCounter = createSavedToolCounter(applicationClient, () => updateTime());  // Source314a
  const statusLabel = (status) => ({
    running: "Running", completed: "Done", failed: "Failed", waiting: "Needs approval",
    waiting_approval: "Needs approval", cancelled: "Stopped", unconfirmed: "Unconfirmed",
    unresolved: "Unconfirmed", accepted: "Accepted"
  }[status] || humanizeToken(status));
  const duration = (ms) => ms < 1000 ? `${Math.round(ms)} ms`
    : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s`
      : `${Math.floor(ms / 60_000)}m ${Math.floor(ms / 1000) % 60}s`;
  const toolWord = (count) => `${count} tool${count === 1 ? "" : "s"}`;
  const ENDED_TURN_STATES = ["completed", "failed", "cancelled"];
  const updateTime = () => {
    if (!current || document.hidden || !isMounted()) return;
    // Source314a: a turn this page did not run itself (it carries `saved`) has no live entries. Its tool count
    // comes from its saved records, and is left out until they were read: never a "0 tools" that isn't known.
    // Ended means a final status. A turn only accepted, waiting or unconfirmed may still run and make tool calls, so
    // it keeps being read; "not running right now" is not ended.
    const counted = Object.hasOwn(current, "saved") && latest?.capsule
      ? toolCounter.count(latest.capsule, current.requestId, ENDED_TURN_STATES.includes(current.status)) : null;
    if (current.saved) {
      const parts = ["Saved turn"];
      const endedAtMs = current.endedAtMs ?? counted?.lastAtMs ?? null;
      if (endedAtMs !== null && endedAtMs > current.startedAtMs) parts.push(duration(endedAtMs - current.startedAtMs));
      if (counted) parts.push(toolWord(counted.tools));
      timing.textContent = parts.join(" · ");
      return;
    }
    const tools = current.entries.filter((entry) => entry.kind === "tool");
    const errors = current.entries.filter((entry) => ["failed", "unconfirmed"].includes(entry.status));
    const parts = [duration(Math.max(0, (current.finishedAtMs ?? Date.now()) - current.startedAtMs))];
    if (!Object.hasOwn(current, "saved")) parts.push(toolWord(tools.length));
    else if (counted) parts.push(toolWord(counted.tools));
    if (errors.length) parts.push(`${errors.length} issue${errors.length === 1 ? "" : "s"}`);
    const lastUpdate = current.current?.observedAtMs;
    if (current.status === "running" && lastUpdate && Date.now() - lastUpdate > 15_000) {
      parts.push(`Last activity ${duration(Date.now() - lastUpdate)} ago`);
    }
    timing.textContent = parts.join(" · ");
  };
  const render = (snapshot) => {
    latest = snapshot;
    const turns = activityHistory(snapshot);
    panel.hidden = turns.length === 0;
    if (!turns.length) return;
    const newActiveId = snapshot.activeTurn?.requestId ?? null;
    if (followLatest || (newActiveId && newActiveId !== activeRequestId) || !turns.some((turn) => turn.requestId === selectedId)) {
      selectedId = turns.at(-1).requestId;
      followLatest = true;
    }
    activeRequestId = newActiveId;
    current = turns.find((turn) => turn.requestId === selectedId) || turns.at(-1);
    savedActivity.select(snapshot.capsule, current.requestId);
    savedActivity.setVisible(inspector.dialog.open && !document.hidden, current.saved === true);
    const held = snapshot.heldCard != null && snapshot.heldCard === current.requestId;
    const live = current.status === "running";
    panel.dataset.status = held ? "waiting_approval" : live ? "running" : current.status;
    const currentLabel = held ? "Approval needed"
      : live ? current.current?.label || "Working"
      : current.status === "completed" ? "Turn complete"
        : current.status === "waiting_approval" ? "Approval needed"
          : current.status === "failed" ? "Request failed"
            : current.status === "cancelled" ? "Request stopped" : "Result unconfirmed";
    if (label.textContent !== currentLabel) label.textContent = currentLabel;
    hint.textContent = panel.dataset.status === "waiting_approval" && onApprovalNeeded ? "Review request" : "Details";
    updateTime();
    if (live && !document.hidden && timer === null) timer = window.setInterval(updateTime, 1000);
    if ((!live || document.hidden) && timer !== null) { window.clearInterval(timer); timer = null; }
    const nextSignature = `${current.requestId}:${current.revision}:${current.status}:${current.saved}:${onlyIssues}:${turns.length}`;
    if (signature === nextSignature) return;
    signature = nextSignature;
    history.replaceChildren(...turns.slice().reverse().map((turn, index) => {
      const option = element("option", "", `${index === 0 ? "Latest turn" : "Earlier turn"} · ${new Date(turn.startedAtMs).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`);
      option.value = turn.requestId;
      option.selected = turn.requestId === current.requestId;
      return option;
    }));
    history.hidden = turns.length < 2;
    const visibleIds = new Set();
    for (const entry of current.entries) {
      const key = `${current.requestId}/${entry.activity_id}`;
      visibleIds.add(key);
      let row = rows.get(key);
      if (!row) {
        const item = element("li", "activity-row");
        const details = element("details", "activity-detail");
        const heading = element("summary");
        const name = element("span", "activity-name");
        const state = element("span", "activity-state");
        const elapsed = element("span", "activity-duration");
        const content = element("pre", "activity-diagnostic");
        heading.append(name, state, elapsed);
        details.append(heading, content);
        item.append(details);
        row = { item, details, name, state, elapsed, content, entry: null };
        rows.set(key, row);
      }
      row.item.hidden = onlyIssues && !["failed", "unconfirmed", "waiting"].includes(entry.status);
      if (row.entry !== entry) {
        row.item.dataset.status = entry.status;
        row.name.textContent = entry.label;
        row.state.textContent = statusLabel(entry.status);
        row.elapsed.textContent = entry.elapsed_ms === null ? "" : duration(entry.elapsed_ms);
        row.content.textContent = entry.detail || "No additional details for this stage.";
        row.entry = entry;
      }
      // Moving existing nodes preserves expansion and keyboard focus.
      if (row.item.parentNode !== list) list.append(row.item);
    }
    for (const [key, row] of rows) {
      if (!visibleIds.has(key)) { row.item.remove(); rows.delete(key); }
    }
    note.textContent = current.saved ? "Open Saved records to inspect this turn after a restart."
      : current.omittedCount > 0
      ? `${current.omittedCount} earlier activity entries omitted from this view. Full receipts remain in Operations.`
      : onlyIssues && !current.entries.some((entry) => ["failed", "unconfirmed", "waiting"].includes(entry.status))
        ? "No issues reported in this turn."
        : "Recent activity stays here while this conversation is open. Expand a step for arguments and result references.";
  };
  history.addEventListener("change", () => {
    selectedId = history.value;
    followLatest = selectedId === activityHistory(latest).at(-1)?.requestId;
    render(latest);
  });
  issues.addEventListener("click", () => {
    onlyIssues = !onlyIssues;
    savedActivity.setIssuesOnly(onlyIssues);
    issues.setAttribute("aria-pressed", String(onlyIssues));
    render(latest);
  });
  const visibilityChanged = () => { if (latest) render(latest); };
  document.addEventListener("visibilitychange", visibilityChanged);
  return { panel, render, dispose: () => {
    savedActivity.dispose();
    toolCounter.dispose();
    inspector.close();
    if (timer !== null) window.clearInterval(timer);
    document.removeEventListener("visibilitychange", visibilityChanged);
  } };
}

function mountConversationHandle(handle, target, isMounted, canvasToggle) {
  const initialState = conversationClient.state(handle);
  const capsule = initialState.capsule;
  const shell = element("section", "conversation-panel");
  const header = element("header", "conversation-header");
  const heading = element("div", "conversation-heading");
  heading.append(
    element("span", "panel-kicker", "CONVERSATION"),
    element("h2", "", capsule.name),
    element(
      "p",
      "",
      "Messages and work stay with this agent."
    )
  );
  const actions = element("div", "conversation-actions");
  const phase = element("span", "status-chip info", "Loading");
  phase.setAttribute("role", "status");
  phase.setAttribute("aria-live", "polite");
  const refresh = element("button", "button secondary", "Refresh");
  refresh.type = "button";
  refresh.dataset.focusKey = "conversation.refresh";
  const stop = element("button", "button danger", "Stop response");
  stop.type = "button";
  stop.dataset.focusKey = "conversation.stop";
  let modelSwitch = null;
  const loadedModel = element("small", "conversation-loaded-model");
  loadedModel.hidden = true;
  const changeModel = element("button", "button secondary", "Change model");
  changeModel.type = "button";
  changeModel.dataset.focusKey = "conversation.change-model";
  changeModel.addEventListener("click", () => {
    if (!isMounted()) return;
    modelSwitch ||= createModelSwitchDialog({
      invoke: (path, options) => applicationClient.invoke(path, options),
      makeIdentity: browserCommandId, reportError: reportBrowserError, onSelected: () => readChatSelection()
    });
    modelSwitch.open(capsule.capsuleId, capsule.name);
  });
  const cancelQueued = element("button", "button secondary", "Cancel queued message");
  cancelQueued.type = "button";
  cancelQueued.hidden = true;
  const recoverHeld = element("button", "button secondary", "Recover held message");
  recoverHeld.type = "button";
  recoverHeld.hidden = true;
  let checkpointPending = false;
  let suspendedSlotId = null;
  let sendRec = null;
  let slotRec = null;
  const followUpNow = () => conversationClient.state(handle).followUp;
  const applyRecovery = (rec) => {
    if (!rec || rec.done || disposed) return;
    rec.done = true;
    if (!input.value.trim()) {
      input.value = rec.safe;
      conversationClient.setDraft(handle, rec.safe);
    }
    if (rec.optEdit) {
      saveBuildOptions();
    } else if (rec.build !== null && !allowBuild.checked) {
      allowBuild.checked = true;
      buildLimit.value = String(rec.build);
      saveBuildOptions();
    }
    updateComposer();
  };
  cancelQueued.addEventListener("click", () => {
    const id = cancelQueued.dataset.slotId;
    const f = followUpNow();
    if (!id || f?.slotId !== id) return;
    if (f.state === "held" && !checkpointPending && !suspended) {
      slotRec = null;
      conversationClient.followUpAction(handle, id, "discard");
      return;
    }
    if (f.state !== "queued") return;
    try {
      conversationClient.followUpAction(handle, id, "cancel");
    } catch (cause) {
      showError(cause?.code === "conversation.follow_up_state"
        ? "That message was already sent."
        : "The queued message could not be cancelled.");
    }
  });
  recoverHeld.addEventListener("click", () => {
    const f = followUpNow();
    if (f?.state !== "held" || checkpointPending || suspended) return;
    if (input.value.trim()) return showError("Copy or clear the current draft before recovering the held message.");
    const recovered = conversationClient.followUpAction(handle, f.slotId, "recover");
    if (recovered !== null && !input.value.trim()) input.value = recovered;
    updateComposer();
    input.focus();
  });
  const newChat = element("button", "button secondary", "New chat");
  newChat.type = "button";
  newChat.dataset.focusKey = "conversation.new-chat";
  newChat.addEventListener("click", async () => {
    if (!isMounted() || !window.confirm(`Start a new chat with ${capsule.name}? Earlier messages stay saved, but ${capsule.name} won't have them in mind.`)) return;
    checkpointPending = true;
    updateComposer();
    const f0 = followUpNow();
    const slotId = f0?.state === "queued" ? f0.slotId : null;
    if (slotId) conversationClient.followUpAction(handle, slotId, "hold");
    let settleAction = "resume";
    const token = browserCommandId("new-chat");
    newChat.disabled = true;
    newChat.textContent = "Starting new chat...";  // Source271: a long history can take a while on a cold disk.
    try {
      await startNewChat((path, options) => applicationClient.invoke(path, options), {
        action: "context_checkpoint", capsule_id: capsule.capsuleId, checkpoint_id: token, trigger: "manual",
        summary: "The user started a new chat. Earlier messages are saved but are not part of this conversation. Bring them up only if the user asks.",
        retain_recent: false, command_id: token
      });
      newChat.textContent = "New chat started";
      settleAction = "recover";
    } catch (error) {
      newChat.textContent = "New chat";
      if (error?.code === "ui.request_timeout") settleAction = "recover";
      reportBrowserError(error);
    } finally {
      newChat.disabled = false;
      checkpointPending = false;
      const f1 = followUpNow();
      if (!disposed && slotId && f1?.slotId === slotId && f1.state === "held") {
        conversationClient.followUpAction(handle, slotId, settleAction);
      }
      if (!disposed) updateComposer();
    }
  });
  actions.append(phase, refresh, stop, cancelQueued, recoverHeld, loadedModel, changeModel, newChat);
  if (canvasToggle) actions.append(canvasToggle);
  header.append(heading, actions);

  const truth = element("div", "conversation-current-truth");
  truth.setAttribute("role", "status");
  truth.setAttribute("aria-live", "polite");
  truth.hidden = true;
  const routingNotice = element("div", "inline-notice creator-actions");
  routingNotice.hidden = true;
  routingNotice.setAttribute("role", "status");
  const routingMessage = element("span", "");
  const reviewRouting = element("button", "button secondary", "Review routing");
  reviewRouting.type = "button";
  reviewRouting.hidden = true;
  reviewRouting.addEventListener("click", () => {
    if (isMounted()) navigate("chat", "manage");
  });
  routingNotice.append(routingMessage, reviewRouting);
  const truthCopy = element("span", "conversation-truth-copy");
  const workSelection = element("select", "conversation-work-selection");
  workSelection.setAttribute("aria-label", "Team workflow");
  const viewWork = element("button", "button secondary", "View work");
  viewWork.type = "button";
  viewWork.addEventListener("click", () => {
    const workflowId = workSelection.value;
    if (!isMounted() || !latest.delegatedWork?.workflows.some(row => row.workflow_id === workflowId)) return;
    uiState.workflowToView = { capsuleId: capsule.capsuleId, workflowId };
    navigate("chat", "process");
  });
  truth.append(truthCopy, workSelection, viewWork);

  const approvalPanel = element("section", "conversation-approval-panel");
  approvalPanel.hidden = true;
  approvalPanel.setAttribute("aria-label", "Exact tool approval review");
  const approvalInspector = conversationInspector("Review request", "approval-inspector");
  // Wave 14 (P1-2): the card's answer window is chat_approval_answer_minutes (blank: 15), read when a review opens.
  let approvalAnswerMinutes = null;
  const answerMinutes = () => approvalAnswerMinutes ?? 15;
  const approvalWindowCopy = () =>
    `Approval allows only this request. Unanswered, it is declined after ${answerMinutes()} minute${answerMinutes() === 1 ? "" : "s"}.`;
  const approvalCopy = element(
    "p",
    "conversation-approval-copy",
    approvalWindowCopy()
  );
  const approvalDetails = element("div", "conversation-approval-details");
  const reviewApproval = element("button", "button primary", "Review request");
  reviewApproval.type = "button";
  reviewApproval.dataset.focusKey = "conversation.approval.review";
  const approvalConfirmLabel = element("label", "conversation-approval-confirm");
  const approvalConfirm = element("input", "");
  approvalConfirm.type = "checkbox";
  approvalConfirm.dataset.focusKey = "conversation.approval.confirm";
  approvalConfirmLabel.append(
    approvalConfirm,
    element("span", "", "I approve the request shown.")
  );
  approvalConfirmLabel.hidden = true;
  const approve = element("button", "button primary", "Approve and continue");
  approve.type = "button";
  approve.dataset.focusKey = "conversation.approval.approve";
  approve.hidden = true;
  approve.disabled = true;
  // approve1 (A): Decline ends this exact call unapproved; nothing runs and the turn goes on, told so.
  const decline = element("button", "button secondary", "Decline");
  decline.type = "button";
  decline.dataset.focusKey = "conversation.approval.decline";
  decline.hidden = true;
  decline.disabled = true;
  const approvalActions = element("div", "conversation-approval-actions");
  approvalActions.append(approve, decline);
  approvalInspector.body.append(
    approvalCopy,
    approvalDetails
  );
  // The tick box and Approve/Decline stay below the scrolling body, always in view.
  const approvalFooter = element("div", "conversation-approval-footer");
  approvalFooter.append(approvalConfirmLabel, approvalActions);
  approvalInspector.dialog.append(approvalFooter);
  approvalPanel.append(element("strong", "", "Approval needed"), reviewApproval, approvalInspector.dialog);

  const transcriptToolbar = element("div", "conversation-transcript-toolbar");
  const count = element("span", "conversation-count", "0 retained messages");
  const older = element("button", "button secondary", "Load earlier");
  older.type = "button";
  older.dataset.focusKey = "conversation.load-older";
  // The count sits beside the agent's name; this row appears only for "Load earlier".
  heading.append(count);
  transcriptToolbar.append(older);

  const transcript = element("div", "conversation-transcript");
  transcript.setAttribute("role", "log");
  transcript.setAttribute("aria-label", `${capsule.name} retained conversation`);
  transcript.setAttribute("aria-live", "polite");
  // A reader scrolled up keeps their place; this shows that newer messages are below.
  const jumpLatest = element("button", "button secondary conversation-jump-latest", "Jump to latest");
  jumpLatest.type = "button";
  jumpLatest.hidden = true;
  jumpLatest.dataset.focusKey = "conversation.jump-latest";
  const syncJumpLatest = () => {
    jumpLatest.hidden = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 56;
  };
  transcript.addEventListener("scroll", syncJumpLatest);
  jumpLatest.addEventListener("click", () => {
    transcript.scrollTop = transcript.scrollHeight;
    syncJumpLatest();
  });
  transcript.setAttribute("aria-relevant", "additions text");
  transcript.tabIndex = 0;

  const composer = element("form", "conversation-composer");
  const composerLabel = element(
    "label",
    "conversation-composer-label",
    `Message ${capsule.name}`
  );
  composerLabel.htmlFor = "conversation-prompt";
  const input = element("textarea", "conversation-input");
  input.id = "conversation-prompt";
  input.name = "prompt";
  input.rows = 2;
  input.maxLength = CONVERSATION_CLIENT_LIMITS.maxPromptBytes;
  input.value = initialState.composerDraft || "";
  const setupNotice = element("section", "inline-notice");
  const addSetup = element("button", "button secondary", "Add setup request");
  addSetup.type = "button";
  const dismissSetup = element("button", "button secondary", "Dismiss setup request");
  dismissSetup.type = "button";
  setupNotice.append(element("p", "", "Your draft is preserved. Add the setup request when ready."), addSetup, dismissSetup);
  const applySetupDraft = (append = false) => {
    const draft = setupChatBridge.take(capsule.capsuleId, input.value, append);
    if (draft !== null) { input.value = draft; conversationClient.setDraft(handle, draft); }
    setupNotice.hidden = !setupChatBridge.peek(capsule.capsuleId);
  };
  addSetup.addEventListener("click", () => { applySetupDraft(true); updateComposer(); });
  dismissSetup.addEventListener("click", () => { setupChatBridge.dismiss(capsule.capsuleId); setupNotice.hidden = true; });
  applySetupDraft();
  input.placeholder = "What would you like to do?";
  input.autocomplete = "off";
  input.dataset.focusKey = "conversation.prompt";
  input.setAttribute("aria-describedby", "conversation-composer-help conversation-error");
  const composerFooter = element("div", "conversation-composer-footer");
  const help = element(
    "span",
    "conversation-help",
    "Enter to send · Shift+Enter for a new line"
  );
  help.id = "conversation-composer-help";
  const byteCount = element("span", "conversation-byte-count", "0 bytes");
  const send = element("button", "button primary", "Send");
  send.type = "submit";
  send.dataset.focusKey = "conversation.send";
  // A token pasted in Chat goes to AR's encrypted vault; only a receipt is sent.
  const pasteToken = element("button", "button secondary", "Paste token");
  pasteToken.type = "button";
  pasteToken.dataset.focusKey = "conversation.paste-token";
  const controlsPill = element("button", "button secondary conversation-controls-pill", "");
  controlsPill.type = "button";
  controlsPill.setAttribute("aria-expanded", "false");
  controlsPill.setAttribute("aria-controls", "conversation-controls-drawer");
  controlsPill.dataset.focusKey = "conversation.controls-pill";
  composerFooter.append(controlsPill, help, byteCount, pasteToken, send);
  const vaultStatus = element("p", "conversation-help chat-token-vault-status");
  vaultStatus.setAttribute("role", "status");
  vaultStatus.setAttribute("aria-live", "polite");
  vaultStatus.hidden = true;
  const tokenVault = createChatTokenVault({
    applicationClient, documentRef: document,
    getCurrentAgentId: () => capsule.capsuleId,
    getDraft: () => input.value,
    setDraft: (text) => { input.value = text; conversationClient.setDraft(handle, text); updateComposer(); },
    focusComposer: () => input.focus(),
    canSend: () => composerCanSend() && !starterPending,
    onStateChange: () => updateComposer(),
    onNotice: (message) => { vaultStatus.textContent = message; vaultStatus.hidden = !message; },
    onSendSanitized: (prompt, recoveryDraft, afterIntake, {reviewedSecretSha256} = {}) =>
      sendPrompt(prompt, false, false, {recoveryDraft, afterIntake, reviewedSecretSha256})
  });
  pasteToken.addEventListener("click", () => { vaultStatus.hidden = true; tokenVault.openManual(); });
  const buildOptions = element("div", "conversation-build-options conversation-isolated-build");
  const buildLabel = element("label", "conversation-help");
  const allowBuild = element("input");
  allowBuild.type = "checkbox";
  allowBuild.checked = initialState.isolatedBuildDraft !== null && initialState.isolatedBuildDraft !== undefined;
  allowBuild.dataset.focusKey = "conversation.isolated-build";
  buildLabel.append(allowBuild, document.createTextNode(" Allow code changes in a separate test workspace"));
  const buildLimit = element("select");
  buildLimit.setAttribute("aria-label", "Maximum code versions for this request");
  buildLimit.dataset.focusKey = "conversation.candidate-limit";
  for (let maximum = 0; maximum <= 8; maximum += 1) {
    const option = element("option", "", maximum === 0 ? "Review saved changes only" : `Up to ${maximum} code version${maximum === 1 ? "" : "s"}`);
    option.value = String(maximum);
    buildLimit.append(option);
  }
  buildLimit.value = String(initialState.isolatedBuildDraft ?? 3);
  buildLimit.hidden = !allowBuild.checked;
  const buildHelp = element("span", "conversation-help", "Allows code versions, tests and independent review for this message. Installation still needs separate approval.");
  buildHelp.hidden = !allowBuild.checked;
  const savedReview = element("details", "conversation-help");
  savedReview.append(element("summary", "", "Review saved work"));
  const reviewIds = element("textarea", "creator-input");
  reviewIds.rows = 2;
  reviewIds.maxLength = 2048;
  reviewIds.setAttribute("aria-label", "Saved candidate IDs to review");
  reviewIds.placeholder = "Candidate IDs from an earlier task, one per line (up to 8)";
  reviewIds.dataset.focusKey = "conversation.saved-review";
  reviewIds.value = initialState.reviewCandidateDraft ?? "";
  savedReview.open = Boolean(reviewIds.value);
  savedReview.hidden = !allowBuild.checked;
  savedReview.append(reviewIds, element("p", "conversation-help", "Allows independent review of these candidates. It does not allow rebuilding or installation."));
  reviewIds.addEventListener("input", () => conversationClient.setReviewCandidateDraft(handle, reviewIds.value));
  const qualifySaved = element("input");
  qualifySaved.type = "checkbox";
  qualifySaved.checked = initialState.qualifySavedCandidateDraft ?? false;
  qualifySaved.dataset.focusKey = "conversation.saved-qualification";
  const qualifySavedLabel = element("label", "conversation-help");
  qualifySavedLabel.append(qualifySaved, document.createTextNode(" Allow qualification of saved candidates"));
  qualifySaved.addEventListener("change", () => conversationClient.setQualifySavedCandidateDraft(handle, qualifySaved.checked));
  savedReview.append(qualifySavedLabel, element("p", "conversation-help", "Also runs fixed qualification and baseline checks for the IDs above. No rebuilding or installation."));
  const saveBuildOptions = () => {
    buildLimit.hidden = buildHelp.hidden = savedReview.hidden = !allowBuild.checked;
    conversationClient.setIsolatedBuildDraft(handle, allowBuild.checked ? Number(buildLimit.value) : null);
  };
  allowBuild.addEventListener("change", saveBuildOptions);
  buildLimit.addEventListener("change", saveBuildOptions);
  const markOptionEdit = () => {
    for (const rec of [sendRec, slotRec]) if (rec) rec.optEdit = true;
  };
  allowBuild.addEventListener("change", markOptionEdit);
  buildLimit.addEventListener("change", markOptionEdit);
  buildOptions.append(buildLabel, buildLimit, buildHelp, savedReview);
  const codeOptions = element("details", "conversation-code-options conversation-isolated-build");
  codeOptions.open = allowBuild.checked;
  codeOptions.append(element("summary", "", "Code changes and testing"), buildOptions);
  const executionOptions = element("div", "conversation-build-options conversation-execution-row");
  // perm-levels (the owner, 2026-11-24): the orchestrator's permission level, saved on the server. Until a level is
  // saved for it (or a level for new orchestrators), the browser's own mode applies as before and shows as Ask or Full auto.
  const executionLabel = element("label", "conversation-help", "Permission level ");
  const executionMode = element("select");
  executionMode.setAttribute("aria-label", "Permission level");
  executionMode.dataset.focusKey = "conversation.execution-mode";
  // The Ask option keeps the mode's value; executionMode.dataset.savedLevel holds the saved level (as its option value).
  for (const [value, label] of [["read_only", "Read only"], ["approval_guided", "Ask before actions"],
    ["ask_risky", "Ask only for risky actions"], ["full_auto", "Full auto"]]) {
    const option = element("option", "", label); option.value = value; executionMode.append(option);
  }
  executionMode.value = initialState.executionPolicyDraft?.mode ?? "approval_guided";
  executionLabel.append(executionMode);
  const automaticLimit = element("select");
  automaticLimit.setAttribute("aria-label", "Automatic action limit");
  automaticLimit.dataset.focusKey = "conversation.automatic-limit";
  for (const maximum of [1, 4, 8, 16, 32, 64, 128]) {
    const option = element("option", "", `${maximum} automatic actions`); option.value = String(maximum); automaticLimit.append(option);
  }
  automaticLimit.value = String(initialState.executionPolicyDraft?.max_effects ?? 32);
  automaticLimit.hidden = executionMode.value !== "full_auto";
  const researchLabel = element("label", "conversation-help");
  const allowResearch = element("input");
  allowResearch.type = "checkbox";
  allowResearch.setAttribute("aria-label", "Allow public web research for this message");
  allowResearch.dataset.focusKey = "conversation.public-research";
  allowResearch.checked = initialState.executionPolicyDraft?.allow_public_research === true;
  researchLabel.append(allowResearch, document.createTextNode(" Allow public web research for this message (queries and public page requests leave this device; shares the action limit)"));
  researchLabel.hidden = executionMode.value !== "full_auto";
  const previewLabel = element("label", "conversation-help", "Optional local preview origins ");
  const previewOrigins = element("input");
  previewOrigins.type = "text";
  previewOrigins.setAttribute("aria-label", "Local preview origins for this message");
  previewOrigins.placeholder = "http://127.0.0.1:8000";
  previewOrigins.value = (initialState.executionPolicyDraft?.browser_origins ?? []).join(", ");
  previewOrigins.dataset.focusKey = "conversation.preview-origins";
  previewLabel.append(previewOrigins, document.createTextNode(
    " Comma-separated; controls only these previews, with read-only network requests. Use game/app previews, never account or admin pages. Origins must already be configured."));
  previewLabel.hidden = automaticLimit.hidden;
  // With a saved level the limit always shows (it also bounds the orchestrators this one gives work to); research and
  // previews only on the automatic levels.
  const syncLevelControls = () => {
    automaticLimit.hidden = !executionMode.dataset.savedLevel && executionMode.value !== "full_auto";
    researchLabel.hidden = executionMode.value !== "full_auto" && executionMode.value !== "ask_risky";
    previewLabel.hidden = researchLabel.hidden;
  };
  syncLevelControls();
  const saveExecutionMode = () => {
    syncLevelControls();
    if (researchLabel.hidden) { allowResearch.checked = false; previewOrigins.value = ""; }
    try {
      previewOrigins.setCustomValidity("");
      const origins = previewOrigins.value.split(",").map(value => value.trim()).filter(Boolean);
      const saved = executionMode.dataset.savedLevel;
      if (saved) conversationClient.usePermissionLevel(handle, saved === "approval_guided" ? "ask" : saved,
        Number(automaticLimit.value), allowResearch.checked, origins);
      else conversationClient.setExecutionMode(handle, executionMode.value === "full_auto" ? "full_auto" : "approval_guided",
        Number(automaticLimit.value), allowResearch.checked, origins);
    } catch (failure) {
      previewOrigins.setCustomValidity(failure.message);
      previewOrigins.reportValidity();
      send.disabled = true;
    }
  };
  // Choosing a level saves it on the server for this orchestrator (a read, then a save at that revision).
  let permissionLevelEpoch = 0;
  let permissionLevelHydrated = false;
  let permissionLevelInFlightEpoch = 0;
  let permissionSavePending = false;
  const saveLevel = async () => {
    if (permissionSavePending) return;
    permissionLevelEpoch += 1;
    const chosen = executionMode.value;
    executionMode.disabled = true;
    permissionSavePending = true;
    if (typeof updateComposer === "function") updateComposer();
    try {
      await conversationClient.savePermissionLevel(handle, chosen === "approval_guided" ? "ask" : chosen);
      executionMode.dataset.savedLevel = chosen;
      permissionLevelHydrated = true;
    } catch (failure) {
      if (isMounted()) { error.textContent = `The permission level was not saved: ${failure.message}. Nothing changed.`; error.hidden = false; }
    } finally {
      if (!disposed) {
        executionMode.disabled = false;
        executionMode.value = executionMode.dataset.savedLevel || latest.executionPolicyDraft?.mode || "approval_guided";
        saveExecutionMode();
      }
      permissionSavePending = false;
      if (isMounted() && typeof updateComposer === "function") updateComposer();
    }
  };
  // Hydrate the saved level; discard a stale read if a newer save or read has started.
  const readPermissionLevel = () => {
    if (disposed || suspended || !isMounted() || executionMode.disabled || typeof conversationClient.readPermissionLevel !== "function") return;
    const epoch = ++permissionLevelEpoch;
    permissionLevelInFlightEpoch = epoch;
    Promise.resolve().then(() => conversationClient.readPermissionLevel(handle)).then((level) => {
      if (disposed || suspended || !isMounted() || executionMode.disabled || permissionLevelEpoch !== epoch) return;
      permissionLevelHydrated = true;
      if (level != null && level !== "") {
        executionMode.dataset.savedLevel = executionMode.value = level === "ask" ? "approval_guided" : level;
        saveExecutionMode();
        if (executionMode.value === "full_auto") executionGrants.checkUnlocked();
      } else if (executionMode.dataset.savedLevel) {
        delete executionMode.dataset.savedLevel;
        conversationClient.usePermissionLevel?.(handle, null);
        executionMode.value = latest.executionPolicyDraft?.mode || "approval_guided";
        saveExecutionMode();
      }
    }).catch(() => {}).finally(() => {
      if (permissionLevelInFlightEpoch === epoch) permissionLevelInFlightEpoch = 0;
    });
  };
  previewOrigins.addEventListener("change", saveExecutionMode);
  allowResearch.addEventListener("change", saveExecutionMode);
  executionMode.addEventListener("change", saveLevel);
  executionMode.addEventListener("change", () => { if (executionMode.value === "full_auto") executionGrants.checkUnlocked(); });
  automaticLimit.addEventListener("change", saveExecutionMode);
  // The reset and the "still ask" summary stay visible; the longer description is one click away.
  const modeHelp = element("details", "conversation-help");
  modeHelp.append(element("summary", "", "How modes work"), element("p", "conversation-help",
    "Read only: this orchestrator and its workers read and answer; nothing that changes something runs, including giving work to other agents, and nothing asks. Ask before actions: every action asks. Ask only for risky actions: Full auto's actions run, and every stop asks. Each orchestrator keeps its own level, higher or lower than the one that gives it work. "
    + "Full auto runs permitted creative actions, bounded work in projects created by Agent Rocko from this conversation, explicitly granted coding work and additive AI connection setup. It may save one private inactive skill proposal from this agent’s finished work, retaining up to 32 KiB of source output even if that work is later archived. Skill publication, activation and added permissions still require their separate reviews. Up to four small connection checks may use provider credit. Existing connections and primary AI choices still need approval to change. A producer checkpoint is not independent review."));
  executionOptions.append(executionLabel, automaticLimit);
  const executionNotice = element("span", "conversation-help", "Saved for this orchestrator once you choose it, and applies from its next action; Rocko can change it too when you ask. Full auto may change and install Agent Rocko itself when you ask it to. Other downloads and installs, paid media, destructive actions and stopping runtimes still ask. Connection checks may use credit.");
  executionNotice.id = "conversation-mode-scope";
  executionMode.setAttribute("aria-describedby", executionNotice.id);
  const error = element("p", "conversation-error");
  error.id = "conversation-error";
  error.setAttribute("role", "alert");
  error.hidden = true;
  const executionGrants = createExecutionGrantPanel({client:conversationClient, handle, isMounted});
  if (executionMode.value === "full_auto") executionGrants.checkUnlocked();  // Source218: the warning banner.
  const workspacePermissions = createWorkspaceTaskPermissions({client:conversationClient, handle, isMounted});
  const consensusOverrideSelect = element("select");
  consensusOverrideSelect.setAttribute("aria-label", "Multi-head consensus for this message");
  consensusOverrideSelect.dataset.focusKey = "conversation.consensus";
  const consensusOverrideChoices = typeof CONSENSUS_MESSAGE_OVERRIDES !== "undefined" ? CONSENSUS_MESSAGE_OVERRIDES : [];
  for (const choice of consensusOverrideChoices) {
    const opt = element("option", "", choice.label);
    opt.value = choice.id;
    consensusOverrideSelect.append(opt);
  }
  consensusOverrideSelect.value = "inherit";
  const consensusOverrideLabel = element("label", "conversation-help", "Multi-head consensus ");
  consensusOverrideLabel.append(consensusOverrideSelect);
  const requestOptions = element("details", "conversation-request-options");
  requestOptions.open = allowBuild.checked || initialState.workspaceTaskDraft?.enabled === true || allowResearch.checked || Boolean(previewOrigins.value);
  requestOptions.append(element("summary", "", "Message options"), researchLabel, previewLabel, consensusOverrideLabel, modeHelp, executionGrants.element, codeOptions, workspacePermissions.element);
  if (executionGrants.standingButton) {
    executionGrants.onOpenStanding?.(() => { requestOptions.open = true; });
    executionGrants.refreshStanding?.();
    executionOptions.append(executionGrants.standingButton);
  }
  executionOptions.append(requestOptions);
  // Focus-mode clickable status pill: collapses permissions & message options into 1 slim pill until clicked.
  const controlsDrawer = element("div", "conversation-controls-drawer");
  controlsDrawer.id = "conversation-controls-drawer";
  controlsDrawer.append(executionOptions, executionNotice);
  let controlsExpanded = false;
  const syncControlsPill = () => {
    const selectedLabel = executionMode.selectedOptions?.[0]?.textContent
      || Array.from(executionMode.options || []).find((opt) => opt.value === executionMode.value)?.textContent
      || "Permissions";
    controlsPill.textContent = `${selectedLabel} · Options ${controlsExpanded ? "\u25b4" : "\u25be"}`;
    controlsPill.setAttribute("aria-expanded", String(controlsExpanded));
    composer.classList?.toggle?.("controls-expanded", controlsExpanded);
  };
  controlsPill.addEventListener("click", () => {
    controlsExpanded = !controlsExpanded;
    syncControlsPill();
  });
  executionMode.addEventListener("change", syncControlsPill);
  syncControlsPill();
  const starterRow = createChatStarterRow(element, prompt => sendPrompt(prompt, true));
  composer.append(starterRow.element, composerLabel, input, setupNotice, tokenVault.element, vaultStatus, controlsDrawer, composerFooter, executionGrants.banner, error);
  const activity = conversationActivity(isMounted, () => {
    if (!cardOpen(latest)) return false;
    openApprovalReview();
    return true;
  });
  shell.append(header, truth, routingNotice, approvalPanel, transcriptToolbar, transcript, jumpLatest, activity.panel, composer);
  target.replaceChildren(shell);

  let latest = initialState;
  let suspended = false;
  let disposed = false;
  // BS1/CLI55: a starter click re-reads the chat before sending. Each click is one attempt; cleanup, suspend and
  // resume end any attempt in flight, so a re-read that settles later cannot send.
  let starterPending = false;
  let starterAttemptEpoch = 0;
  let settleStarterWait = null;
  const invalidateStarterAttempt = () => {
    starterAttemptEpoch += 1;
    starterPending = false;
    const settle = settleStarterWait;
    settleStarterWait = null;
    if (settle) settle();
  };
  let renderedTurns = null;
  let renderedActiveRequestId = null;
  let renderedRemoteSignature = null;
  let transcriptFollowPending = false;
  let transcriptExpectedScrollTop = transcript.scrollTop;
  let transcriptScrollEpoch = 0;
  let activeDraft = null;
  let activeReview = null;
  let activeMeta = null;
  let loadedChat = null;
  let activeStartModel = null;
  let chatModelRead = null;
  let approvalReview = null;
  let announcedCard = null;
  let upstreamApprovalPlanHash = null;
  let approvalLoading = false;
  let approvalSubmitting = false;
  let approvalDeadlineTimer = null;
  const approvalExpired = () => approvalReview?.deadlineAtMs != null && Date.now() >= approvalReview.deadlineAtMs;
  const clearApprovalTimer = () => {
    if (approvalDeadlineTimer !== null) globalThis.clearInterval(approvalDeadlineTimer);
    approvalDeadlineTimer = null;
  };
  // Wave 14 (P1-2): a pending card ends at min(requested + answer window, the turn's deadline); a held card also caps
  // its window at the longest hold and keeps the turn's 60 s margin (chat_tool_server._hold_ends). Without the
  // request time (a saved approval), the turn's deadline stays the only one.
  const approvalWindowFields = (review) => {
    const turnDeadlineAtMs = Object.hasOwn(review, "turnDeadlineAtMs") ? review.turnDeadlineAtMs : (review.deadlineAtMs ?? null);
    const requestedAtMs = Number(review.requestedAtNs ?? review.requested_at_ns) / 1_000_000;
    if (!Number.isFinite(requestedAtMs) || requestedAtMs <= 0) {
      return { deadlineAtMs: turnDeadlineAtMs, turnDeadlineAtMs, answerWindowLimited: false };
    }
    const held = review.held === true;
    const answerMs = held ? Math.min(answerMinutes() * 60_000, 3_600_000) : answerMinutes() * 60_000;
    const answerEndsAtMs = requestedAtMs + answerMs;
    const turnBoundAtMs = turnDeadlineAtMs == null ? null : turnDeadlineAtMs - (held ? 60_000 : 0);
    const answerWindowLimited = turnBoundAtMs == null || answerEndsAtMs < turnBoundAtMs;
    const endsAtMs = answerWindowLimited ? answerEndsAtMs : turnBoundAtMs;
    return { deadlineAtMs: Math.trunc(endsAtMs), turnDeadlineAtMs, answerWindowLimited };
  };
  const readAnswerMinutes = () => {
    let reading;
    try {
      reading = applicationClient.invoke("/models/fleet", { method: "POST", body: { action: "endpoints.status" },
        readOnly: true, timeoutMs: 15000 });
    } catch (_error) {
      return;
    }
    Promise.resolve(reading).then((status) => {
      const minutes = status?.harness?.saved?.settings?.chat_approval_answer_minutes;
      const next = Number.isSafeInteger(minutes) && minutes >= 1 && minutes <= 1440 ? minutes : null;
      if (!isMounted() || next === approvalAnswerMinutes) return;
      approvalAnswerMinutes = next;
      if (approvalReview === null) {
        if (approvalCopy.textContent.startsWith("Approval allows only this request")) approvalCopy.textContent = approvalWindowCopy();
        return;
      }
      if (approvalReview.alreadyApproved === true || !Object.hasOwn(approvalReview, "turnDeadlineAtMs")) return;
      // An expired countdown stays expired: only a running one takes the new window.
      if (approvalDeadlineTimer === null) return;
      Object.assign(approvalReview, approvalWindowFields(approvalReview));
      updateApprovalDeadline();
    }, () => {});
  };
  const updateApprovalDeadline = () => {
    if (approvalReview?.deadlineAtMs == null) return;
    const seconds = Math.max(0, Math.ceil((approvalReview.deadlineAtMs - Date.now()) / 1000));
    const ownWindow = approvalReview.answerWindowLimited === true;
    approvalCopy.textContent = seconds > 0
      ? ownWindow
        ? `This request has ${seconds} seconds left for your answer. Approving allows only this exact request.`
        : `This turn has ${seconds} seconds left. Approving allows only this exact request.`
      : ownWindow
        ? "Nobody answered in time, so this request is declined. Nothing ran; the turn goes on without it."
        : "This turn expired. No new approval can be saved. Stop this response, then send a new request to continue from saved work.";
    if (seconds === 0) {
      approve.disabled = true;
      decline.disabled = true;
      approvalConfirm.disabled = true;
      clearApprovalTimer();
    }
  };

  const showError = (value) => {
    error.textContent = value;
    error.hidden = false;
    approvalInspector.error.textContent = value;
    approvalInspector.error.hidden = !approvalInspector.dialog.open;
  };
  const clearError = () => {
    error.textContent = "";
    error.hidden = true;
    approvalInspector.error.hidden = true;
  };
  const promptBytes = () => new TextEncoder().encode(input.value.trim()).byteLength;
  const composerCanSend = () => !disposed && !suspended && !starterPending && !permissionSavePending &&
    (typeof checkpointPending === "undefined" || !checkpointPending) &&
    elements.connectionNotice.hidden && !applicationClient.isUiOutdated() && previewOrigins.checkValidity() &&
    (latest.sendAllowed || latest.queueAllowed);
  const admitMode = () => (!composerCanSend() ? null : latest.sendAllowed ? "send" : latest.queueAllowed ? "queue" : null);
  const updateComposer = () => {
    // perm-levels: a saved level shows as itself; otherwise the browser's mode, as before.
    const savedLevel = executionMode.dataset?.savedLevel;
    if (!executionMode.disabled) executionMode.value = savedLevel || (latest.executionPolicyDraft?.mode ?? "approval_guided");
    automaticLimit.value = String(latest.executionPolicyDraft?.max_effects ?? 32);
    automaticLimit.hidden = !savedLevel && executionMode.value !== "full_auto";
    allowResearch.checked = latest.executionPolicyDraft?.allow_public_research === true;
    researchLabel.hidden = executionMode.value !== "full_auto" && executionMode.value !== "ask_risky";
    previewLabel.hidden = researchLabel.hidden;
    if (document.activeElement !== previewOrigins) previewOrigins.value = (latest.executionPolicyDraft?.browser_origins ?? []).join(", ");
    const bytes = promptBytes();
    const overLimit = bytes > CONVERSATION_CLIENT_LIMITS.maxPromptBytes;
    const pendingSetup = setupChatBridge.peek(capsule.capsuleId);
    addSetup.disabled = Boolean(pendingSetup) && new TextEncoder().encode(`${input.value}\n\n${pendingSetup}`).length > CONVERSATION_CLIENT_LIMITS.maxPromptBytes;
    byteCount.textContent = `${bytes.toLocaleString()} / ${CONVERSATION_CLIENT_LIMITS.maxPromptBytes.toLocaleString()} bytes`;
    byteCount.classList.toggle("danger", overLimit);
    byteCount.hidden = bytes < CONVERSATION_CLIENT_LIMITS.maxPromptBytes * 0.8;
    const outdated = applicationClient.isUiOutdated();
    input.disabled = !latest.retained || outdated;
    // The box takes text during a reply, so say why Send is waiting.
    // Wave 14 (P1-1, P2-1): while a card waits, say what Send does to it.
    const mode = admitMode();
    const queuedPreview = ["queued", "held"].includes(latest.followUp?.state)
      ? `${latest.followUp.prompt.slice(0, 72)}${latest.followUp.prompt.length > 72 ? "…" : ""}`
      : "";
    help.textContent = latest.followUp?.state === "held" && !checkpointPending
      ? `Held message: "${queuedPreview}". Clear your draft to recover it, or discard the held message.`
      : latest.chatSetupMessage || (latest.heldCard != null
      ? "Answer the waiting approval request before sending."
      : latest.phase === "waiting_approval"
        ? "Sending a message declines the waiting approval request."
        : queuedPreview
          ? `Queued next message: "${queuedPreview}" — sends automatically when ${capsule.name} finishes.`
          : mode === "queue"
            ? `${capsule.name} is replying. Press Enter or Queue to send a steering message next, or press Stop.`
            : latest.stopAllowed && !latest.sendAllowed
              ? `${capsule.name} is replying. You can send when it finishes, or press Stop.`
              : !latest.sendAllowed && latest.phase === "checking_activity"
                ? "Checking latest conversation activity…"
                : "Enter to send · Shift+Enter for a new line");
    send.textContent = mode === "queue" ? "Queue" : "Send";
    allowBuild.disabled = buildLimit.disabled = reviewIds.disabled = !(latest.sendAllowed || latest.queueAllowed) || outdated;
    const canSend = composerCanSend() && !tokenVault.isOpen();
    send.disabled = !canSend || bytes === 0 || overLimit;
    starterRow.update(chatStartersFromSettings(uiState.settingsSnapshot),
      { canSend: canSend && !starterPending, available: latest.firstChatAvailable });
    tokenVault.render();
  };
  const cardOpen = (snapshot) => snapshot.phase === "waiting_approval" || snapshot.heldCard != null;
  const resetApproval = () => {
    clearApprovalTimer();
    approvalConfirm.disabled = false;
    approvalInspector.close();
    approvalReview = null;
    upstreamApprovalPlanHash = null;
    approvalLoading = false;
    approvalSubmitting = false;
    approvalDetails.replaceChildren();
    approvalConfirm.checked = false;
    approvalConfirmLabel.hidden = true;
    approve.hidden = true;
    approve.disabled = true;
    approve.textContent = "Approve and continue";
    decline.hidden = true;
    decline.disabled = true;
    decline.textContent = "Decline";
    approvalCopy.textContent = approvalWindowCopy();
    reviewApproval.hidden = false;
    reviewApproval.disabled = false;
    reviewApproval.textContent = "Review request";
  };
  const showApprovalReview = (review) => {
    clearApprovalTimer();
    if (review.deadlineAtMs != null && typeof globalThis.setInterval === "function") {
      approvalDeadlineTimer = globalThis.setInterval(updateApprovalDeadline, 1000);
    }
    if (review.alreadyApproved === true) {
      approvalCopy.textContent = "Authorization is already saved. Continue the same request without granting permission again.";
      approvalDetails.replaceChildren(element("strong", "", "Request already approved"),
        element("p", "", "Rocko will check the saved authorization before continuing. Expired or changed permission remains blocked."));
      approvalConfirmLabel.hidden = true;
      approve.hidden = false;
      approve.disabled = false;
      approve.textContent = "Continue approved request";
      reviewApproval.disabled = false;
      reviewApproval.textContent = "Review request status";
      updateApprovalDeadline();
      return;
    }
    const invocation = review.invocation;
    const facts = element("dl", "conversation-approval-facts");
    for (const [label, value] of [
      ["Tool", `${invocation.toolId} @ ${invocation.toolVersion}`],
      ["Invocation", invocation.invocationId],
      ["Operation", invocation.operationId],
      ["Role", invocation.roleId],
      ["Skills", invocation.selectedSkillIds.join(", ") || "None"],
      ["Invocation SHA-256", review.invocationSha256],
      ["Definition SHA-256", review.definitionSha256],
      ["Catalog SHA-256", review.catalogSha256]
    ]) {
      facts.append(element("dt", "", label), element("dd", "", String(value)));
    }
    const argumentsPanel = element("div", "conversation-approval-arguments");
    const previewRequest = upstreamPreviewRequest(invocation.toolId, invocation.arguments);
    const exactArguments = previewRequest ? null : element("pre", "", JSON.stringify(invocation.arguments, null, 2));
    let decodedPayload = null;
    let githubFileWrite = false;
    const payloadJson = invocation.arguments && invocation.arguments.payload_json;
    if (typeof payloadJson === "string" || (payloadJson === undefined && invocation.arguments &&
        Object.prototype.hasOwnProperty.call(invocation.arguments, "payload"))) {
      try {
        const parsed = typeof payloadJson === "string" ? JSON.parse(payloadJson) : invocation.arguments.payload;
        if (parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)) {
          githubFileWrite = parsed.action === "github.create_or_update_file";
          const content = parsed.arguments?.content;
          const preview = githubFileWrite && typeof content === "string"
            ? { ...parsed, arguments: { ...parsed.arguments, content: `[content omitted: ${content.length} characters]` } }
            : parsed;
          const pending = [{ value: preview, depth: 0 }];
          let valueCount = 1;
          let safePreview = true;
          while (pending.length && safePreview) {
            const { value, depth } = pending.pop();
            if (typeof value === "number") {
              if (!Number.isFinite(value) || (Number.isInteger(value) && !Number.isSafeInteger(value))) {
                safePreview = false;
              }
            } else if (value !== null && typeof value === "object") {
              if (depth >= 100) {
                safePreview = false;
                break;
              }
              for (const key in value) {
                if (!Object.prototype.hasOwnProperty.call(value, key)) continue;
                valueCount += 1;
                if (valueCount > 10000) {
                  safePreview = false;
                  break;
                }
                pending.push({ value: value[key], depth: depth + 1 });
              }
            }
          }
          if (safePreview) decodedPayload = preview;
        }
      } catch (_error) {
        decodedPayload = null;
      }
    }
    // Wave 17: an agent retirement says, in plain words, how many agents and which, above the exact request.
    const retireIds = invocation.toolId === "application.orchestrators.manage" && decodedPayload !== null
      && decodedPayload.action === "retire_capsules" && Array.isArray(decodedPayload.capsule_ids)
      ? decodedPayload.capsule_ids.map((capsuleId) => String(capsuleId)) : null;
    const retireWords = element("div", "conversation-approval-changes");
    let retireTitle = null;
    if (retireIds) {
      const one = retireIds.length === 1;
      retireTitle = `Retire ${retireIds.length} ${one ? "agent" : "agents"}`
        + (decodedPayload.include_descendants !== false ? ` and ${one ? "its" : "their"} idle children` : "");
      const list = element("ul", "");
      for (const capsuleId of retireIds.slice(0, 8)) list.append(element("li", "", capsuleId));
      if (retireIds.length > 8) list.append(element("li", "", `+${retireIds.length - 8} more`));
      const retireTag = typeof decodedPayload.command_id === "string" && decodedPayload.command_id.trim()
        ? element("p", "", `Request tag: ${decodedPayload.command_id.trim()}`) : null;
      retireWords.append(element("strong", "", retireTitle),
        element("p", "", "Archiving is permanent. Their chat history and records are kept."),
        list, ...(retireTag ? [retireTag] : []));
    }
    const scheduleAction = invocation.toolId === "application.orchestrators.manage" && decodedPayload !== null
      && (decodedPayload.action === "update_schedule" || decodedPayload.action === "create_schedule")
      ? decodedPayload.action : null;
    const scheduleWords = element("div", "conversation-approval-changes");
    let scheduleTitle = null;
    if (scheduleAction) {
      const isUpdate = scheduleAction === "update_schedule";
      const schedId = typeof decodedPayload.schedule_id === "string" && decodedPayload.schedule_id.trim()
        ? decodedPayload.schedule_id.trim() : "schedule";
      scheduleTitle = isUpdate ? `Update existing schedule ${schedId}` : `Create new schedule ${schedId}`;
      const explain = isUpdate
        ? "Modifies an existing schedule — does not create a new one."
        : `Adds a new recurring schedule${typeof decodedPayload.owner_capsule_id === "string" && decodedPayload.owner_capsule_id.trim() ? ` for ${decodedPayload.owner_capsule_id.trim()}` : ""}.`;
      const detailsList = element("ul", "");
      detailsList.append(element("li", "", `Schedule ID: ${schedId}`));
      if (typeof decodedPayload.owner_capsule_id === "string" && decodedPayload.owner_capsule_id.trim()) {
        detailsList.append(element("li", "", `Owner agent: ${decodedPayload.owner_capsule_id.trim()}`));
      }
      if (typeof decodedPayload.enabled === "boolean") {
        detailsList.append(element("li", "", `Status: ${decodedPayload.enabled ? "Enabled" : "Paused"}`));
      }
      if (typeof decodedPayload.interval_ns === "number" && decodedPayload.interval_ns > 0) {
        const secs = Math.round(decodedPayload.interval_ns / 1e9);
        const cadence = secs % 3600 === 0
          ? `Every ${secs / 3600} ${secs / 3600 === 1 ? "hour" : "hours"}`
          : secs % 60 === 0
            ? `Every ${secs / 60} ${secs / 60 === 1 ? "minute" : "minutes"}`
            : `Every ${secs} seconds`;
        detailsList.append(element("li", "", `Cadence: ${cadence}`));
      }
      if (typeof decodedPayload.body === "string" && decodedPayload.body.trim()) {
        const preview = decodedPayload.body.trim().replace(/\s+/g, " ");
        detailsList.append(element("li", "", `Instructions: ${preview.length > 140 ? `${preview.slice(0, 140)}…` : preview}`));
      } else if (typeof decodedPayload.subject === "string" && decodedPayload.subject.trim()) {
        detailsList.append(element("li", "", `Subject: ${decodedPayload.subject.trim()}`));
      }
      scheduleWords.append(element("strong", "", scheduleTitle), element("p", "", explain), detailsList);
    }
    if (previewRequest) {
      argumentsPanel.append(element("p", "", "File contents are omitted from this card."));
    } else if (decodedPayload !== null || githubFileWrite) {
      if (decodedPayload !== null) {
        argumentsPanel.append(
          element("strong", "", "Request details"),
          ...(retireIds ? [retireWords] : []),
          ...(scheduleAction ? [scheduleWords] : []),
          element("p", "", "Request preview. Open Exact arguments to inspect the original."),
          element("pre", "", JSON.stringify(decodedPayload, null, 2))
        );
      }
      const exactDisclosure = element("details", "conversation-approval-exact");
      exactDisclosure.append(element("summary", "", "Exact arguments"), exactArguments);
      argumentsPanel.append(exactDisclosure);
    } else {
      argumentsPanel.append(
        element("strong", "", "Exact arguments"),
        exactArguments
      );
    }
    const technical = element("details", "conversation-approval-technical");
    technical.append(element("summary", "", "Request identity and permissions"), facts);
    const selfBuildTitles = {
      assess: "Assess changes",
      propose: "Propose changes",
      prepare: "Prepare candidate",
      qualify: "Check candidate",
      review: "Review candidate",
      promotion_handoff: "Create handoff"
    };
    let approvalTitle = invocation.toolId;
    if (
      invocation.toolId === "application.self_build.manage.effects" &&
      decodedPayload !== null &&
      Object.prototype.hasOwnProperty.call(decodedPayload, "action") &&
      typeof decodedPayload.action === "string" &&
      Object.prototype.hasOwnProperty.call(selfBuildTitles, decodedPayload.action)
    ) {
      approvalTitle = selfBuildTitles[decodedPayload.action];
    }
    if (retireTitle) approvalTitle = retireTitle;
    if (scheduleTitle) approvalTitle = scheduleTitle;
    // setparity1: a settings save names each setting it changes that only the person's own approval covers.
    const settingsSave = invocation.toolId === "application.models.fleet.effects" && decodedPayload !== null
      && decodedPayload.action === "endpoints.harness_save" && decodedPayload.settings !== null
      && typeof decodedPayload.settings === "object";
    const settingsChanges = element("div", "conversation-approval-changes");
    if (settingsSave) {
      approvalTitle = "Save settings";
      settingsChanges.append(element("p", "", "Reading what this save changes..."));
      applicationClient.invoke("/models/fleet", { method: "POST", body: { action: "endpoints.status" }, readOnly: true })
        .then((status) => {
          if (approvalReview !== review) return;
          const savedRevision = status?.harness?.saved?.revision;
          if (savedRevision !== decodedPayload.expected_revision) {
            // A save made for another revision is not compared with today's settings: say so, and show what each of
            // them would be after it.
            const after = element("ul", "");
            for (const line of personOnlySettingValues(decodedPayload.settings)) after.append(element("li", "", line));
            settingsChanges.replaceChildren(element("strong", "",
              `This save was made for settings revision ${decodedPayload.expected_revision}, but the saved settings are now at revision ${savedRevision}, so what it changes is not shown. After this save these would be:`),
            after);
            return;
          }
          const lines = personOnlySettingLines(status?.harness?.saved?.settings, decodedPayload.settings);
          const list = element("ul", "");
          for (const line of lines) list.append(element("li", "", line));
          // perm-levels: the permission levels it changes, said plainly.
          const levelLines = permissionLevelLines(status?.harness?.saved?.settings, decodedPayload.settings);
          const levelList = element("ul", "");
          for (const line of levelLines) levelList.append(element("li", "", line));
          settingsChanges.replaceChildren(lines.length
            ? element("strong", "", "This save changes settings only your approval covers:")
            : element("p", "", "This save changes none of the settings only your approval covers."),
          ...(lines.length ? [list] : []),
          ...(levelLines.length ? [element("strong", "", "Permission levels:"), levelList] : []));
        })
        .catch(() => {
          if (approvalReview !== review) return;
          settingsChanges.replaceChildren(element("strong", "",
            "The saved settings could not be read, so what this save changes is not shown. Read the request below before you approve."));
        });
    }
    // storage-engine part 2: a cleanup's card says what it removes, from the plan the server keeps: counts, bytes, and
    // the person's own uploads said plainly; or, plainly, why that cannot be shown. The request may be payload_json or
    // the current schema's payload object.
    const storageClean = invocation.toolId === STORAGE_APPLY_TOOL;
    const storageWords = element("div", "conversation-approval-changes");
    if (storageClean) {
      approvalTitle = storageApprovalTitle(invocation.arguments);
      storageWords.append(element("p", "", "Reading what this cleanup removes..."));
      storageApprovalWords(applicationClient, invocation.arguments).then((words) => {
        if (approvalReview !== review) return;
        storageWords.replaceChildren(element("strong", "", words));
      });
    }
    // An agent asking to change its own access to a connected account: the exact change, said plainly.
    const accountAccess = accountAccessApproval(invocation.toolId, invocation.arguments, capsule);
    const accountWords = element("div", "conversation-approval-changes");
    if (accountAccess) {
      approvalTitle = accountAccess.title;
      const renderAccount = (preview) => {
        if (approvalReview !== review) return;
        const list = element("ul", "");
        for (const line of preview.lines) list.append(element("li", "", line));
        accountWords.replaceChildren(element("strong", "", preview.summary),
          element("p", "", preview.permissionsTitle), list);
      };
      renderAccount(accountAccess);
      const resolved = (status) => renderAccount(accountAccessApproval(invocation.toolId, invocation.arguments, capsule, status));
      applicationClient.invoke("/connectors/actions", { method: "POST", body: { action: "status" }, readOnly: true })
        .then((status) => resolved(status ?? null)).catch(() => resolved(null));
    }
    // A GitHub repository create/change/delete: the exact repository and its visibility, said plainly.
    const githubRepository = githubRepositoryApproval(invocation.toolId, invocation.arguments);
    const githubWords = element("div", "conversation-approval-changes");
    if (githubRepository) {
      approvalTitle = githubRepository.title;
      const list = element("ul", "");
      for (const line of githubRepository.lines) {
        list.append(element("li", line.startsWith("Path: ") ? "conversation-approval-github-path" : "", line));
      }
      githubWords.replaceChildren(element("strong", "", githubRepository.summary), list);
    }
    // An upstream bug-fix pull request or a change to its preferences: target, PR type, files and verification.
    const upstreamCard = upstreamContributionApproval(invocation.toolId, invocation.arguments, undefined);
    const upstreamWords = element("div", "conversation-approval-changes");
    if (upstreamCard) {
      approvalTitle = upstreamCard.title;
      const renderUpstream = (preview) => {
        if (approvalReview !== review) return;
        if (previewRequest) {
          const hash = preview?.disabled !== true && preview?.error == null
            && /^[a-f0-9]{64}$/.test(preview?.plan_hash ?? "") ? preview.plan_hash : null;
          upstreamApprovalPlanHash = hash;
          approvalConfirm.checked = false;
          approvalConfirm.disabled = approvalExpired() || hash === null;
          approve.disabled = true;
          if (hash === null && preview != null && !(preview instanceof Error) && preview.disabled !== true) {
            preview = new Error("The preview could not be bound to this request");
          }
        }
        const card = upstreamContributionApproval(invocation.toolId, invocation.arguments, preview);
        const list = element("ul", "");
        for (const line of card.lines) list.append(element("li", "", line));
        const files = element("ul", "");
        for (const path of card.files) files.append(element("li", "", path));
        upstreamWords.replaceChildren(element("strong", "", card.summary), list,
          ...(card.files.length ? [element("p", "", "Files in this pull request:"), files] : []));
      };
      renderUpstream(previewRequest ? undefined : null);
      if (previewRequest) {
        applicationClient.invoke("/connectors/actions", { method: "POST", body: previewRequest, readOnly: true })
          .then((preview) => renderUpstream(preview ?? null))
          .catch((error) => renderUpstream(error instanceof Error ? error : null));
      }
    }
    const modelRemove = invocation.toolId === "application.models.hub.remove";
    const removalWords = element("div", "conversation-approval-changes");
    if (modelRemove) {
      approvalTitle = "Remove downloaded model";
      approvalConfirm.checked = false;
      approvalConfirm.disabled = true;
      removalWords.append(element("p", "", "Reading the files and references in this removal..."));
      const payload = invocation.arguments?.payload ?? decodedPayload;
      const unavailable = () => {
        if (approvalReview === review) removalWords.replaceChildren(element("strong", "",
          "This removal could not be verified. Decline it and request a new review."));
      };
      if (!payload?.binding || !/^[a-f0-9]{64}$/.test(payload.review_sha256)) unavailable();
      else applicationClient.invoke("/models/hub", { method: "POST", readOnly: true,
        body: { action: "remove_review", binding: payload.binding,
          ...(payload.receipt_id ? { receipt_id: payload.receipt_id } : {}) } }).then(plan => {
        if (approvalReview !== review) return;
        if (plan?.review_sha256 !== payload.review_sha256 || !Array.isArray(plan.files) || !plan.files.length ||
            !Array.isArray(plan.references) || !Array.isArray(plan.blockers)) return unavailable();
        const list = element("ul", "");
        let total = 0;
        for (const file of plan.files) {
          if (!file.filename || !Number.isSafeInteger(file.size_bytes) || file.size_bytes <= 0) return unavailable();
          total += file.size_bytes;
          list.append(element("li", "", file.filename + " (" + file.size_bytes.toLocaleString() + " bytes)"));
        }
        if (total !== plan.model?.size_bytes) return unavailable();
        const references = element("ul", "");
        for (const ref of plan.references) {
          if (!ref.kind || !ref.name) return unavailable();
          references.append(element("li", "", ref.kind + " " + ref.name));
        }
        const includeRefs = payload.also_remove_references === true;
        const shared = plan.other_download_receipts?.length > 0;
        removalWords.replaceChildren(element("strong", "", shared
          ? "Remove the download receipt. Another download retains this shared file." : "Files to remove"), list,
          element("p", "", "Total size: " + total.toLocaleString() + " bytes."),
          element("strong", "", !plan.references.length ? "No references will be removed." :
            includeRefs ? "References to remove" : "These references prevent removal"), references);
        for (const words of [...(plan.advisories || []), ...plan.blockers]) removalWords.append(element("p", "", words));
        approvalConfirm.checked = false;
        approvalConfirm.disabled = approvalExpired() || plan.blockers.length > 0 || (plan.references.length > 0 && !includeRefs);
      }).catch(unavailable);
    }
    approvalDetails.replaceChildren(element("strong", "approval-tool-name", approvalTitle),
      ...(settingsSave ? [settingsChanges] : []), ...(storageClean ? [storageWords] : []),
      ...(accountAccess ? [accountWords] : []), ...(githubRepository ? [githubWords] : []),
      ...(upstreamCard ? [upstreamWords] : []),
      ...(modelRemove ? [removalWords] : []), argumentsPanel, technical);
    reviewApproval.disabled = false;
    reviewApproval.textContent = "Review request";
    approvalConfirmLabel.hidden = false;
    approve.hidden = false;
    approve.disabled = approvalConfirm.disabled || !approvalConfirm.checked;
    decline.hidden = false;
    decline.disabled = approvalSubmitting;
    updateApprovalDeadline();
  };
  const updateTranscript = (snapshot) => {
    const observeReaderPosition = () => {
      if (transcript.scrollTop === transcriptExpectedScrollTop) return;
      transcriptExpectedScrollTop = transcript.scrollTop;
      transcriptFollowPending = false;
      transcriptScrollEpoch += 1;
    };
    observeReaderPosition();
    const activeId = snapshot.activeTurn?.requestId ?? null;
    const remoteRequests = snapshot.remoteRequests ?? [];
    const remoteSignature = JSON.stringify(
      remoteRequests.map(({ request_id, status, card = null }) => [request_id, status, card])
        .sort(([left], [right]) => left < right ? -1 : left > right ? 1 : 0)
    );
    const remoteChanged = remoteSignature !== renderedRemoteSignature;
    const turnsChanged = !sameConversationTurns(renderedTurns, snapshot.turns);
    const activeChanged = activeId !== renderedActiveRequestId;
    // CLI2: a turn can change the chat's own model (orchestrators.select_model). When a turn ends, read the
    // selection again so the header pill and the next turn's provisional line name the model now selected.
    const turnEnded = activeChanged && activeId === null && renderedActiveRequestId !== null;
    if (activeChanged) activeStartModel = activeId === null ? null : loadedChat;
    const shouldFollow = renderedTurns === null || transcriptFollowPending ||
      transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 56;
    const previousHeight = transcript.scrollHeight;
    const previousTop = transcript.scrollTop;
    const prepended = renderedTurns !== null &&
      snapshot.turns.length > renderedTurns.length &&
      renderedTurns.every(
        (turn, index) => turn === snapshot.turns[index + snapshot.turns.length - renderedTurns.length]
      );
    if (turnsChanged || activeChanged || remoteChanged) {
      const remoteById = new Map(remoteRequests.map((row) => [row.request_id, row]));
      transcript.replaceChildren();
      for (const turn of snapshot.turns) {
        transcript.append(conversationTurn(turn, remoteById.get(turn.requestId), (workflowId) => {
          if (!isMounted() || uiState.selectedCapsuleId !== capsule.capsuleId) return;
          uiState.workflowToView = { capsuleId: capsule.capsuleId, workflowId };
          navigate("chat", "process");
        }, (requestId, prompt) => {
          if (!isMounted() || uiState.selectedCapsuleId !== capsule.capsuleId ||
              !latest.turns.some((item) => item.requestId === requestId &&
                ["failed", "cancelled"].includes(item.status) && item.user?.content === prompt)) return;
          if (input.value.length !== 0) {
            error.dataset.local = "true";
            showError("Your draft is not empty. Keep it or clear it before copying an earlier message.");
            return;
          }
          try {
            conversationClient.setDraft(handle, prompt);
          } catch (_error) {
            error.dataset.local = "true";
            showError("Could not copy this message to the draft. Your existing draft is unchanged.");
            return;
          }
          delete error.dataset.local;
          clearError();
          input.value = prompt;
          updateComposer();
          input.focus();
        }, (suggestionId) => {
          // Source309b: the press on a follow-up card.
          if (!isMounted() || uiState.selectedCapsuleId !== capsule.capsuleId) return;
          conversationClient.startFollowUp(handle, suggestionId).catch((reason) => {
            if (!isMounted()) return;
            error.dataset.local = "true";
            showError(`This follow-up didn't start: ${reason?.message ?? "the chat is busy"}`);
          });
        }, () => {
          changeModel.click();
        }, () => {
          openApprovalReview();
        }));
      }
      activeDraft = null;
      activeMeta = null;
      activeReview = null;
      if (snapshot.activeTurn !== null) {
        const live = element("article", "conversation-turn conversation-turn-live");
        live.dataset.requestId = snapshot.activeTurn.requestId;
        const userMessage = conversationMessage(
          "user",
          snapshot.activeTurn.prompt,
          "You"
        );
        const assistantMessage = conversationMessage(
          "assistant",
          snapshot.activeTurn.draft || conversationWaitState(snapshot)?.label || "Preparing your request…",
          "Agent Rocko",
          true
        );
        activeDraft = assistantMessage.querySelector(".conversation-message-content");
        activeMeta = assistantMessage.querySelector(".conversation-message-meta");
        // Wave 14 (P2-3): a card held in this tab's own running turn is reviewed from the reply too.
        activeReview = element("button", "button primary conversation-live-review", "Review request");
        activeReview.type = "button";
        activeReview.dataset.focusKey = "conversation.approval.review-inline";
        activeReview.hidden = snapshot.heldCard !== snapshot.activeTurn.requestId;
        activeReview.addEventListener("click", () => openApprovalReview());
        live.append(userMessage, assistantMessage, activeReview);
        transcript.append(live);
      }
      if (snapshot.turns.length === 0 && snapshot.activeTurn === null) {
        const empty = element("div", "conversation-empty");
        empty.append(
          element("strong", "", "This conversation is ready."),
          element("span", "", "Ask a question or describe what you want to build.")
        );
        transcript.append(empty);
      }
      renderedTurns = snapshot.turns;
      renderedActiveRequestId = activeId;
      renderedRemoteSignature = remoteSignature;
      // Keep follow intent across updates arriving before the browser settles scrolling.
      transcriptFollowPending = !prepended && (shouldFollow || activeChanged);
      // DOM/layout adjustments are ours; later external scrolling supersedes this callback.
      transcriptExpectedScrollTop = transcript.scrollTop;
      const scrollEpoch = transcriptScrollEpoch;
      requestAnimationFrame(() => {
        if (!isMounted()) return;
        observeReaderPosition();
        if (scrollEpoch !== transcriptScrollEpoch) return;
        transcriptFollowPending = false;
        if (prepended) {
          transcript.scrollTop = previousTop + transcript.scrollHeight - previousHeight;
        } else if (shouldFollow || activeChanged) {
          transcript.scrollTop = transcript.scrollHeight;
        } else {
          transcript.scrollTop = previousTop;
        }
        transcriptExpectedScrollTop = transcript.scrollTop;
      });
    }
    if (snapshot.activeTurn !== null && activeDraft !== null && activeMeta !== null) {
      const wait = conversationWaitState(snapshot);
      activeDraft.textContent = snapshot.activeTurn.draft || wait?.label || "Preparing your request…";
      activeDraft.classList.toggle("conversation-message-waiting", !snapshot.activeTurn.draft && wait?.busy === true);
      const identity = conversationModelMetadata(snapshot, activeStartModel);
      activeMeta.textContent = ["Agent Rocko", ...replyModelParts(identity), snapshot.heldCard != null ? "Approval needed" : conversationPhaseLabel(snapshot.phase)].join(" · ");
      activeMeta.title = identity?.observedModel ?? "";
      activeMeta.classList.toggle("conversation-meta-approval", snapshot.heldCard != null);
      if (activeReview !== null) activeReview.hidden = snapshot.heldCard !== snapshot.activeTurn.requestId;
      if (shouldFollow) {
        transcriptFollowPending = true;
        transcriptExpectedScrollTop = transcript.scrollTop;
        const scrollEpoch = transcriptScrollEpoch;
        requestAnimationFrame(() => {
          if (!isMounted()) return;
          observeReaderPosition();
          if (scrollEpoch !== transcriptScrollEpoch) return;
          transcriptFollowPending = false;
          transcript.scrollTop = transcript.scrollHeight;
          transcriptExpectedScrollTop = transcript.scrollTop;
        });
      }
    }
    if (turnEnded) readChatSelection();
    if (turnEnded) readPermissionLevel();
  };
  const updateConnectionControls = () => {
    if (!isMounted()) return;
    const unconfirmed = elements.connectionNotice.hidden === false;
    const heldApproval = latest.heldCard != null;
    phase.className = `status-chip ${unconfirmed || heldApproval ? "warning" : conversationPhaseTone(latest.phase)}`;
    phase.textContent = unconfirmed
      ? "Connection unconfirmed"
      : heldApproval
        ? "Approval needed"
        : latest.phase === "ready" && conversationTeamLabel(latest)
          ? conversationTeamLabel(latest) : conversationPhaseLabel(latest.phase, latest.error);
    const checkingSavedActivity = latest.activeTurn === null && latest.turns?.length > 0 && ["reconciling", "checking_activity"].includes(latest.phase);
    phase.hidden = !unconfirmed && !heldApproval && !conversationTeamLabel(latest) && latest.turns?.length > 0 && (latest.phase === "ready" || checkingSavedActivity);
    updateComposer();
  };

  const renderState = (snapshot) => {
    if (!isMounted()) return;
    latest = snapshot;
    if (snapshot.phase === "ready" && !permissionLevelHydrated && permissionLevelInFlightEpoch === 0 && !executionMode.dataset.savedLevel) readPermissionLevel();
    workspacePermissions.update(snapshot);
    allowBuild.checked = snapshot.isolatedBuildDraft !== null && snapshot.isolatedBuildDraft !== undefined;
    buildLimit.hidden = buildHelp.hidden = savedReview.hidden = !allowBuild.checked;
    if (reviewIds.value !== (snapshot.reviewCandidateDraft ?? "")) reviewIds.value = snapshot.reviewCandidateDraft ?? "";
    qualifySaved.checked = snapshot.qualifySavedCandidateDraft ?? false;
    updateConnectionControls();
    const localBusy = ["loading", "streaming", "cancelling", "reconciling"].includes(snapshot.phase);
    const busy = localBusy || ["working", "stopping", "checking_activity"].includes(snapshot.phase);
    transcript.setAttribute("aria-busy", String(busy));
    refresh.disabled = localBusy;
    const checkingSavedActivity = snapshot.activeTurn === null && snapshot.turns?.length > 0 && ["reconciling", "checking_activity"].includes(snapshot.phase);
    refresh.setAttribute("aria-label", "Refresh");
    refresh.setAttribute("aria-busy", String(checkingSavedActivity));
    refresh.textContent = checkingSavedActivity ? "Checking…" : "Refresh";
    refresh.classList.toggle("is-checking", checkingSavedActivity);
    if (checkingSavedActivity) refresh.disabled = true;
    refresh.title = localBusy || checkingSavedActivity ? "Checking the latest conversation activity. Refresh is available when this check finishes." : "Reload this conversation and its status";
    stop.disabled = !snapshot.stopAllowed;
    stop.hidden = !snapshot.stopAllowed;
    const followUp = snapshot.followUp;
    const tracked = slotRec;
    if (tracked && followUp?.slotId !== tracked.id) {
      slotRec = null;
      if (!["claimed", "paused"].includes(tracked.last) || snapshot.composerDraft === tracked.masked) {
        applyRecovery(tracked);
      }
    } else if (tracked && followUp) {
      tracked.last = followUp.state;
      if (followUp.state === "claimed") sendRec = tracked;
    }
    const held = followUp?.state === "held" && !checkpointPending;
    recoverHeld.hidden = !held;
    cancelQueued.textContent = held ? "Discard held message" : "Cancel queued message";
    const queuedSlotId = followUp?.state === "queued" || held ? followUp.slotId : "";
    cancelQueued.hidden = cancelQueued.disabled = !queuedSlotId;
    cancelQueued.dataset.slotId = queuedSlotId;
    count.textContent = `${snapshot.messageCount.toLocaleString()} messages`;
    count.title = `Up to ${CONVERSATION_CLIENT_LIMITS.maxMessages} messages are kept in this view.`;
    older.hidden = !snapshot.hasOlder;
    transcriptToolbar.hidden = older.hidden;
    const historyFull = snapshot.hasOlder && snapshot.messageCount - (snapshot.activeTurn ? 2 : 0) > CONVERSATION_CLIENT_LIMITS.maxMessages - 2;
    older.dataset.searchArchive = String(historyFull);
    older.disabled = !historyFull && !snapshot.canLoadOlder;
    older.textContent = historyFull
      ? "Search older messages"
      : "Load earlier";
    older.title = historyFull ? "Older messages are saved. Search them in Work > History." : "Load the previous messages in this conversation";
    const truthMessages = {
      working: "This agent is working. Results update here automatically.",
      stopping: "This agent is stopping. Waiting for its saved result.",
      checking_activity: "Checking this agent's activity...",
      activity_unavailable: "Activity could not be checked. Refresh to try again.",
      waiting_approval: "Review the tool request to continue, or Stop to cancel this turn.",
      unresolved: "The result is not yet confirmed. Refresh to check before sending again."
    };
    let truthMessage = snapshot.heldCard != null
      ? truthMessages.waiting_approval
      : checkingSavedActivity && snapshot.phase === "checking_activity" ? "" : truthMessages[snapshot.phase] || "";
    if (restartCutTurn(snapshot)) {  // stuckfix1: nothing owns the unconfirmed turn any more.
      truthMessage = "This turn was cut off by a restart. Press Stop to close it, then send again.";
    }
    if (snapshot.phase === "activity_unavailable" && snapshot.activityError) {
      truthMessage += ` ${snapshot.activityError.code}: ${snapshot.activityError.message}`;
    }
    const teamLabel = conversationTeamLabel(snapshot);
    if (teamLabel) truthMessage += `${truthMessage ? " " : ""}${teamLabel}.`;
    const truthPhase = snapshot.heldCard != null ? "waiting_approval" : snapshot.phase;
    truth.hidden = truthMessage === "";
    truth.className = `conversation-current-truth ${truthPhase}`;
    truth.classList.toggle("wait-active", ["working", "stopping", "checking_activity"].includes(truthPhase));
    if (truthCopy.textContent !== truthMessage) truthCopy.textContent = truthMessage;
    const workflows = snapshot.delegatedWork?.workflows || [];
    const workSignature = JSON.stringify(workflows);
    if (workSelection.dataset.signature !== workSignature) {
      const selected = workSelection.value;
      workSelection.replaceChildren(...workflows.map(row => {
        const option = element("option", "", `${row.workflow_id} · ${humanizeToken(row.state)}`);
        option.value = row.workflow_id;
        return option;
      }));
      if (workflows.some(row => row.workflow_id === selected)) workSelection.value = selected;
      workSelection.dataset.signature = workSignature;
    }
    workSelection.hidden = workflows.length < 2;
    viewWork.hidden = workflows.length === 0;
    // 5b: a card held in a running own-tools turn shows the same panel; its answer does not resume the turn.
    approvalPanel.hidden = !cardOpen(snapshot);
    // A newly arrived card moves focus to its Review button, never away from someone typing.
    // Wave 14 (P2-6): each paused card has its own key, and no focused field (input, select, editable text) loses focus.
    const lastTurn = snapshot.turns?.at(-1);
    const cardKey = snapshot.heldCard
      ? (snapshot.heldInvocationId ? `held:${snapshot.heldCard}:${snapshot.heldInvocationId}` : snapshot.heldCard)
      : (snapshot.phase === "waiting_approval"
        ? `paused:${lastTurn?.pause?.pauseId ?? lastTurn?.requestId ?? "paused"}` : null);
    const focused = document.activeElement;
    const activeTag = String(focused?.tagName ?? "").toUpperCase();
    const typing = focused === input || ["INPUT", "TEXTAREA", "SELECT"].includes(activeTag) || focused?.isContentEditable === true;
    if (cardKey !== null && cardKey !== announcedCard && !typing) reviewApproval.focus?.();
    announcedCard = cardKey;
    if (
      !cardOpen(snapshot) ||
      (approvalReview !== null && (
        (approvalReview.held === true) !== (snapshot.heldCard != null) ||
        (approvalReview.held === true && (
          approvalReview.requestId !== snapshot.heldCard ||
          (snapshot.heldInvocationId != null && approvalReview.invocation?.invocationId !== snapshot.heldInvocationId)
        ))
      ))
    ) {
      resetApproval();
    }
    if (snapshot.error !== null) {
      showError(`${snapshot.error.code}: ${snapshot.error.message}`);
    } else if (!error.dataset.local) {
      clearError();
    }
    updateTranscript(snapshot);
    requestAnimationFrame(() => { if (isMounted()) syncJumpLatest(); });
    activity.render(snapshot);
    updateComposer();
  };

  input.addEventListener("input", () => {
    tokenVault.draftChanged();
    conversationClient.setDraft(handle, input.value);
    delete error.dataset.local;
    if (latest.error === null) clearError();
    updateComposer();
  });
  const openApprovalReview = () => {
    if (approvalLoading || approvalSubmitting || !cardOpen(latest)) return;
    approvalInspector.open();
    if (approvalReview !== null) return;
    approvalLoading = true;
    reviewApproval.disabled = true;
    reviewApproval.textContent = "Reading exact request...";
    delete error.dataset.local;
    clearError();
    const reading = latest.heldCard != null
      ? conversationClient.heldApproval(handle) : conversationClient.pendingApproval(handle);
    readAnswerMinutes();
    reading.then((loaded) => {
      if (!isMounted() || !cardOpen(latest)) return;
      // Wave 14 (P1-2): the page's own copy, so a late settings read can move its deadline.
      const review = loaded.alreadyApproved === true ? loaded : { ...loaded, ...approvalWindowFields(loaded) };
      approvalReview = review;
      showApprovalReview(review);
      if (review.alreadyApproved !== true) approvalConfirm.focus?.();
    }).catch((cause) => {
      if (!isMounted() || cause?.name === "AbortError") return;
      error.dataset.local = "true";
      showError(cause instanceof Error ? cause.message : "Approval review failed");
      approvalCopy.textContent = waitingApprovalLine(latest);
      reportBrowserError("conversation approval review", cause);
      reviewApproval.disabled = false;
      reviewApproval.textContent = "Retry exact review";
    }).finally(() => {
      approvalLoading = false;
    });
  };
  reviewApproval.addEventListener("click", openApprovalReview);
  approvalConfirm.addEventListener("change", () => {
    approve.disabled = approvalExpired() || (approvalReview?.alreadyApproved !== true && (approvalConfirm.disabled || !approvalConfirm.checked)) || approvalSubmitting;
  });
  approve.addEventListener("click", () => {
    if (
      approvalSubmitting ||
      approvalReview === null ||
      approvalExpired() ||
      (approvalReview.alreadyApproved !== true && (approvalConfirm.disabled || !approvalConfirm.checked)) ||
      !cardOpen(latest)
    ) return;
    approvalSubmitting = true;
    approve.disabled = true;
    approve.textContent = approvalReview.alreadyApproved === true
      ? "Continuing saved request..." : "Approving exact request...";
    delete error.dataset.local;
    clearError();
    const expectedPlanHash = upstreamApprovalPlanHash ?? undefined;
    const continuation = approvalReview.held === true
      ? conversationClient.approveHeld(handle, {
        invocationId: approvalReview.invocation.invocationId,
        expectedInvocationSha256: approvalReview.invocationSha256,
        ...(expectedPlanHash === undefined ? {} : { expectedPlanHash })
      })
      : approvalReview.alreadyApproved === true
      ? conversationClient.resumeApproved(handle, {
        requestId: approvalReview.requestId, invocationId: approvalReview.invocationId
      })
      : conversationClient.approve(handle, {
        invocationId: approvalReview.invocation.invocationId,
        expectedInvocationSha256: approvalReview.invocationSha256,
        ...(expectedPlanHash === undefined ? {} : { expectedPlanHash })
      });
    continuation.catch((cause) => {
      if (!isMounted() || cause?.name === "AbortError") return;
      if (cause?.code === "conversation.approval_already_saved") resetApproval();
      error.dataset.local = "true";
      showError(cause instanceof Error ? cause.message : "Exact approval could not be reconciled");
      reportBrowserError("conversation approval", cause);
    }).finally(() => {
      if (!isMounted()) return;
      approvalSubmitting = false;
      approve.textContent = approvalReview?.alreadyApproved === true
        ? "Continue approved request" : "Approve and continue";
      approve.disabled = approvalExpired() || (approvalReview?.alreadyApproved !== true && (approvalConfirm.disabled || !approvalConfirm.checked))
        || !cardOpen(latest);
    });
  });
  decline.addEventListener("click", () => {
    if (approvalSubmitting || approvalReview === null || approvalReview.alreadyApproved === true || approvalExpired() ||
      !cardOpen(latest)) return;
    approvalSubmitting = true;
    approve.disabled = true;
    decline.disabled = true;
    decline.textContent = "Declining...";
    delete error.dataset.local;
    clearError();
    const answer = approvalReview.held === true
      ? conversationClient.declineHeld(handle, {
        invocationId: approvalReview.invocation.invocationId,
        expectedInvocationSha256: approvalReview.invocationSha256
      })
      : conversationClient.decline(handle, {
        invocationId: approvalReview.invocation.invocationId,
        expectedInvocationSha256: approvalReview.invocationSha256
      });
    answer.catch((cause) => {
      if (!isMounted() || cause?.name === "AbortError") return;
      error.dataset.local = "true";
      showError(cause instanceof Error ? cause.message : "The decline could not be saved");
      reportBrowserError("conversation decline", cause);
    }).finally(() => {
      if (!isMounted()) return;
      approvalSubmitting = false;
      decline.textContent = "Decline";
      decline.disabled = approvalExpired() || !cardOpen(latest);
      approve.disabled = approvalExpired() || (approvalReview?.alreadyApproved !== true && (approvalConfirm.disabled || !approvalConfirm.checked))
        || !cardOpen(latest);
    });
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      composer.requestSubmit();
    }
  });
  // Resolves once the activity check that follows a re-read has settled, or when the attempt is ended.
  const waitForStarterActivityCheck = () => new Promise((resolve) => {
    let stopWaiting = null;
    let settled = false;
    const settle = () => {
      if (settled) return;
      settled = true;
      if (settleStarterWait === settle) settleStarterWait = null;
      if (stopWaiting) stopWaiting();
      resolve();
    };
    settleStarterWait = settle;
    stopWaiting = conversationClient.subscribe(handle, (snapshot) => {
      if (!["checking_activity", "reconciling"].includes(snapshot.phase)) settle();
    });
    if (settled) stopWaiting();
  });
  // BS1: this tab's copy can be stale. Another tab may already have sent the first message, so a starter re-reads
  // the chat and sends only while it is still empty. A failed re-read sends nothing.
  async function sendStarterPrompt(prompt) {
    if (tokenVault.isOpen() || starterPending || disposed || suspended || !isMounted() || latest.firstChatAvailable !== true
      || elements.connectionNotice.hidden === false || !latest.sendAllowed || prompt.length === 0) return;
    if (!previewOrigins.reportValidity()) return;
    if (new TextEncoder().encode(prompt).byteLength > CONVERSATION_CLIENT_LIMITS.maxPromptBytes) {
      sendPrompt(prompt, true, true);  // Shows the size error without sending.
      return;
    }
    const attemptEpoch = ++starterAttemptEpoch;
    const current = () => attemptEpoch === starterAttemptEpoch && !disposed && !suspended && isMounted();
    starterPending = true;
    delete error.dataset.local;
    clearError();
    updateComposer();
    try {
      const refreshed = await conversationClient.refresh(handle);
      if (!current()) return;
      // refresh() returns the client's handle, not a snapshot; read the snapshot it now publishes.
      const fresh = refreshed && typeof refreshed.sendAllowed === "boolean" ? refreshed : conversationClient.state(handle);
      latest = fresh;
      if (["checking_activity", "reconciling"].includes(latest.phase)) {
        await waitForStarterActivityCheck();
        if (!current()) return;
        latest = conversationClient.state(handle);
      }
      if (elements.connectionNotice.hidden === false || latest.firstChatAvailable !== true || latest.sendAllowed !== true) return;
      starterPending = false;
      sendPrompt(prompt, true, true);
    } catch (cause) {
      if (attemptEpoch !== starterAttemptEpoch || disposed || !isMounted() || cause?.name === "AbortError") return;
      error.dataset.local = "true";
      showError(cause instanceof Error ? cause.message : "This chat could not be checked, so the starter was not sent");
      reportBrowserError("conversation starter refresh", cause);
    } finally {
      if (attemptEpoch === starterAttemptEpoch) {
        starterPending = false;
        if (!disposed && isMounted()) updateComposer();
      }
    }
  }
  function sendPrompt(prompt, fromStarter = false, starterChecked = false, reviewed = null) {
    if (applicationClient.isUiOutdated()) {
      error.dataset.local = "true";
      showError(UI_OUTDATED_SEND_ERROR);
      return;
    }
    if (fromStarter && !starterChecked) {
      void sendStarterPrompt(prompt);
      return;
    }
    if (tokenVault.isOpen() || (fromStarter && !latest.firstChatAvailable)) return;
    const bytes = new TextEncoder().encode(prompt).byteLength;
    const mode = typeof admitMode === "function"
      ? admitMode()
      : (typeof composerCanSend === "function"
        ? (composerCanSend() ? (latest.sendAllowed ? "send" : latest.queueAllowed ? "queue" : null) : null)
        : (latest.sendAllowed ? "send" : latest.queueAllowed ? "queue" : null));
    if (!mode || prompt.length === 0 || (fromStarter && mode !== "send")) return;
    if (!previewOrigins.reportValidity()) return;
    if (bytes > CONVERSATION_CLIENT_LIMITS.maxPromptBytes) {
      error.dataset.local = "true";
      showError(`Message exceeds the ${CONVERSATION_CLIENT_LIMITS.maxPromptBytes.toLocaleString()}-byte durable limit.`);
      return;
    }
    // Pause before anything is sent when the message looks like it holds a token.
    if (!fromStarter && !reviewed && tokenVault.intercept(input.value)) return;
    delete error.dataset.local;
    clearError();
    const before = conversationClient.state?.(handle) ?? latest;
    const submittedBuildLimit = allowBuild.checked ? Number(buildLimit.value) : null;
    const afterIntake = reviewed?.afterIntake ?? [];
    const reviewedDigests = reviewed?.reviewedSecretSha256 ?? [];
    const supersede = mode === "send" && ["queued", "held"].includes(before.followUp?.state) ? before.followUp.slotId : null;
    const keptSlot = typeof slotRec === "undefined" ? null : slotRec;
    if (supersede && typeof slotRec !== "undefined") slotRec = null;
    const consensusOverridePayload = typeof consensusRequestOverride === "function" && typeof consensusOverrideSelect !== "undefined"
      ? consensusRequestOverride(consensusOverrideSelect.value)
      : null;
    const sendOpts = {
      ...(reviewedDigests.length ? { reviewedSecretSha256: reviewedDigests } : {}),
      ...(supersede !== null ? { supersedeSlotId: supersede } : {}),
      ...(consensusOverridePayload !== null ? { consensus: consensusOverridePayload } : {}),
    };
    if (consensusOverridePayload !== null && typeof consensusOverrideSelect !== "undefined") {
      consensusOverrideSelect.value = "inherit";
    }
    const operation = mode === "queue"
      ? conversationClient.queueFollowUp(handle, renderState, prompt, afterIntake, {
        ...(reviewedDigests.length ? { reviewedSecretSha256: reviewedDigests } : {}),
        isOwnerActive: () => !disposed && !suspended && isMounted(),
      })
      : (Object.keys(sendOpts).length
        ? conversationClient.send(handle, prompt, afterIntake, sendOpts)
        : conversationClient.send(handle, prompt, afterIntake));
    const now = conversationClient.state?.(handle) ?? latest;
    const acceptedId = mode === "queue"
      ? (before.followUp === null && now.followUp?.state === "queued" ? now.followUp.slotId : null)
      : (before.activeTurn === null && now.activeTurn
        ? now.activeTurn.requestId
        : (now.lastSendRejected === true ? null : ""));
    let rec = null;
    if (acceptedId === null) {
      slotRec = keptSlot;
    } else {
      const masked = mode === "queue" ? now.followUp.prompt : (now.activeTurn?.prompt ?? prompt);
      rec = {
        id: acceptedId,
        masked,
        safe: reviewed?.recoveryDraft ?? masked,
        build: submittedBuildLimit,
        optEdit: false,
        done: false,
        last: "queued",
      };
      if (mode === "queue" && typeof slotRec !== "undefined") slotRec = rec;
      else if (typeof sendRec !== "undefined") sendRec = rec;
      allowBuild.checked = false;
      if (typeof buildHelp !== "undefined") buildLimit.hidden = buildHelp.hidden = savedReview.hidden = true;
      if (acceptedId === "" && typeof saveBuildOptions === "function") saveBuildOptions();
      if (!fromStarter) {
        input.value = "";
        conversationClient.setDraft(handle, "");
      } else {
        input.focus();
      }
    }
    updateComposer();
    operation.catch((cause) => {
      if (cause?.name === "AbortError") return;
      if (rec && mode === "send") applyRecovery(rec);
      if (disposed || !isMounted()) return;
      showError(cause instanceof Error ? cause.message : "Message delivery failed");
      reportBrowserError("conversation send", cause);
    });
  }
  composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendPrompt(input.value.trim());
  });
  const readChatSelection = async () => {
    if (disposed || suspended || !isMounted()) return;
    chatModelRead?.abort();
    const controller = new AbortController();
    chatModelRead = controller;
    const readStartedIdle = renderedActiveRequestId === null;
    try {
      const query = new URLSearchParams({ action: "model_selection", capsule_id: capsule.capsuleId });
      const result = await applicationClient.invoke(`/orchestrators?${query}`, { method: "GET", signal: controller.signal });
      if (controller.signal.aborted || !isMounted() || result?.schema_version !== 1 || result.capsule_id !== capsule.capsuleId) return;
      loadedChat = conversationSelectedModel(result);
      // CLI2: a turn sent while this read was in flight started on the selection it returns, not the older one.
      if (readStartedIdle && renderedActiveRequestId !== null) activeStartModel = loadedChat;
      const [name, reasoning] = replyModelParts(loadedChat);
      loadedModel.textContent = name ? [name, reasoning?.slice("Reasoning: ".length)].filter(Boolean).join(" · ") : "";
      loadedModel.title = loadedChat?.observedModel ?? "";
      loadedModel.hidden = !name;
    } catch { /* The header is an advisory read. An active turn still reports its own model. */ }
    finally { if (chatModelRead === controller) chatModelRead = null; }
  };
  refresh.addEventListener("click", () => {
    delete error.dataset.local;
    clearError();
    routingPreflight.check();
    readChatSelection();
    readPermissionLevel();
    conversationClient.refresh(handle).catch((cause) => {
      if (!isMounted() || cause?.name === "AbortError") return;
      showError(cause instanceof Error ? cause.message : "Conversation refresh failed");
      reportBrowserError("conversation refresh", cause);
    });
  });
  older.addEventListener("click", () => {
    if (older.dataset.searchArchive === "true") { navigate("work", "history"); return; }
    delete error.dataset.local;
    clearError();
    conversationClient.loadOlder(handle).catch((cause) => {
      if (!isMounted() || cause?.name === "AbortError") return;
      showError(cause instanceof Error ? cause.message : "Earlier messages could not be loaded");
      reportBrowserError("conversation history", cause);
    });
  });
  // Stop returns this view's own message (safe draft) to an empty composer; a queued/held slot returns via renderState.
  stop.addEventListener("click", () => {
    if (["queued", "held"].includes(latest.followUp?.state)) return;
    const rec = sendRec;
    if (rec && latest.activeTurn?.requestId === rec.id) {
      applyRecovery(rec);
      input.focus?.();
      return;
    }
    const prompt = latest.activeTurn?.prompt;
    if (typeof prompt !== "string" || input.value.length !== 0) return;
    input.value = prompt;
    conversationClient.setDraft(handle, prompt);
    updateComposer();
    input.focus?.();
  });
  stop.addEventListener("click", () => {
    delete error.dataset.local;
    clearError();
    conversationClient.cancel(handle).catch((cause) => {
      if (!isMounted() || cause?.name === "AbortError") return;
      showError(conversationClient.state(handle).error?.message ||
        (cause instanceof Error ? cause.message : "Turn cancellation failed"));
      reportBrowserError("conversation cancellation", cause);
    });
  });

  const unsubscribe = conversationClient.subscribe(handle, renderState);
  const unsubscribeUiOutdated = applicationClient.onUiOutdated(updateComposer);
  let stopWatchingActivity = null;
  const routingPreflight = createConversationRoutingPreflight({
    invoke: (path, options) => applicationClient.invoke(path, options),
    capsuleId: capsule.capsuleId, sessionId: capsule.sessionId,
    isMounted: () => !disposed && !suspended && isMounted(),
    onState: (state) => {
      routingMessage.textContent = state.message;
      routingNotice.hidden = !state.message;
      reviewRouting.hidden = !state.requiresUpdate && !state.reviewAvailable;
    }
  });
  const routingVisibilityChanged = () => {
    if (!document.hidden && !suspended) {
      routingPreflight.check();
      readChatSelection();
      readPermissionLevel();
    }
  };
  document.addEventListener("visibilitychange", routingVisibilityChanged);
  const stopActivityWatch = () => {
    const stopWatching = stopWatchingActivity;
    stopWatchingActivity = null;
    if (stopWatching) stopWatching();
  };
  const syncActivityWatch = () => {
    if (disposed || suspended || !isMounted() || document.hidden) {
      stopActivityWatch();
      return;
    }
    if (stopWatchingActivity === null) {
      stopWatchingActivity = conversationClient.watchActivity(handle);
    }
  };
  document.addEventListener("visibilitychange", syncActivityWatch);
  const cleanup = () => {
    if (disposed) return;
    disposed = true;
    const f = followUpNow();
    const rec = slotRec;
    if (["queued", "held"].includes(f?.state)) {
      if (f.state === "queued") conversationClient.followUpAction(handle, f.slotId, "hold");
      conversationClient.followUpAction(handle, f.slotId, "recover");
      if (rec?.id === f.slotId && !input.value) conversationClient.setDraft(handle, rec.safe);
      if (rec?.optEdit) conversationClient.setIsolatedBuildDraft(handle, allowBuild.checked ? Number(buildLimit.value) : null);
    }
    suspendedSlotId = null;
    invalidateStarterAttempt();
    tokenVault.dispose();
    document.removeEventListener("visibilitychange", syncActivityWatch);
    document.removeEventListener("visibilitychange", routingVisibilityChanged);
    routingPreflight.dispose();
    chatModelRead?.abort();
    unsubscribe();
    unsubscribeUiOutdated();
    stopActivityWatch();
    activity.dispose();
    modelSwitch?.dispose();
    clearApprovalTimer();
    approvalInspector.close();
  };
  cleanup.suspend = () => {
    suspended = true;
    const f = followUpNow();
    if (!checkpointPending && f?.state === "queued") {
      conversationClient.followUpAction(handle, f.slotId, "hold");
      suspendedSlotId = f.slotId;
    }
    invalidateStarterAttempt();
    tokenVault.close();
    routingPreflight.suspend();
    chatModelRead?.abort();
    stopActivityWatch();
  };
  cleanup.resume = () => {
    suspended = false;
    const resumeId = suspendedSlotId;
    suspendedSlotId = null;
    if (!checkpointPending && resumeId) {
      const f = followUpNow();
      if (f?.slotId === resumeId && f.state === "held") {
        conversationClient.followUpAction(handle, resumeId, "resume");
      }
    }
    invalidateStarterAttempt();
    applySetupDraft();
    updateComposer();
    routingPreflight.check();
    readChatSelection();
    readPermissionLevel();
    syncActivityWatch();
  };
  cleanup.onProductState = updateConnectionControls;
  routingPreflight.check();
  readChatSelection();
  readPermissionLevel();
  syncActivityWatch();
  return cleanup;
}

// Source320a: after a restart the first read of a long conversation can outlast the page's time limit or hit a
// transient startup status (502/503/504). That read changes nothing, so a transient open failure is asked again,
// a few times, each after a longer wait. Any other failure, or the last retry, is thrown as before.
const CONVERSATION_OPEN_WAITS_MS = Object.freeze([2000, 5000, 10000]);
function isTransientConversationOpenError(error) {
  return error?.name !== "AbortError" && (
    error?.code === "ui.request_timeout" ||
    error?.code === "ui.transport_error" ||
    error?.code === "ui.network_error" ||
    error?.status === 502 || error?.status === 503 || error?.status === 504
  );
}
async function openConversationPatiently(open, { signal = null, waits = CONVERSATION_OPEN_WAITS_MS,
  wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); }) } = {}) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await open();
    } catch (error) {
      const retryable = error?.name !== "AbortError" && (
        error?.code === "ui.request_timeout" ||
        error?.code === "ui.transport_error" ||
        error?.code === "ui.network_error" ||
        error?.status === 502 || error?.status === 503 || error?.status === 504
      );
      if (!retryable || attempt >= waits.length || signal?.aborted) throw error;
      await wait(waits[attempt]);
      if (signal?.aborted) throw error;
    }
  }
}

function renderConversationFoundation() {
  const stack = element("section", "orchestrator-workspace-stack");
  const target = element("div", "conversation-mount");
  const stage = element("div");
  const companion = mountChatCanvas({
    stage,
    conversation: target,
    loadCanvas: async () => {
      const module = await import("./canvas-workspace.js");
      return module.createCanvasWorkspaceRenderer(canvasWorkspaceDependencies);
    },
    openWorkspace: () => navigate("chat", "canvas"),
    storage: globalThis.localStorage,
    initialLayout: uiState.dashboard.canvasLayout,
    onLayoutChange: (mode) => saveDashboardPref("appearance.canvas_layout", "canvasLayout", mode, "Canvas layout updated.")
  });
  const loading = element("section", "conversation-panel conversation-loading");
  loading.append(
    element("span", "panel-kicker", "CONVERSATION"),
    element("h2", "", "Opening conversation…"),
    element("p", "", "Loading this agent and its saved messages.")
  );
  target.append(loading);
  stack.append(orchestratorSelector(), stage);
  // A full remount replaces the focused composer; remember it so the mounted one can take focus back.
  const priorPrompt = document.activeElement;
  const composerFocus = priorPrompt?.id === "conversation-prompt" && elements.workspacePanel.contains(priorPrompt)
    ? { start: priorPrompt.selectionStart, end: priorPrompt.selectionEnd, direction: priorPrompt.selectionDirection }
    : null;
  elements.workspacePanel.replaceChildren(stack);

  const capsuleId = uiState.selectedCapsuleId;
  const controller = new AbortController();
  let mounted = true;
  let suspended = false;
  let autoRecoverPending = false;
  let autoRecoverTimer = null;
  let unmountHandle = () => {};
  const clearAutoRecoverTimer = () => {
    if (autoRecoverTimer !== null) {
      clearTimeout(autoRecoverTimer);
      autoRecoverTimer = null;
    }
  };
  const armAutoRecoverTimer = () => {
    if (!autoRecoverPending || !mounted || suspended || autoRecoverTimer !== null) return;
    autoRecoverTimer = setTimeout(() => {
      autoRecoverTimer = null;
      if (!autoRecoverPending || !mounted || suspended) return;
      autoRecoverPending = false;
      rerenderCurrentWorkspace({ focusKey: null });
    }, 10000);
  };
  if (capsuleId === null) {
    loading.querySelector("h2").textContent = "Connecting to Rocko…";
  } else {
    openConversationPatiently(() => conversationClient.open(capsuleId, { signal: controller.signal }),
      { signal: controller.signal })
      .then((handle) => {
        if (!mounted || controller.signal.aborted) return;
        autoRecoverPending = false;
        clearAutoRecoverTimer();
        unmountHandle = mountConversationHandle(handle, target, () => mounted, companion.toggle);
        if (composerFocus && (!document.activeElement || document.activeElement === document.body)) {
          const prompt = target.querySelector("#conversation-prompt");
          if (prompt && !prompt.disabled) {
            prompt.focus({ preventScroll: true });
            const length = prompt.value.length;
            const clamp = (value) => Math.min(typeof value === "number" ? value : length, length);
            prompt.setSelectionRange(clamp(composerFocus.start), clamp(composerFocus.end), composerFocus.direction ?? "none");
          }
        }
      })
      .catch((error) => {
        if (!mounted || controller.signal.aborted || error?.name === "AbortError") return;
        reportBrowserError("conversation activation", error);
        const starting = error?.code === "conversation.capacity_exceeded";
        const transient = isTransientConversationOpenError(error);
        autoRecoverPending = transient;
        const failure = element("section", "conversation-panel conversation-loading conversation-unavailable");
        const retry = element("button", "button secondary", "Retry conversation");
        retry.type = "button";
        retry.dataset.focusKey = "conversation.retry";
        retry.addEventListener("click", () => {
          autoRecoverPending = false;
          clearAutoRecoverTimer();
          rerenderCurrentWorkspace({ focusKey: null });
        });
        const detail = starting
          ? "Your running chats are safe. Try again in a moment."
          : transient
            ? `${error instanceof Error ? error.message : "Conversation activation timed out."} Will retry automatically once Rocko finishes warming up.`
            : (error instanceof Error ? error.message : "Conversation activation failed");
        failure.append(
          element("span", "panel-kicker", "CONVERSATION UNAVAILABLE"),
          element("h2", "", starting ? "Several chats are starting at once." : "This retained conversation could not be opened."),
          element("p", "", detail),
          retry
        );
        target.replaceChildren(failure);
        if (transient) armAutoRecoverTimer();
      });
  }
  return {
    onProductState(state, previous) {
      if (autoRecoverPending && state.updatedAtMs !== previous?.updatedAtMs) {
        autoRecoverPending = false;
        clearAutoRecoverTimer();
        rerenderCurrentWorkspace({ focusKey: null });
        return;
      }
      unmountHandle.onProductState?.();
      if (state.updatedAtMs !== previous?.updatedAtMs) companion.onProductState();
    },
    suspend() {
      suspended = true;
      clearAutoRecoverTimer();
      unmountHandle.suspend?.();
      companion.suspend();
    },
    resume() {
      suspended = false;
      armAutoRecoverTimer();
      companion.resume();
      unmountHandle.resume?.();
    },
    dispose() {
      mounted = false;
      autoRecoverPending = false;
      clearAutoRecoverTimer();
      controller.abort();
      unmountHandle();
      companion.dispose();
    }
  };
}

function disposeActiveMount() {
  const mount = runtime.activeMount;
  runtime.activeMount = null;
  if (mount === null) return;
  try {
    mount.dispose();
  } catch (error) {
    reportBrowserError(`workspace disposal (${mount.key})`, error);
  }
}

function workspaceMount(result) {
  if (typeof result === "function") {
    return {
      dispose: result,
      suspend: () => {},
      resume: () => {},
      onProductState: null
    };
  }
  if (result === null || typeof result !== "object" || Array.isArray(result)) {
    return {
      dispose: () => {},
      suspend: () => {},
      resume: () => {},
      onProductState: null
    };
  }
  return {
    dispose: typeof result.dispose === "function" ? result.dispose : () => {},
    suspend: typeof result.suspend === "function" ? result.suspend : () => {},
    resume: typeof result.resume === "function" ? result.resume : () => {},
    onProductState: typeof result.onProductState === "function"
      ? result.onProductState
      : null
  };
}

function invokeActiveMountHook(name, ...args) {
  const mount = runtime.activeMount;
  const hook = mount?.[name];
  if (typeof hook !== "function") return false;
  try {
    hook(...args);
    return true;
  } catch (error) {
    reportBrowserError(`workspace ${name} (${mount.key})`, error);
    return false;
  }
}

function lazyWorkspaceFactory(load, factoryName, options, methods = null) {
  let factory = null;
  let pending = null;
  const mount = (method) => (...args) => {
    if (factory) return (method === null ? factory : factory[method])(...args);
    const loading = element("section", "panel workspace-module-loading");
    loading.setAttribute("role", "status");
    loading.append(element("span", "activity-indicator"), element("h2", "", "Opening workspace…"));
    options.panel().replaceChildren(loading);
    let mounted = true;
    let suspended = document.hidden;
    let inner = null;
    let lastProductState = null;
    if (!pending) {
      pending = load().then((module) => { factory = module[factoryName](options); })
        .catch((error) => { pending = null; throw error; });
    }
    pending.then(() => {
      if (!mounted || runtime.disposed) return;
      inner = workspaceMount((method === null ? factory : factory[method])(...args));
      if (suspended) inner.suspend();
      // poll2 (Q2): the replay is the page's first load, a person opening it: never marked, whatever the snapshot's kind.
      if (lastProductState && inner.onProductState) {
        const [state, ...rest] = lastProductState;
        inner.onProductState(state ? { ...state, polled: false } : state, ...rest);
      }
    }).catch((error) => {
      if (!mounted || runtime.disposed) return;
      reportBrowserError("workspace loading", error);
      const retry = element("button", "button secondary", "Retry");
      retry.type = "button";
      retry.addEventListener("click", () => rerenderCurrentWorkspace());
      loading.replaceChildren(element("h2", "", "Workspace could not open"),
        element("p", "", "The interface module could not load. Check the connection and retry."), retry);
    });
    return {
      dispose() { mounted = false; inner?.dispose(); },
      suspend() { suspended = true; inner?.suspend(); },
      resume() { suspended = false; inner?.resume(); },
      onProductState(...state) {
        lastProductState = state;
        if (inner?.onProductState) inner.onProductState(...state);
        else if (inner) rerenderCurrentWorkspace();
      }
    };
  };
  return methods === null ? mount(null) : Object.fromEntries(methods.map((method) => [method, mount(method)]));
}

const creativeWorkspaceRenderers = lazyWorkspaceFactory(() => import("./creative-workspaces.js"), "createCreativeWorkspaceRenderers", {
  panel: () => elements.workspacePanel,
  apiClient,
  ttsClient,
  artifactClient,
  ttsLimits: TTS_CLIENT_LIMITS,
  applicationClient,
  omniClient,
  comfyClient,
  vmeClient,
  navigate,
  selectedArtifactId: () => uiState.media.selectedArtifactId,
  makeIdentity: browserCommandId,
  notify: recordFeedback,
  storage: globalThis.localStorage,
  reportError: reportBrowserError
}, ["speech", "visual", "audio", "text", "workflows"]);
const finishWorkspaceRenderer = lazyWorkspaceFactory(() => import("./finish-workspace.js"), "createFinishWorkspaceRenderer", {
  panel: () => elements.workspacePanel,
  selectedArtifactId: () => uiState.media.selectedArtifactId,
  client: mediaProcessClient,
  artifactClient,
  effects: MEDIA_AUDIO_EFFECTS,
  limits: MEDIA_PROCESS_CLIENT_LIMITS,
  makeIdentity: browserCommandId,
  notify: recordFeedback,
  reportError: reportBrowserError
});
const projectWorkspaceRenderers = lazyWorkspaceFactory(() => import("./project-workspaces.js"), "createProjectWorkspaceRenderers", {
  panel: () => elements.workspacePanel,
  client: vmeClient,
  apiClient,
  applicationClient,
  limits: VME_CLIENT_LIMITS,
  artifactClient,
  selectedArtifactId: () => uiState.media.selectedArtifactId,
  setSelectedArtifactId: (artifactId) => { uiState.media.selectedArtifactId = artifactId; },
  readAudioPeaks: (artifactId, options) => mediaProcessClient.readAudioPeaks(artifactId, options),
  navigate,
  makeIdentity: browserCommandId,
  notify: recordFeedback,
  reportError: reportBrowserError
}, ["all", "video", "deliverables"]);
const modelWorkspaceRenderers = lazyWorkspaceFactory(() => import("./model-workspaces.js"), "createModelWorkspaceRenderers", {
  panel: () => elements.workspacePanel,
  applicationClient,
  apiClient,
  componentsClient,
  prepareChat: (prompt) => {
    const master = uiState.masterCapsuleId;
    if (!setupChatBridge.stage(master, prompt)) return false;
    uiState.selectedCapsuleId = master;
    uiState.selectedCapsuleIdentity = uiState.capsules.find(row => row.capsule_id === master) || null;
    navigate("chat", "conversation");
    return true;
  },
  consumeModelSearch: () => { const query = uiState.pendingModelSearch; uiState.pendingModelSearch = null; return query; },
  consumeModelSource: () => { const source = uiState.pendingModelSource; uiState.pendingModelSource = null; return source; },
  consumeModelUrl: () => { const source = uiState.pendingModelUrl; uiState.pendingModelUrl = null; return source; },
  navigate,
  makeIdentity: browserCommandId,
  notify: recordFeedback,
  storage: globalThis.localStorage,
  reportError: reportBrowserError
}, ["connect", "library", "load", "lmstudio", "loaded", "connections", "capacity", "engines", "playground"]);
const orchestratorWorkspaceRenderers = lazyWorkspaceFactory(() => import("./orchestrator-workspaces.js"), "createOrchestratorWorkspaceRenderers", {
  panel: () => elements.workspacePanel,
  getSelectedCapsuleId: () => uiState.selectedCapsuleId,
  openRolePacks: (capsuleId) => {
    uiState.rolePacksCapsuleId = capsuleId;
    navigate("work", "role_packs");
  },
  getSelectedWorkflowId: (capsuleId) => uiState.workflowToView?.capsuleId === capsuleId
    ? uiState.workflowToView.workflowId : "",
  selectWorkflow: (capsuleId, workflowId) => { uiState.workflowToView = { capsuleId, workflowId }; },
  openWorkflow: (capsuleId, workflowId) => {
    uiState.selectedCapsuleId = capsuleId;
    // Directory supplies navigation identity only. Process rechecks exact owner access.
    uiState.selectedCapsuleIdentity = { capsule_id: capsuleId, name: capsuleId };
    uiState.workflowToView = { capsuleId, workflowId };
    rerenderCurrentWorkspace();
  },
  getProcessScroll: () => document.getElementById("workspace")?.scrollTop ?? 0,
  setProcessScroll: (value) => { const workspace = document.getElementById("workspace"); if (workspace) workspace.scrollTop = value; },
  orchestratorSelector,
  navigate,
  applicationClient,
  apiClient,
  orchestratorClient,
  conversationClient,
  canvasClient,
  operationsClient,
  governanceClient,
  artifactClient,
  productStateClient,
  makeIdentity: browserCommandId,
  notify: recordFeedback,
  reportError: reportBrowserError
}, ["process", "team", "context", "artifacts", "evidence", "manage"]);
function openWorkspaceFileInCanvas(file) {
  if (!file || typeof file !== 'object' || Array.isArray(file)
      || Object.keys(file).sort().join(',') !== 'expected_sha256,experiment_id,path'
      || typeof file.experiment_id !== 'string' || !file.experiment_id || file.experiment_id.length > 256
      || /[\u0000-\u0020\u007f]/u.test(file.experiment_id)
      || typeof file.path !== 'string' || !file.path || new TextEncoder().encode(file.path).length > 1024
      || /[\u0000-\u001f\u007f]/u.test(file.path) || !/^[0-9a-f]{64}$/.test(file.expected_sha256)) {
    throw new TypeError('Select a saved copy file with its current identity.');
  }
  uiState.pendingCanvasFile = { ...file };
  navigate('chat', 'canvas');
}

function takeCanvasWorkspaceFile() {
  const file = uiState.pendingCanvasFile;
  uiState.pendingCanvasFile = null;
  return file;
}

const workOperationsWorkspaceRenderers = lazyWorkspaceFactory(() => import("./work-operations-workspaces.js"), "createWorkOperationsWorkspaceRenderers", {
  panel: () => elements.workspacePanel,
  applicationClient,
  operationsClient,
  componentsClient,
  apiClient,
  governanceClient,
  makeIdentity: browserCommandId,
  notify: recordFeedback,
  navigate,
  selectCapsule: (capsuleId) => { uiState.selectedCapsuleId = capsuleId; },
  openFileInCanvas: openWorkspaceFileInCanvas,
  reportError: reportBrowserError
}, ["workers", "schedules", "history", "evaluate", "training", "respond", "govern", "logs"]);
const settingsWorkspaceRenderers = lazyWorkspaceFactory(() => import("./settings-workspaces.js"), "createSettingsWorkspaceRenderers", {
  panel: () => elements.workspacePanel,
  navigate,
  reportError: reportBrowserError,
  apiClient,
  componentsClient,
  settingsClient,
  operationsClient,
  applicationClient,
  notify: recordFeedback,
  settingsScopes: SETTINGS_SCOPES,
  getAgentChoices: () => uiState.capsules.map(row => ({ id: row.capsule_id, name: capsuleLabel(row) })),
  runtimeUpdateClient, runtimeUpdateMonitor,
  shutdown: openShutdownDialog  // The Storage panel's "Close Agent Rocko and shrink now".
}, ["intelligence", "creation", "system", "advanced"]);
const canvasWorkspaceDependencies = {
  panel: () => elements.workspacePanel,
  getSelectedCapsuleId: () => uiState.selectedCapsuleId,
  orchestratorSelector,
  workspaceRegistry,
  canvasClient,
  artifactClient,
  selectedArtifactId: () => uiState.media.selectedArtifactId,
  takeWorkspaceFile: takeCanvasWorkspaceFile,
  applicationClient,
  makeIdentity: browserCommandId,
  openBrowserSetup: () => navigate("models", "install", { componentId: "tools.browser-control" }),
  notify: recordFeedback,
  reportError: reportBrowserError
};
const canvasWorkspaceRenderer = lazyWorkspaceFactory(() => import("./canvas-workspace.js"), "createCanvasWorkspaceRenderer", canvasWorkspaceDependencies);

const welcomeWorkspaceRenderer = lazyWorkspaceFactory(() => import("./welcome-workspace.js"), "createWelcomeWorkspaceRenderer", {
  panel: () => elements.workspacePanel, applicationClient, makeIdentity: browserCommandId, navigate,
  getPreferences: () => ({ ready: uiState.settingsReady, saving: uiState.settingsSaving }),
  hideWelcome: () => setWelcomeVisible(false),
  prepareChat: (prompt) => {
    const master = uiState.masterCapsuleId;
    if (!setupChatBridge.stage(master, prompt)) return false;
    uiState.selectedCapsuleId = master;
    return true;
  }
});

const rolePacksRenderer = lazyWorkspaceFactory(() => import("./role-packs-panel.js"), "createRolePacksPanel", {
  panel: () => elements.workspacePanel,
  applicationClient,
  getRoles: () => uiState.capsules.map(({ capsule_id: id, name }) => ({ id, name })),
  getSelectedRole: () => uiState.rolePacksCapsuleId || uiState.selectedCapsuleId,
  selectRole: (capsuleId) => { uiState.rolePacksCapsuleId = capsuleId; }
});

const MOUNTED_WORKSPACE_RENDERERS = new Map([
  ["welcome.start", welcomeWorkspaceRenderer],
  ["home.overview", renderHome],
  ["work.active", renderWorkActive],
  ["work.orchestrators", renderWorkOrchestrators],
  ["work.workers", workOperationsWorkspaceRenderers.workers],
  ["work.schedules", workOperationsWorkspaceRenderers.schedules],
  ["work.inbox", renderWorkInbox],
  ["work.history", workOperationsWorkspaceRenderers.history],
  ["work.role_packs", rolePacksRenderer],
  ["operations.overview", renderOperationsOverview],
  ["operations.observe", renderOperationsObserve],
  ["operations.evaluate", workOperationsWorkspaceRenderers.evaluate],
  ["operations.training", workOperationsWorkspaceRenderers.training],
  ["operations.respond", workOperationsWorkspaceRenderers.respond],
  ["operations.govern", workOperationsWorkspaceRenderers.govern],
  ["operations.investigate", workOperationsWorkspaceRenderers.logs],
  ["api.server", renderApiServer],
  ["api.routes", renderApiRoutes],
  ["api.clients", renderApiClients],
  ["api.documentation", renderApiDocumentation],
  ["models.connect", modelWorkspaceRenderers.connect],
  ["models.library", modelWorkspaceRenderers.library],
  ["models.install", renderModelsInstall],
  ["models.load", modelWorkspaceRenderers.load],
  ["models.lmstudio", modelWorkspaceRenderers.lmstudio],
  ["models.loaded", modelWorkspaceRenderers.loaded],
  ["models.routes", renderModelsRoutes],
  ["models.connections", modelWorkspaceRenderers.connections],
  ["models.capacity", modelWorkspaceRenderers.capacity],
  ["models.engines", modelWorkspaceRenderers.engines],
  ["models.playground", modelWorkspaceRenderers.playground],
  ["create.studio", renderCreateStudio],
  ["create.speech", creativeWorkspaceRenderers.speech],
  ["create.visual", creativeWorkspaceRenderers.visual],
  ["create.audio", creativeWorkspaceRenderers.audio],
  ["create.text", creativeWorkspaceRenderers.text],
  ["create.finish", finishWorkspaceRenderer],
  ["create.workflows", creativeWorkspaceRenderers.workflows],
  ["media.library", renderMediaLibrary],
  ["media.player", renderMediaPlayer],
  ["media.lineage", renderMediaLineage],
  ["projects.all", projectWorkspaceRenderers.all],
  ["projects.video", projectWorkspaceRenderers.video],
  ["projects.deliverables", projectWorkspaceRenderers.deliverables],
  ["apps.installed", () => renderAppsWorkspace("installed")],
  ["apps.discover", () => renderAppsWorkspace("discover")],
  ["apps.publish", () => renderAppsWorkspace("publish")],
  ["settings.general", renderGeneralSettings],
  ["settings.appearance", renderAppearance],
  ["settings.intelligence", settingsWorkspaceRenderers.intelligence],
  ["settings.creation", settingsWorkspaceRenderers.creation],
  ["settings.system", settingsWorkspaceRenderers.system],
  ["settings.advanced", settingsWorkspaceRenderers.advanced]
]);
MOUNTED_WORKSPACE_RENDERERS.set("chat.canvas", canvasWorkspaceRenderer);
MOUNTED_WORKSPACE_RENDERERS.set("chat.conversation", renderConversationFoundation);
MOUNTED_WORKSPACE_RENDERERS.set("chat.process", orchestratorWorkspaceRenderers.process);
MOUNTED_WORKSPACE_RENDERERS.set("chat.team", orchestratorWorkspaceRenderers.team);
MOUNTED_WORKSPACE_RENDERERS.set("chat.context", orchestratorWorkspaceRenderers.context);
MOUNTED_WORKSPACE_RENDERERS.set("chat.artifacts", orchestratorWorkspaceRenderers.artifacts);
MOUNTED_WORKSPACE_RENDERERS.set("chat.evidence", orchestratorWorkspaceRenderers.evidence);
MOUNTED_WORKSPACE_RENDERERS.set("chat.manage", orchestratorWorkspaceRenderers.manage);

function renderAppsWorkspace(initialTab) {
  const consumedAppId = uiState.selectedAppId || null;
  uiState.selectedAppId = null;
  const resolved = resolveDashboardLayout(uiState.dashboard, window.innerWidth);
  const panel = createAppsPanel({
    client: applicationClient,
    initialTab,
    initialAppId: initialTab === "installed" ? consumedAppId : null,
    initialPublishAppId: initialTab === "publish" ? consumedAppId : null,
    theme: currentTheme(),
    density: uiState.density === "compact" ? "compact" : "comfortable",
    dashboardLevel: resolved.effectiveLevel,
    storage: globalThis.localStorage,
    navigate,
    notify(message) {
      const text = String(message || "").trim();
      if (!text) return;
      if (elements.routeAnnouncer) elements.routeAnnouncer.textContent = text;
      recordFeedback(text);
    },
  });
  elements.workspacePanel.replaceChildren(panel.element);
  return {
    setAppearance: (appearance) => panel.setAppearance?.(appearance),
    suspend: () => panel.suspend(),
    resume: () => panel.resume(),
    dispose: () => panel.dispose(),
  };
}

function renderWorkspace(workspace, tab) {
  disposeActiveMount();
  const key = `${workspace.id}.${tab.id}`;
  document.getElementById("workspace").dataset.workspaceId = workspace.id;
  document.getElementById("workspace").dataset.layout = key === "chat.conversation" ? "conversation" : key === "chat.canvas" ? "canvas" : key === "projects.video" ? "video" : "standard";
  const renderer = MOUNTED_WORKSPACE_RENDERERS.get(key);
  const result = renderer ? renderer(workspace, tab) : renderReserved(workspace, tab);
  runtime.activeMount = {
    key,
    ...workspaceMount(result)
  };
}

function currentWorkspaceFocusKey() {
  if (!elements.workspacePanel?.contains(document.activeElement)) return null;
  return document.activeElement?.dataset?.focusKey || null;
}

function restoreWorkspaceFocus(focusKey, selection = null) {
  if (focusKey === null) return;
  requestAnimationFrame(() => {
    if (runtime.disposed || !elements.workspacePanel) return;
    const replacement = Array.from(
      elements.workspacePanel.querySelectorAll("[data-focus-key]")
    ).find((candidate) => candidate.dataset.focusKey === focusKey);
    if (replacement && !replacement.matches(":disabled")) {
      replacement.focus({ preventScroll: true });
      if (selection && typeof replacement.selectionStart === "number") {
        replacement.setSelectionRange(selection.start, selection.end, selection.direction);
      }
    }
  });
}

function rerenderCurrentWorkspace({ focusKey = currentWorkspaceFocusKey() } = {}) {
  if (runtime.disposed || !elements.workspacePanel) return;
  const workspace = workspaceIndex.get(uiState.route.workspaceId);
  const tab = workspace?.tabs.find((candidate) => candidate.id === uiState.route.tabId);
  if (workspace && tab) renderWorkspace(workspace, tab);
  restoreWorkspaceFocus(focusKey);
  runtime.pendingApprovals?.update();
}

// Wave 14 (P1-3): a topbar button naming an approval card that waits in another chat (or in any chat while another
// page is open); pressing it opens that chat. It reads pending_approvals on its own light timer while the page is
// visible. A client without the read, or a failed read, leaves it hidden and changes nothing else.
function createPendingApprovalIndicator({ client, makeElement, currentChat, capsuleName, onOpen, isHidden = () => false,
  setTimeoutImpl = (fn, ms) => setTimeout(fn, ms), clearTimeoutImpl = (id) => clearTimeout(id), intervalMs = 15000 }) {
  const button = makeElement("button", "pending-approval-pill", "");
  button.type = "button";
  button.hidden = true;
  button.dataset.focusKey = "shell.pending-approval";
  let approvals = [];
  let target = null;
  let timer = null;
  let reading = null;
  let stopped = true;
  const update = () => {
    const visibleChat = currentChat();
    const waiting = approvals.filter((row) => row.capsule_id !== visibleChat);
    target = waiting[0] ?? null;
    button.hidden = target === null;
    if (target === null) return;
    const name = capsuleName(target.capsule_id);
    const chats = new Set(waiting.map((row) => row.capsule_id)).size;
    button.textContent = waiting.length === 1 ? `Approval waiting · ${name}` : `${waiting.length} approvals waiting`;
    const label = waiting.length === 1
      ? `An approval request is waiting in ${name}. Open that chat.`
      : `${waiting.length} approval requests are waiting in ${chats} chat${chats === 1 ? "" : "s"}. Open ${name}.`;
    button.title = label;
    button.setAttribute("aria-label", label);
  };
  const refresh = async () => {
    if (typeof client?.pendingApprovals !== "function") return;
    reading?.abort();
    const own = reading = new AbortController();
    let next = [];
    try {
      const value = await client.pendingApprovals({ signal: own.signal });
      next = Array.isArray(value?.approvals) ? value.approvals.filter((row) =>
        typeof row?.capsule_id === "string" && typeof row?.request_id === "string") : [];
    } catch (_error) {
      next = [];  // Unknown is shown as nothing waiting; each chat still shows its own card.
    }
    if (own !== reading) return;
    reading = null;
    approvals = next;
    update();
  };
  const schedule = () => {
    if (stopped || timer !== null) return;
    timer = setTimeoutImpl(async () => {
      timer = null;
      if (stopped) return;
      if (!isHidden()) await refresh();
      schedule();
    }, intervalMs);
  };
  button.addEventListener("click", () => {
    if (target === null) return;
    onOpen(target.capsule_id, target.request_id);
    update();
  });
  return {
    element: button,
    update,
    refresh,
    start() {
      if (!stopped) return;
      stopped = false;
      if (!isHidden()) void refresh();
      schedule();
    },
    stop() {
      stopped = true;
      if (timer !== null) clearTimeoutImpl(timer);
      timer = null;
      reading?.abort();
      reading = null;
    }
  };
}

function openPendingApprovalChat(capsuleId) {
  if (runtime.disposed) return;
  const onConversation = uiState.route.workspaceId === "chat" && uiState.route.tabId === "conversation";
  uiState.selectedCapsuleId = capsuleId;
  uiState.selectedCapsuleIdentity = uiState.capsules?.find((row) => row.capsule_id === capsuleId)
    || { capsule_id: capsuleId, name: capsuleId };
  navigate("chat", "conversation");
  if (onConversation) rerenderCurrentWorkspace();
}

function activateRoute(route) {
  const normalized = normalizeRoute(route.workspaceId, route.tabId);
  const workspace = workspaceIndex.get(normalized.workspaceId);
  const tab = workspace.tabs.find((candidate) => candidate.id === normalized.tabId);
  const restoreTabFocus = document.activeElement?.classList?.contains("secondary-tab") === true;
  uiState.route = normalized;
  uiState.lastTabs.set(workspace.id, tab.id);
  rememberRoute(normalized);

  setActiveNavigation(workspace.id);
  renderSecondaryNavigation(workspace, tab);
  elements.workspaceEyebrow.textContent = workspace.eyebrow;
  elements.workspaceTitle.textContent = workspace.label;
  elements.workspaceDescription.textContent = workspace.description;
  const workspaceHeader = elements.workspaceTitle.closest(".workspace-header");
  workspaceHeader?.querySelector(".workspace-page-guide")?.remove();
  const guide = createPageGuide(tab);
  if (guide) workspaceHeader?.append(guide);
  elements.topbarArea.textContent = workspace.label;
  elements.topbarTab.textContent = tab.label;
  runtime.pendingApprovals?.update();
  elements.routeAnnouncer.textContent = `${workspace.label}, ${tab.label}`;
  elements.workspacePanel.setAttribute("aria-labelledby", `tab-${workspace.id}-${tab.id}`);
  document.title = `${tab.label} \u00b7 ${workspace.label} \u00b7 Agent Rocko`;
  renderWorkspace(workspace, tab);
  if (restoreTabFocus) {
    requestAnimationFrame(() => {
      document.getElementById(`tab-${workspace.id}-${tab.id}`)?.focus();
    });
  }
}

function updateServiceState() {
  const notice = connectionNoticeState(
    uiState.productState,
    !elements.connectionNotice.hidden
  );
  elements.connectionNotice.hidden = !notice.visible;
  elements.connectionCheck.disabled = notice.disabled;
  const label = applicationHealthLabel();
  const ready = label === "Ready";
  const unavailable = label === "Unavailable" || label === "Settings unavailable";
  elements.serviceState.classList.toggle("ready", ready);
  elements.serviceState.classList.toggle("unavailable", unavailable);
  if (elements.serviceStateLabel.textContent !== label) {
    elements.serviceStateLabel.textContent = label;
  }
  if (elements.workspaceHeaderState) {
    const badge = elements.workspaceHeaderState.parentElement;
    if (badge) badge.hidden = ["ready", "refreshing"].includes(uiState.productState.status) && !uiState.productState.error && Boolean(uiState.productState.snapshot);
    if (uiState.productState.status === "error") {
      elements.workspaceHeaderState.textContent = uiState.productState.snapshot
        ? "Reconnecting \u00b7 showing last known status" : "Connection delayed \u00b7 retrying";
    } else if (uiState.productState.status === "suspended") {
      elements.workspaceHeaderState.textContent = "Updates paused while hidden";
    } else if (uiState.productState.status === "refreshing") {
      elements.workspaceHeaderState.textContent = uiState.productState.error === null
        ? "Updating status"
        : "Reconnecting \u00b7 showing last known status";
    } else {
      elements.workspaceHeaderState.textContent = uiState.productState.snapshot
        ? "Live updates"
        : "Connecting to live state";
    }
  }
}

function isOrchestratorCapsule(item) {
  return item?.entity_kind === "capsule" &&
    ["master_orchestrator", "sub_orchestrator"].includes(item.capsule_kind);
}

function capsuleDirectoryDisplaySignature() {
  return JSON.stringify([
    capsuleDirectorySignature(uiState.capsules),
    [...uiState.capsuleNames], uiState.capsuleNamesError,
    uiState.selectedCapsuleId,
    uiState.capsuleDirectory.status,
    uiState.capsuleDirectory.truncated,
    uiState.capsuleDirectory.continuationPages,
    uiState.capsuleDirectory.error,
    uiState.capsuleDirectory.providerHealth?.state || null,
    uiState.capsuleDirectory.providerHealth?.freshness || null,
    uiState.capsuleDirectory.providerHealth?.completeness || null,
    uiState.capsuleDirectory.providerHealth?.safe_error_code || null
  ]);
}

function capsuleDirectoryRouteVisible() {
  return ["welcome", "home", "chat"].includes(uiState.route.workspaceId) ||
    (uiState.route.workspaceId === "work" &&
      ["orchestrators", "inbox"].includes(uiState.route.tabId));
}

function refreshCapsuleDirectoryWorkspace(previousCapsuleId) {
  const sameProcess = uiState.route.workspaceId === "chat" && ["process", "conversation"].includes(uiState.route.tabId) &&
    previousCapsuleId !== null && previousCapsuleId === uiState.selectedCapsuleId;
  const selector = sameProcess && elements.workspacePanel?.querySelector(".orchestrator-bar");
  const focusKey = currentWorkspaceFocusKey();
  if (selector && invokeActiveMountHook("onProductState", uiState.productState, uiState.productState,
    { capsuleDirectoryChanged: true })) {
    // Keep the current owner's workflow selection, pending form and live poller.
    // A real owner change still disposes the old mount through the normal path.
    selector.replaceWith(orchestratorSelector());
    restoreWorkspaceFocus(focusKey);
    return;
  }
  rerenderCurrentWorkspace();
}

function capsuleDirectorySourceToken(section) {
  const watermark = section?.watermark;
  if (section?.health?.state !== "available" || section.health.freshness !== "fresh" ||
      section.omitted_item_count !== 0 || typeof watermark?.generation !== "string" ||
      !Number.isSafeInteger(watermark.revision) || watermark.revision < 0 ||
      typeof watermark.change_token !== "string" || !/^[0-9a-f]{64}$/.test(watermark.change_token)) return null;
  return JSON.stringify([watermark.generation, watermark.revision, watermark.change_token]);
}

async function readAuthorizedCapsuleNames(poll = false) {
  const { validateOrchestratorGraphSnapshot } = await import("./orchestrator-workspaces.js");
  const graph = validateOrchestratorGraphSnapshot(await applicationClient.invoke(
    "/orchestrators?action=snapshot&view=directory&time_format=decimal", {readOnly:true, timeoutMs:15000, poll: poll === true}));
  return new Map(graph.capsules.map(capsule => [capsule.capsule_id, capsule.name]));
}

// poll2: the names read is of the same kind as the directory read that found the graph changed.
function refreshCapsuleNames(section, poll = false) {
  const watermark = section?.watermark;
  if (!watermark || typeof watermark.generation !== "string" || !Number.isSafeInteger(watermark.revision)) return;
  const token = JSON.stringify([watermark.generation,watermark.revision,watermark.change_token]);
  if (token === runtime.capsuleNamesToken) return;
  runtime.capsuleNamesToken = token;
  // A changed graph may revoke a read_content grant. Clear its private labels
  // until the authorized read succeeds, rather than retain names on failure.
  uiState.capsuleNames.clear();
  // What the directory read has just displayed; refresh again only if the labels really change it.
  const displayedSignature = capsuleDirectoryDisplaySignature();
  runtime.capsuleNamesPromise = readAuthorizedCapsuleNames(poll === true).then(names => {
    if (runtime.disposed || token !== runtime.capsuleNamesToken) return;
    uiState.capsuleNames = names; uiState.capsuleNamesError = false;
  }).catch(() => {
    if (runtime.disposed || token !== runtime.capsuleNamesToken) return;
    uiState.capsuleNamesError = true;
  }).finally(() => {
    if (!runtime.disposed && token === runtime.capsuleNamesToken && capsuleDirectoryRouteVisible() &&
        capsuleDirectoryDisplaySignature() !== displayedSignature) {
      refreshCapsuleDirectoryWorkspace(uiState.selectedCapsuleId);
    }
  });
}

// poll1: continuation pages are of the same kind as the product-state read that caused them. poll is true when that
// read was the timer's: its every run, the first at start and on a returning tab included, and a refresh() that
// joined one in flight (each was marked before poll1). A refresh started for a person's action, with no timed read
// in flight, and the settings-recovery fallback leave the pages unmarked.
async function refreshCapsuleDirectory(snapshot, { poll = false } = {}) {
  const epoch = ++runtime.capsuleRefreshEpoch;
  const initial = snapshot?.supplemental?.["orchestrator-graph"];
  let sourceToken = capsuleDirectorySourceToken(initial);
  if (sourceToken !== null && sourceToken === runtime.capsuleDirectoryToken &&
      uiState.capsuleDirectory.status === "ready" && !uiState.capsuleDirectory.error &&
      !uiState.capsuleDirectory.truncated) return;
  runtime.capsuleDirectoryToken = null;
  const before = capsuleDirectoryDisplaySignature();
  const previousCapsuleId = uiState.selectedCapsuleId;
  const markError = () => {
    if (epoch !== runtime.capsuleRefreshEpoch || runtime.disposed) return;
    uiState.capsuleDirectory = {
      ...uiState.capsuleDirectory,
      status: "error",
      error: true
    };
    if (capsuleDirectoryRouteVisible()) refreshCapsuleDirectoryWorkspace(previousCapsuleId);
  };
  if (uiState.capsuleDirectory.status === "idle") {
    uiState.capsuleDirectory = {
      ...uiState.capsuleDirectory,
      status: "loading"
    };
  }
  if (!initial) {
    if (epoch === runtime.capsuleRefreshEpoch && !runtime.disposed) {
      uiState.capsules = [];
      uiState.capsuleNames.clear();
      runtime.capsuleNamesToken = null;
      uiState.selectedCapsuleId = null;
      uiState.capsuleDirectory = {
        status: "unavailable",
        truncated: false,
        continuationPages: 0,
        error: false,
        providerHealth: null
      };
      if (
        before !== capsuleDirectoryDisplaySignature() &&
        capsuleDirectoryRouteVisible()
      ) {
        refreshCapsuleDirectoryWorkspace(previousCapsuleId);
      }
    }
    return;
  }
  const byId = new Map();
  let hitCapsuleBound = false;
  const addItems = (items) => {
    let reachedAnotherEntity = false;
    for (const item of items) {
      if (item?.entity_kind !== "capsule") {
        reachedAnotherEntity = true;
        break;
      }
      if (isOrchestratorCapsule(item)) {
        if (byId.size < WORK_VIEW_LIMITS.maxCapsules) {
          byId.set(item.capsule_id, item);
        } else if (!byId.has(item.capsule_id)) {
          hitCapsuleBound = true;
        }
      }
    }
    return reachedAnotherEntity;
  };
  let reachedAnotherEntity = addItems(initial.items || []);
  let hasMore = Boolean(initial.page?.has_more);
  let afterItemId = initial.page?.next_item_id || null;
  let pageCount = 0;
  let providerHealth = initial.health || null;
  while (
    hasMore &&
    !reachedAnotherEntity &&
    afterItemId !== null &&
    byId.size < WORK_VIEW_LIMITS.maxCapsules &&
    pageCount < WORK_VIEW_LIMITS.maxCapsuleContinuationPages
  ) {
    let continuation;
    try {
      continuation = await productStateClient.readSupplementalPage(
        "orchestrator-graph",
        { afterItemId, limit: 99, poll: poll === true }
      );
    } catch (error) {
      if (error?.name !== "AbortError") markError();
      throw error;
    }
    if (epoch !== runtime.capsuleRefreshEpoch || runtime.disposed) return;
    const section = continuation.section;
    if (capsuleDirectorySourceToken(section) !== sourceToken) sourceToken = null;
    if (section.health?.state !== "available") providerHealth = section.health;
    reachedAnotherEntity = addItems(section.items || []);
    hasMore = Boolean(section.page?.has_more);
    const next = section.page?.next_item_id || null;
    if (next === afterItemId) {
      markError();
      throw new Error("Orchestrator directory cursor did not advance");
    }
    afterItemId = next;
    pageCount += 1;
  }
  if (epoch !== runtime.capsuleRefreshEpoch || runtime.disposed) return;
  const capsules = Array.from(byId.values()).sort((left, right) => {
    if (left.capsule_kind !== right.capsule_kind) {
      return left.capsule_kind === "master_orchestrator" ? -1 : 1;
    }
    return left.capsule_id.localeCompare(right.capsule_id);
  });
  uiState.capsules = capsules;
  if (!capsules.some((capsule) => capsule.capsule_id === uiState.selectedCapsuleId) &&
      uiState.selectedCapsuleIdentity?.capsule_id !== uiState.selectedCapsuleId) {
    uiState.selectedCapsuleId = capsules.find(
      (capsule) => capsule.capsule_kind === "master_orchestrator"
    )?.capsule_id || uiState.masterCapsuleId || null;
  }
  const truncated = hitCapsuleBound || (hasMore && !reachedAnotherEntity);
  uiState.capsuleDirectory = {
    status: providerHealth?.state === "unavailable"
      ? "unavailable"
      : truncated || providerHealth?.state === "partial"
        ? "partial"
        : "ready",
    truncated,
    continuationPages: pageCount,
    error: false,
    providerHealth
  };
  if (uiState.capsuleDirectory.status === "ready" && sourceToken !== null) {
    runtime.capsuleDirectoryToken = sourceToken;
  }
  // Publish the directory immediately. Optional private labels are fetched
  // once per graph watermark, without blocking navigation or other snapshots.
  refreshCapsuleNames(initial, poll === true);
  if (
    before !== capsuleDirectoryDisplaySignature() &&
    capsuleDirectoryRouteVisible()
  ) {
    refreshCapsuleDirectoryWorkspace(previousCapsuleId);
  }
}

function handleProductState(state, previous) {
  if (runtime.disposed) return;
  if (applicationClient.startupNotice && !runtime.sourceNoticeShown) {
    runtime.sourceNoticeShown = true;
    const notice = applicationClient.startupNotice;
    let shown = false;
    if (notice.startsWith("Running the installed version. ")) {
      try {
        shown = localStorage.getItem("ar.waitingSourceNotice") === notice;
        localStorage.setItem("ar.waitingSourceNotice", notice);
      } catch { /* The in-memory flag still covers this launch. */ }
    }
    if (!shown) recordFeedback(notice);
  }
  if (!runtime.sourceNoticeCleared && state.snapshot && !applicationClient.startupNotice?.startsWith("Running the installed version. ")) {
    runtime.sourceNoticeCleared = true;
    try { localStorage.removeItem("ar.waitingSourceNotice"); } catch { /* Storage is optional. */ }
  }
  const displayChanged = productStateDisplaySignature(state) !==
    productStateDisplaySignature(previous);
  uiState.productState = state;
  maybeRecoverStartupSettings();
  maybeDiscoverStartupOrchestrator();
  updateServiceState();
  if (state.updatedAtMs !== previous?.updatedAtMs) updateProductTimestamp();
  const snapshotChanged = state.snapshot !== previous?.snapshot;
  if (snapshotChanged && state.snapshot !== null && !waitingForStartupSettingsRecovery()) {
    refreshCapsuleDirectory(state.snapshot, { poll: state.polled === true }).catch((error) => {
      if (error?.name !== "AbortError") reportBrowserError("orchestrator directory", error);
    });
  }
  if (uiState.route.workspaceId === "chat" && (
    displayChanged
    || state.status !== previous?.status
    || state.error !== previous?.error
    || state.updatedAtMs !== previous?.updatedAtMs
  )) {
    invokeActiveMountHook("onProductState", state, previous);
  }
  if (["welcome", "create", "home", "work", "operations", "media"].includes(uiState.route.workspaceId)) {
    const handledByMount = (displayChanged || snapshotChanged) && invokeActiveMountHook(
      "onProductState",
      state,
      previous,
      { displayChanged, snapshotChanged }
    );
    if (displayChanged && !handledByMount) rerenderCurrentWorkspace();
  }
}

function recordFeedback(message, {jobId = "", needsAction = true, subjects = []} = {}) {
  if (runtime.disposed || !elements.feedbackHistory) return;
  const text = String(message).slice(0, 4096);
  const observed = new Date();
  const observedLabel = observed.toLocaleString([], {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"
  });
  const item = element("li", "feedback-entry");
  if (jobId) item.title = jobId;
  const covered = Array.isArray(subjects) ? subjects.filter(subject => typeof subject === "string") : [];
  if (covered.length) item.dataset.subjects = covered.join(" ");
  const timestamp = element("time", "", observedLabel);
  timestamp.dateTime = observed.toISOString();
  item.append(timestamp, element("span", "", text));
  const region = elements.feedbackRegion;
  const first = elements.feedbackHistory.firstElementChild;
  // A newer outcome of the same action on every component of the shown action notice resolves it (CX6):
  // it takes the topbar and the older notice stays in history. Unrelated notices never displace it.
  const supersedes = Boolean(first?.dataset.subjects) && covered.length > 0 &&
    first.dataset.subjects.split(" ").every(subject => covered.includes(subject));
  const keepAction = first && !needsAction && !supersedes && elements.feedbackSnooze.dataset.needsAction === "true" &&
    (region.open || region.dataset.unread === "true" || feedbackReminder !== null);
  if (keepAction) first.after(item);
  else elements.feedbackHistory.prepend(item);
  while (elements.feedbackHistory.childElementCount > MAX_FEEDBACK_ENTRIES) {
    elements.feedbackHistory.lastElementChild.remove();
  }
  if (keepAction) return;
  // A new notice shows its text in the topbar until it is opened.
  clearTimeout(feedbackReminder);
  feedbackReminder = null;
  elements.feedbackRegion.dataset.unread = "true";
  elements.feedbackSnooze.dataset.needsAction = String(needsAction);
  elements.feedbackSnooze.textContent = needsAction ? "Remind me later" : "OK";
  elements.feedbackLatest.textContent = text;
  elements.feedbackTime.textContent = observedLabel;
  elements.feedbackTime.dateTime = timestamp.dateTime;
  elements.feedbackRegion.hidden = false;
}

function openShutdownDialog() {
  elements.shutdownStatus.textContent = "";
  elements.shutdownConfirm.disabled = false;
  if (typeof elements.shutdownDialog.showModal === "function") {
    elements.shutdownDialog.showModal();
  } else if (window.confirm("Stop Agent Rocko and all of its running work?")) {
    requestShutdown();
  }
}

const SHUTDOWN_WAIT_MS = 180000;  // A clean stop can pass 15 s, and each part has its own limit.

async function requestShutdown() {
  elements.shutdownConfirm.disabled = true;
  elements.shutdownStatus.textContent = "Stopping all Agent Rocko processes...";
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), SHUTDOWN_WAIT_MS);
  try {
    await applicationClient.invoke("/system/shutdown", {
      method: "POST",
      body: { confirmation: "shutdown-agent-rocko" },
      timeoutMs: SHUTDOWN_WAIT_MS,
      signal: controller.signal
    });
    elements.shutdownStatus.textContent = "Stopped. Closing Agent Rocko...";
    disposeBrowserFoundation();
    if (typeof window.closeApp === "function") {
      try {
        await Promise.resolve(window.closeApp());
      } catch (closeError) {
        reportBrowserError("host window close", closeError);
        elements.shutdownStatus.textContent = "Agent Rocko stopped. This window can now be closed.";
      }
    } else {
      elements.shutdownStatus.textContent = "Agent Rocko stopped. This window can now be closed.";
    }
  } catch (error) {
    elements.shutdownConfirm.disabled = false;
    elements.shutdownStatus.textContent = error?.name === "AbortError"
      ? "Shutdown request timed out. Agent Rocko may still be stopping; check its status before retrying."
      : error instanceof Error ? error.message : "Shutdown failed";
  } finally {
    window.clearTimeout(timeout);
  }
}

function showUiOutdatedNotice() {
  if (uiOutdatedNotice) return;
  const notice = document.createElement("div");
  notice.className = "ui-outdated-notice";
  notice.id = "ui-outdated-notice";
  notice.setAttribute("role", "alert");
  const message = document.createElement("strong");
  message.textContent = UI_OUTDATED_NOTICE;
  const reload = document.createElement("button");
  reload.type = "button";
  reload.className = "button primary";
  reload.textContent = "Reload now";
  reload.addEventListener("click", () => window.location.reload());
  notice.append(message, reload);
  uiOutdatedNotice = notice;
  document.body.prepend(notice);
}

function cacheElements() {
  elements.primaryNavigation = document.getElementById("primary-navigation");
  elements.secondaryTabs = document.getElementById("secondary-tabs");
  runtime.secondaryTabVisibility = observeSelectedTabVisibility(elements.secondaryTabs);
  elements.connectionNotice = document.getElementById("connection-notice");
  elements.connectionCheck = document.getElementById("connection-check");
  elements.connectionCheck.addEventListener("click", () => {
    if (elements.connectionCheck.disabled) return;
    // The client publishes read errors; consume the rejection without a toast.
    void productStateClient.refresh().catch(() => {});
  });
  elements.workspacePanel = document.getElementById("workspace-panel");
  elements.workspaceEyebrow = document.getElementById("workspace-eyebrow");
  elements.workspaceTitle = document.getElementById("workspace-title");
  elements.workspaceDescription = document.getElementById("workspace-description");
  elements.routeAnnouncer = document.getElementById("route-announcer");
  elements.topbarArea = document.getElementById("topbar-area");
  elements.topbarTab = document.getElementById("topbar-tab");
  elements.serviceState = document.getElementById("service-state");
  elements.serviceStateLabel = document.getElementById("service-state-label");
  elements.workspaceHeaderState = document.querySelector("#workspace-header-state span");
  elements.navToggle = document.getElementById("nav-toggle");
  elements.sidebarCollapse = document.getElementById("sidebar-collapse");
  elements.navScrim = document.getElementById("nav-scrim");
  elements.primarySidebar = document.getElementById("primary-sidebar");
  elements.shutdownDialog = document.getElementById("shutdown-dialog");
  elements.shutdownConfirm = document.getElementById("shutdown-confirm");
  elements.shutdownStatus = document.getElementById("shutdown-status");
  elements.feedbackRegion = document.getElementById("workspace-feedback");
  elements.feedbackLatest = document.getElementById("feedback-latest");
  elements.feedbackTime = document.getElementById("feedback-time");
  elements.feedbackHistory = document.getElementById("feedback-history");
  elements.feedbackSnooze = document.getElementById("feedback-snooze");
  document.getElementById("feedback-clear").addEventListener("click", () => {
    clearTimeout(feedbackReminder);
    feedbackReminder = null;
    elements.feedbackHistory.replaceChildren();
    elements.feedbackLatest.textContent = "";
    elements.feedbackTime.textContent = "";
    elements.feedbackTime.removeAttribute("datetime");
    elements.feedbackRegion.hidden = true;
    elements.feedbackRegion.open = false;
    elements.workspacePanel.focus();
  });
  // App notices sit in the topbar. Opening them marks them read, which folds the text away until
  // the next notice; "Remind me later" folds it now and brings it back after an hour.
  const region = elements.feedbackRegion;
  const closeFeedback = (focusSummary = false) => {
    region.open = false;
    if (focusSummary) region.querySelector("summary").focus();
  };
  region.addEventListener("toggle", () => { if (region.open) region.dataset.unread = "false"; });
  region.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !region.open) return;
    event.preventDefault();
    event.stopPropagation();
    closeFeedback(true);
  });
  region.addEventListener("focusout", (event) => {
    if (event.relatedTarget && !region.contains(event.relatedTarget)) closeFeedback();
  });
  document.addEventListener("pointerdown", (event) => {
    if (region.open && !region.contains(event.target)) closeFeedback();
  });
  elements.feedbackSnooze.addEventListener("click", () => {
    clearTimeout(feedbackReminder);
    feedbackReminder = null;
    region.dataset.unread = "false";
    closeFeedback(true);
    if (elements.feedbackSnooze.dataset.needsAction === "false") return;
    feedbackReminder = setTimeout(() => {
      feedbackReminder = null;
      if (!runtime.disposed && !region.hidden) region.dataset.unread = "true";
    }, FEEDBACK_REMINDER_MS);
  });
}

function suspendBrowserFoundation() {
  runtimeUpdateMonitor.suspend();
  if (runtime.disposed) return;
  runtime.pendingApprovals?.stop();
  productStateClient.suspend();
  invokeActiveMountHook("suspend");
  try {
    workspaceRegistry.suspendAll();
  } catch (error) {
    reportBrowserError("workspace suspension", error);
  }
}

function resumeBrowserFoundation() {
  runtimeUpdateMonitor.resume();
  if (runtime.disposed || document.hidden) return;
  invokeActiveMountHook("resume");
  if (runtime.serverClientsStarted) {
    productStateClient.resume();
    runtime.pendingApprovals?.start();
    refreshSettings({ rerender: activeWorkspaceNeedsSettingsProjection() }).catch(() => {});
  }
  if (uiState.route.workspaceId === "chat" && uiState.route.tabId === "canvas") {
    rerenderCurrentWorkspace();
  }
}

function disposeBrowserFoundation() {
  runtimeUpdateMonitor.stop();
  if (runtime.disposed) return false;
  runtime.disposed = true;
  runtime.pendingApprovals?.stop();
  if (runtime.orchestratorDiscoveryTimer !== null) clearTimeout(runtime.orchestratorDiscoveryTimer);
  runtime.orchestratorDiscoveryTimer = null;
  newAgentDialog?.dispose();
  runtime.secondaryTabVisibility?.disconnect();
  uiState.pendingCanvasFile = null;
  runtime.capsuleRefreshEpoch += 1;
  disposeActiveMount();
  runtime.productUnsubscribe?.();
  runtime.productUnsubscribe = null;
  if (runtime.navigationMedia && runtime.navigationMediaListener) {
    runtime.navigationMedia.removeEventListener(
      "change",
      runtime.navigationMediaListener
    );
  }
  runtime.navigationMedia = null;
  runtime.navigationMediaListener = null;
  const disposals = [
    ["Product State client", () => productStateClient.dispose()],
    ["Settings client", () => settingsClient.dispose()],
    ["Conversation client", () => conversationClient.disposeAll()],
    ["workspace registry", () => workspaceRegistry.disposeAll()],
    ["Canvas client", () => canvasClient.dispose()],
    ["application client", () => applicationClient.dispose()]
  ];
  for (const [label, dispose] of disposals) {
    try {
      dispose();
    } catch (error) {
      reportBrowserError(`${label} disposal`, error);
    }
  }
  return true;
}

// Source188: a failed startup lookup of Rocko asks again (then every 8 s) until the server answers, so a slow restart
// never leaves the picker waiting for a reload.
const STARTUP_DISCOVERY_RETRY_MS = Object.freeze([500, 1000, 2000, 4000, 8000]);
async function initializeOrchestratorSelection(attempt = 0) {
  try {
    const capabilities = await orchestratorClient.capabilities();
    if (runtime.disposed) return;
    uiState.masterCapsuleId = capabilities.masterCapsuleId;
    if (uiState.selectedCapsuleId === null) {
      uiState.selectedCapsuleId = capabilities.masterCapsuleId;
      if (["home", "chat"].includes(uiState.route.workspaceId)) {
        rerenderCurrentWorkspace();
      }
    }
  } catch (error) {
    if (runtime.disposed || error?.name === "AbortError") return;
    if (attempt === 0) reportBrowserError("master orchestrator discovery", error);
    const delay = STARTUP_DISCOVERY_RETRY_MS[Math.min(attempt, STARTUP_DISCOVERY_RETRY_MS.length - 1)];
    runtime.orchestratorDiscoveryTimer = setTimeout(() => {
      runtime.orchestratorDiscoveryTimer = null;
      initializeOrchestratorSelection(attempt + 1);
    }, delay);
  }
}

async function initializeServerClients() {
  // Settings is required to finish startup. Let its initial bounded request
  // settle first; after that the status stream and Rocko discovery start together.
  try {
    await initializeSettings();
  } catch (error) {
    reportBrowserError("settings initialization", error);
  }
  if (runtime.disposed) return;
  runtime.serverClientsStarted = true;
  productStateClient.start();
  runtime.pendingApprovals?.start();
  maybeDiscoverStartupOrchestrator();
}

function maybeDiscoverStartupOrchestrator() {
  // Wave 10: discovery no longer waits for the first status read. Durable audit writes
  // are offloaded, so a slow cold product/state must not hold back Rocko's conversation.
  if (runtime.disposed || !runtime.serverClientsStarted || runtime.orchestratorDiscoveryStarted ||
      waitingForStartupSettingsRecovery()) return;
  runtime.orchestratorDiscoveryStarted = true;
  initializeOrchestratorSelection();
}

function waitingForStartupSettingsRecovery() {
  return !runtime.settingsEverReady && (runtime.settingsRefreshPromise !== null ||
    (!runtime.settingsRecoveryAttempted && uiState.settingsError?.name !== "AbortError" &&
      uiState.settingsError?.code === "ui.request_timeout"));
}

function start() {
  cacheElements();
  applyRockoBrand();
  runtime.pendingApprovals = createPendingApprovalIndicator({
    client: governanceClient,
    makeElement: element,
    currentChat: () => uiState.route?.workspaceId === "chat" && uiState.route?.tabId === "conversation"
      ? uiState.selectedCapsuleId : null,
    capsuleName: (capsuleId) => {
      const row = uiState.capsules?.find((item) => item.capsule_id === capsuleId);
      return row ? capsuleLabel(row) : uiState.capsuleNames?.get(capsuleId) || capsuleId;
    },
    onOpen: openPendingApprovalChat,
    isHidden: () => document.hidden,
    intervalMs: 4000
  });
  document.querySelector(".topbar-actions")?.prepend(runtime.pendingApprovals.element);
  window.addEventListener("focus", () => {
    if (!runtime.disposed && runtime.serverClientsStarted) runtime.pendingApprovals?.refresh();
  });
  runtime.navigationMedia = window.matchMedia("(max-width: 900px)");
  runtime.navigationMediaListener = () => {
    if (!runtime.navigationMedia.matches) {
      closeNavigation({ restoreFocus: false });
    } else {
      syncNavigationAccessibility();
    }
  };
  runtime.navigationMedia.addEventListener("change", runtime.navigationMediaListener);
  uiState.showWelcome = safeStorageGet("agent-rocko.show-welcome", "shown") !== "hidden";
  uiState.theme = safeStorageGet("agent-rocko.theme", "midnight");
  uiState.density = safeStorageGet("agent-rocko.density", "comfortable") === "compact"
    ? "compact"
    : "comfortable";
  uiState.motion = safeStorageGet("agent-rocko.motion", "full") === "reduced"
    ? "reduced"
    : "full";
  uiState.sidebar = safeStorageGet("ar.sidebar", "expanded") === "collapsed" ? "collapsed" : "expanded";
  uiState.dashboard = {
    ...normalizeDashboardPrefs({
      dashboardLevel: safeStorageGet("ar.dashboard.dashboardLevel", DEFAULT_DASHBOARD_PREFS.dashboardLevel),
      showSidebar: safeStorageGet("ar.dashboard.showSidebar", DEFAULT_DASHBOARD_PREFS.showSidebar),
      showWorkspaceHeader: safeStorageGet("ar.dashboard.showWorkspaceHeader", DEFAULT_DASHBOARD_PREFS.showWorkspaceHeader),
      showSecondaryTabs: safeStorageGet("ar.dashboard.showSecondaryTabs", DEFAULT_DASHBOARD_PREFS.showSecondaryTabs),
      compactComposer: safeStorageGet("ar.dashboard.compactComposer", DEFAULT_DASHBOARD_PREFS.compactComposer),
      canvasLayout: safeStorageGet("ar.dashboard.canvasLayout", DEFAULT_DASHBOARD_PREFS.canvasLayout)
    })
  };
  let resizeFrame = 0;
  window.addEventListener("resize", () => {
    if (resizeFrame) return;
    resizeFrame = window.requestAnimationFrame(() => {
      resizeFrame = 0;
      if (uiState.dashboard.dashboardLevel === "auto") applyPreferences();
    });
  });
  applyPreferences();
  renderPrimaryNavigation();
  syncNavigationAccessibility();
  elements.navToggle.addEventListener("click", () => {
    if (document.body.classList.contains("nav-open")) closeNavigation();
    else openNavigation();
  });
  elements.navScrim.addEventListener("click", closeNavigation);
  elements.sidebarCollapse?.addEventListener("click", () => {
    uiState.sidebar = uiState.sidebar === "collapsed" ? "expanded" : "collapsed";
    try { localStorage.setItem("ar.sidebar", uiState.sidebar); } catch (_error) { /* Per-browser convenience only. */ }
    applyPreferences();
  });
  document.getElementById("shutdown-open").addEventListener("click", openShutdownDialog);
  elements.shutdownConfirm.addEventListener("click", requestShutdown);
  window.addEventListener("hashchange", () => activateRoute(routeFromHash()));
  window.addEventListener("keydown", (event) => {
    if (handleDrawerKeyboard(event)) return;
    if (event.key === "Escape") closeNavigation();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) suspendBrowserFoundation();
    else resumeBrowserFoundation();
  });
  window.addEventListener("pagehide", (event) => {
    if (event.persisted) suspendBrowserFoundation();
    else disposeBrowserFoundation();
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) resumeBrowserFoundation();
  });

  const initial = routeFromHash();
  const canonicalHash = `#/${initial.workspaceId}/${initial.tabId}`;
  if (window.location.hash !== canonicalHash) window.history.replaceState(null, "", canonicalHash);
  activateRoute(initial);
  runtime.productUnsubscribe = productStateClient.subscribe(
    (state) => state,
    handleProductState,
    { emitCurrent: true }
  );
  applicationClient.onUiOutdated(showUiOutdatedNotice);
  initializeServerClients().then(() => runtimeUpdateMonitor.start()).catch((error) => reportBrowserError("startup", error));
}

document.addEventListener("DOMContentLoaded", start, { once: true });
