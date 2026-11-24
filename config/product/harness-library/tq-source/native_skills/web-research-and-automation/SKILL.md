---
name: web-research-and-automation
description: Use for public web research, search, browsing, and bounded site automation. Choose direct HTTP, one rendered page, or a reused interactive session. Applies to browser-agent and web-automation-builder, and to explicit web research, search, browse, or automation intent.
tools: [web_search, web_news_research, web_fetch, browser_browse, browser_screenshot, browser_session_open, browser_session_close, browser_snapshot, browser_act, browser_extract, browser_observe, canvas_open_artifact]
---

# Web research and automation

Pick the cheapest public-web surface that can produce citable evidence. Policy, credentials, and live page state still win.

If the user explicitly asks to click, fill, select, or manipulate a rendered
page, start with one `browser_snapshot(url=...)`; do not browse the same URL
first.

## Choose one surface

- **Direct HTTP** — `web_search` with `strategy=http`, or `web_fetch`, when the page is public HTML and does not need JavaScript.
- **One rendered page** — `web_search` with `strategy=browser`, or `browser_browse`, when the engine is browser-only, HTTP returns a challenge or empty/loading page, or a screenshot is required.
- **Interactive session** — `browser_session_open`, then snapshot/act on that same session for multi-step work.
- Ordinary or unshared interactive sessions are turn-scoped. Close them when finished; TQ reaps them at turn end.
- Successful `browser_snapshot(url=..., share_with_canvas=true)` handoffs are explicit exceptions: keep them open across turns until one of these happens: Canvas End, Canvas replacement, chat/profile reset, explicit `browser_session_close`, or backend expiry.

`strategy=auto` may launch Camoufox. Run **one** browser-backed search or browse at a time. Do not overlap Camoufox calls.

When current active sessions are needed, call `browser_session_list` and use that result as truth instead of conversation memory.
Do not invent reasons for missing sessions; only use causes stated by tool results/events (for example, explicit close, expiry, or end of turn).

For current, recent, or latest news with no narrower time window, call `web_news_research` once with `freshness="year"`. Its opened article and `canvas_path` are the final evidence; do not repair an old all-time result with a second browse.

`strategy=browser` renders the selected engine; it does not make an HTTP-capable engine a browser-only provider. When the request specifically says **a browser-only search engine**, select one registered provider whose transport is browser-only and make exactly one provider attempt. When the request says **once**, one typed empty/challenge result is final evidence: report it and display its screenshot when requested. Do not try a second provider unless the user explicitly requested fallback or a multi-provider comparison.

## Work the page

- Follow only URLs the user supplied or that a search/snapshot already returned.
- Consent, login, captcha, or bot-challenge pages are structured failures. Report them. Do not evade, hammer retries, or solve challenges.
- For a challenge-diagnosis assignment, use the returned `page_evidence` and one screenshot as the evidence, then finish. `browser_browse` already returns that screenshot in `screenshot_path`; do not call `browser_screenshot` afterward. If pixels must be interpreted, call `describe_image` once on the returned path. Do not search TQ source to rediscover how the classifier works.
- After navigating to a public article, use `web_fetch` once on the exact observed final URL for prose, author/date, or summarization. Use `browser_extract` only for genuinely structured/live DOM data with an explicit schema; do not repeat an equivalent extraction after a null or incomplete result.
- A successful final `browser_act(canvas_view=true)` already publishes that page state to Canvas. Do not call `browser_screenshot` for the same state unless a full-page capture was explicitly requested.
- Login, upload, download, form submit, and any other consequential action need explicit user authority. Preview `browser_upload` files before confirm.
- After each action, read the new URL, title, and visible state. A click is not proof.
- `browser_snapshot` auto-opens a session; do not precede it with `browser_session_open`. When `browser_browse` already returned exact link text, use deterministic `browser_click` on that text rather than instruction-only `browser_act`.
- For `browser_act(action="click")`, use the actionable `link` or `button` ref itself, never an adjacent heading or text ref with the same label.
- When the user asks to watch or leave a live interactive page in Canvas, call `browser_snapshot(url=...)` with `share_with_canvas=true` and treat the handoff as ready only when that result is successful and includes a valid `session_id` plus `shared_with_canvas=true`. If that result is not ready, close the session normally and report the failure; otherwise keep it open for Canvas watch.

## Return

`url`, `title`, short excerpt/citation, and an honest failure state (`challenge`, `empty`, timeout, blocked). Add a screenshot/`canvas_path` only when the pixels matter.

## Orchestrator delegation

Do not attach the browser toolkit to every profile.

- Keep HTTP search/fetch on the current owner when that is enough.
- Delegate live browse/session capture to `browser-agent` as advisory evidence (no `owned_paths`).
- Delegate reusable automation authorship to `web-automation-builder`.
- Stay the integration owner: one browser worker at a time, then synthesize citations and failures.
