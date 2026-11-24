// Navigation only: Media resolves ownership, existence and playback on user click.
const MAX_SCAN_CHARS = 65_536;
const MAX_ACTIONS = 4;

export function chatArtifactIds(content) {
  if (typeof content !== "string") return [];
  const ids = new Set();
  for (const match of content.slice(0, MAX_SCAN_CHARS).matchAll(/sha256(?::|%3[Aa])([0-9a-f]{64})/g)) {
    const before = content[match.index - 1] || "";
    const after = content[match.index + match[0].length] || "";
    if (/[A-Za-z0-9_:]/.test(before) || /[A-Za-z0-9_]/.test(after)) continue;
    ids.add(`sha256:${match[1]}`);
    if (ids.size === MAX_ACTIONS) break;
  }
  return [...ids];
}

export function renderChatArtifactActions(element, content, onOpen, destination = "Media") {
  const ids = chatArtifactIds(content);
  if (!ids.length) return null;
  const actions = element("div", "actions conversation-artifact-actions");
  actions.setAttribute("aria-label", "Artifacts mentioned in this response");
  for (const [index, id] of ids.entries()) {
    const label = destination === "Workflow" ? "View workflow result" : "Open in Media";
    const button = element("button", "button secondary", `${label}${ids.length > 1 ? ` · Item ${index + 1}` : ""}`);
    button.type = "button";
    button.title = id;
    button.setAttribute("aria-label", `Open referenced item ${index + 1} in ${destination}`);
    button.addEventListener("click", () => onOpen(id));
    actions.append(button);
  }
  return actions;
}
