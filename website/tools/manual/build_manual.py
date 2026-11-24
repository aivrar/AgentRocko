"""Build the /manual/ pages in site/ from the Markdown chapters in manual/book/.

Usage (from the website directory):
    python tools/manual/build_manual.py

The Markdown in manual/book/ is the source of truth. This script never edits it. It writes:
    site/manual/index.html                landing page
    site/manual/<chapter>/index.html      one page per chapter
    site/manual/search-index.js           data for the search box (loaded as a script; the CSP forbids fetch)
Hand-written files that stay as they are: site/manual/manual.css and site/manual/manual.js.

Page structure the book already has is turned into a two-layer reading experience:
  * "In plain words" notes are shown as callouts and stay visible.
  * Everything else for a page sits in a collapsed "Details and controls" block.
  * Route / section / renderer lines and "Source read" lists sit in a nested "Technical notes" block.
"""
import html
import json
import re
import sys
from pathlib import Path

import markdown

WEB = Path(__file__).resolve().parents[2]
BOOK = WEB / "manual" / "book"
OUT = WEB / "site" / "manual"
BASE = "/manual/"
AS_OF = "30 October 2026"

# group -> chapter stems, in reading order
GROUPS = [
    ("Begin", ["start-here", "14-everyday-paths", "01-window", "02-welcome-home"]),
    ("Start", ["03-chat", "04-work"]),
    ("Create", ["05-create", "06-media", "07-projects-video"]),
    ("System", ["08-models", "09-operations", "10-api", "11-settings"]),
    ("Reference", ["13-how-a-job-moves", "12-libraries", "16-glossary", "00-arrangement", "15-development-changes"]),
]
DESC = {
    "start-here": "One page: what Agent Rocko is, your first ten minutes, and fixes for common problems.",
    "14-everyday-paths": "Step-by-step walkthroughs: connect an AI, make speech, edit a video, find a file.",
    "01-window": "The sidebar, the tabs, themes, loading and error states, and how to shut down.",
    "02-welcome-home": "Welcome, your first connection, and Home, the desk you come back to.",
    "03-chat": "Talk to an agent, and follow its plans, helpers, memory, files and checks.",
    "04-work": "Everything running across all agents: jobs, workers, schedules, inbox and history.",
    "05-create": "Speech, images and video, music, specialist text, audio finishing and workflows.",
    "06-media": "The library of every saved file, the player, and where each file came from.",
    "07-projects-video": "Video projects, the editor and timeline, rendering, and finished outputs.",
    "08-models": "Connect an AI, install tools, load local models and manage connections and capacity.",
    "09-operations": "Health, checks, incidents, rules and approvals, and the activity log.",
    "10-api": "How other programs connect to Agent Rocko. Most people never need this.",
    "11-settings": "The few real preferences, plus shortcuts to the pages where settings live.",
    "13-how-a-job-moves": "What happens between pressing a button and getting a result.",
    "12-libraries": "Every optional engine, library and runtime in the catalog.",
    "16-glossary": "Plain meanings for the words you will see, and where to look when stuck.",
    "00-arrangement": "How the app folder, the Windows launcher and the private Linux system fit together.",
    "15-development-changes": "How the older packaged Tester copy differs from the development build.",
}
# The book keeps the older Tester tab names as headings so its anchors stay valid; show the current tab labels.
DISPLAY = {
    ("03-chat", "Artifacts"): "Files & results",
    ("03-chat", "Evidence"): "Checks",
    ("04-work", "Orchestrators"): "Agents",
    ("04-work", "Workers & Review"): "Workers & reviews",
    ("06-media", "Sources (Lineage)"): "Sources",
    ("08-models", "Connect"): "Connect AI",
    ("08-models", "Load"): "Load local",
    ("08-models", "Connections"): "Saved connections",
    ("09-operations", "Observe"): "Health",
    ("09-operations", "Evaluate"): "Compare",
    ("09-operations", "Respond"): "Incidents",
    ("09-operations", "Govern"): "Rules & approvals",
}
TECH_H2 = {"Figures worth capturing": "Planned figures (for the maintainers)", "Source read": "Source read", "Sources": "Sources", "Sources and limits": "Sources and limits"}

