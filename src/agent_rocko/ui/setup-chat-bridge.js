"use strict";

// One in-memory handoff to the owner's composer, never an automatic message.
export function createSetupChatBridge(maximumBytes) {
  let pending = null;
  const bytes = text => new TextEncoder().encode(text).length;
  return Object.freeze({
    stage(capsuleId, prompt) {
      if (typeof capsuleId !== "string" || !capsuleId || typeof prompt !== "string" ||
          !prompt.trim() || bytes(prompt) > Math.min(4096, maximumBytes)) return false;
      pending = { capsuleId, prompt }; return true;
    },
    peek(capsuleId) { return pending?.capsuleId === capsuleId ? pending.prompt : null; },
    take(capsuleId, currentDraft, append = false) {
      if (!pending || pending.capsuleId !== capsuleId || (currentDraft.trim() && !append)) return null;
      const draft = currentDraft.trim() ? `${currentDraft}\n\n${pending.prompt}` : pending.prompt;
      if (bytes(draft) > maximumBytes) return null;
      pending = null; return draft;
    },
    dismiss(capsuleId) { if (pending?.capsuleId === capsuleId) pending = null; },
  });
}
