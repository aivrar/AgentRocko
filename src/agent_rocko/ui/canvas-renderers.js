"use strict";

// Universal, safe "display anything" renderers and layout helpers for Agent Rocko Canvas.
// Security invariant: untrusted text is always rendered via textContent/DOM construction
// (never innerHTML), and untrusted HTML/SVG/charts run only inside opaque-origin sandboxed
// iframes (never allow-same-origin) with referrerPolicy="no-referrer".

function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

export function safeHref(raw) {
  try {
    const parsed = new URL(String(raw || "").trim());
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href;
  } catch { /* ignore invalid URLs */ }
  return null;
}

export function isSameOriginOrLocalMediaUrl(raw, { allowData = false } = {}) {
  const text = String(raw || "").trim();
  if (!text) return false;
  if (text.startsWith("blob:")) return true;
  if (allowData && text.startsWith("data:image/")) return true;
  const origin = globalThis.window?.location?.origin;
  if (!origin || origin === "null") return Boolean(safeHref(text));
  try {
    const parsed = new URL(text, origin);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && parsed.origin === origin;
  } catch {
    return false;
  }
}

export function formatBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MiB`;
}

export function classifyUrl(rawUrl) {
  const href = safeHref(rawUrl);
  if (!href) return { kind: "invalid", href: null, host: String(rawUrl || "") };
  const parsed = new URL(href);
  const path = parsed.pathname.toLowerCase();
  const query = parsed.search.toLowerCase();
  const host = parsed.host;
  if (
    /\.(png|jpe?g|webp|gif|avif|bmp|ico)(\?|$)/i.test(path) ||
    /\/(thumbs|thumb|images\/[^/]+\/(file|thumb))$/i.test(path) ||
    /[?&]fm=(jpg|jpeg|png|webp|avif|gif)\b/i.test(query) ||
    /^(images\.unsplash\.com|images\.pexels\.com|cdn\.pixabay\.com)$/i.test(parsed.hostname)
  ) {
    return { kind: "image", href, host };
  }
  if (/\.svg$/i.test(path)) return { kind: "svg", href, host };
  if (/\.(mp4|webm|mov|m4v|ogv)$/i.test(path)) return { kind: "video", href, host };
  if (/\.(mp3|wav|ogg|flac|m4a|aac)$/i.test(path)) return { kind: "audio", href, host };
  if (/\.pdf$/i.test(path)) return { kind: "pdf", href, host };
  return { kind: "webpage", href, host };
}

export function classifyArtifact(mediaType = "", label = "", text = null) {
  const mime = String(mediaType || "").split(";")[0].trim().toLowerCase();
  const name = String(label || "").trim().toLowerCase();
  const fallback = !mime || mime === "application/octet-stream";
  const textFallback = fallback || mime === "text/plain";
  if (mime === "application/vnd.agent-rocko.web-preview+json") return "managed_preview";
  // S4-P2-02: an explicit MIME type wins; the .pdf suffix only decides when the
  // type is missing or generic, so "evil.pdf" served as text/html stays HTML.
  if (mime === "application/pdf") return "pdf";
  if (fallback && name.endsWith(".pdf")) return "pdf";
  if (mime === "image/svg+xml" || (fallback && name.endsWith(".svg"))) return "svg";
  if (mime.startsWith("image/")) return "image";
  if (mime.startsWith("video/")) return "video";
  if (mime.startsWith("audio/")) return "audio";
  if (mime === "text/html" || mime === "application/xhtml+xml" || (textFallback && /\.(html?|xhtml)$/.test(name))) return "html";
  if (mime === "application/json" || mime.endsWith("+json") || (textFallback && name.endsWith(".json"))) return "json";
  if (mime === "text/csv" || mime === "text/tab-separated-values" || (textFallback && /\.(csv|tsv)$/.test(name))) return "table";
  if (mime === "text/markdown" || mime === "text/x-markdown" || (textFallback && /\.(md|markdown|mdx)$/.test(name))) return "markdown";
  if (
    mime.startsWith("text/") ||
    ["application/javascript", "application/typescript", "application/xml", "application/x-yaml", "application/toml", "application/sql"].includes(mime) ||
    /\.(py|js|mjs|cjs|ts|tsx|jsx|css|scss|xml|ya?ml|toml|sql|sh|bash|ps1|rs|go|c|h|cpp|hpp|java|txt|log)$/.test(name)
  ) {
    if (typeof text === "string") {
      const trimmed = text.trim();
      if (/^<!doctype\s+html|^<html[\s>]/i.test(trimmed)) return "html";
      if (/^<svg[\s>]/i.test(trimmed) && trimmed.includes("</svg>")) return "svg";
      if ((trimmed.startsWith("{") && trimmed.endsWith("}")) || (trimmed.startsWith("[") && trimmed.endsWith("]"))) {
        try { JSON.parse(trimmed); return "json"; } catch { /* fall through */ }
      }
    }
    return /\.(py|js|mjs|cjs|ts|tsx|jsx|css|scss|xml|ya?ml|toml|sql|sh|bash|ps1|rs|go|c|h|cpp|hpp|java)$/.test(name) || mime !== "text/plain"
      ? "code"
      : "markdown";
  }
  return "binary";
}

export function isTextReadableArtifact(mediaType = "", label = "") {
  const kind = classifyArtifact(mediaType, label);
  return ["svg", "html", "json", "table", "markdown", "code"].includes(kind);
}

function copyButton(getText, label = "Copy") {
  const btn = el("button", "button quiet canvas-mini-btn", label);
  btn.type = "button";
  btn.addEventListener("click", async (event) => {
    event.stopPropagation();
    try {
      await navigator.clipboard.writeText(String(getText() || ""));
      btn.textContent = "Copied";
      setTimeout(() => { btn.textContent = label; }, 1400);
    } catch {
      btn.textContent = "Copy unavailable";
      setTimeout(() => { btn.textContent = label; }, 1400);
    }
  });
  return btn;
}

// --- Inline Markdown formatting (safe DOM nodes only) ---
function appendInlineMarkdown(parent, text) {
  const source = String(text || "");
  const token = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[([^\]]+)\]\(([^)]+)\))/g;
  let last = 0;
  let match;
  while ((match = token.exec(source)) !== null) {
    if (match.index > last) parent.append(document.createTextNode(source.slice(last, match.index)));
    const full = match[0];
    if (full.startsWith("`")) {
      parent.append(el("code", "canvas-md-inline-code", full.slice(1, -1)));
    } else if (full.startsWith("**")) {
      parent.append(el("strong", "", full.slice(2, -2)));
    } else if (full.startsWith("*")) {
      parent.append(el("em", "", full.slice(1, -1)));
    } else if (full.startsWith("[")) {
      const href = safeHref(match[3]);
      if (href) {
        const a = el("a", "canvas-md-link", match[2]);
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        parent.append(a);
      } else {
        parent.append(document.createTextNode(full));
      }
    }
    last = token.lastIndex;
  }
  if (last < source.length) parent.append(document.createTextNode(source.slice(last)));
}