# "I want to..." rows on the start page -> where they point (first target of the row)
GO = {
    "Connect an AI for the first time": "02-welcome-home#start-here",
    "Talk to Rocko": "03-chat#chat",
    "Make speech, or turn speech into text": "05-create#speech",
    "Make an image or a video clip": "05-create#image--video",
    "Make music or sounds": "05-create#music--audio",
    "Clean up or edit a recording": "05-create#audio-edit--finish",
    "Find a file I made": "06-media#library",
    "Edit and render a video": "07-projects-video#all-projects",
    "Add an optional tool or engine": "08-models#install",
    "Start a model on my graphics card": "08-models#load",
    "See what is running right now": "04-work#active",
    "Check whether the app is healthy": "09-operations#overview",
    "Find something I did in the past": "04-work#history",
    "Change how the app looks": "11-settings#appearance",
}


def esc(text):
    return html.escape(text, quote=True)


def slug(text):
    text = re.sub(r"<[^>]+>", "", text).lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def unique(seen, base):
    candidate, n = base, 0
    while candidate in seen:
        n += 1
        candidate = f"{base}-{n}"
    seen.add(candidate)
    return candidate


def make_md():
    md = markdown.Markdown(extensions=["tables", "fenced_code", "sane_lists"], output_format="html")
    # Book text contains literal <angle brackets> (for example "Page read at <time>"); never treat them as HTML.
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    return md


MD = make_md()
CHAPTER_SLUGS = set()


def conv(text):
    MD.reset()
    return MD.convert(text)


def inline(text):
    h = conv(text).strip()
    m = re.fullmatch(r"<p>(.*)</p>", h, re.S)
    return m.group(1) if m else h


def fix_links(h, here):
    def sub(match):
        href, label = match.group(1), match.group(2)
        if re.match(r"https?://", href):
            return f'<a class="ext" href="{href}" rel="noreferrer">{label}</a>'
        if href.startswith("#"):
            return match.group(0)
        m = re.fullmatch(r"(start-here|\d\d-[\w-]+)\.md(#[\w-]+)?", href)
        if m:
            return f'<a href="{BASE}{m.group(1)}/{m.group(2) or ""}">{label}</a>'
        if href == "README.md":
            return f'<a href="{BASE}">{label}</a>'
        if href.startswith("../"):
            return label  # private maintenance file: keep the words, drop the link
        raise SystemExit(f"{here}: unhandled link {href!r}")

    return re.sub(r'<a href="([^"]*)">(.*?)</a>', sub, h, flags=re.S)


def add_heading_ids(h, prefix, seen):
    def sub(match):
        level, text = match.group(1), match.group(2)
        return f'<h{level} id="{unique(seen, slug(text))}">{text}</h{level}>'

    return re.sub(r"<h([3-6])>(.*?)</h\1>", sub, h, flags=re.S)


def finish_html(h, here, prefix, seen):
    h = fix_links(h, here)
    h = add_heading_ids(h, prefix, seen)
    h = h.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>")
    return h


def plain_html(text):
    """'lead **Use it to:** a **Next:** b' -> lead plus labelled rows."""
    parts = re.split(r"\*\*(Use it to|Next):\*\*", text)
    out = [f'<span class="plain-lead">{inline(parts[0].strip())}</span>']
    for i in range(1, len(parts), 2):
        out.append(f'<span class="plain-row"><b>{parts[i]}</b><span>{inline(parts[i + 1].strip())}</span></span>')
    return "".join(out)


def plain_block(text):
    return f'<div class="plain"><span class="plain-label">In plain words</span>{plain_html(text)}</div>'


def strip_tags(h):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))).strip()


