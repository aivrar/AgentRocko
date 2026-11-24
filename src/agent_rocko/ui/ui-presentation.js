// Small original icons. No network requests, icon font or third-party runtime.
import { ROCKO_PICTURE } from "./rocko-brand.js";

const paths = {
  welcome: '<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z"/>',
  home: '<path d="m3 10 9-7 9 7v10H7V10m3 10v-7h4v7"/>',
  chat: '<path d="M4 4h16v12H9l-5 4Z"/><path d="M8 8h8M8 12h5"/>',
  work: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M8 5V3h8v2M7 11l2 2 4-4m-6 8h10"/>',
  create: '<path d="m4 20 4-1L20 7l-3-3L5 16Zm10-13 3 3M4 4v4M2 6h4m13 9v6m-3-3h6"/>',
  media: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8" cy="8" r="1.5"/><path d="m3 17 6-5 4 3 3-6 5 8"/>',
  projects: '<path d="M3 7V4h7l2 3h9v13H3Z"/><path d="m10 11 5 3-5 3Z"/>',
  models: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4M10 10h4v4h-4Z"/>',
  operations: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  api: '<path d="m8 5-6 7 6 7m8-14 6 7-6 7m-2-17-4 20"/>',
  settings: '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-3a8 8 0 0 1 16 0v3"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8" cy="8" r="1.5"/><path d="m3 17 6-5 4 3 3-6 5 8"/>',
  video: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="m10 8 6 4-6 4Z"/>',
  audio: '<path d="M9 18V5l11-2v13M9 9l11-2"/><ellipse cx="6" cy="18" rx="3" ry="2"/><ellipse cx="17" cy="16" rx="3" ry="2"/>',
  text: '<path d="M5 3h10l4 4v14H5Zm9 0v5h5M8 12h8m-8 4h6"/>',
  file: '<path d="M5 3h10l4 4v14H5Zm9 0v5h5"/>',
};
export function iconMarkup(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${paths[name] || paths.file}</svg>`;
}
export function applyRockoBrand(documentRef = document) {
  const mark = documentRef.querySelector(".brand-mark");
  if (mark) mark.innerHTML = `<img src="${ROCKO_PICTURE}" width="42" height="42" alt="">`;
  const favicon = documentRef.querySelector('link[rel="icon"]');
  if (favicon) favicon.href = ROCKO_PICTURE;
}
export function decorateAvatar(node, role) {
  node.innerHTML = role === "user" ? iconMarkup("user") : `<img src="${ROCKO_PICTURE}" width="40" height="40" alt="">`;
}
export function mediaTypeIcon(element, mediaType) {
  const node = element("span", "media-type-mark");
  node.innerHTML = iconMarkup(mediaType.split("/")[0]); node.setAttribute("aria-hidden", "true");
  return node;
}
export function artifactTypeLabel(artifact) {
  const type = artifact.media_type || "";
  if (["application/x-subrip", "text/vtt"].includes(type)) return "Captions";
  if (type.includes("vme-render-receipt")) return "Render report";
  return ({ image: "Image", audio: "Audio", video: "Video", text: "Text" })[type.split("/")[0]] ||
    (type.includes("json") ? "Report" : "File");
}
export function artifactName(artifact) {
  const names = [artifact.display_name, artifact.metadata?.display_name, artifact.metadata?.title,
    artifact.metadata?.label, artifact.metadata?.filename, artifact.provenance?.descriptor?.filename];
  const name = names.filter(value => typeof value === "string").map(value => value.trim())
    .find(value => value && value !== artifact.artifact_id && !/^(?:sha256:)?[a-f0-9]{16,64}(?:_[0-9]{5}_)?(?:\.[a-z0-9]{1,8})?$/i.test(value));
  return name ? Array.from(name).slice(0, 1024).join("") : null;
}
export function artifactTitle(artifact) {
  const name=artifactName(artifact);
  if (name) return name;
  const date = Number.isFinite(artifact.created_at_ns) ? new Date(artifact.created_at_ns / 1e6)
    .toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "Saved item";
  return `${artifactTypeLabel(artifact)} · ${date}`;
}

export function artifactProducerLabel(artifact) {
  if (artifact.producer === "agent-rocko.tts") return "Speech";
  return ({"agent-rocko.vme.render":"Video editor render","agent-rocko.vme.audiogen":"Audio generator","comfyui":"ComfyUI","comfy.workflow-catalog":"Comfy workflow","browser.control":"Browser capture","agent-rocko.canvas-preview":"App preview","agent-rocko.workspace-artifact-handoff":"Workspace file"})[artifact.producer] ||
    (artifact.producer?.startsWith("agent-rocko.vme.") ? "Video editor" : artifact.producer?.replaceAll("_"," ")) || "Unknown";
}

export function artifactSizeLabel(size) {
  if(!Number.isSafeInteger(size)||size<0)return "Size unknown";
  const units=["B","KiB","MiB","GiB","TiB"];let index=0,value=size;
  while(value>=1024&&index<units.length-1){value/=1024;index++;}
  return `${value.toFixed(index===0?0:value>=10?1:2)} ${units[index]}`;
}

export function artifactReferenceTitle(record, manifest = null) {
  if (manifest?.artifact_id === record.artifactId) return artifactTitle(manifest);
  const label=record.sources?.filter(source=>source.kind === "canvas")
    .map(source=>artifactName({artifact_id:record.artifactId,display_name:source.label})).find(Boolean);
  return label || (record.native ? "Saved file" : "External file");
}

export function renderCleanupCandidates(element, candidates, formatBytes, formatTime) {
  const root=element("div","media-cleanup-candidates");
  if (!candidates.length) return root;
  let page=0;const size=20;
  const list=element("ul","media-cleanup-list"),actions=element("div","creator-actions");
  const status=element("p","creator-help");status.setAttribute("aria-live","polite");
  const previous=element("button","button secondary","Previous candidates"),next=element("button","button secondary","Next candidates");
  previous.type=next.type="button";
  function draw() {
    list.replaceChildren();
    for (const item of candidates.slice(page*size,(page+1)*size)) {
      const row=element("li","",`${artifactTitle(item)} · ${formatBytes(item.size_bytes)} · ${formatTime(item.created_at_ns)} · ${item.reason === "older_than" ? "older than limit" : "over budget"}`);
      row.title=`Artifact ID: ${item.artifact_id}`;list.append(row);
    }
    status.textContent=`Candidates ${page*size+1}–${Math.min((page+1)*size,candidates.length)} of ${candidates.length}`;
    previous.disabled=page===0;next.disabled=(page+1)*size>=candidates.length;
  }
  previous.addEventListener("click",()=>{if(page>0){page--;draw();}});
  next.addEventListener("click",()=>{if((page+1)*size<candidates.length){page++;draw();}});
  actions.append(previous,next);actions.hidden=candidates.length<=size;
  root.append(status,list,actions);draw();return root;
}
export function addAgentFilter(choices, select, documentRef = document) {
  const search = documentRef.createElement("input");
  search.type = "search"; search.className = "orchestrator-agent-filter";
  search.placeholder = "Find an agent"; search.setAttribute("aria-label", "Filter available agents");
  search.maxLength = 128;
  search.addEventListener("input", () => {
    const query = search.value.trim().toLocaleLowerCase();
    for (const option of select.options) option.hidden = !option.selected && !option.textContent.toLocaleLowerCase().includes(query);
  });
  choices.prepend(search);
}

export function homeActivityPanel(element, snapshot, openMedia, openWork) {
  const operations = snapshot?.operations?.operations || [];
  const outputs = [...(snapshot?.artifacts?.artifacts || [])].filter(a => /^(image|audio|video|text)\//.test(a.media_type))
    .sort((a, b) => b.created_at_ns - a.created_at_ns).slice(0, 3);
  const panel = element("section", "panel home-recent-activity");
  panel.append(element("h3", "", "Pick up your work"));
  if (!operations.length && !outputs.length) {
    panel.append(element("p", "", "Your recent jobs and saved outputs will appear here. Start a conversation to make something with Rocko."));
    return panel;
  }
  const list = element("div", "home-activity-links");
  if (operations.length) {
    const button = element("button", "button secondary", "Browse recent work");
    button.type = "button"; button.addEventListener("click", openWork); list.append(button);
  }
  for (const artifact of outputs) {
    const button = element("button", "button secondary", `Open ${artifactTitle(artifact)}`);
    button.title = artifact.artifact_id;
    button.type = "button"; button.addEventListener("click", () => openMedia(artifact.artifact_id)); list.append(button);
  }
  panel.append(element("p", "creator-help", "Open Work for all your jobs, or Media for your saved files."), list);
  return panel;
}

export function homeWorkspace(element, snapshot, navigate, openMedia) {
  const root = element("section", "home-workspace");
  const hero = element("section", "hero-panel");
  const copy = element("div", "hero-copy");
  copy.append(element("h2", "", "Your workspace"), element("p", "", "Ask your AI for help in Chat, or choose a workspace below."));
  const actions = element("div", "quick-actions");
  for (const [label, workspace, tab, primary] of [["Open Chat", "chat", "conversation", true], ["Create something", "create", "studio", false]]) {
    const button = element("button", `quick-action${primary ? " primary" : ""}`, label);
    button.type = "button"; button.addEventListener("click", () => navigate(workspace, tab)); actions.append(button);
  }
  copy.append(actions); hero.append(copy); root.append(hero);
  const destinations = element("section", "home-destinations");
  destinations.setAttribute("aria-label", "Your workspaces");
  for (const [title, help, icon, workspace, tab] of [
    ["AI connections", "Choose your account, model or local server", "models", "models", "connect"],
    ["Your jobs", "Follow work and collect its results", "work", "work", "active"],
    ["Media library", "Find and play your saved files", "media", "media", "library"],
    ["Projects", "Assemble and edit your creations", "projects", "projects", "all"]]) {
    const button = element("button", "panel home-destination"); button.type = "button";
    const mark = element("span", "home-destination-icon"); mark.innerHTML = iconMarkup(icon);
    button.append(mark, element("strong", "", title), element("span", "", help));
    button.addEventListener("click", () => navigate(workspace, tab)); destinations.append(button);
  }
  root.append(destinations, homeActivityPanel(element, snapshot, openMedia, () => navigate("work", "active")));
  return root;
}
