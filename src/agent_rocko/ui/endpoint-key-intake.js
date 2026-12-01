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
  const token = match[1].replace(/[.,;:!?)\]}]+$/, "");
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
export function maskEndpointKeys(prompt) {
  const values = new Set();
  for (const m of prompt.matchAll(new RegExp(KEY.source, "gi"))) values.add(m[1]);
  for (const m of prompt.matchAll(new RegExp(ENV.source, "g"))) {
    const value = m[1].trim().replace(/^["']+|["']+$/g, "");
    if (value) values.add(value);
  }
  const forms = newForms(prompt);
  for (const {token} of forms) values.add(token);
  if (CUE().test(prompt)) for (const m of prompt.matchAll(COLON())) values.add(m[1]);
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
export async function prepareEndpointKeyPrompt(client, prompt, signal) {
  if (!needsEndpointKeyIntake(prompt)) return prompt;
  const result = await client.invoke("/models/fleet", {method:"POST", readOnly:false,
    body:{action:"endpoints.chat_keys", prompt}, timeoutMs:15000, signal});
  if (result?.schema_version !== 1 || result.secret_included !== false || typeof result.prompt !== "string" ||
      !Array.isArray(result.credentials) || result.credentials.length < 1 || result.credentials.length > 12) {
    throw new Error("API key intake was not confirmed. Inspect Connections before sending again.");
  }
  return result.prompt;
}