def parse_page(body):
    head, sep, rest = body.partition("\n### ")
    plain = None
    meta = {}
    keep = []
    for line in head.split("\n"):
        if line.startswith("> **In plain words.**") and plain is None:
            plain = line[len("> **In plain words.**"):].strip()
            continue
        m = re.match(r"^(Route|Section|Renderer|Opened from): (.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2)
            continue
        keep.append(line)
    rest = ("### " + rest) if sep else ""
    tech = ""
    m = re.search(r"(?m)^### Source read\s*$", rest)
    if m:
        after = rest[m.end():]
        n = re.search(r"(?m)^### ", after)
        tech = after[: n.start()] if n else after
        rest = rest[: m.start()] + (after[n.start():] if n else "")
    return plain, meta, ("\n".join(keep) + "\n" + rest).strip(), tech.strip()


def split_sections(text):
    parts = re.split(r"(?m)^(?=## )", text)
    for p in parts:
        if p.count("```") % 2:
            raise SystemExit("odd number of code fences in a section; the splitter would misread it")
    sections = []
    for p in parts[1:]:
        head, _, body = p.partition("\n")
        sections.append((head[3:].strip(), body))
    return parts[0], sections


def sorted_ids(sections, ids):
    """The H2 anchors in document order (GitHub-style, duplicates numbered)."""
    out, seen = [], set()
    for name, _ in sections:
        out.append(unique(seen, slug(name)))
    return out


def load_chapters():
    stems = [stem for _, group in GROUPS for stem in group]
    on_disk = sorted(p.stem for p in BOOK.glob("*.md") if p.stem != "README")
    if sorted(stems) != on_disk:
        raise SystemExit(f"GROUPS and book/*.md disagree: {sorted(set(stems) ^ set(on_disk))}")
    CHAPTER_SLUGS.update(stems)
    chapters = {}
    for stem in stems:
        text = (BOOK / f"{stem}.md").read_text(encoding="utf-8")
        if "\r" in text or "﻿" in text:
            raise SystemExit(f"{stem}: CR or BOM in source")
        title = re.match(r"# (.+)\n", text).group(1).strip()
        chapters[stem] = parse_chapter(stem, title, text)
    return chapters


def parse_chapter(stem, title, text):
    pre, sections = split_sections(text)
    seen_ids = set()
    ch = {"stem": stem, "title": title, "number": stem[:2] if stem[0].isdigit() else "", "sections": [], "ids": set(), "index": [], "pages": 0}
    # preamble
    note, plain, intro = "", None, []
    for line in pre.split("\n")[1:]:
        if line.startswith("> **In plain words.**"):
            plain = line[len("> **In plain words.**"):].strip()
        elif line.startswith("> ") and not note:
            note = line[2:].strip()
        else:
            intro.append(line)
    pre_html = ""
    if note:
        pre_html += f'<p class="chapter-note">{inline(note)}</p>'
    if plain:
        pre_html += plain_block(plain)
    ch["plain"] = plain or DESC[stem]
    pre_html += finish_html(conv("\n".join(intro).strip()), stem, "intro", seen_ids)
    ch["pre"] = pre_html
    ch["index"].append({"t": title, "x": strip_tags(inline(ch["plain"])) , "u": f"{BASE}{stem}/"})
    for name, _ in sections:  # reserve every H2 anchor first so no H3 can take one
        seen_ids.add(unique(ch["ids"], slug(name)))
    h2_ids = iter(sorted_ids(sections, ch["ids"]))
    for name, body in sections:
        sid = next(h2_ids)
        url = f"{BASE}{stem}/#{sid}"
        if name in TECH_H2:
            ch["sections"].append({"kind": "tech", "id": sid, "title": name, "html": finish_html(conv(body.strip()), stem, sid, seen_ids)})
            continue
        if re.search(r"(?m)^Route: ", body):
            plain, meta, detail, tech = parse_page(body)
            if not plain:
                raise SystemExit(f"{stem} {name}: page without an 'In plain words' note")
            ch["pages"] += 1
            name = DISPLAY.get((stem, name), name)
            detail_html = finish_html(conv(detail), stem, sid, seen_ids)
            tech_meta = "".join(f"<dt>{k}</dt><dd>{inline(v)}</dd>" for k, v in meta.items() if k != "Opened from")
            tech_html = f'<dl class="tech-meta">{tech_meta}</dl>' + (finish_html(conv("### Source read\n\n" + tech), stem, sid + "-src", seen_ids) if tech else "")
            ch["sections"].append({
                "kind": "page", "id": sid, "title": name, "plain": plain,
                "opened": inline(meta["Opened from"]) if "Opened from" in meta else "",
                "detail": detail_html, "tech": tech_html,
            })
            ch["index"].append({"t": name, "x": strip_tags(inline(plain.replace("**", ""))), "u": url})
            for m in re.finditer(r'<h3 id="[^"]+">(.*?)</h3>\s*(.*?)(?=<h3 |\Z)', detail_html, re.S):
                ch["index"].append({"t": f"{name}: {strip_tags(m.group(1))}", "x": strip_tags(m.group(2))[:260], "u": url})
        else:
            plain = None
            lines = []
            for line in body.split("\n"):
                if line.startswith("> **In plain words.**") and plain is None:
                    plain = line[len("> **In plain words.**"):].strip()
                else:
                    lines.append(line)
            h = (plain_block(plain) if plain else "") + finish_html(conv("\n".join(lines).strip()), stem, sid, seen_ids)
            ch["sections"].append({"kind": "plain", "id": sid, "title": name, "html": h})
            ch["index"].append({"t": name, "x": strip_tags(h)[:260], "u": url})
    return ch


# ---------------------------------------------------------------- page chrome

def head(title, description, extra_class=""):
    return f"""<!doctype html>
<html lang="en" class="no-js page-manual{extra_class}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#0b0d0f">
  <meta name="robots" content="noindex, nofollow, noarchive">
  <meta name="description" content="{esc(description)}">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <title>{esc(title)}</title>
  <link rel="icon" type="image/png" href="/assets/rocko-mascot.png">
  <link rel="preload" href="/assets/fonts/barlow-condensed-bold.woff2" as="font" type="font/woff2" crossorigin>
  <link rel="stylesheet" href="/style.css">
  <link rel="stylesheet" href="/manual/manual.css">
  <script src="/site.js" defer></script>
  <script src="/manual/search-index.js" defer></script>
  <script src="/manual/manual.js" defer></script>
</head>
<!-- Generated by tools/manual/build_manual.py from manual/book/*.md. Edit the book, not this file. -->
<body id="top">
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header">
    <div class="header-inner">
      <a class="brand" href="/" aria-label="Agent Rocko home">
        <img class="brand-mark" src="/assets/rocko-mascot.png" width="56" height="56" alt="" decoding="async">
        <span class="brand-name"><span>Agent</span><strong>ROCKO</strong></span>
      </a>
      <nav class="desktop-nav" aria-label="Main navigation">
        <a class="nav-home" href="/"><span aria-hidden="true">&larr;</span>Agent Rocko</a>
        <a href="/manual/" aria-current="true">Manual</a>
        <a href="/manual/start-here/">Start here</a>
        <a href="/manual/#chapters">Chapters</a>
        <a class="nav-projects" href="/projects/">Projects</a>
      </nav>
      <div class="header-controls">
        <button class="motion-toggle" id="motion-toggle" type="button" aria-pressed="false" aria-label="Pause decorative motion"><span class="motion-symbol" aria-hidden="true"></span><span id="motion-label">Motion on</span></button>
        <span class="private-label"><span aria-hidden="true"></span>Private preview</span>
        <button class="menu-toggle" id="menu-toggle" type="button" aria-expanded="false" aria-controls="mobile-nav" aria-label="Open navigation"><span></span><span></span></button>
      </div>
    </div>
    <div class="scroll-track" aria-hidden="true"><div id="scroll-progress"></div></div>
  </header>
  <nav class="mobile-nav" id="mobile-nav" aria-label="Mobile navigation" hidden><a href="/">Agent Rocko <span>&larr;</span></a><a href="/manual/">Manual <span>&rarr;</span></a><a href="/manual/start-here/">Start here <span>&rarr;</span></a><a href="/manual/#chapters">Chapters <span>&rarr;</span></a><a href="/projects/">Projects <span>&rarr;</span></a></nav>
"""


FOOT = """  <footer class="site-footer">
    <div class="footer-teaser reveal">
      <div><span class="teaser-label">About Agent Rocko</span><p>Agent Rocko brings agents, model connections, and creative tools into a Windows desktop workspace that is still in development.</p></div>
      <a class="action-link" href="/"><span>Visit Agent Rocko</span><span class="action-arrow is-across" aria-hidden="true"><i>&rarr;</i><i>&rarr;</i></span></a>
    </div>
    <div class="footer-wordmark reveal" aria-hidden="true"><span class="wm-word"><span>R</span><span>O</span><span>C</span><span>K</span><span>O</span></span><img src="/assets/rocko-mascot.png" width="1254" height="1254" alt="" loading="lazy" decoding="async"></div>
    <div class="footer-bottom"><span>Agent Rocko / Manual / development build, __ASOF__</span><a href="/manual/">All chapters <span aria-hidden="true">&rarr;</span></a><a href="#top">Back to top <span aria-hidden="true">&uarr;</span></a></div>
  </footer>
</body>
</html>
""".replace("__ASOF__", AS_OF)


def order():
    return [stem for _, group in GROUPS for stem in group]


def group_of(stem):
    return next(name for name, group in GROUPS if stem in group)


def label(ch):
    return (ch["number"] + " " if ch["number"] else "") + ch["title"]


def side_nav(chapters, current):
    out = []
    for name, group in GROUPS:
        out.append(f'<h2 class="side-group">{name}</h2><ul>')
        for stem in group:
            ch = chapters[stem]
            cur = ' aria-current="page"' if stem == current else ""
            num = f'<i>{ch["number"]}</i>' if ch["number"] else '<i>&middot;</i>'
            out.append(f'<li><a href="{BASE}{stem}/"{cur}>{num}<span>{esc(ch["title"])}</span></a></li>')
        out.append("</ul>")
    return "".join(out)


def chapter_page(chapters, stem):
    ch = chapters[stem]
    seq = order()
    i = seq.index(stem)
    prev_ch = chapters[seq[i - 1]] if i else None
    next_ch = chapters[seq[i + 1]] if i + 1 < len(seq) else None
    body = [ch["pre"]]
    rail = []
    for s in ch["sections"]:
        if s["kind"] == "page":
            opened = f'<p class="reach"><span class="reach-label">Where to find it</span> {s["opened"]}</p>' if s["opened"] else ""
            body.append(
                f'<section class="m-page"><h2 id="{s["id"]}">{esc(s["title"])}</h2>{plain_block(s["plain"])}{opened}'
                f'<details class="m-detail"><summary><span>Details and controls</span></summary><div class="m-detail-body">{s["detail"]}'
                f'<details class="m-tech"><summary>Technical notes</summary><div class="m-tech-body">{s["tech"]}</div></details></div></details></section>'
            )
            rail.append((s["id"], s["title"]))
        elif s["kind"] == "plain":
            body.append(f'<section class="m-section"><h2 id="{s["id"]}">{esc(s["title"])}</h2>{s["html"]}</section>')
            rail.append((s["id"], s["title"]))
        else:
            body.append(
                f'<details class="m-tech m-tech-section"><summary><h2 id="{s["id"]}">{esc(TECH_H2[s["title"]])}</h2></summary><div class="m-tech-body">{s["html"]}</div></details>'
            )
    rail_html = "".join(f'<li><a href="#{a}">{esc(t)}</a></li>' for a, t in rail)
    pn = ""
    if prev_ch:
        pn += f'<a class="pn-prev" href="{BASE}{prev_ch["stem"]}/"><span>Previous</span><strong>{esc(prev_ch["title"])}</strong></a>'
    if next_ch:
        pn += f'<a class="pn-next" href="{BASE}{next_ch["stem"]}/"><span>Next</span><strong>{esc(next_ch["title"])}</strong></a>'
    eyebrow = f'Chapter {ch["number"]}' if ch["number"] else "Start here"
    page = head(f'{ch["title"]} — Agent Rocko Manual', DESC[stem]) + f"""  <main id="main" class="m-main">
    <div class="m-bar">
      <div class="m-bar-inner">
        <nav class="crumbs" aria-label="Breadcrumb"><a href="/manual/">Manual</a><span aria-hidden="true">/</span><span aria-current="page">{esc(label(ch))}</span></nav>
        <div class="m-modes" role="group" aria-label="Reading mode"><button class="m-mode" type="button" data-mode="quick" aria-pressed="true">Quick read</button><button class="m-mode" type="button" data-mode="full" aria-pressed="false">Full detail</button></div>
        <form class="m-search" role="search" action="/manual/"><label class="visually-hidden" for="m-q">Search the manual</label><input id="m-q" type="search" placeholder="Search the manual" autocomplete="off" spellcheck="false"></form>
      </div>
      <p class="visually-hidden" id="m-status" role="status" aria-live="polite"></p>
      <div class="m-results" id="m-results" hidden></div>
    </div>
    <div class="m-layout">
      <aside class="m-side" aria-label="Chapters"><nav aria-label="Manual chapters">{side_nav(chapters, stem)}</nav></aside>
      <div class="m-article-col">
        <details class="m-chapters"><summary>Chapters</summary><nav aria-label="Manual chapters (menu)">{side_nav(chapters, stem)}</nav></details>
        <article class="m-article">
          <header class="m-head"><p class="m-eyebrow">{esc(eyebrow)} <span aria-hidden="true">/</span> {esc(group_of(stem))}</p><h1>{esc(ch["title"])}</h1></header>
          {"".join(body)}
          <nav class="m-pn" aria-label="Previous and next chapter">{pn}</nav>
        </article>
      </div>
      <aside class="m-rail" aria-label="On this page"><p class="rail-title">On this page</p><ol>{rail_html}</ol></aside>
    </div>
  </main>
""" + FOOT
    return page


def parse_table_rows(md_text, heading):
    m = re.search(rf"(?ms)^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", md_text)
    rows = []
    for line in m.group(1).split("\n"):
        if line.startswith("|") and not re.match(r"^\|\s*-", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append(cells)
    return rows[1:]  # drop header


def landing_page(chapters):
    start = (BOOK / "start-here.md").read_text(encoding="utf-8")
    steps_md = re.search(r"(?ms)^## Your first ten minutes\s*\n(.*?)(?=^## )", start).group(1).strip()
    steps = finish_html(conv(steps_md), "landing", "landing", set())
    rows = parse_table_rows(start, "I want to...")
    wants = []
    for task, where in rows:
        if task not in GO:
            raise SystemExit(f"start-here row without a target: {task!r}")
        target = GO[task]
        stem, frag = target.split("#")
        if stem not in chapters or frag not in chapters[stem]["ids"]:
            raise SystemExit(f"bad target {target} for {task!r}")
        wants.append(f'<li><a href="{BASE}{stem}/#{frag}"><span class="w-task">{esc(task)}</span><span class="w-where">{esc(where)}</span><span class="w-go" aria-hidden="true">&rarr;</span></a></li>')
    if len(rows) != len(GO):
        raise SystemExit("GO has entries that start-here no longer lists")
    pages = sum(c["pages"] for c in chapters.values())
    groups = []
    for name, group in GROUPS:
        items = []
        for stem in group:
            ch = chapters[stem]
            num = ch["number"] or "Start"
            items.append(f'<li><a href="{BASE}{stem}/"><span class="m-no">{num}</span><span class="m-name">{esc(ch["title"])}</span><span class="m-desc">{esc(DESC[stem])}</span><span class="m-go" aria-hidden="true">&rarr;</span></a></li>')
        groups.append(f'<div class="m-group"><h3 class="block-title">{name}</h3><ol class="m-index">{"".join(items)}</ol></div>')
    page = head("Manual — Agent Rocko", "A plain guide to every page of Agent Rocko, with deeper notes when you want them.", " page-manual-home") + f"""  <main id="main">
    <section class="hero hero-projects hero-manual" aria-labelledby="hero-title">
      <div class="hero-stage" id="hero-stage">
        <div class="hero-copy">
          <p class="eyebrow">Agent Rocko / User manual</p>
          <h1 id="hero-title"><span><span class="line-inner">THE MANUAL.</span></span><span class="outline-type"><span class="line-inner">FIND YOUR WAY.</span></span></h1>
          <p class="hero-description">A plain guide to every page of Agent Rocko. Read the short version to find your way around, or open the full detail for each page when you need it.</p>
          <a class="action-link" href="/manual/start-here/"><span>Start here</span><span class="action-arrow" aria-hidden="true"><i>&searr;</i><i>&searr;</i></span></a>
        </div>
        <figure class="hero-stats">
          <dl class="stat-grid">
            <div><dt>Pages described</dt><dd data-count="{pages}">{pages}</dd></div>
            <div><dt>Sections</dt><dd data-count="11">11</dd></div>
            <div><dt>Chapters</dt><dd data-count="{len(chapters)}">{len(chapters)}</dd></div>
            <div><dt>Ways to read</dt><dd data-count="2">2</dd></div>
          </dl>
          <figcaption><span class="fig-title">Fig. 4 &mdash; The manual by the numbers</span><span>Source-based edition, {AS_OF}.</span></figcaption>
        </figure>
      </div>
      <div class="hero-foot">
        <span class="status-now"><i aria-hidden="true"></i>App under construction</span>
        <span class="hero-foot-note">Labels can change</span>
        <a href="#find">Scroll to explore <span aria-hidden="true">&darr;</span></a>
      </div>
    </section>
    <section class="panel m-land m-land-paper" id="find" aria-labelledby="find-title">
      <div class="section-index"><span><b>01</b>Find your way</span><span>Search, or pick a task</span></div>
      <div class="panel-body m-land-body">
        <div class="split m-land-head">
          <h2 class="display-heading" id="find-title">NEW HERE? <span>START SMALL.</span></h2>
          <div class="m-land-search">
            <p class="lead">Search every page, or pick what you want to do.</p>
            <div class="m-bar m-bar-land"><form class="m-search" role="search" action="/manual/"><label class="visually-hidden" for="m-q">Search the manual</label><input id="m-q" type="search" placeholder="Search the manual" autocomplete="off" spellcheck="false"></form>
            <p class="visually-hidden" id="m-status" role="status" aria-live="polite"></p>
            <div class="m-results" id="m-results" hidden></div></div>
          </div>
        </div>
        <div class="split m-land-cols">
          <div>
            <h3 class="block-title">Your first ten minutes</h3>
            <div class="m-steps">{steps}</div>
            <a class="text-link" href="/manual/start-here/">Read the full start page &rarr;</a>
          </div>
          <div>
            <h3 class="block-title">I want to&hellip;</h3>
            <ul class="m-wants">{"".join(wants)}</ul>
          </div>
        </div>
      </div>
    </section>
    <section class="panel m-land m-land-ink" id="chapters" aria-labelledby="chapters-title">
      <div class="section-index"><span><b>02</b>Chapters</span><span>Five groups</span></div>
      <div class="panel-body m-land-body">
        <h2 class="display-heading" id="chapters-title">EVERY PAGE. <span>EVERY CHAPTER.</span></h2>
        <div class="m-groups">{"".join(groups)}</div>
      </div>
    </section>
    <section class="panel m-land m-land-blue" id="about" aria-labelledby="about-title">
      <div class="section-index"><span><b>03</b>About this edition</span><span>What it is, and is not</span></div>
      <div class="panel-body m-land-body split">
        <h2 class="display-heading" id="about-title">TWO WAYS <span>TO READ.</span></h2>
        <div class="m-about">
          <p class="lead">Quick read shows the short note on each page. Full detail opens every control and state.</p>
          <p class="body-copy">Every page starts with a short <strong>In plain words</strong> note: what it is for, what to use it for, and where to go next. Below it, <strong>Details and controls</strong> list what you see and what each control does. <strong>Technical notes</strong> hold the code names and source references; you can ignore them. The switch at the top of each chapter opens or closes all of them at once.</p>
          <p class="body-copy">This edition describes the development build of Agent Rocko as of {AS_OF}. It was written by reading the app&rsquo;s source, not by running it, and it has no screenshots. The app is under construction and changes quickly, so a label or a button may already differ from what you see. The older packaged Tester copy differs in places; <a class="text-link" href="/manual/15-development-changes/">Development changes</a> lists how.</p>
        </div>
      </div>
    </section>
  </main>
""" + FOOT
    return page


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def validate(chapters, pages_html):
    problems = []
    ids = {stem: ch["ids"] for stem, ch in chapters.items()}
    for where, h in pages_html.items():
        if re.search(r'\sstyle="', h) or "<script>" in h or re.search(r"\son\w+=", h):
            problems.append(f"{where}: inline style/script/handler")
        for tag in set(re.findall(r"</?([a-zA-Z][a-zA-Z0-9]*)", h)):
            if tag.lower() not in ALLOWED_TAGS:
                problems.append(f"{where}: unexpected tag <{tag}>")
        for href in re.findall(r'<a [^>]*?href="(/manual/[^"]*)"', h):
            m = re.fullmatch(r"/manual/(?:([\w-]+)/)?(?:#([\w-]+))?", href)
            if not m:
                problems.append(f"{where}: odd link {href}")
                continue
            stem, frag = m.groups()
            if stem and stem not in chapters:
                problems.append(f"{where}: link to missing chapter {href}")
            elif stem and frag and frag not in ids[stem] and not re.search(rf'id="{re.escape(frag)}"', pages_html[stem]):
                problems.append(f"{where}: missing anchor {href}")
        for frag in re.findall(r'href="#([\w-]+)"', h):
            if frag not in ("top", "main") and not re.search(rf'id="{re.escape(frag)}"', h):
                problems.append(f"{where}: missing in-page anchor #{frag}")
    return problems


ALLOWED_TAGS = set("""html head meta title link script body a header nav button span strong main div form label input p aside details summary article section h1 h2 h3 h4 h5 h6 ol ul li i b em code pre table thead tbody tr th td dl dt dd figure figcaption br hr blockquote img svg g line circle polygon noscript footer""".split())


def main():
    chapters = load_chapters()
    pages_html = {stem: chapter_page(chapters, stem) for stem in order()}
    land = landing_page(chapters)
    problems = validate(chapters, {**pages_html, "index": land})
    if problems:
        print("\n".join(problems[:60]))
        print(f"{len(problems)} problem(s); nothing written")
        return 1
    for stem, h in pages_html.items():
        write(OUT / stem / "index.html", h)
    write(OUT / "index.html", land)
    index = [dict(e, c=chapters[stem]["title"]) for stem in order() for e in chapters[stem]["index"]]
    write(OUT / "search-index.js", "window.MANUAL_INDEX = " + json.dumps(index, ensure_ascii=True, separators=(",", ":")) + ";\n")
    print(f"wrote {len(pages_html)} chapter pages, the landing page and {len(index)} search entries; {sum(c['pages'] for c in chapters.values())} page briefs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
