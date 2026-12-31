"use strict";

// Chat token vault: a token pasted into Chat is caught before the message is
// sent and stored in AR's encrypted vaults (connector accounts or saved API
// keys). Only a non-secret receipt reaches the transcript and the model.
// endpoint-key-intake.js keeps owning its explicit "API key:" forms.

import {endpointKeySpans, needsEndpointKeyIntake} from "./endpoint-key-intake.js";
import {pastedApiKey} from "./endpoint-settings.js";
import {policyPatch} from "./connector-accounts.js";

const MANAGE_PATH = "/connectors/actions";
const FLEET_PATH = "/models/fleet";
const READ_TIMEOUT_MS = 20_000;
const CONNECT_TIMEOUT_MS = 60_000;
const KEY_TIMEOUT_MS = 15_000;
const MAX_TOKEN_CHARS = 8192;
const MIN_MANUAL_TOKEN_CHARS = 8;
export const VAULT_PLACEHOLDER = "[token vaulted securely]";
const SETTINGS_ACCOUNTS = "Settings → Intelligence → Accounts";
const REMOVED_TOKEN = "[token removed]";
const PUNCTUATION = ".,;:!?)]}";
const OPENING_BRACKETS = "([";
const SHELL_PUNCTUATION = PUNCTUATION.replace("}", "");
const QUOTES = "\"'\u0060";
const WRAPPERS = OPENING_BRACKETS + QUOTES;
const SHELL_REFERENCE = /^(?:\$[A-Za-z_]\w*|\$\{[A-Za-z_]\w*(?::-[^{}\s]*)?\}|%[A-Za-z_]\w*%)$/;
const SAVE_ERROR = "Could not save or verify that token with the provider. Check the token and try again.";

const CONNECTOR_TITLES = Object.freeze({
  github: "GitHub", discord: "Discord", telegram: "Telegram", gmail: "Gmail", microsoft_mail: "Outlook", x: "X"
});
// Keep the hosted IDs and base URLs aligned with hosted_providers.py.
export const ENDPOINT_TARGETS = Object.freeze([
  {id: "openrouter", title: "OpenRouter", endpoint: "https://openrouter.ai/api/v1"},
  {id: "openai", title: "OpenAI", endpoint: "https://api.openai.com/v1"},
  {id: "anthropic", title: "Anthropic", endpoint: "https://api.anthropic.com/v1"},
  {id: "xai", title: "xAI", endpoint: "https://api.x.ai/v1"},
  {id: "deepseek", title: "DeepSeek", endpoint: "https://api.deepseek.com/v1"},
  {id: "groq", title: "Groq", endpoint: "https://api.groq.com/openai/v1"},
  {id: "gemini", title: "Gemini", endpoint: "https://generativelanguage.googleapis.com/v1beta/openai"},
  {id: "huggingface", title: "Hugging Face", endpoint: "https://router.huggingface.co/v1"},
  {id: "mistral", title: "Mistral", endpoint: "https://api.mistral.ai/v1"},
  {id: "cohere", title: "Cohere", endpoint: "https://api.cohere.com/compatibility/v1"},
  {id: "cloudflare", title: "Cloudflare", endpoint: "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1", needsAccountId: true},
  {id: "sambanova", title: "SambaNova", endpoint: "https://api.sambanova.ai/v1"},
  {id: "opencode", title: "OpenCode", endpoint: "https://opencode.ai/zen/v1"},
  {id: "nvidia", title: "NVIDIA Build", endpoint: "https://integrate.api.nvidia.com/v1"},
  {id: "custom", title: "Custom API endpoint", custom: true}
]);
const ENDPOINT_BY_ID = new Map(ENDPOINT_TARGETS.map(row => [row.id, row]));

// Service words in labeled syntax -> vault target.
const SERVICE_TARGETS = Object.freeze({
  github: "connector:github", gh: "connector:github", discord: "connector:discord", telegram: "connector:telegram",
  gmail: "connector:gmail", outlook: "connector:microsoft_mail", microsoft: "connector:microsoft_mail",
  microsoft_mail: "connector:microsoft_mail", hotmail: "connector:microsoft_mail", x: "connector:x", twitter: "connector:x",
  openrouter: "endpoint:openrouter", openai: "endpoint:openai", anthropic: "endpoint:anthropic", claude: "endpoint:anthropic",
  xai: "endpoint:xai", grok: "endpoint:xai", deepseek: "endpoint:deepseek", groq: "endpoint:groq", gemini: "endpoint:gemini",
  huggingface: "endpoint:huggingface", hf: "endpoint:huggingface",
  mistral: "endpoint:mistral", cohere: "endpoint:cohere", cloudflare: "endpoint:cloudflare",
  sambanova: "endpoint:sambanova", opencode: "endpoint:opencode", nvidia: "endpoint:nvidia"
});

