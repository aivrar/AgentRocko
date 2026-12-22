"use strict";
import { ASR_CHOICES, isASRChoice } from "./asr-choices.js";

export function validateASRRequest(size, task = "transcribe", language = null) {
  if (!isASRChoice(size)) throw new TypeError("Choose a supported speech recognizer.");
  if (!["transcribe", "translate"].includes(task)) throw new TypeError("Choose a transcription task.");
  const profile = ASR_CHOICES[size];
  if (task === "translate" && profile.translate === false) {
    throw new TypeError(`${size} cannot translate. Choose a Whisper size other than Turbo.`);
  }
  const raw = String(language || "").trim().toLowerCase().replaceAll("_", "-");
  const code = raw.split("-")[0];
  if (raw && raw !== "auto" && profile.languages?.length && (!code || !profile.languages.includes(code))) {
    throw new TypeError(`${size} supports ${profile.languages.join(", ")} only. Choose Whisper for this language.`);
  }
}

export function restrictASRTaskOptions(select, size) {
  for (const option of (select.options ?? select.children ?? [])) {
    if (option.value === "translate") option.disabled = ASR_CHOICES[size]?.translate === false;
  }
  if (select.value === "translate" && ASR_CHOICES[size]?.translate === false) select.value = "transcribe";
}
