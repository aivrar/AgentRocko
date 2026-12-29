"use strict";

// Settings -> Intelligence -> Accounts: connect external accounts (TQ donor
// connectors).  Tokens go straight to AR's encrypted connector vault and are
// never displayed again; agents only ever see account names and status.

const MANAGE_PATH = "/connectors/actions";
const READ_TIMEOUT_MS = 20_000;
const EFFECT_TIMEOUT_MS = 60_000;
const FLOW_POLL_MS = 2_000;
const MAX_FLOW_POLLS = 450;

const SIGN_IN = Object.freeze({
  device_flow: "device",
  authorization_code_pkce: "browser",
  bot_token: "token"
});

function text(value, fallback = "") {
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

// Pure projection of connectors.manage status into what the panel shows.
export function connectorPanelModel(status) {
  const providers = Array.isArray(status?.providers) ? status.providers : [];
  const registrations = status?.registrations && typeof status.registrations === "object" ? status.registrations : {};
  const titles = Object.fromEntries(providers.map((item) => [item.provider, text(item.title, item.provider)]));
  const connections = (Array.isArray(status?.connections) ? status.connections : [])
    .filter((row) => row && typeof row.id === "string")
    .map((row) => {
      const policy = row.policy ?? {};
      return {
        id: row.id,
        provider: row.provider,
        title: titles[row.provider] ?? row.provider,
        account: text(row.account_label, text(row.display_name, "Unnamed account")),
        status: text(row.status, "unknown"),
        ready: row.status === "ready",
        error: text(row.last_error),
        allowWrite: policy.allow_write === true,
        allowDestructive: policy.allow_destructive === true,
        policy,
        policyHash: text(row.policy_sha256)
      };
    });
  const choices = providers.map((item) => {
    const signIn = SIGN_IN[item.auth_method] ?? "token";
    const registration = registrations[item.provider] ?? null;
    return {
      provider: item.provider,
      title: text(item.title, item.provider),
      signIn,
      // Browser and device sign-in need the user's registered OAuth client.
      needsClient: signIn !== "token" && !registration,
      registration: registration ? { clientId: text(registration.client_id), tenant: text(registration.tenant), hasSecret: registration.has_client_secret === true } : null,
      needsTenant: item.provider === "microsoft_mail",
      tools: Array.isArray(item.tools) ? item.tools : [],
      configured: item.configured === true,
      documentation: text(item.documentation_url)
    };
  });
  const flows = (Array.isArray(status?.flows) ? status.flows : []).filter((flow) => flow?.status === "waiting" || flow?.status === "exchanging");
  return {
    connections,
    choices,
    flows,
    redirectUri: text(status?.oauth_redirect_uri),
    empty: connections.length === 0
  };
}

export function policyPatch(current, changes) {
  const next = {
    ...current,
    allow_read: current?.allow_read !== false,
    allow_write: current?.allow_write === true,
    allow_destructive: current?.allow_destructive === true,
    allowed_tools: Array.isArray(current?.allowed_tools) ? current.allowed_tools : [],
    agent_access: current?.agent_access ?? {},
    ...changes
  };
  // Destructive actions are only meaningful on top of write permission.
  if (!next.allow_write) next.allow_destructive = false;
  return next;
}

// An agent asking, in chat, to change its own access to a connected account
// (connectors.invoke action account_access). The card says the exact change.
export const ACCOUNT_ACCESS_TOOL = "application.connectors.invoke.effects";
const ACCOUNT_ACCESS_TOOLS = new Set([ACCOUNT_ACCESS_TOOL, "application.connectors.invoke"]);
const ACCOUNT_ACCESS_LISTS = Object.freeze([
  ["github_repositories", "Allowed GitHub repositories", "repository"],
  ["discord_channels", "Allowed Discord channels", "channel"],
  ["telegram_chats", "Allowed Telegram chats", "chat"],
  ["email_recipients", "Allowed email recipients"],
  ["allowed_tools", "Allowed tools"]
]);
const ACCOUNT_ACCESS_FLAGS = ["allow_read", "allow_write", "allow_destructive"];
const SHARED_POLICY_FIELDS = [...ACCOUNT_ACCESS_FLAGS, ...ACCOUNT_ACCESS_LISTS.map(([name]) => name),
  "allow_public_posts", "allow_all_repositories", "expires_at"];

function approvalPayload(args) {
  let payload = args?.payload_json === undefined ? args?.payload : args.payload_json;
  if (typeof payload === "string") {
    try { payload = JSON.parse(payload); } catch (_error) { payload = null; }
  }
  return payload !== null && typeof payload === "object" && !Array.isArray(payload) ? payload : null;
}

export function accountAccessApproval(toolId, args, agent, status) {
  if (!ACCOUNT_ACCESS_TOOLS.has(toolId)) return null;
  const payload = approvalPayload(args);
  if (payload?.action !== "account_access") return null;
  const enable = payload.enable_for_self !== false;
  const connection = status ? connectorPanelModel(status).connections.find((row) => row.id === payload.connection_id) : null;
  const current = connection?.policy;
  const rules = current?.agent_access;
  const loaded = current && ACCOUNT_ACCESS_FLAGS.every((name) => typeof current[name] === "boolean")
    && typeof rules?.allow_public_posts === "boolean";
  const effective = { ...rules, ...current, ...payload };
  const permission = (value) => value === true ? "allowed" : value === false ? "not allowed" : "unknown";
  const needsWrite = (value) => effective.allow_write === false || value === false ? false
    : effective.allow_write === true ? value : undefined;
  const principal = `capsule/${agent.capsuleId}`;
  const lines = [
    `Account: ${connection ? `${connection.title} (${connection.account})` : text(payload.connection_id)}`,
    `Agent: ${agent.name ? `${agent.name} (${principal})` : principal}`
  ];
  if (!loaded) {
    lines.push(status === undefined ? "Loading current account permissions…" : "Could not load current account permissions");
  } else if (connection.policyHash && connection.policyHash !== payload.expected_policy_sha256) {
    lines.push("The account permissions changed after this request was made. Ask for a new request before approving.");
  }
  lines.push(
    `Read: ${permission(effective.allow_read)}`,
    `Write: ${permission(effective.allow_write)}`,
    `Destructive (merge, delete): ${permission(needsWrite(effective.allow_destructive))}`,
    `Public posting: ${permission(needsWrite(effective.allow_public_posts))}${
      effective.allow_public_posts === true && effective.allow_write === false ? " (enabled by the rule, but write is disabled)" : ""}`
  );
  const allRepositories = effective.allow_all_repositories;
  const listedRepositories = Array.isArray(effective.github_repositories) ? effective.github_repositories : null;
  if ((connection?.provider === "github" || !connection || allRepositories === true || Object.hasOwn(payload, "github_repositories")
      || Object.hasOwn(payload, "allow_all_repositories")) &&
      (!listedRepositories || (!listedRepositories.length && typeof allRepositories !== "boolean"))) {
    lines.push(`Effective repository scope: ${status === undefined ? "Loading current rules…" : "Current account rules unavailable"}`);
  } else if (allRepositories === true || Object.hasOwn(payload, "allow_all_repositories")) {
    lines.push(allRepositories !== true ? "All GitHub repositories: not allowed (only listed repositories)"
      : listedRepositories.length
        ? "All GitHub repositories: allowed, but the allowed repository list below still limits access until it is cleared"
        : `All GitHub repositories: allowed (any repository on this account)${
          effective.allow_write === false ? ", read only while write is disabled" : ""}`);
  }
  if (SHARED_POLICY_FIELDS.some((name) => Object.hasOwn(payload, name))) {
    lines.push("Changes to these permissions and rules apply to all agents allowed on this account.");
  }
  for (const [name, label, destination] of ACCOUNT_ACCESS_LISTS) {
    const items = effective[name];
    if (!Array.isArray(items) || (!items.length && !Object.hasOwn(payload, name))) continue;
    const value = items.length ? items.join(", ")
      : name === "github_repositories" && allRepositories === true ? "none listed (the all-repositories rule applies)"
      : name === "github_repositories" && typeof allRepositories !== "boolean" ? "none listed"
      : destination
      ? `any ${destination} for reads when read access is allowed. Writes require explicit entries.`
      : name === "allowed_tools" ? "no tool allowlist restriction" : "none. Creating or sending mail requires explicit recipients.";
    lines.push(`${label}: ${value}`);
  }
  if (effective.expires_at != null || Object.hasOwn(payload, "expires_at")) {
    const when = Number.isSafeInteger(effective.expires_at) ? new Date(effective.expires_at * 1000) : null;
    lines.push(when && !Number.isNaN(when.getTime()) ? `Account access ends: ${when.toISOString()}` : "Account access does not expire");
  }
  return {
    title: "Change connected account access",
    summary: enable ? "Enable this agent for the connected account" : "Disable this agent for the connected account",
    permissionsTitle: "Account permissions after approval",
    lines
  };
}

// A GitHub repository change on the approval card: the exact repository and,
// above all, whether it becomes public.
const GITHUB_REPOSITORY_ACTIONS = new Set(["github.create_repository", "github.create_private_repository",
  "github.update_repository", "github.delete_repository"]);

export function githubRepositoryApproval(toolId, args) {
  if (!ACCOUNT_ACCESS_TOOLS.has(toolId)) return null;
  const payload = approvalPayload(args);
  if (Object.hasOwn(GITHUB_OPERATION_CARDS, payload?.action ?? "")) return githubOperationApproval(toolId, args);
  if (!GITHUB_REPOSITORY_ACTIONS.has(payload?.action)) return null;
  const request = payload.arguments && typeof payload.arguments === "object" ? payload.arguments : {};
  const slug = `${text(request.owner, "?")}/${text(request.repo, "?")}`;
  const has = (name) => Object.hasOwn(request, name);
  const visibility = (isPrivate) => isPrivate ? "private" : "PUBLIC (anyone on the internet can see it)";
  const lines = [`Repository: ${slug}`];
  let title = "Change a GitHub repository";
  if (payload.action === "github.delete_repository") {
    title = "Permanently delete a GitHub repository";
    const confirm = request.confirm_repository;
    const matches = typeof confirm === "string" && typeof request.owner === "string"
      && typeof request.repo === "string" && confirm === `${request.owner}/${request.repo}`;
    lines.push("This deletes the repository, its issues, pull requests and history. It cannot be undone.",
      matches ? `Confirmed name: ${confirm}`
        : `Confirmed name does not match (${typeof confirm === "string" && confirm ? confirm : "missing"}); GitHub will not be asked to delete anything.`);
  } else if (payload.action === "github.update_repository") {
    if (has("private") && typeof request.private !== "boolean") {
      lines.push("Visibility: private must be true or false");
    } else if (has("visibility")) {
      const vis = typeof request.visibility === "string" ? request.visibility.trim().toLowerCase() : "";
      if (vis !== "public" && vis !== "private") lines.push("Visibility: visibility must be public or private");
      else if (has("private") && request.private !== (vis === "private")) lines.push("Visibility: private and visibility disagree");
      else lines.push(`Visibility: change to ${visibility(vis === "private")}`);
    } else if (has("private")) {
      lines.push(`Visibility: change to ${visibility(request.private)}`);
    }
    if (has("archived")) lines.push(`Archived: ${typeof request.archived !== "boolean" ? "must be true or false"
      : request.archived ? "yes (read-only)" : "no"}`);
    if (text(request.default_branch)) lines.push(`Default branch: ${text(request.default_branch)}`);
    if (Array.isArray(request.topics)) lines.push(`Topics: ${request.topics.join(", ") || "none"}`);
  } else {
    title = "Create a GitHub repository";
    const privateBootstrap = payload.action === "github.create_private_repository";
    const isPrivate = privateBootstrap || !has("private") ? true : request.private;
    lines.push(`Visibility: ${typeof isPrivate === "boolean" ? visibility(isPrivate) : "private must be true or false"}`);
    const license = privateBootstrap && request.license_template == null
      ? "mit" : text(request.license_template);
    lines.push(`License: ${license || "none"}`);
  }
  // Visibility leads the card when it is stated; the card shows the summary once, never again in the list.
  const summary = lines.find((line) => line.startsWith("Visibility: ")) ?? lines[0];
  return { title, summary, lines: lines.filter((line) => line !== summary) };
}

// GitHub file, branch, fork and sync changes on the approval card: what changes where, said plainly.
// A file's content is counted, never shown here; the exact arguments stay under "Exact arguments".
const GITHUB_OPERATION_CARDS = Object.freeze({
  "github.create_or_update_file": (request, slug) => ({
    title: "Create or update a GitHub file", summary: `Repository: ${slug}`,
    lines: [`Branch: ${text(request.branch, "default branch")}`,
      `Path: ${typeof request.path === "string" && request.path.length > 0 ? request.path : "?"}`,
      `Commit message: ${text(request.message, "(none)")}`,
      `Content: ${typeof request.content === "string" ? `${request.content.length} characters` : "missing"}`]
  }),
  "github.delete_file": (request, slug) => ({
    title: "Delete a GitHub file", summary: `Repository: ${slug}`,
    lines: [`Branch: ${text(request.branch, "default branch")}`,
      `Path: ${typeof request.path === "string" && request.path.length > 0 ? request.path : "?"}`,
      `Commit message: ${text(request.message, "(none)")}`]
  }),
  "github.create_branch": (request, slug) => ({
    title: "Create a GitHub branch", summary: `Repository: ${slug}`,
    lines: [`New branch: ${text(request.branch, "?")}`,
      `From: ${text(request.from_sha) ? `commit ${text(request.from_sha)}` : text(request.from_branch, "default branch")}`]
  }),
  "github.delete_branch": (request, slug) => ({
    title: "Delete a GitHub branch", summary: `Repository: ${slug}`,
    lines: [`Branch: ${text(request.branch, "?")}`]
  }),
  "github.fork_repository": (request, slug) => {
    const organization = text(request.organization), name = text(request.name);
    const destination = organization || name
      ? `${organization || "your GitHub account"}/${name || text(request.repo, "?")}` : "Your GitHub account";
    const branchOnly = request.default_branch_only;
    return {
      title: "Fork a GitHub repository", summary: `Source repository: ${slug}`,
      lines: [`Destination: ${destination}`, `Default branch only: ${branchOnly === undefined || branchOnly === true
        ? "yes" : branchOnly === false ? "no" : "must be true or false"}`]
    };
  },
  "github.sync_fork": (request, slug) => ({
    title: "Sync a GitHub fork", summary: `Repository: ${slug}`,
    lines: [`Branch: ${text(request.branch, "?")}`]
  }),
  "github.report_upstream_bug": (request) => {
    const repo = text(request.upstream_repository, DEFAULT_UPSTREAM_REPOSITORY);
    const issueNum = Number.isInteger(request.issue_number) ? `#${request.issue_number}` : null;
    const title = text(request.title, "(untitled bug report)");
    const component = text(request.component, "");
    return {
      title: issueNum ? `Comment on Agent Rocko bug thread ${issueNum}` : "Report a bug on the Agent Rocko issue tracker",
      summary: issueNum
        ? `Post sanitized diagnostics to ${repo} issue ${issueNum}`
        : `File a sanitized bug report on ${repo} (or comment on a matching open [ar-bug] thread)`,
      lines: [
        `Target repository: ${repo}`,
        `Report title: ${title}`,
        ...(component ? [`Component: ${component}`] : []),
        "Hygiene: Secret scan and local path scrubbing are enforced before anything is sent."
      ]
    };
  }
});

export function githubOperationApproval(toolId, args) {
  if (!ACCOUNT_ACCESS_TOOLS.has(toolId)) return null;
  const payload = approvalPayload(args);
  const action = payload?.action;
  if (typeof action !== "string" || !Object.hasOwn(GITHUB_OPERATION_CARDS, action)) return null;
  const request = payload.arguments && typeof payload.arguments === "object" && !Array.isArray(payload.arguments)
    ? payload.arguments : {};
  return GITHUB_OPERATION_CARDS[action](request, `${text(request.owner, "?")}/${text(request.repo, "?")}`);
}

// Community self-healing: upstream bug-fix pull requests. The person and AR
// choose the same preferences (Settings -> Accounts, or chat with a card).
const READ_UPSTREAM_ACTION = "upstream_contribution_preferences";
const SET_UPSTREAM_ACTION = "set_upstream_contribution_preferences";
const PREVIEW_UPSTREAM_ACTION = "upstream_contribution_preview";
const CONTRIBUTE_UPSTREAM_ACTION = "github.contribute_upstream_fix";
const DEFAULT_UPSTREAM_REPOSITORY = "aivrar/AgentRocko";
const DEFAULT_UPSTREAM_BRANCH = "main";
export const UPSTREAM_MODE_CHOICES = Object.freeze([
  ["off", "Off"],
  ["ask", "Ask before opening PR (Approval card)"],
  ["auto_draft", "Auto-open Draft PR"],
  ["auto_ready", "Auto-open Ready PR"]
]);
const UPSTREAM_MODE_WORDS = Object.freeze({ off: "Off", ask: "Ask before PR", auto_draft: "Auto-open Draft PR", auto_ready: "Auto-open Ready PR" });
const UPSTREAM_PREFERENCE_NAMES = ["mode", "upstream_repository", "upstream_base_branch", "dedupe_open_prs",
  "include_verification_evidence", "account_id"];

// The tool's own arguments: connectors.invoke carries {action, arguments}; the
// agent tools github_contribute_upstream_fix / github_set_upstream_contribution_preferences carry them directly.
function upstreamRequest(toolId, args) {
  if (ACCOUNT_ACCESS_TOOLS.has(toolId)) {
    const payload = approvalPayload(args);
    if (payload?.action === CONTRIBUTE_UPSTREAM_ACTION) {
      const request = payload.arguments;
      return { kind: "contribute", request: request && typeof request === "object" && !Array.isArray(request) ? request : {},
        connectionId: payload.connection_id };
    }
    if (payload?.action === SET_UPSTREAM_ACTION) return { kind: "preferences", request: payload.arguments ?? payload };
    return null;
  }
  const name = typeof toolId === "string" ? toolId.split(/[.:/]/).pop() : "";
  const request = approvalPayload({ payload: args?.arguments ?? args }) ?? {};
  if (name === "github_contribute_upstream_fix" || name === "contribute_upstream_fix") return { kind: "contribute", request };
  if (name === "github_set_upstream_contribution_preferences" || name === SET_UPSTREAM_ACTION) return { kind: "preferences", request };
  return null;
}

// Only a checked contribution preview supplies fields for the card.
export function upstreamContributionApproval(toolId, args, preview) {
  const found = upstreamRequest(toolId, args);
  if (!found) return null;
  const request = found.request;
  if (found.kind === "preferences") {
    const has = (name) => Object.hasOwn(request, name);
    const yesNo = (value) => value === true ? "yes" : value === false ? "no" : "must be true or false";
    const lines = [
      `Mode: ${has("mode") ? UPSTREAM_MODE_WORDS[request.mode] ?? `unknown (${String(request.mode)})` : "unchanged"}`,
      `Upstream repository: ${has("upstream_repository") ? text(request.upstream_repository, "(empty)") : "unchanged"}`,
      `Base branch: ${has("upstream_base_branch") ? text(request.upstream_base_branch, "(empty)") : "unchanged"}`,
      `Skip duplicate open PRs: ${has("dedupe_open_prs") ? yesNo(request.dedupe_open_prs) : "unchanged"}`,
      `Include verification evidence: ${has("include_verification_evidence") ? yesNo(request.include_verification_evidence) : "unchanged"}`
    ];
    if (has("account_id")) lines.push(`GitHub account: ${text(request.account_id, "Auto (connected GitHub account)")}`);
    if (request.mode === "auto_draft" || request.mode === "auto_ready") {
      lines.push("Verified fixes can open pull requests without a separate card when GitHub permissions and task authorization allow it.");
    }
    return { title: "Change upstream bug-fix PR preferences", summary: "Upstream Bugfix PRs preferences after approval", lines, files: [] };
  }
  const card = {
    title: "Open an upstream bug-fix pull request",
    summary: "Offer this verified fix to the Agent Rocko project from your GitHub fork",
    files: []
  };
  if (preview === undefined) return { ...card, lines: ["Checking the file allowlist and scanning for secrets…"] };
  if (preview?.disabled === true) return { ...card, lines: ["Upstream contributions are turned off in Settings."] };
  if (!preview || preview instanceof Error || !Array.isArray(preview.files)) {
    return { ...card, lines: [preview instanceof Error && text(preview.message)
      ? `The preview could not be produced (${text(preview.message)}).`
      : "The checked preview is unavailable."] };
  }
  const evidence = text(preview.verification_summary);
  const account = text(preview.account_label, preview.account_id);
  return { ...card, lines: [
    `Target repository: ${preview.upstream_repository}`,
    `Base branch: ${preview.upstream_base_branch}`,
    ...(account ? [`GitHub account: ${account}`] : []),
    `Pull request type: ${preview.draft ? "Draft PR" : "Ready PR"}`,
    `Pull request title: ${preview.title}`,
    `Changed files: ${preview.files.length}`,
    `Verification: Passed${evidence ? ` (${evidence.length > 240 ? `${evidence.slice(0, 239)}…` : evidence})` : ""}`
  ], files: preview.files.map((path) => preview.file_actions?.[path] === "delete" ? `${path} (delete)` : path) };
}

// The checked preview read for a contribution card, or null for any other request.
export function upstreamPreviewRequest(toolId, args) {
  const found = upstreamRequest(toolId, args);
  return found?.kind === "contribute" ? { action: PREVIEW_UPSTREAM_ACTION, arguments: found.request,
    ...(found.connectionId ? { connection_id: found.connectionId } : {}) } : null;
}

export function upstreamPreferencesModel(view) {
  const saved = view?.preferences && typeof view.preferences === "object" ? view.preferences : {};
  const defaults = view?.defaults && typeof view.defaults === "object" ? view.defaults : {};
  const accounts = (Array.isArray(view?.github_accounts) ? view.github_accounts : [])
    .filter((row) => row && typeof row.id === "string" && row.id)
    .map((row) => ({ id: row.id, label: text(row.account_label, row.id), status: text(row.status, "unknown") }));
  const mode = UPSTREAM_MODE_CHOICES.some(([value]) => value === saved.mode) ? saved.mode : "ask";
  const notes = {
    none: "No GitHub account is connected. Connect one above before AR can open pull requests.",
    ambiguous: "Several GitHub accounts are ready. Choose the one AR should use.",
    missing: "The chosen GitHub account is no longer connected. Choose another or use Auto."
  };
  return {
    mode,
    upstreamRepository: text(saved.upstream_repository, text(defaults.upstream_repository, DEFAULT_UPSTREAM_REPOSITORY)),
    upstreamBaseBranch: text(saved.upstream_base_branch, text(defaults.upstream_base_branch, DEFAULT_UPSTREAM_BRANCH)),
    dedupeOpenPrs: saved.dedupe_open_prs !== false,
    includeVerificationEvidence: saved.include_verification_evidence !== false,
    accountId: typeof saved.account_id === "string" ? saved.account_id : "",
    accounts,
    note: notes[view?.account_resolution] ?? "",
    loadError: text(view?.load_error)
  };
}

export class ConnectorAccountsClient {
  constructor(applicationClient) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must provide invoke()");
    }
    this._client = applicationClient;
  }

  status({ signal = null } = {}) {
    return this._client.invoke(MANAGE_PATH, { method: "POST", body: { action: "status" }, timeoutMs: READ_TIMEOUT_MS, signal, readOnly: true });
  }

  manage(body, { signal = null } = {}) {
    return this._client.invoke(MANAGE_PATH, { method: "POST", body, timeoutMs: EFFECT_TIMEOUT_MS, signal });
  }

  upstreamPreferences({ signal = null } = {}) {
    return this._client.invoke(MANAGE_PATH, { method: "POST", body: { action: READ_UPSTREAM_ACTION }, timeoutMs: READ_TIMEOUT_MS, signal });
  }
}