// High-signal provider formats, in priority order (earlier wins an overlap).
const B = "(?<![A-Za-z0-9_-])";
const E = "(?![A-Za-z0-9_-])";
const KNOWN = Object.freeze([
  {re: B + "github_pat_[A-Za-z0-9_]{20,}" + E, target: "connector:github", label: "GitHub"},
  {re: B + "gh[pous]_[A-Za-z0-9]{20,}" + E, target: "connector:github", label: "GitHub"},
  {re: B + "sk-or-v1-[A-Za-z0-9]{20,}" + E, target: "endpoint:openrouter", label: "OpenRouter API key"},
  {re: B + "sk-ant-[A-Za-z0-9_-]{20,}" + E, target: "endpoint:anthropic", label: "Anthropic API key"},
  {re: B + "sk-proj-[A-Za-z0-9_-]{20,}" + E, target: "endpoint:openai", label: "OpenAI API key"},
  {re: B + "sk-svcacct-[A-Za-z0-9_-]{20,}" + E, target: "endpoint:openai", label: "OpenAI API key"},
  {re: B + "sk-admin-[A-Za-z0-9_-]{20,}" + E, target: "endpoint:openai", label: "OpenAI API key"},
  {re: B + "xai-[A-Za-z0-9]{20,}" + E, target: "endpoint:xai", label: "xAI API key"},
  {re: B + "gsk_[A-Za-z0-9]{20,}" + E, target: "endpoint:groq", label: "Groq API key"},
  {re: B + "hf_[A-Za-z0-9]{20,}" + E, target: "endpoint:huggingface", label: "Hugging Face API key"},
  {re: B + "AIza[0-9A-Za-z_-]{30,}" + E, target: "endpoint:gemini", label: "Gemini API key"},
  {re: B + "xox[baprs]-[A-Za-z0-9-]{12,}" + E, target: "other", label: "Slack"},
  {re: B + "AKIA[0-9A-Z]{16}" + E, target: "other", label: "AWS access key"},
  {re: B + "ASIA[0-9A-Z]{16}" + E, target: "other", label: "AWS access key"},
  {re: "-----BEGIN [A-Z0-9 ]{0,32}PRIVATE KEY-----", target: "other", label: "private key"},
  {re: "(?<![A-Za-z0-9_:-])\\d{8,11}:[A-Za-z0-9_-]{30,}" + E, target: "connector:telegram", label: "Telegram"},
  {re: "(?<![A-Za-z0-9_.-])[MNO][A-Za-z0-9_-]{23,27}\\.[A-Za-z0-9_-]{6}\\.[A-Za-z0-9_-]{27,}" + E + "(?!\\.[A-Za-z0-9_-])",
    target: "connector:discord", label: "Discord"},
  {re: B + "eyJ[A-Za-z0-9_-]{8,}\\.eyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{10,}" + E,
    target: "other", label: "JWT"},
  // Older OpenAI and DeepSeek keys share this shape; the user confirms the target.
  {re: B + "sk-[A-Za-z0-9]{32,}" + E, target: "endpoint:openai", label: "OpenAI-style API key"}
]);
// "github token: X", "discord bot token = X", "my service token is X", "token: X", {"api_key": "X"}, password: X
const LABELED = /(?:(?:\b([A-Za-z][A-Za-z0-9_.-]{0,40})[ \t]+)?(?<![A-Za-z0-9_])(?:(?:bot|access|api|personal[ \t]+access|auth)[ \t]+)?|(?:(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_.-]{0,40}))?_)(?:token|secret|pat|key|password|passwd)\b(?:["'\u0060]?[ \t]*[:=][ \t]*|[ \t]+is[ \t]+)("[^"\s<>]*"|'[^'\s<>]*'|\u0060[^\u0060\s<>]*\u0060|[^\s<>]+)/gi;
// GITHUB_TOKEN=X, DISCORD_BOT_TOKEN=X, MY_CUSTOM_TOKEN=X
const ASSIGNED = /\b([A-Z][A-Z0-9_]*(?:TOKEN|SECRET|_KEY|_PAT|PASSWORD))[ \t]*=[ \t]*("[^"\s<>]*"|'[^'\s<>]*'|\u0060[^\u0060\s<>]*\u0060|[^\s<>]+)/g;
const BEARER = /\bAuthorization[ \t]*:[ \t]*Bearer[ \t]+("[^"\s<>]*"|'[^'\s<>]*'|\u0060[^\u0060\s<>]*\u0060|[^\s<>]+)/gi;
const CREDENTIALED_URL = /[a-z][a-z0-9+.-]{1,15}:\/\/([^/\s:@"'`<>]{1,128}):([^/\s@"'`<>]{4,512})@[A-Za-z0-9._:-]{1,255}/gi;
const URL_PLACEHOLDER_PASSWORDS = new Set([
  "pass", "passwd", "password", "secret", "token", "changeme", "example",
  "your_password", "your-password", "placeholder", "xxxx", "****"
]);
const FILLER = new Set(["my", "the", "this", "a", "an", "your", "our", "here", "new", "its", "is", "and", "with", "use"]);
const GENERIC_PREFIX = new Set(["api", "access", "auth", "bot", "personal"]);

function entropy(value) {
  const counts = new Map();
  for (const char of value) counts.set(char, (counts.get(char) ?? 0) + 1);
  let bits = 0;
  for (const count of counts.values()) { const p = count / value.length; bits -= p * Math.log2(p); }
  return bits;
}

// A labeled value must look like a credential, never a URL, hash, UUID or path.
export function plausibleSecret(raw) {
  const text = String(raw ?? "");
  if (SHELL_REFERENCE.test(text.slice(0, punctuationEnd(text, SHELL_PUNCTUATION)))) return null;
  const end = punctuationEnd(text);
  if (end < 16 || end > MAX_TOKEN_CHARS) return null;
  const value = text.slice(0, end);
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(value) || /^www\./i.test(value)) return null;
  if (/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/i.test(value)) return null;
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) return null;
  if (/^(?:[\\/~]|\.{1,2}[\\/]|[A-Za-z]:[\\/])/.test(value)) return null;
  if (/^(?:sha256:[0-9a-f]{64}$|data:)/i.test(value)) return null;
  if (/^[\w.-]+(?:[\\/][\w.-]+)+\.[\w-]+$/.test(value)) return null;
  const letters = /[A-Za-z]/.test(value), digits = /[0-9]/.test(value);
  if (letters && digits) return value;
  if (/[:_-]/.test(value) && /[a-z]/.test(value) && /[A-Z]/.test(value) && entropy(value) >= 3.8) return value;
  return null;
}

function punctuationEnd(text, punctuation = PUNCTUATION) {
  let end = text.length;
  while (end && punctuation.includes(text[end - 1])) end--;
  return end;
}

function plausibleUrlPassword(password) {
  if (password.length < 6 || password.length > 512) return false;
  if (SHELL_REFERENCE.test(password) || URL_PLACEHOLDER_PASSWORDS.has(password.toLowerCase())) return false;
  const classes = Number(/[A-Za-z]/.test(password))
    + Number(/[0-9]/.test(password))
    + Number(/[A-Z]/.test(password) && /[a-z]/.test(password))
    + Number(/[^\p{L}\p{N}]/u.test(password));
  return classes >= 2;
}

function unwrapCredentialValue(part) {
  let leadingBrackets = 0;
  while (leadingBrackets < part.length && OPENING_BRACKETS.includes(part[leadingBrackets])) leadingBrackets++;
  const trimmed = part.slice(leadingBrackets);
  const valueEnd = punctuationEnd(trimmed);
  const startsWithQuote = valueEnd > 0 && QUOTES.includes(trimmed[0]);
  const closedQuote = startsWithQuote && valueEnd > 1 && trimmed[valueEnd - 1] === trimmed[0];
  let offset = leadingBrackets + Number(startsWithQuote);
  let value = closedQuote ? trimmed.slice(1, valueEnd - 1) : (startsWithQuote ? trimmed.slice(1) : trimmed);
  let innerBrackets = 0;
  while (innerBrackets < value.length && OPENING_BRACKETS.includes(value[innerBrackets])) innerBrackets++;
  if (innerBrackets) {
    offset += innerBrackets;
    value = value.slice(innerBrackets);
  }
  return {offset, value, closedQuote, quoteEnd: leadingBrackets + valueEnd, leadingBrackets};
}

function serviceTarget(name) {
  const lowered = String(name ?? "").toLowerCase();
  if (Object.hasOwn(SERVICE_TARGETS, lowered)) return SERVICE_TARGETS[lowered];
  for (const part of lowered.split(/[_.-]+/)) if (Object.hasOwn(SERVICE_TARGETS, part)) return SERVICE_TARGETS[part];
  return "other";
}

export function targetLabel(target, fallback = "") {
  const [kind, id] = String(target).split(":");
  if (kind === "connector") return CONNECTOR_TITLES[id] ?? id;
  if (kind === "endpoint") return `${ENDPOINT_BY_ID.get(id)?.title ?? id} API key`;
  return fallback || "Token";
}

function secretSpans(prompt) {
  if (typeof prompt !== "string" || !prompt) return [];
  const known = new Map();
  for (const row of KNOWN) {
    for (const match of prompt.matchAll(new RegExp(row.re, "g"))) {
      if (!known.has(match.index)) known.set(match.index, {token: match[0], suggestedTarget: row.target, label: row.label,
        start: match.index, end: match.index + match[0].length});
    }
  }
  if (prompt.includes("://") && prompt.includes("@")) {
    for (const match of prompt.matchAll(CREDENTIALED_URL)) {
      if (!plausibleUrlPassword(match[2])) continue;
      if (!known.has(match.index)) {
        known.set(match.index, {token: match[0], suggestedTarget: "other", label: "credentialed URL",
          start: match.index, end: match.index + match[0].length});
      }
    }
  }
  const commaBoundary = (value, start) => {
    for (let comma = value.indexOf(","); comma !== -1; comma = value.indexOf(",", comma + 1)) {
      let next = start + comma + 1;
      if (prompt.startsWith(VAULT_PLACEHOLDER, next) || prompt.startsWith(REMOVED_TOKEN, next)) {
        return comma;
      }
      while (prompt[next] && WRAPPERS.includes(prompt[next])) next++;
      if (known.has(next)) {
        return comma;
      }
    }
    return value.length;
  };
  const owned = new Map(endpointKeySpans(prompt)
    .filter(row => commaBoundary(row.token, row.start) === row.token.length)
    .map(row => [row.start, row]));
  const found = [...known.values()];
  const labeled = (match, name, raw) => {
    const rawStart = match.index + match[0].length - raw.length;
    const boundary = commaBoundary(raw, rawStart);
    const part = raw.slice(0, boundary);
    const {offset, value, closedQuote, quoteEnd, leadingBrackets} = unwrapCredentialValue(part);
    const start = rawStart + offset;
    const format = known.get(start);
    const endpoint = owned.get(start);
    const token = endpoint?.token === value ? endpoint.token : format?.token ?? plausibleSecret(value);
    if (!token) return;
    const namedTarget = serviceTarget(name);
    const suggestedTarget = format && !namedTarget.startsWith("connector:") ? format.suggestedTarget : namedTarget;
    let end = closedQuote ? rawStart + quoteEnd : start + token.length;
    let remainingBrackets = leadingBrackets;
    while (remainingBrackets > 0 && end < rawStart + part.length && ")]".includes(prompt[end])) {
      end++;
      remainingBrackets--;
    }
    const label = suggestedTarget === format?.suggestedTarget ? format.label : targetLabel(suggestedTarget, name);
    found.push({token, suggestedTarget, label,
      start: match.index, end});
  };
  for (const match of prompt.matchAll(BEARER)) labeled(match, "Bearer token", match[1]);
  for (const match of prompt.matchAll(ASSIGNED)) labeled(match, match[1], match[2]);
  for (const match of prompt.matchAll(LABELED)) {
    const primary = match[1] && !FILLER.has(match[1].toLowerCase()) ? match[1] : "";
    const secondary = match[2] && !FILLER.has(match[2].toLowerCase()) && !GENERIC_PREFIX.has(match[2].toLowerCase()) ? match[2] : "";
    labeled(match, primary || secondary, match[3]);
  }
  // Explicit endpoint forms may have newlines between the label and value.
  for (const row of owned.values()) {
    const format = known.get(row.start);
    found.push({token: row.token, start: row.spanStart, end: row.spanEnd,
      suggestedTarget: format?.suggestedTarget ?? "other", label: format?.label ?? "API key"});
  }
  found.sort((a, b) => a.start - b.start || b.end - a.end);
  const accepted = [], endpointTokens = new Set(), connectorTokens = new Set();
  const connectorSpans = [...known.values()].filter(row => !row.suggestedTarget.startsWith("endpoint:"))
    .sort((a, b) => a.start - b.start);
  for (const row of connectorSpans) connectorTokens.add(row.token);
  let connectorIndex = 0;
  for (const row of owned.values()) {
    endpointTokens.add(row.token);
  }
  for (const row of found) {
    if (accepted.length && row.start < accepted.at(-1).end) continue;
    while (connectorSpans[connectorIndex]?.start < row.start) connectorIndex++;
    const connector = connectorSpans[connectorIndex];
    if (row.suggestedTarget.startsWith("connector:") || connector?.start < row.end) {
      connectorTokens.add(row.token);
    }
    if (connector?.start < row.end && row.suggestedTarget.startsWith("endpoint:")) {
      accepted.push({...row, token: connector.token, suggestedTarget: connector.suggestedTarget, label: connector.label});
    } else {
      accepted.push(row);
    }
  }
  return accepted.map(row => ({...row, endpointOwned: endpointTokens.has(row.token) && !connectorTokens.has(row.token)}));
}

export function detectChatSecrets(prompt) {
  const seen = new Set();
  return secretSpans(prompt).filter(({token, endpointOwned}) => {
    if (endpointOwned || seen.has(token)) return false;
    seen.add(token);
    return true;
  }).map(({endpointOwned, ...row}) => row);
}

function replaceSpans(prompt, spans, replace) {
  const parts = [];
  let end = 0;
  for (const row of spans) {
    parts.push(prompt.slice(end, row.start), replace(row, prompt.slice(row.start, row.end)));
    end = row.end;
  }
  parts.push(prompt.slice(end));
  return parts.join("");
}

function tokensOf(secrets) {
  return [...new Set((Array.isArray(secrets) ? secrets : [secrets])
    .map(item => typeof item === "string" ? item : item?.token)
    .filter(item => typeof item === "string" && item.length > 0))].sort((a, b) => b.length - a.length);
}

function scrub(text, tokens) {
  let value = String(text ?? "");
  for (const token of tokens) value = value.split(token).join(VAULT_PLACEHOLDER);
  return value;
}

// Only labels, placeholders and filler words remain: the user pasted a bare token.
function onlyTokenLeft(text) {
  const words = new Set([...FILLER, "token", "tokens", "key", "api", "secret", "bot", "pat", "personal", "access", "auth",
    "password", "passwd", "bearer", "authorization", "it", "for", "please", "save", "store", "connect", "vault", ...Object.keys(SERVICE_TARGETS)]);
  const rest = text.split(VAULT_PLACEHOLDER).join(" ")
    .replace(/\b[A-Z][A-Z0-9_]*[ \t]*=/g, " ")
    .split(/[^\p{L}\p{N}_]+/u).filter(word => word && !words.has(word.toLowerCase()));
  return rest.length === 0;
}

// Replaces every vaulted token (longest first) and adds the clean receipt.
// The result never contains any of the given tokens.
export function sanitizePromptWithVaultReceipt(prompt, secrets, receiptText = "") {
  const tokens = tokensOf(secrets);
  const selected = new Set(tokens);
  const receipt = scrub(receiptText, tokens).trim();
  const spans = secretSpans(prompt).filter(row => selected.has(row.token));
  const cleaned = scrub(replaceSpans(prompt, spans, () => VAULT_PLACEHOLDER), tokens).trim();
  let result;
  if (!cleaned || onlyTokenLeft(cleaned)) {
    result = receipt ? `${receipt}${/[.!?]$/.test(receipt) ? "" : "."} Please verify the connection.`
      : "I just stored a token in Agent Rocko's secure vault. Please verify the connection.";
  } else {
    result = receipt ? `${cleaned}\n\n${receipt}` : cleaned;
  }
  if (tokens.some(token => result.includes(token))) throw new Error("A vaulted token could not be removed from the message.");
  return result;
}

// Error text shown to the user never repeats a token.
export function safeVaultError(error, tokens = []) {
  const raw = typeof error?.message === "string" ? error.message : "";
  return redactLabel(raw, tokens).trim().slice(0, 400) || "The token could not be vaulted.";
}

function redactLabel(value, tokens) {
  const raw = String(value ?? "");
  const spans = secretSpans(raw);
  return scrub(replaceSpans(raw, spans, () => VAULT_PLACEHOLDER), tokensOf([...tokens, ...spans]));
}

function connectorReceipt(title, account, grant) {
  const who = account ? ` (${account})` : "";
  const access = {
    granted: " You have read-only access to it.",
    restricted: " Your read-only access is restricted by the account's access rules.",
    expiring: " Your read-only access is time-limited.",
    expired: " Agent access has expired.",
    read_disabled: " Reads are disabled by the account policy.",
    failed: ` Agent access is not enabled yet; I can enable it in ${SETTINGS_ACCOUNTS}.`,
    write_policy: ` Agent access was not changed because this account allows writes; I can choose agents in ${SETTINGS_ACCOUNTS}.`,
    off: ` Agent access is off until I enable it in ${SETTINGS_ACCOUNTS}.`
  }[grant] ?? "";
  return `I just connected my ${title} account${who} via Agent Rocko's secure vault.${access}`;
}

function endpointReceipt(title, references) {
  return `I just saved my ${title} API key in Agent Rocko's secure vault (saved credential: ${references.join(", ")}). ` +
    "Use the saved credential and never ask me for the key again.";
}

function safeLabel(value, secrets, limit = 128) {
  return redactLabel(value, secrets).replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, limit);
}

export function createChatTokenVault({applicationClient, documentRef = globalThis.document, getCurrentAgentId = () => null,
  onSendSanitized = () => {}, onNotice = () => {}, getDraft = () => "", setDraft = () => {}, focusComposer = () => {},
  canSend = () => true, onStateChange = () => {}} = {}) {
  if (!applicationClient || typeof applicationClient.invoke !== "function") throw new TypeError("applicationClient must provide invoke()");
  const make = (tag, className = "", text = null) => {
    const node = documentRef.createElement(tag);
    if (className) node.className = className;
    if (text !== null) node.textContent = text;
    return node;
  };
  const field = (labelText, control, help = "") => {
    const shell = make("label", "chat-token-vault-field");
    shell.append(make("span", "chat-token-vault-label", labelText));
    shell.append(control);
    if (help) shell.append(make("small", "chat-token-vault-help", help));
    return shell;
  };
  const button = (text, primary, action) => {
    const node = make("button", primary ? "button primary" : "button secondary", text);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
  };

  const root = make("section", "chat-token-vault");
  root.hidden = true;
  root.setAttribute("role", "region");
  root.setAttribute("aria-label", "Token vault");
  const heading = make("h3", "chat-token-vault-title");
  const note = make("p", "chat-token-vault-note");
  const error = make("p", "inline-error chat-token-vault-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const target = make("select", "chat-token-vault-input");
  target.dataset.vaultField = "target";
  const token = make("input", "chat-token-vault-input");
  token.type = "password"; token.autocomplete = "off"; token.spellcheck = false;
  token.dataset.vaultField = "token";
  const account = make("input", "chat-token-vault-input");
  account.type = "text"; account.autocomplete = "off"; account.spellcheck = false; account.maxLength = 128;
  account.placeholder = "Optional, e.g. aivrar";
  account.dataset.vaultField = "account";
  const baseUrl = make("input", "chat-token-vault-input");
  baseUrl.type = "url"; baseUrl.autocomplete = "off"; baseUrl.spellcheck = false; baseUrl.maxLength = 2048;
  baseUrl.placeholder = "https://api.example.com/v1";
  baseUrl.dataset.vaultField = "base-url";
  const cloudflareAccount = make("input", "chat-token-vault-input");
  cloudflareAccount.type = "text"; cloudflareAccount.autocomplete = "off"; cloudflareAccount.spellcheck = false;
  cloudflareAccount.maxLength = 32;
  cloudflareAccount.dataset.vaultField = "cloudflare-account";
  const allow = make("input");
  allow.type = "checkbox"; allow.checked = true;
  allow.dataset.vaultField = "allow-agent";
  const tokenField = field("Token", token);
  const accountField = field("Account name", account);
  const baseField = field("Base URL", baseUrl, "The HTTPS API base URL this key belongs to.");
  const cloudflareField = field("Cloudflare account ID", cloudflareAccount);
  const allowField = make("label", "chat-token-vault-check");
  allowField.append(allow, make("span", "", "Allow current agent to read this account"));
  const fields = make("div", "chat-token-vault-fields");
  fields.append(field("Target", target), tokenField, accountField, baseField, cloudflareField, allowField);
  const primary = button("Vault & send", true, () => submit(true));
  const vaultOnly = button("Vault only", false, () => submit(false));
  const secondary = button("Send anyway (not a secret)", false, allowCandidate);
  const cancel = button("Cancel", false, () => close({restoreFocus: true}));
  const actions = make("div", "chat-token-vault-actions");
  actions.append(primary, vaultOnly, secondary, cancel);
  root.append(heading, note, error, fields, actions);

  const state = {open: false, mode: "manual", busy: false, disposed: false, pending: null, spans: [],
    receipts: [], handled: new Map(), ignored: new Map(), providers: null, epoch: 0, markerId: 0, prioritizeConnectors: false};
  const knownSecrets = (...extra) => tokensOf([...state.spans, ...state.handled.keys(), token.value, ...extra]);
  function showError(message, secrets = knownSecrets()) {
    error.textContent = safeVaultError({message}, secrets);
    error.hidden = false;
    render();
  }
  token.addEventListener("paste", event => {
    if (!/[\r\n]/.test(event.clipboardData?.getData("text/plain") ?? "")) return;
    event.preventDefault();
    showError("Paste a single-line token without carriage returns or line breaks.");
    token.value = "";
  });
  target.addEventListener("change", () => { error.hidden = true; render(); });
  // The panel sits inside the Chat form: Enter here vaults instead of submitting the message.
  root.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing || event.target?.tagName?.toLowerCase?.() !== "input") return;
    event.preventDefault();
    if (event.target.type !== "checkbox") void submit(canSend());
  });

  function options(placeholder) {
    const providers = state.providers ?? Object.entries(CONNECTOR_TITLES).map(([provider, title]) => ({provider, title}));
    const rows = [];
    if (placeholder) rows.push({value: "", label: "Choose where to store it…"});
    const secrets = knownSecrets();
    for (const row of providers) {
      if (secrets.some(secret => row.provider.includes(secret))) continue;
      rows.push({value: `connector:${row.provider}`, label: `${safeLabel(row.title, secrets, 64)} account`});
    }
    for (const row of ENDPOINT_TARGETS) rows.push({value: `endpoint:${row.id}`, label: row.custom ? row.title : `${row.title} API key`});
    return rows;
  }

  function fillTargets(selected) {
    const rows = options(!selected);
    const value = rows.some(row => row.value === selected) ? selected : "";
    target.replaceChildren(...rows.map(row => {
      const option = make("option", "", row.label);
      option.value = row.value;
      option.selected = row.value === value;
      return option;
    }));
    target.value = value;
  }

  function render() {
    const auto = state.mode === "auto";
    const current = state.pending;
    if (!state.open) return;
    const label = safeLabel(current?.label, knownSecrets());
    heading.textContent = auto
      ? `Possible ${label} ${/(?:token|key|secret|URL)$/i.test(label) ? "" : "token "}detected`
      : "Vault a token securely";
    note.textContent = auto
      ? "Vault it directly so the secret is never saved in chat history or sent to the AI model."
      : "Stored directly in Agent Rocko's encrypted vault — never saved in chat history or sent to the AI model.";
    const kind = target.value.split(":")[0];
    const custom = target.value === "endpoint:custom";
    accountField.hidden = kind !== "connector";
    allowField.hidden = kind !== "connector";
    baseField.hidden = !custom;
    cloudflareField.hidden = target.value !== "endpoint:cloudflare";
    token.placeholder = auto && current ? "Detected token ready — or paste a different one" : "Paste the token";
    const hasDraft = auto || Boolean(String(getDraft() ?? "").trim());
    primary.textContent = hasDraft ? "Vault & send" : "Vault & tell Rocko";
    secondary.hidden = !auto;
    for (const node of [target, token, account, baseUrl, cloudflareAccount, allow, primary, vaultOnly, secondary, cancel]) node.disabled = state.busy;
    primary.disabled ||= !target.value || !canSend();
    vaultOnly.disabled ||= !target.value;
    secondary.disabled ||= !canSend();
  }

  async function loadProviders() {
    const epoch = state.epoch;
    try {
      const value = await applicationClient.invoke(MANAGE_PATH, {method: "POST", body: {action: "status"},
        timeoutMs: READ_TIMEOUT_MS, readOnly: true});
      const rows = (Array.isArray(value?.providers) ? value.providers : [])
        .filter(row => typeof row?.provider === "string" && /^[a-z][a-z0-9_]{0,63}$/.test(row.provider))
        .map(row => ({provider: row.provider, title: safeLabel(row.title, knownSecrets(), 64) || CONNECTOR_TITLES[row.provider] || row.provider}));
      if (state.disposed || epoch !== state.epoch || !rows.length) return;
      state.providers = rows;
      if (state.open) { fillTargets(target.value); render(); }
    } catch { /* Fallback titles stay in place; the connect call itself reports real failures. */ }
  }

  function show(mode, selected) {
    state.open = true; state.mode = mode; state.busy = false; state.epoch++;
    error.hidden = true; error.textContent = "";
    token.value = ""; account.value = ""; baseUrl.value = ""; cloudflareAccount.value = ""; allow.checked = true;
    fillTargets(selected);
    root.hidden = false;
    render();
    onStateChange();
    if (state.providers === null) void loadProviders();
    (mode !== "auto" ? token : !target.value ? target : primary.disabled ? vaultOnly : primary).focus?.();
  }

  function openManual() {
    if (state.disposed || state.open) return;
    show("manual", "");
  }

  function maskDraft(draft, spans) {
    return replaceSpans(draft, spans, (row, original) => {
      let marker;
      do { marker = "[token " + ++state.markerId + " hidden]"; } while (draft.includes(marker));
      state.spans.push({...row, marker, original});
      return marker;
    });
  }

  // Called by the Chat submit handler before conversationClient.send().
  // Returns true when the send was paused for vaulting.
  function intercept(draft) {
    if (state.disposed || typeof draft !== "string") return false;
    if (state.open) return true;
    const spans = secretSpans(draft);
    if (spans.every(row => row.endpointOwned)) return false;
    const masked = maskDraft(draft, spans);
    state.prioritizeConnectors = needsEndpointKeyIntake(draft);
    state.open = true;
    state.mode = "auto";
    setDraft(masked);
    advance(true);
    return true;
  }

  function resolveDraft(draft, send) {
    // Scrub raw copies reintroduced while the panel was open before restoring
    // any individually reviewed text at its surviving marker.
    let text = scrub(draft, knownSecrets());
    for (const row of state.spans) {
      const replacement = state.handled.has(row.token) ? (state.handled.get(row.token) ? VAULT_PLACEHOLDER : REMOVED_TOKEN)
        : send && row.endpointOwned ? row.original
        : send === true && state.ignored.has(row.marker) ? row.original
        : send === "endpoint" && state.ignored.has(row.marker) ? row.marker : REMOVED_TOKEN;
      text = text.replaceAll(row.marker, () => replacement);
    }
    return text;
  }

  function reset(restoreFocus) {
    const secrets = knownSecrets();
    if (state.providers) {
      state.providers = state.providers.filter(row => !secrets.some(secret => row.provider.includes(secret)))
        .map(row => ({...row, title: safeLabel(row.title, secrets, 64)}));
    }
    state.open = false; state.busy = false; state.epoch++;
    token.value = ""; baseUrl.value = ""; account.value = ""; cloudflareAccount.value = "";
    state.pending = null; state.spans = []; state.receipts = []; state.handled.clear(); state.ignored.clear();
    state.prioritizeConnectors = false;
    error.hidden = true; error.textContent = "";
    root.hidden = true;
    fillTargets("");
    heading.textContent = "";
    onStateChange();
    if (restoreFocus) focusComposer();
  }

  function close({restoreFocus = false} = {}) {
    if (!state.open) return;
    const live = String(getDraft() ?? "");
    const draft = state.mode === "auto" ? maskDraft(live, secretSpans(live)) : live;
    const cleaned = resolveDraft(draft, false);
    const receipt = state.receipts.join(" ");
    if (cleaned !== live || (receipt && state.mode === "auto")) {
      setDraft(receipt && state.mode === "auto" ? [cleaned, receipt].filter(Boolean).join("\n\n") : cleaned);
    }
    reset(restoreFocus);
  }

  function advance(send) {
    const live = String(getDraft() ?? "");
    if (!send && state.mode === "manual") {
      const cleaned = resolveDraft(live, false);
      if (cleaned !== live) setDraft(cleaned);
      reset(true);
      return;
    }
    const spans = secretSpans(live);
    if (spans.length && (state.spans.length || spans.some(row => !row.endpointOwned))) {
      setDraft(maskDraft(live, spans));
    }
    const draft = String(getDraft() ?? "");
    const present = state.spans.filter(row => draft.includes(row.marker));
    forgetRemovedChoices(present);
    const unreviewed = present.filter(row => !row.endpointOwned && !state.handled.has(row.token) && !state.ignored.has(row.marker));
    const pending = (state.prioritizeConnectors && unreviewed.find(row => !row.suggestedTarget.startsWith("endpoint:"))) || unreviewed[0];
    if (pending && (send || state.mode === "auto")) {
      state.pending = pending;
      show("auto", pending.suggestedTarget === "other" ? "" : pending.suggestedTarget);
      return;
    }
    if (!send || !canSend()) {
      close({restoreFocus: true});
      return;
    }
    const receipt = state.receipts.join(" ");
    const cleaned = resolveDraft(draft, true);
    // False positives may be included in chat, but never in a legacy intake request.
    const recovery = resolveDraft(draft, false);
    const reviewed = present.filter(row => state.ignored.has(row.marker) && !state.handled.has(row.token));
    const deferAllowed = needsEndpointKeyIntake(cleaned) && reviewed.length > 0;
    const prompt = deferAllowed ? resolveDraft(draft, "endpoint") : cleaned;
    const allowed = deferAllowed ? reviewed.map(({marker, original}) => [marker, original]) : [];
    const message = receipt ? sanitizePromptWithVaultReceipt(prompt, [], receipt) : prompt;
    const safeDraft = receipt ? [recovery, receipt].filter(Boolean).join("\n\n") : recovery;
    const reviewedSecretSha256 = reviewed.map(({marker}) => state.ignored.get(marker));
    setDraft(safeDraft);
    reset(true);
    if (message.trim()) onSendSanitized(message, safeDraft, allowed, {reviewedSecretSha256});
  }

  async function allowCandidate() {
    if (!state.open || state.busy || !state.pending || !canSend()) return;
    const {marker, token: value} = state.pending;
    const epoch = state.epoch;
    state.busy = true;
    render();
    let digest;
    try {
      digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
    } catch {
      if (epoch !== state.epoch) return;
      state.busy = false;
      showError("Could not confirm that value. Try again or remove it from the message.");
      return;
    }
    if (epoch !== state.epoch) return;
    state.busy = false;
    state.ignored.set(marker, Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join(""));
    advance(true);
  }

  function forgetRemovedChoices(present) {
    const markers = new Set(present.map(row => row.marker));
    for (const marker of state.ignored.keys()) {
      if (!markers.has(marker)) state.ignored.delete(marker);
    }
  }

  function draftChanged() {
    if (!state.ignored.size) return;
    const draft = String(getDraft() ?? "");
    forgetRemovedChoices(state.spans.filter(row => draft.includes(row.marker)));
  }

  function grantStatus(policy) {
    if (policy?.allow_read !== true) return "read_disabled";
    if (policy.allow_write === true || policy.allow_destructive === true) return "write_policy";
    const accessRules = policy.agent_access ?? {};
    if (accessRules.expires_at != null && !(accessRules.expires_at * 1000 > Date.now())) return "expired";
    if (accessRules.task_ids?.length || accessRules.github_repositories?.length) return "restricted";
    return accessRules.expires_at != null ? "expiring" : "granted";
  }

  async function grantAgent(connection, wantGrant, agentId) {
    if (!wantGrant || typeof agentId !== "string" || !agentId) return "off";
    const policy = connection.policy;
    const grant = grantStatus(policy);
    if (["read_disabled", "write_policy", "expired"].includes(grant)) return grant;
    const rules = policy.agent_access ?? {};
    const principal = "capsule/" + agentId;
    const principals = Array.isArray(rules.principals) ? rules.principals : [];
    if (principals.includes(principal)) return grant;
    try {
      const updated = await applicationClient.invoke(MANAGE_PATH, {method: "POST", timeoutMs: CONNECT_TIMEOUT_MS, body: {
        action: "set_policy", connection_id: connection.id,
        ...(typeof connection.policy_sha256 === "string" && connection.policy_sha256 ? {expected_policy_sha256: connection.policy_sha256} : {}),
        policy: {...policyPatch(policy, {agent_access: {...rules, principals: [...principals, principal]}}),
          allow_write: false, allow_destructive: false}
      }});
      return updated?.policy?.agent_access?.principals?.includes(principal) ? grantStatus(updated.policy) : "failed";
    } catch {
      return "failed";
    }
  }

  async function vaultConnector(provider, secret, accountName, current, wantGrant, agentId, secrets) {
    const body = {action: "connect_token", provider, token: secret, account_label: accountName};
    let connection;
    try {
      connection = await applicationClient.invoke(MANAGE_PATH, {method: "POST", body, timeoutMs: CONNECT_TIMEOUT_MS});
    } catch {
      throw new Error(SAVE_ERROR);
    } finally {
      body.token = "";
    }
    if (typeof connection?.id !== "string" || !connection.id) {
      throw new Error("The account connection could not be confirmed. Check " + SETTINGS_ACCOUNTS + ".");
    }
    const title = safeLabel(state.providers?.find(row => row.provider === provider)?.title, secrets, 64)
      || CONNECTOR_TITLES[provider] || "Connector";
    const name = safeLabel(connection.account_label, secrets) || safeLabel(connection.display_name, secrets) || accountName;
    if (!current()) {
      return {
        receipt: "",
        notice: title + " account" + (name ? " (" + name + ")" : "") +
          " connected. Check " + SETTINGS_ACCOUNTS + " to review agent access."
      };
    }
    const grant = await grantAgent(connection, wantGrant, agentId);
    const notice = title + " account" + (name ? " (" + name + ")" : "") + " connected." +
      (grant === "failed" ? " Agent access could not be enabled; enable it in " + SETTINGS_ACCOUNTS + "." : "") +
      (grant === "write_policy" ? " Agent access was not changed because this account allows writes." : "");
    return {receipt: connectorReceipt(title, name, grant), notice};
  }

  async function vaultEndpoint(id, secret, current, secrets) {
    const row = ENDPOINT_BY_ID.get(id);
    if (!row) throw new Error("Choose where to store this token.");
    if (/[^\x20-\x7e]/.test(secret)) throw new Error("An API key must be single-line HTTP header text.");
    let endpoint = row.endpoint;
    let provider = row.id;
    if (row.custom) {
      const address = pastedApiKey(baseUrl.value);
      let parsed;
      try { parsed = new URL(address); } catch { /* reported below */ }
      if (!parsed || parsed.protocol !== "https:" || parsed.username || parsed.password || /[\s\\?#]/.test(address)) {
        throw new Error("Enter the HTTPS API base URL for this key, without credentials, query or fragment.");
      }
      endpoint = parsed.href.replace(/\/+$/, "");
      provider = /^[a-z0-9]/.test(parsed.hostname) ? parsed.hostname.slice(0, 64) : "compatible";
    } else if (row.needsAccountId) {
      const accountId = pastedApiKey(cloudflareAccount.value);
      if (!/^[a-fA-F0-9]{32}$/.test(accountId)) throw new Error("Enter the 32-character Cloudflare account ID.");
      endpoint = endpoint.replace("{account_id}", accountId.toLowerCase());
    }
    if (secrets.some(value => endpoint.includes(value))) throw new Error("Remove the token from the endpoint address.");
    let nickname = "chat-vault";
    if (row.custom || row.needsAccountId) {
      const hash = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(endpoint));
      nickname += "-" + Array.from(new Uint8Array(hash).slice(0, 12), byte => byte.toString(16).padStart(2, "0")).join("");
    }
    if (!current()) return;
    const reference = provider + ":" + nickname;
    const body = {action: "endpoints.credential_save", provider, nickname, base_url: endpoint, secret, expected_version: null};
    let result;
    try {
      result = await applicationClient.invoke(FLEET_PATH, {method: "POST", readOnly: false, body, timeoutMs: KEY_TIMEOUT_MS});
    } catch (error) {
      if (error?.code === "ui.request_timeout") {
        throw new Error("The API key save timed out before it could be confirmed. Check Connections before trying again.");
      }
      throw new Error(SAVE_ERROR);
    } finally {
      body.secret = "";
    }
    if (result?.schema_version !== 1 || result.secret_included !== false || result.credential?.credential_ref !== reference) {
      throw new Error("The API key save was not confirmed. Check Connections before trying again.");
    }
    const title = row.custom ? "custom endpoint" : row.title;
    return {receipt: endpointReceipt(title, [reference]), notice: (row.custom ? "Custom endpoint" : row.title) + " API key saved."};
  }

  async function submit(send) {
    if (!state.open || state.busy || state.disposed || (send && !canSend())) return;
    if (state.pending && !String(getDraft() ?? "").includes(state.pending.marker)) {
      advance(send);
      return;
    }
    const typed = token.value;
    const secret = pastedApiKey(typed) || state.pending?.token || "";
    const secrets = knownSecrets(secret);
    token.value = "";
    const [kind, id] = target.value.split(":");
    const accountName = safeLabel(account.value, secrets);
    error.hidden = true;
    if (!id) return showError("Choose where to store this token.", secrets);
    if (/[\r\n]/.test(typed) || /[\r\n]/.test(secret)) {
      return showError("Paste a single-line token without carriage returns or line breaks.", secrets);
    }
    if (secret.length < MIN_MANUAL_TOKEN_CHARS || secret.length > MAX_TOKEN_CHARS) {
      return showError("Paste the full token before vaulting.", secrets);
    }
    const requestEpoch = ++state.epoch;
    const wantGrant = Boolean(allow.checked);
    const agentId = getCurrentAgentId?.();
    const current = () => !state.disposed && requestEpoch === state.epoch;
    state.busy = true;
    render();
    onStateChange();
    let outcome;
    try {
      outcome = kind === "connector"
        ? await vaultConnector(id, secret, accountName, current, wantGrant, agentId, secrets)
        : await vaultEndpoint(id, secret, current, secrets);
    } catch (cause) {
      if (!current()) {
        onNotice(safeVaultError({ message: cause?.message || SAVE_ERROR }, knownSecrets(...secrets)));
        return;
      }
      state.busy = false;
      showError(cause?.message, knownSecrets(...secrets));
      onStateChange();
      return;
    }
    if (!outcome) return;
    if (!current()) {
      if (outcome.notice) onNotice(redactLabel(outcome.notice, knownSecrets(...secrets)));
      return;
    }
    state.busy = false;
    if (state.pending && !state.handled.has(state.pending.token)) state.handled.set(state.pending.token, false);
    state.handled.set(secret, true);
    state.receipts.push(redactLabel(outcome.receipt, knownSecrets()));
    onNotice(redactLabel(outcome.notice, knownSecrets()));
    advance(send);
  }

  function dispose() {
    if (state.disposed) return;
    close();
    state.disposed = true;
  }

  return {element: root, openManual, intercept, close, dispose, render, draftChanged,
    isOpen: () => state.open, isBusy: () => state.busy};
}
