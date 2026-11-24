// Deliberately small, inert Markdown subset. Large replies remain complete literal text.
const MAX_PARSE_CHARACTERS = 65536;
const MAX_LINES = 512;
const MAX_INLINE_NODES = 512;

export function renderChatMarkdown(target, value) {
  const text = String(value ?? "");
  const doc = target.ownerDocument;
  target.replaceChildren();
  target.classList.add("chat-markdown");
  const node = (tag, content) => {
    const result = doc.createElement(tag);
    if (content !== undefined) result.textContent = content;
    return result;
  };
  const literal = (content) => {
    const result = node("div", content);
    result.className = "chat-markdown-literal";
    target.append(result);
  };
  if (text.length > MAX_PARSE_CHARACTERS) {
    literal(text);
    return;
  }
  const lines = text.split("\n");
  if (lines.length > MAX_LINES) {
    literal(text);
    return;
  }
  let remaining = MAX_INLINE_NODES;
  const inline = (parent, content) => {
    // No HTML interpretation, images, nested emphasis or automatic navigation.
    const pattern = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|\[([^\[\]\n]+)\]\((https?:\/\/[^\s<>()[\]\\]+)\)/g;
    let cursor = 0;
    let match;
    while (remaining > 0 && (match = pattern.exec(content)) !== null) {
      const end = match.index + match[0].length;
      let formatted;
      if (match[3] !== undefined) {
        if ("![".includes(content[match.index - 1] ?? "\0")) continue;
        const destination = match[4];
        // Do not let URL normalization turn ambiguous/control-bearing text into a link.
        if (/[^\x20-\x7e]/.test(destination) || !/^https?:\/\/[^/]/.test(destination)) continue;
        let url;
        try { url = new URL(destination); } catch { continue; }
        if (!url.hostname || url.username || url.password) continue;
        formatted = node("a");
        const label = /^`([^`]+)`$/.exec(match[3]);
        formatted.append(node(label ? "code" : "span", label ? label[1] : match[3]));
        formatted.setAttribute("href", destination);
        formatted.setAttribute("target", "_blank");
        formatted.setAttribute("rel", "noopener noreferrer");
        formatted.setAttribute("referrerpolicy", "no-referrer");
        formatted.setAttribute("title", destination);
        formatted.setAttribute("aria-label", `${formatted.textContent} (${destination})`);
      } else {
        const marker = match[1] !== undefined ? "*" : "`";
        if (content[match.index - 1] === marker || content[end] === marker) continue;
        formatted = node(match[1] !== undefined ? "strong" : "code", match[1] ?? match[2]);
      }
      if (match.index > cursor) parent.append(node("span", content.slice(cursor, match.index)));
      parent.append(formatted);
      remaining -= 1;
      cursor = end;
    }
    if (cursor < content.length) parent.append(node("span", content.slice(cursor)));
  };
  const fence = (line) => /^```[A-Za-z0-9_-]*[ \t]*\r?$/.test(line);
  const bullet = (line) => /^([-+*]) (.+)\r?$/.exec(line);
  const numbered = (line) => /^(\d{1,9})\. (.+)\r?$/.exec(line);
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (fence(line)) {
      let end = index + 1;
      while (end < lines.length && !/^```[ \t]*\r?$/.test(lines[end])) end += 1;
      if (end === lines.length) {
        literal(lines.slice(index).join("\n"));
        break;
      }
      const pre = node("pre");
      const code = lines.slice(index + 1, end).join("\n") + (end > index + 1 ? "\n" : "");
      pre.append(node("code", code));
      target.append(pre);
      index = end + 1;
    } else if (line.trim() === "") {
      // Retain blank lines as inert whitespace, including whitespace-only replies.
      target.append(node("span", line + (index < lines.length - 1 ? "\n" : "")));
      index += 1;
    } else if (bullet(line) || numbered(line)) {
      const ordered = Boolean(numbered(line));
      const list = node(ordered ? "ol" : "ul");
      const first = ordered ? numbered(line) : bullet(line);
      if (ordered) list.setAttribute("start", first[1]);
      let expected = ordered ? Number(first[1]) : 0;
      while (index < lines.length) {
        const item = ordered ? numbered(lines[index]) : bullet(lines[index]);
        if (!item) break;
        const li = node("li");
        if (ordered && Number(item[1]) !== expected) li.setAttribute("value", item[1]);
        inline(li, item[2]);
        list.append(li);
        expected = Number(item[1]) + 1;
        index += 1;
      }
      target.append(list);
    } else {
      const start = index++;
      while (index < lines.length && lines[index].trim() !== "" &&
        !fence(lines[index]) && !bullet(lines[index]) && !numbered(lines[index])) index += 1;
      const paragraph = node("p");
      inline(paragraph, lines.slice(start, index).join("\n"));
      target.append(paragraph);
    }
  }
}
