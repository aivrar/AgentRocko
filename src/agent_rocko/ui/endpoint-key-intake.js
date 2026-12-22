"use strict";

// Only explicit user key/file syntax triggers intake. Ordinary chat and saved
// sanitized turns make no extra request. The model receives references only.
const KEY = /\b(?:(?:groq|cloudflare|cohere|nvidia|gemini|github|sambanova|huggingface|mistral|opencode|openrouter|deepseek)\s+(?:API\s+)?key|API\s+key)\s*:\s*([^\s`"']+)/gi;
const ENV = /\b(?:[A-Z][A-Z0-9_]*_API_KEY|CLOUDFLARE_API_TOKEN|HF_TOKEN|GITHUB_MODELS_TOKEN)\s*=\s*([^\r\n]+)/g;
// One explicit whitespace class, identical to endpoint_key_intake.py. It
// excludes C0 separators (U+001C-U+001F) and NUL on purpose.
const WS = " \t\n\v\f\r\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff";
const W = "[" + WS + "]";
const TRAIL = ".,;:!?)]}";
const CUE = () => new RegExp("\\b(?:endpoint|base" + W + "+URL|API" + W + "+URL)" + W + "*(?:(?:is|at)" + W + "+|[:=]" + W + "*)?(https?://[^" + WS + "`\"'<>]+)", "i");
const COLON = () => new RegExp("\\bAPI" + W + "+key" + W + "*:" + W + "*([^" + WS + "`\"']+)", "gi");
const NEW = () => new RegExp("\\bAPI" + W + "+key(?:" + W + "*=" + W + "*|" + W + "+is" + W + "+|" + W + "+(?!is(?:" + W + "|[:=]|$))(?!=))" +
  "(?![=:]|https?://)([!#-&(-_a-~]+)(?![^" + WS + "])", "gi");
function newSecret(match) {
  let end = match[1].length;
  while (end && TRAIL.includes(match[1][end - 1])) end--;
  const token = match[1].slice(0, end);
  return token.length >= 12 && /[A-Za-z]/.test(token) && /[0-9]/.test(token) ? token : null;
}
// Matches are taken from the original prompt; nothing is stripped first.
function newForms(prompt) {
  if (!CUE().test(prompt)) return [];
  return [...prompt.matchAll(NEW())].map(m => ({match: m, token: newSecret(m)})).filter(x => x.token !== null);
}
export function needsEndpointKeyIntake(prompt) {
  KEY.lastIndex = 0; ENV.lastIndex = 0;
  const legacy = KEY.test(prompt) || ENV.test(prompt) || /^\s*API keys file:/im.test(prompt) || /^\s*API key:/im.test(prompt);
  KEY.lastIndex = 0; ENV.lastIndex = 0;
  return legacy || newForms(prompt).length > 0 || (CUE().test(prompt) && COLON().test(prompt));
}

// Only values the server can extract exactly belong to legacy intake. In
// particular a hosted assignment consumes its whole line, and GitHub Models
// is retired. Other token formats still need review in the chat vault.
export function endpointKeySpans(prompt) {
  const spans = [];
  const hosted = "groq|cloudflare|cohere|nvidia|gemini|sambanova|huggingface|mistral|opencode|openrouter|deepseek";
  const variables = hosted.split("|").filter(id => !["cloudflare", "huggingface"].includes(id)).map(id => id.toUpperCase() + "_API_KEY");
  variables.push("CLOUDFLARE_API_TOKEN", "HF_TOKEN");
  const assignment = new RegExp("^[ \\t]*(?:export[ \\t]+)?(?:" + variables.join("|") +
    ")[ \\t]*=[ \\t]*([\"']?)([^\\s\"'\u0060<>]+)\\1[ \\t]*\\r?$", "gm");
  const named = new RegExp("\\b(?:" + hosted + ")\\s+(?:API\\s+)?key\\s*:\\s*([^\\s\u0060\"']+)(?=\\s|$)", "gi");
  const add = (match, token, value = token, quoted = false) => {
    const start = match.index + match[0].lastIndexOf(value);
    const spanStart = match.index + match[0].search(/\S/);
    const spanEnd = start + token.length + Number(quoted);
    spans.push({token, start, spanStart, spanEnd});
  };
  for (const match of prompt.matchAll(assignment)) add(match, match[2], match[2], Boolean(match[1]));
  for (const match of prompt.matchAll(named)) add(match, match[1]);
  for (const {match, token} of newForms(prompt)) add(match, token, match[1]);
  if (CUE().test(prompt)) {
    for (const match of prompt.matchAll(COLON())) {
      if (!/\S/.test(prompt[match.index + match[0].length] ?? "")) add(match, match[1]);
    }
  }
  return spans;
}
export function maskEndpointKeys(prompt) {
  const values = new Set();
  const addValue = (raw) => {
    if (!raw) return;
    values.add(raw);
    let end = raw.length;
    while (end && TRAIL.includes(raw[end - 1])) end--;
    const trimmed = raw.slice(0, end);
    if (trimmed) values.add(trimmed);
  };
  for (const m of prompt.matchAll(new RegExp(KEY.source, "gi"))) addValue(m[1]);
  for (const m of prompt.matchAll(new RegExp(ENV.source, "g"))) {
    const value = m[1].trim().replace(/^["']+|["']+$/g, "");
    addValue(value);
  }
  const forms = newForms(prompt);
  for (const {token} of forms) values.add(token);
  if (CUE().test(prompt)) for (const m of prompt.matchAll(COLON())) addValue(m[1]);
  const PLACE = "[saving API key]";
  let text = prompt.replace(new RegExp(KEY.source, "gi"), match => match.slice(0, match.indexOf(":") + 1) + " " + PLACE)
    .replace(new RegExp(ENV.source, "g"), match => match.slice(0, match.indexOf("=") + 1) + PLACE)
    .replace(/^(\s*API key:)\s*[^\r\n]+/gim, "$1 " + PLACE);
  if (forms.length) {
    text = text.replace(NEW(), (whole, run, offset, all) => {
      const token = newSecret([whole, run]);
      if (token === null) return whole;
      const prefix = whole.match(new RegExp("^API" + W + "+key", "i"))[0];
      return prefix + " " + PLACE + run.slice(token.length);
    });
  }
  if (values.size) {
    const ordered = [...values].sort((a, b) => b.length - a.length)
      .map(v => v.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const pattern = new RegExp(ordered.join("|"), "g");
    text = text.split(PLACE).map(part => part.replace(pattern, PLACE)).join(PLACE);
  }
  return text;
}
export async function prepareEndpointKeyPrompt(client, prompt, signal, afterIntake = []) {
  if (!needsEndpointKeyIntake(prompt)) return prompt;
  const result = await client.invoke("/models/fleet", {method:"POST", readOnly:false,
    body:{action:"endpoints.chat_keys", prompt}, timeoutMs:15000, signal});
  if (result?.schema_version !== 1 || result.secret_included !== false || typeof result.prompt !== "string" ||
      !Array.isArray(result.credentials) || result.credentials.length < 1 || result.credentials.length > 12) {
    throw new Error("API key intake was not confirmed. Inspect Connections before sending again.");
  }
  // Individually approved false positives remain outside the fleet request.
  return afterIntake.reduce((text, [marker, value]) => text.replaceAll(marker, () => value), result.prompt);
}
