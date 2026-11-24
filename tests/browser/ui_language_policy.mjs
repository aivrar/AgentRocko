// QA only. Technical contracts and user-authored content aren't ordinary UI copy.
export const UI_JARGON = /\b(?:exact|bounded|durable|authoritative|authorit(?:y|ies)|capsules?|workloads?|provenance|receipts?|brokers?|leases?|orchestrators?|truth|preflight|validated|retained)\b/gi;
export function jargonWords(text) {
  return [...new Set((String(text).match(UI_JARGON) || []).map(word => word.toLowerCase()))];
}
export function auditVisibleLanguage(root) {
  const issues = [], seen = new Set();
  const excluded = 'code,pre,[data-ui-technical],.conversation-message,.conversation-message-body,.canvas-workspace-world,.media-artifact-card strong,.orchestrator-select,.model-route-selection-list';
  const visible = el => el && !el.closest('[hidden],[aria-hidden="true"]') && !!el.getClientRects().length &&
    getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden';
  const ordinary = el => {
    if (!visible(el) || el.closest(excluded) || el.closest('option') || el.closest('.visually-hidden')) return false;
    const details = el.closest('details');
    return !details || el.closest('summary')?.parentElement === details;
  };
  function inspect(text, el, kind) {
    const clean = String(text || '').replace(/\s+/g,' ').trim();
    const words = jargonWords(clean);
    if (!clean || !words.length || seen.has(kind+'\0'+clean)) return;
    seen.add(kind+'\0'+clean);
    issues.push({text:clean.slice(0,1600),words,kind,tag:el.tagName,css:el.className || ''});
  }
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const n=walker.currentNode;
    if (ordinary(n.parentElement)) inspect(n.textContent,n.parentElement,'text');
  }
  for (const el of root.querySelectorAll('input,select,textarea,button,[role="button"]')) {
    if (!ordinary(el)) continue;
    for (const attr of ['aria-label','placeholder']) if (el.hasAttribute(attr)) inspect(el.getAttribute(attr),el,attr);
  }
  return issues;
}
