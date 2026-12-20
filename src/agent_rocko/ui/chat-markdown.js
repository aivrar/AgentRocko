// Deliberately small, inert Markdown subset. Large replies remain complete literal text.
const MAX_PARSE_CHARACTERS = 65536;
const MAX_LINES = 512;
const MAX_INLINE_NODES = 512;
const MAX_TABLE_ROWS = 100;
const MAX_TABLE_COLUMNS = 12;
const isWordCharacter = (character) => character !== undefined && /[\p{L}\p{N}_]/u.test(character);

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
    const pattern = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|\[([^\[\]\n]+)\]\((https?:\/\/[^\s<>()[\]\\]+)\)|\*([^*\s](?:[^*\n]*[^*\s])?)\*/g;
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
        const tag = match[1] !== undefined ? "strong" : match[5] !== undefined ? "em" : "code";
        const marker = tag === "code" ? "`" : "*";
        if (content[match.index - 1] === marker || content[end] === marker) continue;
        // Single asterisks are italics only at word edges, so `2*3*4` and `2 * 3 * 4` stay literal.
        if (tag === "em" && (isWordCharacter(content[match.index - 1]) || isWordCharacter(content[end]))) continue;
        formatted = node(tag, match[1] ?? match[2] ?? match[5]);
      }
      if (match.index > cursor) parent.append(node("span", content.slice(cursor, match.index)));
      parent.append(formatted);
      remaining -= 1;
      cursor = end;
    }
    if (cursor < content.length) parent.append(node("span", content.slice(cursor)));
  };
  const fence = (line) => /^ {0,3}(?:(`{3,})[^`\r]*|(~{3,})[^\r]*)\r?$/.exec(line);
  const heading = (line) => /^(#{1,4})(?:[ \t]+(.*?))?[ \t]*\r?$/.exec(line);
  const bullet = (line) => /^([-+*]) (.+)\r?$/.exec(line);
  const numbered = (line) => /^(\d{1,9})\. (.+)\r?$/.exec(line);
  const splitRow = (line) => {
    let row = line.trim();
    if (row.startsWith("|")) row = row.slice(1);
    if (row.endsWith("|") && !row.endsWith("\\|")) row = row.slice(0, -1);
    const cells = [];
    let cell = "";
    for (let position = 0; position < row.length; position += 1) {
      if (row[position] === "\\" && row[position + 1] === "|") { cell += "|"; position += 1; }
      else if (row[position] === "|") { cells.push(cell.trim()); cell = ""; }
      else cell += row[position];
    }
    cells.push(cell.trim());
    return cells;
  };
  const delimiterRow = (line) => line.includes("|") &&
    /^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$/.test(line);
  // A header row plus a matching delimiter row, within the column cap.
  const tableStart = (position) => {
    const header = lines[position];
    if (header === undefined || !header.includes("|") || lines[position + 1] === undefined) return null;
    if (fence(header) || heading(header) || !delimiterRow(lines[position + 1])) return null;
    const columns = splitRow(header).length;
    return columns <= MAX_TABLE_COLUMNS && splitRow(lines[position + 1]).length === columns ? columns : null;
  };
  let index = 0;
  function appendFence(parent, opening, indent = "") {
    const marker = opening[1] ?? opening[2];
    const close = new RegExp(`^ {0,3}${marker[0]}{${marker.length},}[ \\t]*\\r?$`);
    const code = [];
    const start = index++;
    let closed = false;
    while (index < lines.length) {
      const line = lines[index];
      const content = line.startsWith(indent) ? line.slice(indent.length) : line;
      if (close.test(content)) { closed = true; index += 1; break; }
      if (indent && !line.startsWith(indent) && line.trim()) break;
      code.push(content);
      index += 1;
    }
    if (!indent && !closed) {
      literal(lines.slice(start).join("\n"));
      return;
    }
    const pre = node("pre");
    pre.append(node("code", code.length ? code.join("\n") + "\n" : ""));
    parent.append(pre);
  }
  function appendTable(columns) {
    const body = [];
    let end = index + 2;
    while (end < lines.length && lines[end].trim() !== "" && lines[end].includes("|") &&
      !fence(lines[end]) && !heading(lines[end]) && !bullet(lines[end]) && !numbered(lines[end])) { body.push(lines[end]); end += 1; }
    if (body.length > MAX_TABLE_ROWS) return false;
    const wrapper = node("div");
    wrapper.className = "chat-markdown-table";
    const table = node("table");
    const row = (tag, line) => {
      const result = node("tr");
      const cells = splitRow(line);
      for (let column = 0; column < columns; column += 1) {
        const cell = node(tag);
        if (tag === "th") cell.setAttribute("scope", "col");
        inline(cell, cells[column] ?? "");
        result.append(cell);
      }
      return result;
    };
    const head = node("thead");
    head.append(row("th", lines[index]));
    const tbody = node("tbody");
    for (const line of body) tbody.append(row("td", line));
    table.append(head, tbody);
    wrapper.append(table);
    target.append(wrapper);
    index = end;
    return true;
  }
  while (index < lines.length) {
    const line = lines[index];
    const opening = fence(line);
    const title = heading(line);
    if (opening) {
      appendFence(target, opening);
    } else if (title) {
      const label = node(`h${title[1].length}`);
      inline(label, (title[2] ?? "").replace(/(?:^|[ \t]+)#+$/, ""));
      target.append(label);
      index += 1;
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
        const indent = " ".repeat(item[1].length + (ordered ? 2 : 1));
        const itemFence = fence(item[2]);
        if (itemFence) appendFence(li, itemFence, indent);
        else {
          inline(li, item[2]);
          index += 1;
          const next = lines[index]?.trim() === "" ? index + 1 : index;
          if (lines[next]?.startsWith(indent)) {
            const continuation = fence(lines[next].slice(indent.length));
            if (continuation) { index = next; appendFence(li, continuation, indent); }
          }
        }
        list.append(li);
        expected = Number(item[1]) + 1;
      }
      target.append(list);
    } else if (tableStart(index) !== null && appendTable(tableStart(index))) {
      // The table consumed its own rows.
    } else {
      const start = index++;
      while (index < lines.length && lines[index].trim() !== "" &&
        !fence(lines[index]) && !heading(lines[index]) && !bullet(lines[index]) && !numbered(lines[index]) &&
        tableStart(index) === null) index += 1;
      const paragraph = node("p");
      inline(paragraph, lines.slice(start, index).join("\n"));
      target.append(paragraph);
    }
  }
}