// S4-P2-01: an about:srcdoc frame inherits the UI's CSP (script-src 'self';
// style-src 'self'), so scripts and inline <style> inside it can never run. The
// frame is therefore a static preview: fully sandboxed (no allow-scripts, never
// allow-same-origin) and given a plain light page background from outside.
export const STATIC_HTML_PREVIEW_HINT = "Static preview: scripts and page styles do not run in Canvas. Download to open the full page.";

export function renderSandboxedIframe(htmlOrSvg, { title = "Canvas preview", tall = false } = {}) {
  const frame = document.createElement("iframe");
  frame.className = `canvas-sandbox-frame${tall ? " is-tall" : ""}`;
  frame.setAttribute("sandbox", "");
  frame.referrerPolicy = "no-referrer";
  frame.title = title;
  if (frame.style) {
    frame.style.backgroundColor = "#ffffff";
    frame.style.colorScheme = "light";
  }
  frame.srcdoc = String(htmlOrSvg || "");
  return frame;
}

function svgDataUrl(svgMarkup) {
  let cleaned = String(svgMarkup || "").trim();
  if (!/xmlns\s*=/i.test(cleaned)) {
    cleaned = cleaned.replace(/<svg\b/i, '<svg xmlns="http://www.w3.org/2000/svg"');
  }
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(cleaned)}`;
}

function renderSvgElement(svgMarkup, { title = "SVG diagram", tall = false } = {}) {
  const stage = el("div", "canvas-media-stage canvas-svg-stage");
  const img = el("img", `canvas-artifact-image${tall ? " is-tall" : ""}`);
  img.alt = title;
  img.src = svgDataUrl(svgMarkup);
  stage.append(img);
  return stage;
}

export function wrapHtmlDocument(rawHtml) {
  const trimmed = String(rawHtml || "").trim();
  if (/^<!doctype\s+html|^<html[\s>]/i.test(trimmed)) return trimmed;
  // No inline <style>: the inherited UI CSP would block it (S4-P2-01).
  return `<!doctype html><html><head><meta charset="utf-8"></head><body>${trimmed}</body></html>`;
}

function renderCodeBlock(code, lang = "") {
  const wrap = el("div", "canvas-code-block");
  const head = el("div", "canvas-code-head");
  const lower = String(lang || "").trim().toLowerCase();
  head.append(el("span", "canvas-code-lang", lower || "text"));
  const actions = el("div", "canvas-code-actions");
  const pre = el("pre", "canvas-code-pre", code);
  let livePreview = null;
  if (["html", "svg"].includes(lower)) {
    let showingPreview = true;
    const toggle = el("button", "button quiet canvas-mini-btn", "Source");
    toggle.type = "button";
    livePreview = lower === "svg"
      ? renderSvgElement(code, { title: "SVG preview" })
      : renderSandboxedIframe(wrapHtmlDocument(code), { title: "Static HTML preview" });
    pre.hidden = true;
    toggle.addEventListener("click", (ev) => {
      ev.stopPropagation();
      showingPreview = !showingPreview;
      livePreview.hidden = !showingPreview;
      pre.hidden = showingPreview;
      toggle.textContent = showingPreview ? "Source" : "Preview";
    });
    actions.append(toggle);
  }
  actions.append(copyButton(() => code));
  head.append(actions);
  wrap.append(head);
  if (livePreview) wrap.append(livePreview);
  wrap.append(pre);
  return wrap;
}

function parseTableRow(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

export function renderMarkdown(text, { compact = false } = {}) {
  const root = el("div", `canvas-markdown${compact ? " is-compact" : ""}`);
  const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  let paragraph = [];

  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = el("p");
    appendInlineMarkdown(p, paragraph.join(" "));
    root.append(p);
    paragraph = [];
  };

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      flushParagraph();
      i += 1;
      continue;
    }

    // Fenced code block
    const fence = trimmed.match(/^```([A-Za-z0-9_+-]*)\s*$/);
    if (fence) {
      flushParagraph();
      const lang = fence[1] || "";
      const block = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        block.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      root.append(renderCodeBlock(block.join("\n"), lang));
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      flushParagraph();
      root.append(el("hr", "canvas-md-hr"));
      i += 1;
      continue;
    }

    // Heading
    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      flushParagraph();
      const level = Math.min(4, heading[1].length);
      const h = el(`h${Math.min(6, level + 2)}`, `canvas-md-h${level}`);
      appendInlineMarkdown(h, heading[2]);
      root.append(h);
      i += 1;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      flushParagraph();
      const quoteLines = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      const bq = el("blockquote", "canvas-md-quote");
      appendInlineMarkdown(bq, quoteLines.join(" "));
      root.append(bq);
      continue;
    }

    // GFM Table
    if (trimmed.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
      flushParagraph();
      const headers = parseTableRow(line);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes("|") && lines[i].trim() !== "") {
        bodyRows.push(parseTableRow(lines[i]));
        i += 1;
      }
      root.append(buildHtmlTable(headers, bodyRows));
      continue;
    }

    // Lists (unordered / ordered / task)
    if (/^([-*+]\s+|\d+\.\s+)/.test(trimmed)) {
      flushParagraph();
      const ordered = /^\d+\.\s+/.test(trimmed);
      const list = el(ordered ? "ol" : "ul", "canvas-md-list");
      while (i < lines.length && (ordered ? /^\s*\d+\.\s+/.test(lines[i]) : /^\s*[-*+]\s+/.test(lines[i]))) {
        let itemText = lines[i].trim().replace(ordered ? /^\d+\.\s+/ : /^[-*+]\s+/, "");
        const li = el("li");
        const task = itemText.match(/^\[([ xX])\]\s+(.+)$/);
        if (task) {
          const badge = el("span", `canvas-md-check${task[1].toLowerCase() === "x" ? " is-done" : ""}`, task[1].toLowerCase() === "x" ? "✓" : "○");
          li.append(badge, document.createTextNode(" "));
          itemText = task[2];
        }
        appendInlineMarkdown(li, itemText);
        list.append(li);
        i += 1;
      }
      root.append(list);
      continue;
    }

    paragraph.push(trimmed);
    i += 1;
  }
  flushParagraph();
  return root;
}