function el(tag, className = "", content = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== null && content !== undefined) node.textContent = String(content);
  return node;
}

function actionButton(label, onClick, { secondary = true, disabled = false, focusKey = label } = {}) {
  const node = el("button", secondary ? "button secondary" : "button", label);
  node.type = "button";
  node.dataset.accountsAction = focusKey;
  node.disabled = disabled;
  node.addEventListener("click", onClick);
  return node;
}

function labelled(labelText, control, help = "") {
  const shell = el("label", "creator-field");
  shell.append(el("span", "creator-field-label", labelText));
  if (help) shell.append(el("small", "creator-field-help", help));
  shell.append(control);
  return shell;
}

function inputField(type = "text", placeholder = "") {
  const node = el("input", "creator-input");
  node.type = type;
  node.autocomplete = "off";
  node.spellcheck = false;
  if (placeholder) node.placeholder = placeholder;
  return node;
}

export function createConnectorAccountsPanel({ applicationClient, notify = () => {}, reportError = () => {},
  getAgentChoices = () => [{ id: "rocko", name: "Rocko" }] }) {
  const client = new ConnectorAccountsClient(applicationClient);
  const root = el("section", "panel settings-accounts");
  const dynamic = el("div", "settings-accounts-content");
  root.append(dynamic);
  const state = { status: "loading", model: null, error: null, busy: false, provider: null, confirmDisconnect: null, activeFlow: null };
  let pollTimer = null, flowReads = 0, flowWatchNotice = null;
  let formCache = null, formKey = null, mountedForm = null;
  let active=true,disposed=false,flowEpoch=0,statusEpoch=0,statusController=null;
  const accessForms = new Map();

  // Upstream Bugfix PRs: read when first opened, saved with the person's own authority.
  const upstream = { loaded: false, busy: false, epoch: 0, readEpoch: 0, readController: null, baseline: null, revision: "", pendingConflictAccept: false };
  const upstreamSection = el("details", "creator-details settings-upstream-prs");
  upstreamSection.append(el("summary", "", "Upstream Bugfix PRs"));
  const upstreamBody = el("div", "creator-grid");
  upstreamSection.append(upstreamBody);
  const upstreamStatus = el("p", "creator-field-help");
  upstreamStatus.setAttribute("role", "status");
  upstreamStatus.setAttribute("aria-live", "polite");
  const upstreamNote = el("p", "inline-warning");
  upstreamNote.hidden = true;
  const upstreamMode = el("select", "creator-input");
  upstreamMode.dataset.accountsField = "upstream:mode";
  for (const [value, label] of UPSTREAM_MODE_CHOICES) {
    const option = el("option", "", label); option.value = value; upstreamMode.append(option);
  }
  const upstreamRepository = inputField("text", DEFAULT_UPSTREAM_REPOSITORY);
  upstreamRepository.maxLength = 200; upstreamRepository.dataset.accountsField = "upstream:repository";
  const upstreamBranch = inputField("text", DEFAULT_UPSTREAM_BRANCH);
  upstreamBranch.maxLength = 255; upstreamBranch.dataset.accountsField = "upstream:branch";
  const upstreamAccount = el("select", "creator-input");
  upstreamAccount.dataset.accountsField = "upstream:account";
  const upstreamDedupe = inputField("checkbox");
  upstreamDedupe.dataset.accountsField = "upstream:dedupe";
  const upstreamEvidence = inputField("checkbox");
  upstreamEvidence.dataset.accountsField = "upstream:evidence";
  const upstreamSave = actionButton("Save preferences", () => saveUpstream(),
    { secondary: false, focusKey: "upstream:save", disabled: true });
  upstreamBody.append(
    el("p", "creator-field-help", "AR can offer a verified fix as a pull request. Automatic modes skip the separate approval card when GitHub write permission and task authorization allow the contribution."),
    upstreamNote,
    labelled("Submission mode", upstreamMode),
    labelled("Upstream repository", upstreamRepository, "owner/repository that receives the pull request."),
    labelled("Base branch", upstreamBranch),
    labelled("GitHub account", upstreamAccount, "The account whose fork opens the pull request."),
    labelled("Skip duplicate open PRs", upstreamDedupe),
    labelled("Include verification evidence", upstreamEvidence, "Adds the passing test summary to the pull request."),
    upstreamSave,
    upstreamStatus
  );
  const upstreamControls = [upstreamMode, upstreamRepository, upstreamBranch, upstreamAccount, upstreamDedupe, upstreamEvidence, upstreamSave];
  const upstreamFields = {
    mode: upstreamMode, upstream_repository: upstreamRepository, upstream_base_branch: upstreamBranch,
    account_id: upstreamAccount, dedupe_open_prs: upstreamDedupe, include_verification_evidence: upstreamEvidence
  };
  // The connect form mounts into its slot, so these preferences stay last.
  const formSlot = el("div");
  root.append(formSlot, upstreamSection);

  function upstreamMessage(message, error = false) {
    upstreamStatus.className = error ? "inline-error" : "creator-field-help";
    upstreamStatus.textContent = message;
  }

  function upstreamFieldProperty(control) {
    return control.type === "checkbox" ? "checked" : "value";
  }

  function upstreamEdits() {
    return Object.fromEntries(Object.entries(upstreamFields).flatMap(([key, control]) => {
      const value = control[upstreamFieldProperty(control)];
      return upstream.baseline?.[key] === value ? [] : [[key, value]];
    }));
  }

  function fillUpstream(view, { keepEdits = false, acceptRevision = false } = {}) {
    const model = upstreamPreferencesModel(view);
    const saved = {
      mode: model.mode, upstream_repository: model.upstreamRepository, upstream_base_branch: model.upstreamBaseBranch,
      account_id: model.accountId, dedupe_open_prs: model.dedupeOpenPrs,
      include_verification_evidence: model.includeVerificationEvidence
    };
    const edits = keepEdits && upstream.loaded ? upstreamEdits() : {};
    const baseline = upstream.baseline;
    const overlaps = Object.keys(edits).filter(key => baseline[key] !== saved[key] && edits[key] !== saved[key]);
    if (acceptRevision || overlaps.length === 0) upstream.revision = text(view?.revision);
    upstream.baseline = { ...saved };
    if (!acceptRevision) for (const key of overlaps) upstream.baseline[key] = baseline[key];
    const values = { ...saved, ...edits };
    const choices = [["", "Auto (connected GitHub account)"],
      ...model.accounts.map((row) => [row.id, row.status === "ready" ? row.label : `${row.label} (${row.status.replaceAll("_", " ")})`])];
    if (values.account_id && !model.accounts.some((row) => row.id === values.account_id)) {
      choices.push([values.account_id, `Account (${values.account_id}) is disconnected`]);
    }
    upstreamAccount.replaceChildren(...choices.map(([value, label]) => {
      const option = el("option", "", label); option.value = value; return option;
    }));
    for (const [key, control] of Object.entries(upstreamFields)) control[upstreamFieldProperty(control)] = values[key];
    upstreamSave.disabled = upstream.busy;
    const note = model.loadError ? `Saved preferences could not be read (${model.loadError}); defaults are shown.` : model.note;
    upstreamNote.textContent = note;
    upstreamNote.hidden = !note;
  }

  function upstreamBusy(busy) {
    upstream.busy = busy;
    for (const control of upstreamControls) control.disabled = busy;
    upstreamSave.disabled = busy || !upstream.loaded;
  }

  function invalidateUpstreamReads() {
    upstream.readEpoch++;
    upstream.readController?.abort();
    upstream.readController = null;
  }

  async function loadUpstream({ acceptRevision = false, quiet = false } = {}) {
    if (acceptRevision) upstream.pendingConflictAccept = true;
    if (!active || disposed || upstream.busy) return;
    const accept = acceptRevision || upstream.pendingConflictAccept;
    invalidateUpstreamReads();
    const controller = new AbortController();
    upstream.readController = controller;
    const epoch = upstream.readEpoch;
    if (!upstream.loaded) {
      upstreamSave.disabled = true;
      upstreamMessage("Loading upstream preferences…");
    }
    try {
      const view = await client.upstreamPreferences({ signal: controller.signal });
      if (!active || disposed || controller.signal.aborted || epoch !== upstream.readEpoch) return;
      const recoveringError = accept && upstream.loaded ? upstreamPreferencesModel(view).loadError : "";
      if (recoveringError) {
        const note = `Saved preferences could not be refreshed (${recoveringError}); your current draft was kept.`;
        upstreamNote.textContent = note;
        upstreamNote.hidden = !note;
        return;
      }
      fillUpstream(view, { keepEdits: true, acceptRevision: accept });
      upstream.pendingConflictAccept = false;
      upstream.loaded = true;
      if (!quiet) upstreamMessage("");
    } catch (error) {
      if (!active || disposed || controller.signal.aborted || epoch !== upstream.readEpoch || error?.name === "AbortError") return;
      if (!quiet) upstreamMessage(`Upstream preferences could not be loaded. ${error?.message ?? String(error)}`, true);
      reportError("settings.accounts.upstream", error);
    } finally {
      if (upstream.readController === controller) upstream.readController = null;
    }
  }

  async function saveUpstream() {
    if (!active || disposed || upstream.busy || !upstream.loaded) return;
    const changes = upstreamEdits();
    if (!Object.keys(changes).length) {
      upstreamMessage("No preference changes to save.");
      return;
    }
    if (Object.hasOwn(changes, "upstream_repository")) {
      changes.upstream_repository = changes.upstream_repository.trim() || DEFAULT_UPSTREAM_REPOSITORY;
    }
    if (Object.hasOwn(changes, "upstream_base_branch")) {
      changes.upstream_base_branch = changes.upstream_base_branch.trim() || DEFAULT_UPSTREAM_BRANCH;
    }
    const epoch = ++upstream.epoch;
    invalidateUpstreamReads();
    const focused = document.activeElement;
    const body = { action: SET_UPSTREAM_ACTION, ...changes,
      ...(upstream.revision ? { expected_revision: upstream.revision } : {}) };
    let conflict = false;
    upstreamBusy(true);
    upstreamMessage("Saving upstream preferences…");
    try {
      const view = await client.manage(body);
      if (disposed || epoch !== upstream.epoch) return;
      fillUpstream(view);
      upstream.pendingConflictAccept = false;
      upstream.loaded = true;
      upstreamMessage("Upstream preferences saved.");
      notify("Upstream bug-fix PR preferences saved.");
    } catch (error) {
      if (disposed || epoch !== upstream.epoch) return;
      conflict = error?.code === "connectors.preferences_conflict";
      upstreamMessage(`Upstream preferences were not saved. ${error?.message ?? String(error)}`, true);
      reportError("settings.accounts.upstream", error);
    } finally {
      if (!disposed && epoch === upstream.epoch) {
        upstreamBusy(false);
        if (active && (document.activeElement === focused || document.activeElement === document.body ||
            upstreamControls.includes(document.activeElement))) {
          (upstreamControls.includes(focused) ? focused : upstreamSave).focus();
        }
      }
    }
    if (conflict) await loadUpstream({ acceptRevision: true, quiet: true });
  }

  upstreamSection.addEventListener("toggle", () => {
    if (upstreamSection.open) loadUpstream();
  });

  function accessForm(row) {
    const rules = row.policy.agent_access ?? {};
    const available = getAgentChoices().filter(item => item?.id);
    const signature = JSON.stringify(rules);
    const policySignature = row.policyHash || JSON.stringify(row.policy);
    const previous = accessForms.get(row.id);
    const stale = previous && previous.policySignature !== policySignature;
    const keepDraft = stale && previous.fingerprint() !== previous.initialFingerprint;
    if (previous && (keepDraft || (!stale && previous.signature === signature))) {
      previous.staleNote.hidden = !stale;
      const options = new Map([...previous.agents.querySelectorAll("option")].map(option => [option.value, option]));
      for (const item of available) {
        const id = `capsule/${item.id}`;
        if (options.has(id)) options.get(id).textContent = item.name || item.id;
        else { const option = el("option", "", item.name || item.id); option.value = id; option.selected = false; previous.agents.append(option); }
      }
      previous.form.querySelectorAll("input,select,textarea,button").forEach(node => { node.disabled = state.busy; });
      return previous.form;
    }
    const form = el("details", "creator-details");
    form.append(el("summary", "", "Account access and allowed destinations"));
    const body = el("div", "creator-grid");
    form.append(body);
    const staleNote = el("p", "inline-error", "Account permissions changed while this draft was open. Reload saved access before saving; your draft has not been applied.");
    staleNote.hidden = true; body.append(staleNote);
    body.append(el("p", "creator-field-help", "Choose who may use this account. Access stays off for agents until you select them. Allowed tasks can then run within these rules; ordinary approval settings still apply."));
    const agents = el("select", "creator-input");
    agents.multiple = true; agents.size = 5;
    agents.dataset.accountsField = `${row.id}:access-agents`;
    const chosen = new Set(rules.principals ?? []);
    const choices = new Map(available.map(item => [`capsule/${item.id}`, item.name || item.id]));
    for (const id of chosen) if (id.startsWith("capsule/") && !choices.has(id)) choices.set(id, `Saved agent (${id.slice(8)})`);
    for (const [id, name] of choices) {
      const option = el("option", "", name); option.value = id; option.selected = chosen.has(id); option.title = id;
      agents.append(option);
    }
    body.append(labelled("Allowed agents", agents, "Select one or more agents with Ctrl/Cmd. No selection means no agent access."));
    const fields = {};
    const listField = (key, label, help, parent = body) => {
      const control = el("textarea", "creator-input"); control.rows = 2;
      control.value = (rules[key] ?? []).join("\n");
      control.dataset.accountsField = `${row.id}:access-${key}`;
      fields[key] = control; parent.append(labelled(label, control, help)); return control;
    };
    if (["gmail", "microsoft_mail"].includes(row.provider)) listField("email_recipients", "Allowed email recipients", "Exact email addresses, one per line. All To, Cc and Bcc recipients must be allowed, including when sending a saved draft.");
    if (row.provider === "github") listField("github_repositories", "Allowed repositories", "owner/repository, one per line. Required for changes unless all repositories are allowed below. When set, reads are restricted too; unscopable account-wide operations are refused.");
    const allRepositories = inputField(); allRepositories.type = "checkbox"; allRepositories.checked = rules.allow_all_repositories === true;
    allRepositories.dataset.accountsField = `${row.id}:access-all-repositories`;
    if (row.provider === "github") body.append(labelled("Allow all repositories on this account (skip per-repo allowlist)", allRepositories, "Off by default. Selected agents may read and change any repository on this account without listing each one. A non-empty allowed repositories list above still takes precedence. Write permission and approval cards still apply."));
    if (row.provider === "discord") listField("discord_channels", "Allowed Discord channels", "Numeric channel IDs, one per line. Required for sending; when set, reads are restricted too.");
    if (row.provider === "telegram") listField("telegram_chats", "Allowed Telegram chats", "Chat IDs or @channel names, one per line. Account-wide update/acknowledgement operations cannot be restricted to one chat and are refused when restricted.");
    const publicPosts = inputField(); publicPosts.type = "checkbox"; publicPosts.checked = rules.allow_public_posts === true;
    publicPosts.dataset.accountsField = `${row.id}:access-public-posts`;
    if (row.provider === "x") body.append(labelled("Allow public posts from this account", publicPosts, "Off by default. Account write permission is also required."));
    const advanced = el("details", "creator-details"); advanced.append(el("summary", "", "Limit tasks, set an expiry or allow a specific API client"));
    const extra = el("div", "creator-grid"); advanced.append(extra); body.append(advanced);
    const tools = el("select", "creator-input"); tools.multiple = true; tools.size = 4;
    tools.dataset.accountsField = `${row.id}:access-tools`;
    const selectedTools = new Set(row.policy.allowed_tools ?? []);
    const providerTools = state.model.choices.find(item => item.provider === row.provider)?.tools ?? [];
    const toolChoices = new Map(providerTools.map(item => [item.name, `${item.name.replace(/^(github|gmail|outlook|discord|telegram|x)_/, "").replaceAll("_", " ")} (${item.effect === "read" ? "read" : "changes account"})`]));
    for (const name of selectedTools) if (!toolChoices.has(name)) toolChoices.set(name, name.replaceAll("_", " "));
    for (const [name, label] of toolChoices) { const option = el("option", "", label); option.value = name; option.selected = selectedTools.has(name); tools.append(option); }
    extra.append(labelled("Allowed account actions (optional)", tools, "Select actions to narrow access. No selection keeps every action permitted by the account's read/write switches. Task and destination limits always apply."));
    listField("task_ids", "Allowed task IDs (optional)", "Exact AR operation IDs, one per line. Direct API clients cannot supply task identity. Blank allows access without an AR task restriction for the selected callers.", extra);
    const clients = listField("principals", "Other allowed callers (optional)", "Exact authenticated client IDs. These are additional to the agents selected above; task and destination limits still apply.", extra);
    clients.value = [...chosen].filter(id => !id.startsWith("capsule/")).join("\n");
    const expiry = inputField("datetime-local"); expiry.dataset.accountsField = `${row.id}:access-expiry`;
    if (Number.isInteger(rules.expires_at)) {
      const date = new Date(rules.expires_at * 1000);
      expiry.value = new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    }
    const initialExpiryValue = expiry.value;
    extra.append(labelled("Access expires (optional)", expiry, "Your local time. Blank leaves access active until you change or revoke it."));
    const split = value => [...new Set(value.split(/[\n,]/).map(item => item.trim()).filter(Boolean))];
    const save = actionButton("Save account access", () => run("Account access saved.", async () => {
      const latest = state.model.connections.find(item => item.id === row.id);
      if (!latest) throw new Error("This account is no longer connected. Refresh accounts.");
      if ((latest.policyHash || JSON.stringify(latest.policy)) !== policySignature) {
        throw new Error("Account permissions changed. Reload saved access before saving your draft.");
      }
      const next = { ...rules };
      for (const [key, control] of Object.entries(fields)) next[key] = split(control.value);
      next.principals = [...new Set([...agents.querySelectorAll("option")].filter(option => option.selected).map(option => option.value).concat(split(clients.value)))];
      next.allow_public_posts = publicPosts.checked;
      if (row.provider === "github") next.allow_all_repositories = allRepositories.checked;
      if (expiry.value === initialExpiryValue && Number.isInteger(rules.expires_at)) {
        next.expires_at = rules.expires_at;
      } else {
        const seconds = expiry.value ? Math.floor(Date.parse(expiry.value) / 1000) : null;
        if (expiry.value && (!Number.isSafeInteger(seconds) || seconds <= 0)) throw new Error("Choose a valid access expiry.");
        next.expires_at = seconds;
      }
      const allowedTools = [...tools.querySelectorAll("option")].filter(option => option.selected).map(option => option.value);
      await client.manage({ action: "set_policy", connection_id: row.id,
        ...(row.policyHash ? { expected_policy_sha256: row.policyHash } : {}),
        policy: policyPatch(latest.policy, { agent_access: next, allowed_tools: allowedTools }) });
      accessForms.delete(row.id); await refresh();
    }), { disabled: state.busy, focusKey: `${row.id}:save-access` });
    body.append(save);
    body.append(actionButton("Reload saved access (discard draft)", () => run("Saved account access reloaded.", async () => {
      accessForms.delete(row.id);
      const ok = await refresh();
      if (!ok) throw state.error ?? new Error("Could not reload saved account access.");
    }), { disabled: state.busy, focusKey: `${row.id}:reload-access` }));
    form.querySelectorAll("input,select,textarea,button").forEach(node => { node.disabled = state.busy; });
    const fingerprint = () => JSON.stringify([...form.querySelectorAll("input,select,textarea")].map(node =>
      node.multiple ? [...node.querySelectorAll("option")].filter(option => option.selected).map(option => option.value)
        : node.type === "checkbox" ? node.checked : node.value));
    accessForms.set(row.id, { signature, policySignature, fingerprint, initialFingerprint: fingerprint(), form, agents, staleNote });
    return form;
  }

  function stopPolling() {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = null;
    flowEpoch++;
  }

  function isPending(flow) {
    return flow?.status === "waiting" || flow?.status === "exchanging";
  }

  function focusKey(node) {
    return node?.dataset?.accountsField ?? node?.dataset?.accountsAction;
  }

  function restoreFocus(previous, key) {
    if (!active || disposed || !previous || (!previous.isConnected && !key)) return;
    const current = document.activeElement;
    if (current?.isConnected && current !== document.body) return;
    const target = previous.isConnected ? previous : [...root.querySelectorAll("input,select,textarea,button")]
      .find(node => focusKey(node) === key);
    if (target && !target.disabled && (!target.getClientRects || target.getClientRects().length)) {
      target.focus({ preventScroll: true });
    }
  }

  function acceptFlow(flow) {
    if (isPending(flow)) { state.activeFlow = flow; return; }
    state.activeFlow = null;
    flowWatchNotice = null;
    stopPolling();
    if (state.model) state.model.flows = state.model.flows.filter(row => row.id !== flow.id);
    if (flow.status === "complete") notify("Account connected.");
    else {
      const status = { failed: "failed", expired: "expired", cancelled: "was cancelled" }[flow.status] ?? "ended";
      state.error = new Error(`Sign-in ${status}. ${text(flow.error, "Try signing in again.")}`);
    }
  }

  async function run(label, operation, { quiet = false } = {}) {
    if (!active||disposed||state.busy) return null;
    const focused = document.activeElement;
    const previousKey = focusKey(focused);
    state.busy = true;
    state.error = null;
    draw();
    try {
      const value = await operation();
      if (!quiet) notify(label);
      return value;
    } catch (error) {
      state.error = error;
      reportError("settings.accounts", error);
      return null;
    } finally {
      state.busy = false;
      draw();
      restoreFocus(focused, previousKey);
    }
  }

  async function refresh() {
    if(!active||disposed)return false;
    statusController?.abort();const controller=new AbortController();statusController=controller;const epoch=++statusEpoch;
    let refreshed = false;
    try {
      const value=await client.status({signal:controller.signal});
      if(!active||disposed||controller.signal.aborted||epoch!==statusEpoch)return false;
      state.model = connectorPanelModel(value);
      state.status = "ready";
      state.error = null;
      refreshed = true;
      state.provider ??= state.model.choices[0]?.provider ?? null;
      if (state.activeFlow) {
        const observed = (value.flows ?? []).find(flow => flow.id === state.activeFlow.id);
        if (observed) {
          flowWatchNotice = null;
          acceptFlow({ ...state.activeFlow, ...observed });
        } else {
          stopPolling();
          state.activeFlow = null;
          flowWatchNotice = null;
          state.error = new Error("This sign-in is no longer available. Check your connected accounts or start again.");
        }
      }
    } catch (error) {
      if(!active||disposed||controller.signal.aborted||epoch!==statusEpoch)return false;
      state.status = state.model ? "ready" : "error";
      state.error = error;
    }
    if(statusController===controller)statusController=null;
    draw();
    if (isPending(state.activeFlow) && !pollTimer && !flowReads && !flowWatchNotice) pollFlow(state.activeFlow.id);
    if (upstreamSection.open || upstream.loaded) await loadUpstream({ quiet: upstream.loaded });
    return refreshed;
  }

  function pollFlow(flowId, polls = 0) {
    stopPolling();
    if(!active||disposed)return;
    const epoch=flowEpoch;
    pollTimer = setTimeout(async () => {
      pollTimer=null;
      if(!active||disposed||epoch!==flowEpoch)return;
      flowReads++;
      try {
        const flow = await client.manage({ action: "flow", flow_id: flowId });
        if(!active||disposed||epoch!==flowEpoch)return;
        acceptFlow(flow);
        if (flow.status === "complete") {
          await refresh();
          return;
        }
        if (isPending(flow)) {
          if (polls + 1 < MAX_FLOW_POLLS) pollFlow(flowId, polls + 1);
          else flowWatchNotice = "Sign-in status is no longer refreshing. Press Refresh accounts to check again.";
        }
        draw();
      } catch (error) {
        if(!active||disposed||epoch!==flowEpoch)return;
        state.error = error;
        flowWatchNotice = "Sign-in status could not be checked. Press Refresh accounts to check again.";
        draw();
      } finally {
        flowReads--;
        if (active && !disposed && !flowReads && !pollTimer && !flowWatchNotice && isPending(state.activeFlow)) {
          pollFlow(state.activeFlow.id, polls + 1);
        }
      }
    }, FLOW_POLL_MS);
  }

  function connectionRow(row) {
    const item = el("article", `settings-account ${row.ready ? "ready" : "attention"}`);
    const heading = el("header", "settings-account-heading");
    const status = { ready: "Ready", needs_reauth: "Needs sign-in again", error: "Error", cancelled: "Sign-in cancelled", waiting: "Waiting for sign-in", expired: "Sign-in expired", superseded: "Replaced", unknown: "Status unknown" }[row.status] ?? row.status.replaceAll("_", " ");
    heading.append(el("strong", "", row.account), el("small", "", `${row.title} · ${status}`));
    item.append(heading);
    if (row.error) item.append(el("p", "inline-error", row.error));
    const policy = el("div", "settings-account-policy");
    const toggle = (key, labelText, checked, disabled, changes) => {
      const box = el("input");
      box.type = "checkbox";
      box.dataset.accountsField = `${row.id}:${key}`;
      box.checked = checked;
      box.disabled = disabled || state.busy;
      box.addEventListener("change", () => run("Account permissions updated.", async () => {
        await client.manage({ action: "set_policy", connection_id: row.id,
          ...(row.policyHash ? { expected_policy_sha256: row.policyHash } : {}),
          policy: policyPatch(row.policy, changes(box.checked)) });
        await refresh();
      }));
      const shell = el("label", "settings-account-toggle");
      shell.append(box, el("span", "", labelText));
      return shell;
    };
    policy.append(
      toggle("allow_write", "Allow writes (send, post, comment)", row.allowWrite, false, (value) => ({ allow_write: value })),
      toggle("allow_destructive", "Allow destructive actions (merge, delete)", row.allowDestructive, !row.allowWrite, (value) => ({ allow_destructive: value }))
    );
    item.append(policy);
    item.append(accessForm(row));
    const actions = el("div", "settings-account-actions");
    actions.append(actionButton("Check", () => run("Account checked.", async () => {
      await client.manage({ action: "health", connection_id: row.id });
      await refresh();
    }), { disabled: state.busy, focusKey: `${row.id}:check` }));
    const confirming = state.confirmDisconnect === row.id;
    actions.append(actionButton(confirming ? "Confirm disconnect" : "Disconnect", () => {
      if (!confirming) {
        state.confirmDisconnect = row.id;
        draw();
        return;
      }
      state.confirmDisconnect = null;
      run("Account disconnected.", async () => {
        await client.manage({ action: "disconnect", connection_id: row.id });
        await refresh();
      });
    }, { disabled: state.busy, focusKey: `${row.id}:disconnect` }));
    item.append(actions);
    return item;
  }

  function connectForm(model) {
    // Retain the actual input nodes, including secret drafts, only in this mount.
    // Polls and busy redraws must not erase an account the user is entering.
    const key = JSON.stringify([state.provider, model.choices, model.redirectUri]);
    if (formCache && formKey === key) {
      formCache.querySelectorAll("input,select,button").forEach(control => { control.disabled = state.busy; });
      return formCache;
    }
    if (formCache) formCache.querySelectorAll('input[type="password"]').forEach(control => { control.value = ""; });
    const form = el("div", "settings-account-connect");
    formCache = form; formKey = key;
    const select = el("select", "creator-input");
    select.dataset.accountsField = "provider";
    for (const choice of model.choices) {
      const option = el("option", "", choice.title);
      option.value = choice.provider;
      option.selected = choice.provider === state.provider;
      select.append(option);
    }
    select.disabled = state.busy;
    select.addEventListener("change", () => { state.provider = select.value; draw(); });
    form.append(labelled("Service", select));
    const choice = model.choices.find((item) => item.provider === state.provider);
    if (!choice) return form;

    const tokenInput = inputField("password", choice.signIn === "token" ? "Bot token" : "Access token");
    const label = inputField("text", "Optional name, e.g. work");
    tokenInput.maxLength = 8192; label.maxLength = 128;
    const connectToken = () => run(`${choice.title} account connected.`, async () => {
      if (!tokenInput.value.trim()) throw new Error("Paste an access or bot token before connecting.");
      await client.manage({ action: "connect_token", provider: choice.provider, token: tokenInput.value, account_label: label.value });
      tokenInput.value = "";
      label.value = "";
      await refresh();
    });

    // Dual providers: the token path (Option 1) and the registered-app sign-in (Option 2) are separate sections.
    const dual = choice.signIn !== "token";
    const optionOne = dual ? el("div", "settings-account-option") : form;
    const optionTwo = dual ? el("div", "settings-account-option") : form;
    if (dual) {
      optionOne.append(el("h4", "settings-account-option-title", choice.provider === "github"
        ? "Option 1: Paste a Personal Access Token (fastest — supports full permissions)"
        : "Option 1: Paste an access token"));
      optionTwo.append(el("h4", "settings-account-option-title", choice.provider === "github"
        ? "Option 2: Register a GitHub OAuth / Device-Flow App"
        : `Option 2: Register a ${choice.title} OAuth app`));
      form.append(optionOne, optionTwo);
    }
    if (choice.signIn === "device" && !choice.needsClient) {
      optionTwo.append(el("p", "creator-field-help", "Sign in on github.com with a one-time code, or paste a personal access token."));
      optionTwo.append(actionButton("Sign in with GitHub", () => run("GitHub sign-in started.", async () => {
        const flow = await client.manage({ action: "begin", provider: "github", account_label: label.value });
        state.activeFlow = flow;
        flowWatchNotice = null;
        pollFlow(flow.id);
      }, { quiet: true }), { secondary: false, disabled: state.busy }));
    }
    if (choice.signIn !== "token") {
        const editor = choice.needsClient ? optionTwo : el("details", "settings-account-registration");
        if (!choice.needsClient) {
          editor.append(el("summary", "", "Change app registration"),
            el("p", "creator-field-help", `App registered · client ID ending ${choice.registration.clientId.slice(-6)}${choice.registration.hasSecret ? " · client secret saved" : ""}.`));
          optionTwo.append(editor);
        }
        const clientId = inputField("text", "OAuth client ID");
        const secret = inputField("password", choice.registration?.hasSecret ? "Leave blank to keep the saved secret" : "Client secret (if your app has one)");
        const tenant = inputField("text", "Tenant (common, organizations, or a tenant ID)");
        clientId.value = choice.registration?.clientId ?? ""; tenant.value = choice.registration?.tenant ?? "";
        clientId.maxLength = 512; secret.maxLength = 4096; tenant.maxLength = 128;
        const clearSecret = inputField("checkbox");
        editor.append(el("p", "creator-field-help", choice.signIn === "device"
          ? "For GitHub sign-in, register your own OAuth app with Device Flow enabled, then enter its client ID. You can also paste a personal access token below."
          : `${choice.title} sign-in needs your own registered app. Use this redirect URI: ${model.redirectUri}`));
        editor.append(labelled("Client ID", clientId));
        if (choice.signIn !== "device") {
          editor.append(labelled("Client secret", secret));
          if (choice.registration?.hasSecret) editor.append(labelled("Remove saved client secret", clearSecret, "A new secret above replaces the saved secret instead."));
        }
        if (choice.needsTenant) editor.append(labelled("Tenant", tenant));
        editor.append(actionButton("Save app registration", () => run(`${choice.title} app saved.`, async () => {
          if (!clientId.value.trim()) throw new Error("Enter the registered app's OAuth client ID before saving.");
          await client.manage({
            action: "configure", provider: choice.provider, client_id: clientId.value,
            client_secret: secret.value, ...(clearSecret.checked && !secret.value ? { clear_secret: true } : {}),
            ...(choice.needsTenant ? { tenant: tenant.value } : {})
          });
          secret.value = "";
          await refresh();
        }), { disabled: state.busy }));
    }
    if (choice.signIn === "browser" && !choice.needsClient) {
        optionTwo.append(actionButton(`Sign in with ${choice.title}`, () => run("Sign-in started.", async () => {
          const flow = await client.manage({ action: "begin", provider: choice.provider, account_label: label.value });
          state.activeFlow = flow;
          flowWatchNotice = null;
          pollFlow(flow.id);
        }, { quiet: true }), { secondary: false, disabled: state.busy }));
    }
    optionOne.append(labelled(choice.signIn === "token" ? "Bot token" : "Or paste a token", tokenInput,
      "Stored encrypted in Agent Rocko and never shown again."), labelled("Account name", label));
    optionOne.append(actionButton("Connect with token", connectToken, { disabled: state.busy }));
    return form;
  }

  function safeHttpsUrl(raw) {
    if (typeof raw !== "string") return null;
    const trimmed = raw.trim();
    if (!trimmed || trimmed.length > 4096) return null;
    try {
      const parsed = new URL(trimmed);
      if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
      return parsed.href;
    } catch {
      return null;
    }
  }

  function flowNotice(flow) {
    const notice = el("div", "settings-account-flow");
    const verificationHref = safeHttpsUrl(flow.verification_uri);
    const authorizationHref = safeHttpsUrl(flow.authorization_url);
    if (flow.user_code && flow.verification_uri) {
      notice.append(el("p", "", "Open the page below and enter this code:"), el("code", "settings-account-code", flow.user_code));
      if (verificationHref) {
        const link = el("a", "", flow.verification_uri);
        link.href = verificationHref;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        notice.append(link);
      } else {
        notice.append(el("p", "inline-error", "Verification link blocked: provider URL must use HTTPS."));
      }
    } else if (flow.authorization_url) {
      notice.append(el("p", "", "Finish signing in on the provider's page, then return here."));
      if (authorizationHref) {
        const link = el("a", "button", "Open sign-in page");
        link.href = authorizationHref;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        notice.append(link);
      } else {
        notice.append(el("p", "inline-error", "Sign-in link blocked: provider URL must use HTTPS."));
      }
    }
    if (!flow.user_code && !flow.authorization_url) notice.append(el("p", "", "Finish on the sign-in page you opened earlier, or cancel and start again."));
    if (flow.error) notice.append(el("p", "inline-error", flow.error));
    if (flowWatchNotice) notice.append(el("p", "inline-warning", flowWatchNotice));
    notice.append(actionButton("Cancel sign-in", () => cancelFlow(flow), { disabled: state.busy, focusKey: `cancel:${flow.id}` }));
    return notice;
  }

  function cancelFlow(flow) {
    return run("Sign-in cancelled.", async () => {
      await client.manage({ action: "cancel_flow", flow_id: flow.id });
      if (state.activeFlow?.id === flow.id) {
        stopPolling(); state.activeFlow = null; flowWatchNotice = null;
      }
      await refresh();
    });
  }

  function draw() {
    if(!active||disposed)return;
    const focused = document.activeElement;
    const previous = focused && root.contains(focused) ? focused : null;
    const previousKey = focusKey(previous);
    const heading = el("div", "creator-section-heading");
    heading.append(el("h3", "", "Accounts"),actionButton("Refresh accounts",refresh,{disabled:state.busy||state.status==="loading"}));
    const body = [heading, el("p", "creator-field-help",
      "Connect GitHub, Gmail, Outlook, Discord, Telegram or X. New accounts are read-only with agent access off. Select allowed agents and destinations under each account; writes also follow your approval settings.")];
    if (state.error) body.push(el("p", "inline-error", state.error.message ?? String(state.error)));
    if (state.status === "loading") body.push(el("p", "creator-empty-copy", "Loading accounts…"));
    if (state.status === "ready" && state.model) {
      const list = el("div", "settings-account-list");
      if (state.model.empty) list.append(el("p", "creator-empty-copy", "No accounts connected yet."));
      state.model.connections.forEach((row) => list.append(connectionRow(row)));
      body.push(list);
      if (state.activeFlow && (state.activeFlow.status === "waiting" || state.activeFlow.status === "exchanging")) {
        body.push(flowNotice(state.activeFlow));
      }
      for (const flow of state.model.flows.filter(row => row.id !== state.activeFlow?.id)) {
        const title = state.model.choices.find(choice => choice.provider === flow.provider)?.title ?? "Account";
        const pending = el("div", "settings-account-flow");
        pending.append(el("p", "", `A sign-in for ${title} is still pending.`),
          actionButton("Resume sign-in", () => {
            if (state.busy) return;
            state.error = null; flowWatchNotice = null; state.activeFlow = flow;
            pollFlow(flow.id); draw();
          }, { disabled: state.busy, focusKey: `resume:${flow.id}` }),
          actionButton("Cancel pending sign-in", () => cancelFlow(flow), { disabled: state.busy, focusKey: `cancel-pending:${flow.id}` }));
        body.push(pending);
      }
    }
    dynamic.replaceChildren(...body);
    const form = state.model ? connectForm(state.model) : null;
    if (mountedForm !== form) {
      mountedForm?.remove();
      if (form) formSlot.append(form);
      mountedForm = form;
    }
    restoreFocus(previous, previousKey);
  }

  draw();
  refresh();
  return { element: root, refresh, loadUpstreamPreferences: loadUpstream,
    suspend(){if(disposed||!active)return;active=false;statusEpoch++;statusController?.abort();invalidateUpstreamReads();stopPolling();},
    resume(){if(disposed||active)return;active=true;refresh();},
    dispose(){disposed=true;active=false;statusEpoch++;statusController?.abort();invalidateUpstreamReads();stopPolling();
      formCache?.querySelectorAll('input[type="password"]').forEach(control => { control.value = ""; });
      formCache=null;formKey=null;
      accessForms.clear();
    }
  };
}
