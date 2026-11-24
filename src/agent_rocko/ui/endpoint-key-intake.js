"use strict";

// Only explicit user key/file syntax triggers intake. Ordinary chat and saved
// sanitized turns make no extra request. The model receives references only.
const KEY = /\b(?:(?:groq|cloudflare|cohere|nvidia|gemini|github|sambanova|huggingface|mistral|opencode|openrouter|deepseek)\s+(?:API\s+)?key|API\s+key)\s*:\s*([^\s`"']+)/gi;
const ENV = /\b(?:[A-Z][A-Z0-9_]*_API_KEY|CLOUDFLARE_API_TOKEN|HF_TOKEN|GITHUB_MODELS_TOKEN)\s*=\s*([^\r\n]+)/g;
export function needsEndpointKeyIntake(prompt) {
  KEY.lastIndex = 0; ENV.lastIndex = 0;
  return KEY.test(prompt) || ENV.test(prompt) || /^\s*API keys file:/im.test(prompt) || /^\s*API key:/im.test(prompt);
}
export function maskEndpointKeys(prompt) {
  return prompt.replace(KEY, match => match.slice(0, match.indexOf(":" ) + 1) + " [saving API key]")
    .replace(ENV, match => match.slice(0, match.indexOf("=") + 1) + "[saving API key]")
    .replace(/^(\s*API key:)\s*[^\r\n]+/gim, "$1 [saving API key]");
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