// --- CSV / TSV parser & table builder ---
export function parseDelimited(text, delimiter = ",") {
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;
  const src = String(text || "");
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (inQuotes) {
      if (ch === '"' && src[i + 1] === '"') { cell += '"'; i += 1; }
      else if (ch === '"') inQuotes = false;
      else cell += ch;
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(cell); cell = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && src[i + 1] === "\n") i += 1;
      row.push(cell); cell = "";
      if (row.some((v) => v !== "")) rows.push(row);
      row = [];
    } else {
      cell += ch;
    }
  }
  if (cell !== "" || row.length) {
    row.push(cell);
    if (row.some((v) => v !== "")) rows.push(row);
  }
  return rows;
}

function buildHtmlTable(headers, bodyRows, { maxRows = 300 } = {}) {
  const wrap = el("div", "canvas-table-wrap");
  const table = el("table", "canvas-data-table");
  const thead = el("thead");
  const headRow = el("tr");
  for (const h of headers) headRow.append(el("th", "", h));
  thead.append(headRow);
  const tbody = el("tbody");
  const shown = bodyRows.slice(0, maxRows);
  for (const r of shown) {
    const tr = el("tr");
    for (let c = 0; c < headers.length; c++) tr.append(el("td", "", r[c] ?? ""));
    tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  if (bodyRows.length > maxRows) {
    wrap.append(el("small", "canvas-editor-hint", `Showing ${maxRows} of ${bodyRows.length} rows.`));
  }
  return wrap;
}

// --- Collapsible JSON tree ---
function renderJsonNode(value, key = null, depth = 0) {
  const prefix = key !== null ? `${key}: ` : "";
  if (value === null) return el("div", "canvas-json-leaf", `${prefix}null`);
  if (typeof value === "boolean") return el("div", "canvas-json-leaf is-bool", `${prefix}${value}`);
  if (typeof value === "number") return el("div", "canvas-json-leaf is-num", `${prefix}${value}`);
  if (typeof value === "string") {
    const shown = value.length > 240 ? `${value.slice(0, 240)}…` : value;
    return el("div", "canvas-json-leaf is-str", `${prefix}"${shown}"`);
  }
  if (Array.isArray(value)) {
    const details = el("details", "canvas-json-branch");
    details.open = depth < 2 && value.length <= 12;
    details.append(el("summary", "", `${prefix}Array(${value.length})`));
    const body = el("div", "canvas-json-children");
    value.slice(0, 100).forEach((item, idx) => body.append(renderJsonNode(item, `[${idx}]`, depth + 1)));
    if (value.length > 100) body.append(el("small", "canvas-editor-hint", `…${value.length - 100} more items`));
    details.append(body);
    return details;
  }
  const entries = Object.entries(value);
  const details = el("details", "canvas-json-branch");
  details.open = depth < 2 && entries.length <= 12;
  details.append(el("summary", "", `${prefix}{${entries.length}}`));
  const body = el("div", "canvas-json-children");
  entries.slice(0, 100).forEach(([k, v]) => body.append(renderJsonNode(v, k, depth + 1)));
  if (entries.length > 100) body.append(el("small", "canvas-editor-hint", `…${entries.length - 100} more keys`));
  details.append(body);
  return details;
}

export function renderRichArtifact({
  node,
  manifest,
  text = null,
  truncated = false,
  contentUrl,
  title = "Preview",
  tall = false,
  onExpand = null,
  cleanups = null,
}) {
  const container = el("div", "canvas-universal-preview");
  const kind = classifyArtifact(manifest?.media_type, node?.label || title, text);

  const metaBar = el("div", "canvas-preview-meta");
  const badges = el("div", "canvas-preview-badges");
  badges.append(el("span", "canvas-type-badge", kind.toUpperCase()));
  if (manifest?.media_type) badges.append(el("span", "canvas-meta-chip", manifest.media_type));
  if (manifest?.size_bytes) badges.append(el("span", "canvas-meta-chip", formatBytes(manifest.size_bytes)));
  const actions = el("div", "canvas-preview-bar-actions");
  if (typeof onExpand === "function") {
    const expand = el("button", "button quiet canvas-mini-btn", "Expand");
    expand.type = "button";
    expand.addEventListener("click", (ev) => { ev.stopPropagation(); onExpand(); });
    actions.append(expand);
  }
  if (contentUrl) {
    const dl = el("a", "button quiet canvas-mini-btn", "Download");
    dl.href = contentUrl;
    dl.download = node?.label || "";
    actions.append(dl);
  }
  metaBar.append(badges, actions);
  container.append(metaBar);

  if (kind === "image") {
    const stage = el("div", "canvas-media-stage");
    const img = el("img", `canvas-artifact-image${tall ? " is-tall" : ""}`);
    img.alt = title;
    img.loading = "lazy";
    img.src = contentUrl;
    img.addEventListener("load", () => {
      if (img.naturalWidth && img.naturalHeight) {
        badges.append(el("span", "canvas-meta-chip", `${img.naturalWidth} × ${img.naturalHeight}`));
      }
    }, { once: true });
    if (typeof onExpand === "function") {
      img.style.cursor = "zoom-in";
      img.addEventListener("click", () => onExpand());
    }
    stage.append(img);
    container.append(stage);
    return container;
  }

  if (kind === "video" || kind === "audio") {
    const stage = el("div", `canvas-media-stage is-${kind}`);
    const media = el(kind, `canvas-artifact-media${tall ? " is-tall" : ""}`);
    media.controls = true;
    media.preload = "metadata";
    if (kind === "video") media.playsInline = true;
    media.src = contentUrl;
    stage.append(media);
    container.append(stage);
    cleanups?.add(() => { media.pause(); media.removeAttribute("src"); media.load(); });
    return container;
  }

  if (kind === "pdf") {
    const frame = document.createElement("iframe");
    frame.className = `canvas-pdf-frame${tall ? " is-tall" : ""}`;
    frame.src = contentUrl;
    frame.title = title;
    container.append(frame);
    return container;
  }

  if (kind === "svg") {
    const raw = typeof text === "string" ? text : null;
    if (raw) {
      let showSource = false;
      const frame = renderSvgElement(raw, { title, tall });
      const pre = el("pre", "canvas-artifact-text", raw);
      pre.hidden = true;
      const toggle = el("button", "button quiet canvas-mini-btn", "Source");
      toggle.type = "button";
      toggle.addEventListener("click", () => {
        showSource = !showSource;
        frame.hidden = showSource;
        pre.hidden = !showSource;
        toggle.textContent = showSource ? "Preview" : "Source";
      });
      actions.prepend(toggle, copyButton(() => raw));
      container.append(frame, pre);
    } else if (contentUrl) {
      const img = el("img", `canvas-artifact-image${tall ? " is-tall" : ""}`);
      img.alt = title;
      img.src = contentUrl;
      container.append(img);
    }
    return container;
  }

  if (kind === "html") {
    const raw = String(text || "");
    let showSource = false;
    const frame = renderSandboxedIframe(wrapHtmlDocument(raw), { title, tall });
    const pre = el("pre", "canvas-artifact-text", raw);
    pre.hidden = true;
    const toggle = el("button", "button quiet canvas-mini-btn", "Source");
    toggle.type = "button";
    toggle.addEventListener("click", () => {
      showSource = !showSource;
      frame.hidden = showSource;
      pre.hidden = !showSource;
      toggle.textContent = showSource ? "Preview" : "Source";
    });
    actions.prepend(toggle, copyButton(() => raw));
    container.append(frame, pre, el("small", "canvas-editor-hint", STATIC_HTML_PREVIEW_HINT));
    if (truncated) container.append(el("small", "canvas-editor-hint", "Preview text reached its display limit."));
    return container;
  }

  if (kind === "json") {
    const raw = String(text || "");
    let parsed = null;
    let pretty = raw;
    try {
      parsed = JSON.parse(raw);
      pretty = JSON.stringify(parsed, null, 2);
    } catch { /* show raw */ }
    if (parsed !== null) {
      let showRaw = false;
      const tree = el("div", "canvas-json-tree");
      tree.append(renderJsonNode(parsed));
      const pre = el("pre", "canvas-artifact-text", pretty);
      pre.hidden = true;
      const toggle = el("button", "button quiet canvas-mini-btn", "Raw");
      toggle.type = "button";
      toggle.addEventListener("click", () => {
        showRaw = !showRaw;
        tree.hidden = showRaw;
        pre.hidden = !showRaw;
        toggle.textContent = showRaw ? "Tree" : "Raw";
      });
      actions.prepend(toggle, copyButton(() => pretty));
      container.append(tree, pre);
    } else {
      actions.prepend(copyButton(() => raw));
      container.append(el("pre", "canvas-artifact-text", raw));
    }
    if (truncated) container.append(el("small", "canvas-editor-hint", "Preview text reached its display limit."));
    return container;
  }

  if (kind === "table") {
    const raw = String(text || "");
    const delimiter = (manifest?.media_type?.includes("tab-separated") || String(node?.label || "").toLowerCase().endsWith(".tsv")) ? "\t" : ",";
    const rows = parseDelimited(raw, delimiter);
    if (rows.length >= 2) {
      let showRaw = false;
      const tableWrap = buildHtmlTable(rows[0], rows.slice(1));
      const pre = el("pre", "canvas-artifact-text", raw);
      pre.hidden = true;
      const toggle = el("button", "button quiet canvas-mini-btn", "Raw");
      toggle.type = "button";
      toggle.addEventListener("click", () => {
        showRaw = !showRaw;
        tableWrap.hidden = showRaw;
        pre.hidden = !showRaw;
        toggle.textContent = showRaw ? "Table" : "Raw";
      });
      badges.append(el("span", "canvas-meta-chip", `${rows.length - 1} rows × ${rows[0].length} cols`));
      actions.prepend(toggle, copyButton(() => raw));
      container.append(tableWrap, pre);
    } else {
      actions.prepend(copyButton(() => raw));
      container.append(el("pre", "canvas-artifact-text", raw));
    }
    return container;
  }

  if (kind === "markdown") {
    const raw = String(text || "");
    let showRaw = false;
    const rendered = renderMarkdown(raw);
    const pre = el("pre", "canvas-artifact-text", raw);
    pre.hidden = true;
    const toggle = el("button", "button quiet canvas-mini-btn", "Raw");
    toggle.type = "button";
    toggle.addEventListener("click", () => {
      showRaw = !showRaw;
      rendered.hidden = showRaw;
      pre.hidden = !showRaw;
      toggle.textContent = showRaw ? "Rendered" : "Raw";
    });
    actions.prepend(toggle, copyButton(() => raw));
    container.append(rendered, pre);
    if (truncated) container.append(el("small", "canvas-editor-hint", "Preview text reached its display limit."));
    return container;
  }

  if (kind === "code") {
    const raw = String(text || "");
    const ext = String(node?.label || "").split(".").pop()?.toLowerCase() || manifest?.media_type?.split("/").pop() || "code";
    actions.prepend(copyButton(() => raw));
    container.append(renderCodeBlock(raw, ext));
    if (truncated) container.append(el("small", "canvas-editor-hint", "Preview text reached its display limit."));
    return container;
  }

  // Fallback for unknown binary types: show crisp file card with metadata + download
  const card = el("div", "canvas-binary-card");
  card.append(
    el("strong", "", title),
    el("p", "canvas-editor-hint", `Saved ${manifest?.media_type || "file"} (${formatBytes(manifest?.size_bytes) || "binary"}). Download to open locally.`)
  );
  container.append(card);
  return container;
}

// --- Direct URL media preview (photos, videos, audio, PDFs, e.g. from local media API or web) ---
export function renderDirectUrlMedia(rawUrl, { title = "Media", compact = false, tall = false, onExpand = null, cleanups = null } = {}) {
  const info = classifyUrl(rawUrl);
  if (!info.href) return null;
  if (info.kind === "image" || info.kind === "svg") {
    if (!isSameOriginOrLocalMediaUrl(info.href, { allowData: true })) return null;
    const stage = el("div", `canvas-media-stage${compact ? " is-card" : ""}`);
    const img = el("img", `canvas-artifact-image${compact ? " is-card-thumb" : ""}${tall ? " is-tall" : ""}`);
    img.alt = title;
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.src = info.href;
    img.addEventListener("error", () => {
      stage.replaceChildren(
        el("div", "canvas-binary-card", `${info.host || "External image"} — open in Live Browser or pin via Media API`)
      );
    }, { once: true });
    if (typeof onExpand === "function") {
      img.style.cursor = "zoom-in";
      img.addEventListener("click", (ev) => { ev.stopPropagation(); onExpand(); });
    }
    stage.append(img);
    return stage;
  }
  if (!isSameOriginOrLocalMediaUrl(info.href)) return null;
  if (info.kind === "video") {
    const stage = el("div", `canvas-media-stage is-video${compact ? " is-card" : ""}`);
    const video = el("video", `canvas-artifact-media${compact ? " is-card-thumb" : ""}${tall ? " is-tall" : ""}`);
    video.controls = true;
    video.playsInline = true;
    video.preload = "metadata";
    video.src = info.href;
    video.addEventListener("error", () => {
      stage.replaceChildren(
        el("div", "canvas-binary-card", `${info.host || "Video"} — could not load inline preview`)
      );
    }, { once: true });
    stage.append(video);
    cleanups?.add(() => { video.pause(); video.removeAttribute("src"); video.load(); });
    return stage;
  }
  if (info.kind === "audio") {
    const stage = el("div", `canvas-media-stage is-audio${compact ? " is-card" : ""}`);
    const audio = el("audio", "canvas-artifact-media");
    audio.controls = true;
    audio.preload = "metadata";
    audio.src = info.href;
    audio.addEventListener("error", () => {
      stage.replaceChildren(
        el("div", "canvas-binary-card", `${info.host || "Audio"} — could not load inline preview`)
      );
    }, { once: true });
    stage.append(audio);
    cleanups?.add(() => { audio.pause(); audio.removeAttribute("src"); audio.load(); });
    return stage;
  }
  if (info.kind === "pdf" && !compact) {
    const frame = document.createElement("iframe");
    frame.className = `canvas-pdf-frame${tall ? " is-tall" : ""}`;
    frame.referrerPolicy = "no-referrer";
    frame.src = info.href;
    frame.title = title;
    return frame;
  }
  return null;
}

// --- Clean tidy grid auto-layout (returns updated node array without mutating input) ---
export function autoLayoutCanvasNodes(nodes, { startX = 32, startY = 32, gapX = 28, gapY = 28, columns = 3 } = {}) {
  if (!Array.isArray(nodes) || !nodes.length) return [];
  const cols = Math.max(1, Math.min(columns, nodes.length));
  const sorted = [...nodes].sort((a, b) => (a.y - b.y) || (a.x - b.x) || a.node_id.localeCompare(b.node_id));
  const colY = Array(cols).fill(startY);
  const colWidth = 360;
  return sorted.map((node) => {
    const w = Math.max(260, Math.min(540, Math.round(node.width || colWidth)));
    const h = Math.max(180, Math.min(440, Math.round(node.height || 240)));
    // Place in the shortest column for balanced masonry neatness
    let bestCol = 0;
    for (let c = 1; c < cols; c++) {
      if (colY[c] < colY[bestCol]) bestCol = c;
    }
    const x = startX + bestCol * (colWidth + gapX);
    const y = colY[bestCol];
    colY[bestCol] = y + h + gapY;
    return { ...node, x, y, width: Math.min(w, colWidth), height: h };
  });
}
