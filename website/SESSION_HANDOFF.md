# Agent Rocko website — complete session handoff

Rewritten: 2026-10-05 (end of the first Claude Code website session), replacing the
Codex-era handoff and its appended notes with one current document.
Working directory for website sessions: E:/AgentRocko/website.

Read this whole file before doing anything. It is the single source of truth for what
exists, why, how to change it safely, and what is waiting on the user. Details describe a
verified checkpoint; recheck live state before any deployment.

---------------------------------------------------------------------------------------

## 0. Resume in five minutes

1. Read this file completely (AGENTS.md is loaded automatically and points here).
2. Read-only access check (expect `active`):
   ```powershell
   ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes aivrar@160.153.177.57 'systemctl is-active caddy'
   ```
3. Confirm nothing drifted: compare live hashes with section 1 (command in section 13).
4. Ask what the user wants next, or continue the request they give. Do NOT start any
   parked idea (section 17) on your own. Do NOT deploy just to "refresh".
5. For website edits: start the preview, edit, screenshot, run the test suite, inspect
   screenshots, then publish. On 2026-10-26 the user said "you MUST ALWAYS publish";
   this standing preference applies to website changes unless they say otherwise. Do not
   deploy solely to resume a session or refresh this handoff.

No task is running. Nothing is half-finished. The last request (this handoff) is done.

---------------------------------------------------------------------------------------

## 1. Current live state at a glance (verified 2026-10-26)

- https://agentrocko.com — password-protected (HTTP Basic, realm "Agent Rocko Preview"),
  noindex. Two pages:
  - `/` main Agent Rocko site: hero, 01 The idea, 02 Inside Rocko, 03 How it runs,
    04 Build notes, 05 Download (placeholder), footer with "More from the workshop".
  - `/projects/` showcase of the user's public GitHub repos (generated page).
- www.agentrocko.com → 301 → https://agentrocko.com/. Anonymous requests get 401,
  including /projects/ and every asset.
- Caddy v2.11.3 active. Shared /etc/caddy/Caddyfile SHA-256
  691454bd105816d9f26dd0ff9faa59a5b46828953b08a5fbeabbcf11cc6089e7 (unchanged by
  every website deploy). Fliporium (fliporium.com) returns 200.
- Live file hashes (first 12 hex) — all equal to local site/:
  | File | SHA-256 prefix |
  | --- | --- |
  | index.html | a76649f47adc |
  | style.css | 684cc6af0f43 |
  | site.js | 00281683abe8 |
  | projects/index.html | c0078d92cdcd |
  | assets/rocko-mascot.png | 240c8bf376c8 (approved concept 15, unchanged) |
- Preview login: unchanged since the Codex era (never rotated). Credentials live only in
  the ignored website/.env. Deploy prints LOGIN_VERIFIED=200 when the .env login works.
- Latest test result: ALL PASS locally and live — 5 main-page viewports, 2 projects-page
  viewports, reduced motion, no-JS, zero external requests, zero console errors.

---------------------------------------------------------------------------------------

## 2. The user and how they like to work

- Owner of Agent Rocko and of github.com/aivrar (30 public repos, portable Windows AI
  tools). Rocko is their real shaggy gray/cream dog. GitHub bio: "I love AI, I love coding
  and even better I love coding with AI. I will work for VRAM."
- They asked Claude to "take over as the front end designer". They give direction and
  review live; they reply warmly when happy ("this all looks so lovely").
- Standing instruction as of 2026-10-26: "you MUST ALWAYS publish" website edits.
  Complete local checks and publish unless the user says otherwise. This supersedes
  earlier website-session language requiring a separate publication request.
- Strong dislike of recognisable "AI slop" design (generic gradients, glows,
  glassmorphism, rounded feature cards, icon grids, pill badges, typing effects,
  marquees, custom cursors, stock robots/brains, fake screenshots or stats).
- Wants it "dynamic, animated and exciting without going overboard / cheesy".
- Wants honesty: no promised dates, sizes, requirements or features without evidence.
- GitHub: they shared https://github.com/aivrar as an FYI and said explicitly
  **do not log in**. Use only anonymous public reads; never authenticate, push or create
  repositories without an explicit request.
- They park ideas to "think on later" (section 17). Do not implement those unprompted.

---------------------------------------------------------------------------------------

## 3. Non-negotiable boundaries

- Website = static HTML/CSS/vanilla JS on the existing GoDaddy VPS. No CMS, database,
  framework, CDN, analytics, third-party scripts or remote fonts.
- The Agent Rocko desktop app (E:/AgentRocko) is NOT going online. Never expose or deploy
  it, start its services, rebuild executables, change its icons, or touch its source for
  website work. Reading its docs for accurate copy is fine.
- Keep password protection and noindex unless the user explicitly changes that.
- Approved mascot: concept 15 (illustrated fluffy cyborg Rocko, no headset/earpiece).
  Public copy site/assets/rocko-mascot.png must stay byte-identical (SHA-256 240c8bf3…).
  CSS sizing/overlays are fine; never edit, crop or regenerate the file.
- Only site/ is published. AGENTS.md, this file, README.md, .env, branding/, design/,
  tests/, tools/, deploy/ and rockoReal.png (the real dog photo) are private.
- Never print, copy or commit passwords or private-key contents. Never read E:/fliporium/.vps.
- Shared VPS: preserve Fliporium and every other site/service and the shared Caddyfile.
- The parent E:/AgentRocko worktree is heavily dirty and website/ is untracked. No git
  commits, resets, cleanups or whole-repo staging. Nothing has been committed.
- Preserve the user's rejected-branding folders exactly as they arranged them.

---------------------------------------------------------------------------------------

## 4. Server access (tested, secret-safe)

- GoDaddy VPS, IPv4 160.153.177.57, SSH user `aivrar`, port 22.
- Native OpenSSH: C:/WINDOWS/System32/OpenSSH/ssh.exe (also what `ssh` resolves to).
- Accepted key: C:/Users/chris/.ssh/id_rsa (never read or copy it). Known hosts:
  C:/Users/chris/.ssh/known_hosts. Batch-mode key auth works; `sudo -n` works.
- Checks:
  ```powershell
  ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes aivrar@160.153.177.57 'systemctl is-active caddy'
  ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes aivrar@160.153.177.57 'sudo -n true && echo SUDO_OK'
  ```
- Never disable host-key checking. If access fails, distinguish executable resolution,
  network/permission policy, connectivity, auth, host key and sudo before concluding
  anything (a Codex session once failed only because its sandbox lost network access).
- Multi-line remote commands: PowerShell mangles nested quotes. Use the Bash tool with
  the native ssh and a quoted heredoc:
  ```bash
  /c/WINDOWS/System32/OpenSSH/ssh.exe -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes aivrar@160.153.177.57 'bash -s' <<'EOF'
  systemctl is-active caddy
  sha256sum /etc/caddy/Caddyfile
  EOF
  ```
- Backup directories are root-only: use `sudo -n ls` to list them.

---------------------------------------------------------------------------------------

## 5. Hosting layout, DNS and neighbours

| Purpose | Path |
| --- | --- |
| Shared Caddy main config | /etc/caddy/Caddyfile (contains `import /etc/caddy/sites/agentrocko.caddy` at line ~153) |
| Agent Rocko fragment | /etc/caddy/sites/agentrocko.caddy (root:caddy 640; bcrypt hash only) |
| Public root | /var/www/agentrocko (dirs 755, files 644; includes projects/) |
| Backups | /var/backups/agentrocko-XXXXXXXX (each = state BEFORE that deploy) |
| Staging | /tmp/agentrocko-site.XXXXXXXX |
| Caddy admin (installer only) | http://127.0.0.1:2019/config/ |

DNS (user-managed at GoDaddy, done; do not redo): A agentrocko.com → 160.153.177.57;
CNAME www → agentrocko.com; nameservers ns13/ns14.domaincontrol.com. Leave mail/TXT/DMARC.

Neighbours: fliporium.com (+www) served by the same Caddy. Historically also
feelworldonline.com / worldofnewscraft.com (old Nginx config, Nginx stopped), old
backends and headscale — not re-audited; do not touch. E:/fliporium/deploy/Caddyfile
contains `import /etc/caddy/sites/*.caddy` so a Fliporium full deploy keeps Agent Rocko.
Never overwrite the shared Caddyfile with a single-site config; never run a Fliporium
deploy for website work. The `Unnecessary header_up X-Forwarded-For` warnings printed
during validation come from another site's config — pre-existing, not ours.

---------------------------------------------------------------------------------------

## 6. Local file map

```
E:/AgentRocko/website/
  AGENTS.md                      auto-loaded entry point -> this file
  SESSION_HANDOFF.md             this file
  README.md                      operating notes (deploy, projects generator)
  .env                           PREVIEW_USERNAME / PREVIEW_PASSWORD (git-ignored, never print)
  rockoReal.png                  real dog photo (private; never publish without asking)
  site/                          THE ONLY PUBLISHED FOLDER
    index.html                   main page (hand-written)
    projects/index.html          GENERATED by tools/projects/build_projects.py — do not hand-edit
    manual/                      the user manual (section 26): index.html, <chapter>/index.html and
                                 search-index.js are GENERATED by tools/manual/build_manual.py;
                                 manual.css and manual.js are hand-written
    style.css                    one stylesheet for both pages (~740 lines)
    site.js                      one script for both pages (~200 lines)
    assets/rocko-mascot.png      approved concept 15 (1254x1254 RGBA, 1,739,881 bytes)
    assets/signal-engine.png     old unused sculpture (kept, behind auth)
    assets/mark.svg              old unused mark (kept)
    assets/fonts/                Barlow Condensed Bold, IBM Plex Sans 400/600, Plex Mono 400 + OFL texts
  tools/projects/                PRIVATE generator for /projects/
    build_projects.py            anonymous GitHub API read -> renders the page
    projects.json                curation: featured, categories, titles, exclude, extras
    projects.template.html       page markup with {{TOKENS}}
  tests/
    preview_server.py            loopback server with production-like CSP/headers
    check_preview.py             full rendering/interaction/security suite (both pages)
    capture_views.py             design-review screenshots at many sizes (added 2026-10-05)
  deploy/
    deploy.ps1                   uploader + remote installer caller (BOM-safe, verifies login)
    install.sh                   server-side install/backup/validate/reload/rollback
    AgentRocko.caddy.template    Caddy fragment with placeholders only
  design/ART-DIRECTION.md        art direction + layout notes + asset provenance
  design/source-fonts/           licences + unused original Barlow TTF
  branding/
    REJECTED-rocko-concepts-2026-10-04/       first ten concepts (user moved/rejected)
    rocko-cyborg-round-2-2026-10-04/          15-cobalt-cyborg-bold-mark.png = SELECTED MASTER,
                                              prompts.json, README, preview.html, REJECTED/11-14
```
Note: plex-sans-regular.woff2 and plex-sans-semibold.woff2 are byte-identical files, so
600-weight text is likely synthesised bold. Harmless; only change if the user asks for
typography refinement (would need a real semibold WOFF2 + licence check).

---------------------------------------------------------------------------------------

## 7. The main page (/) — structure and content

Order and colours (each section is a full-screen "panel"):

| # | id | Background | Heading | Content |
| --- | --- | --- | --- | --- |
| hero | — | ink | YOUR MACHINE. / YOUR MISSION. (outline) | description, "Step inside Rocko" CTA, Rocko "Fig. 1" with 3 callouts, hero foot (App in development / Desktop software. Not a hosted app. / Scroll) |
| 01 | the-idea | paper | NOT ANOTHER TAB. / A PLACE TO GET INTO IT. (cobalt) | 3 moment links (Think/Build/Create open the matching tab), body copy, principles A/B/C |
| 02 | inside-rocko | cobalt | ONE WORKSPACE. MORE RANGE. | explorer: vertical tabs THINK/BUILD/CREATE (horizontal <=800px), illustrative 3-step workflows, "Interactive concept / No app connection / no data sent" |
| 03 | how-it-runs | paper | WINDOWS OUTSIDE. / LINUX INSIDE. | lead + body about WSL 2; Fig. 2 nested cutaway (PC → Rocko folder → AgentRocko.exe → 127.0.0.1 → private Linux/WSL 2 → services); 6 facts tagged "In current builds" / "Planned for release" |
| 04 | development | ink | GOOD THINGS TAKE BUILDING. | lead, NOW/NEXT/LATER ledger (LATER links to #download), "No public download or release date is being promised here." |
| 05 | download | cobalt | GET ROCKO. / WHEN IT'S READY. (outline) | release slots (Windows AgentRockoSetup.exe with empty Version/Size/SHA-256; Source code "Future home: github.com/aivrar"; Linux "Planned"), 5 install steps, "Expected requirements" (to be confirmed), copyable `Get-FileHash .\AgentRockoSetup.exe -Algorithm SHA256`, FAQ (<details>) |
| footer | — | ink | teaser "More from the workshop" → /projects/; ROCKO wordmark + mascot; bottom line | |

Header (sticky, 72px; 62px <=800px): logo + AGENT/ROCKO, nav "01 The idea … 05 Download",
divider, "Projects" (→ /projects/), motion switch, "Private preview" label (hidden
<=1180px). Nav numbers hide <=1320px; the menu button replaces the nav <=1080px.
Progress bar runs along the header's bottom rule. Current section gets aria-current +
cobalt underline.

Hero "Fig. 1" callouts (inline SVG in the image's 1254 coordinate space + HTML markers):
1 Cobalt optic (marker 23.13%/7.34%, target eye 482,392), 2 Titanium plating
(5.58%/65.87%, target 318,758), 3 Original fluff, inspired by the real Rocko
(92.82%/89.31%, target 902,958). Hovering a marker or its caption entry highlights both.

Honesty rules baked into copy (keep them):
- Inside Rocko workflows are labelled illustrative, not live controls.
- "In current builds" facts come from E:/AgentRocko/README.md (own WSL distro
  `linbox-Agent_Rocko`, loopback-only 127.0.0.1:10190 by default, Windows guardian
  `AgentRocko.exe` keeps the previous qualified generation for rollback,
  `AgentRockoRuntime.exe` + WebView2 window).
- "Planned for release" facts come from E:/AgentRocko/2026-09-27-PORTABLE-DISTRIBUTION-PLAN.md
  (AgentRockoSetup.exe in its own folder, read-only PC check, WSL only with consent,
  lean verified base + on-demand layers, movable folder via re-registration, Linux later)
  and docs/decisions/0038 (lean optional components).
- Not established: release date, sizes, licence (no LICENSE file in the repo), hosting
  (GitHub Releases vs Hugging Face undecided), code signing, final requirements,
  per-feature online behaviour (CLI auto-updates mean it is NOT offline-only).

---------------------------------------------------------------------------------------

## 8. The projects page (/projects/)

Purpose (user's words): "a new page that links back and forth from the main page … to
bring attention to all of my repos on github … same styling and motions".

Generated from anonymous public GitHub data + curation. Structure:
- Header: "← Agent Rocko", 01 Featured, 02 Catalog, 03 Rocko's roots, divider,
  "GitHub ↗" (github.com/aivrar).
- Hero (ink): THE WORKSHOP. / OPEN SOURCE. (outline); description; "See the projects";
  Fig. 3 stat ledger (Projects 28, GitHub stars 494, Forks 77, Languages 8 — count up on
  load) + language bars (Python 14, TypeScript 3, C 2, HTML 2, JavaScript 2, C# 1, Go 1,
  Rust 1, Other 2) + "Public GitHub data as of 5 Oct 2026"; foot "27 of 28 MIT-licensed".
- 01 Featured (paper): MOST STARRED. / START HERE. — lead spec sheet Portable Hermes Agent
  (231 ★, topics shown), then 2x2: vLLM Windows Build 59, Brave Origin for Windows 57,
  Multi-TurboQuant 28, LocalSoundsAPI 26.
- 02 Catalog (ink): THE FULL CATALOG. — filter chips (All 28, AI runtimes & agents 7,
  Voice, music & media AI 5, Desktop apps 8, Creative tools 3, Games & AI characters 3,
  Build & packaging 2), sort Stars/Recent/A–Z, live status line, numbered rows (CSS
  counters renumber visible rows) linking to GitHub. ImageBuddy shows "Archived".
  SERP to Prompt Writer row links its "Model files" (serp-models repo).
- 03 Rocko's roots (cobalt): WHERE ROCKO COMES FROM. — verified: Rocko's runtime host
  started from Portable Linux in a Box source (E:/AgentRocko/native/windows_host/
  AGENT-ROCKO-BUILD.md + its README is the PLIAB README); Portable TTS Server V2's own
  description says "From portable-linux-in-a-box". Links to /#how-it-runs and the repo.
- Footer: teaser "Back to the main event" → /, ROCKO wordmark, github.com/aivrar link.

Data rules: descriptions are the repos' own GitHub descriptions verbatim; display names
are README titles (curated in projects.json where the README title was unusable, e.g.
vLLM Windows Build, Multi-TurboQuant, Portable TTS/Music Server, Super Calculator for
scientific-calculator, Media Buddy, Fliporium, Rave Life). Excluded: `aivrar` (profile
README) and `serp-models`. Unknown future repos appear under "More" with a warning.

Refresh numbers (anonymous, no login), then test and deploy:
```powershell
python ./tools/projects/build_projects.py            # or --from saved-api.json
```

---------------------------------------------------------------------------------------

## 9. Design system (how the CSS works)

Tokens (:root): ink #0b0d0f, ink-raised #151a21, paper #eeede7, muted #9aa0a6,
line #262a2f, blue (cobalt) #3159ff, blue-soft #8ca4ff, orange #ff8558 (status/focus),
--header-h 72px (62px <=800), --gutter clamp(20px,4vw,72px), --max 2000px,
--pad-x = max(gutter, (100% - max)/2) so content never exceeds 2000px and ultra-wide
screens get even margins. Fonts: Barlow Condensed 700 (display), IBM Plex Sans (body),
IBM Plex Mono (11px uppercase "label voice", one shared selector list near the top).

Layout:
- `.panel` sections: min-height 100svh minus header, flex column, container-type
  inline-size (so `cqi` units refer to the panel). The LAST section of each page uses
  min-height (panel - --footer-h) so it plus the footer fill the final screen;
  --footer-h is measured by site.js. Sticky header + scroll-padding = header height, so
  nav jumps land exactly on a section with no "seam" (the user's original complaint).
- `.panel-body` grid columns minmax(0,1fr) (prevents long unbreakable lines, e.g. the
  PowerShell command, from blowing out the layout). `.split` = 1.1fr / 1fr columns with
  --split-gap; collapses <=800px.
- Display headings share one size: min(150px, (100cqi - split-gap) * .525 / 6.6), fitted so
  the widest first line "WINDOWS OUTSIDE." (6.58em) fills a split column. Mobile:
  clamp(44px, 100cqi/6.6, 104px).
- Hero h1: font-size = min((100cqi - --art - --gap) / --h1-ratio, 24svh) so the headline
  always reaches toward the right-hand figure. --h1-ratio 5.06 on the main page
  ("YOUR MACHINE." measures 5.044em), 5.42 on projects ("THE WORKSHOP." ≈ 5.45em at
  display spacing). --art = Rocko size, as large as the screen height allows (≤46cqi,
  ≤980px); on projects --art is the stats figure width.
- If any headline text changes, re-measure its em width (create a span with class
  display-heading at font-size 100px, white-space nowrap, measure width/100) and adjust
  the ratio, or lines will wrap or leave a gap.
- CSP forbids inline style attributes and <style> blocks. Use classes; for data-driven
  sizes use SVG presentation attributes (language bars are <rect width="...">) or set
  CSS custom properties from site.js via element.style.setProperty (CSSOM is allowed).

Motion system (all gated on JS + body.motion-enabled + no OS reduced-motion; base CSS is
always the finished state; .motion-off kills transitions so everything snaps):
- Intro (html.intro, removed after 2.8s): headline lines rise from masks (.line-inner),
  hero copy rises, Rocko settles, one cobalt scan band sweeps Rocko clipped to a traced
  SVG silhouette polygon (#rocko-outline, 138 points from the PNG alpha), callout leader
  lines grow from markers (transform-box: fill-box), caption/foot fade in. Projects: stat
  cells rise, language bars draw, numbers count up.
- Ambient: cheek-port glow pulse (.art-glow, screen blend), orange status squares blink,
  scroll cue bobs, Fig. 2 link carries a travelling signal dot.
- Hover: Rocko head tilt (hero -2.5deg, footer 9deg, header logo -10deg), CTA arrow
  swaps (variants: default ↘, .is-across →, .is-up ↗; arrows fill their box so the swap
  distance is the box width), underline sweeps, catalog row lift.
- Reveals (IntersectionObserver adds .will-reveal then .is-visible): fade-up default;
  display headings rise behind a retracting panel-coloured cover (--panel-bg per
  section); section rules draw across; lists cascade; Fig. 2 assembles outside-in;
  footer ROCKO letters rise in sequence then Rocko pops up over the rule.
- Inside Rocko: each time a workflow panel shows, its path fills and steps light 01→02→03.
- Scroll depth (>800px): site.js sets --exit 0→1 as a section's bottom rises to the
  header; the section dims (overlay up to .5) and its children drift via the individual
  `translate` property; incoming panels cast a soft upward shadow.
- Motion choice persists per browser session (sessionStorage "agentrocko-motion").

---------------------------------------------------------------------------------------

## 10. site.js (shared by both pages)

Every feature checks for its own elements. Features: motion preference + toggle +
persistence; intro class; pointer parallax (main hero); reveal observer; count-up for
[data-count]; footer height → --footer-h; scroll progress + depth (--exit); mobile menu
(Escape closes and refocuses, links close it); current-section nav (only `#` links);
tabs (Left/Right/Up/Down/Home/End, aria-orientation follows layout); idea "moment" links
select tabs; copy button with aria-live status; projects catalog filter/sort with
aria-pressed and a status sentence.

---------------------------------------------------------------------------------------

## 11. Deployment runbook

The user has instructed that website edits should always be published unless they say
otherwise. Do not deploy just to resume or refresh this handoff. From E:/AgentRocko/website in PowerShell:
```powershell
./deploy/deploy.ps1
```
Run it plainly. NEVER wrap it in `2>&1` (or pipe stderr) in Windows PowerShell 5.1:
Caddy's normal stderr log lines become terminating errors and cut the SSH session
mid-install (happened once; the install still completed, but output was lost).

What it does: reads .env; forces BOM-less UTF-8 console input for the run (see 15.1);
hashes the password remotely (bcrypt cost 12) via .NET Process stdin (exact password +
LF; never argv, never a PowerShell pipeline); stages under /tmp; refuses non-allowlisted
files (.html .css .js .svg .png .jpg .jpeg .webp .woff2 + the two OFL texts; no hidden
paths or reparse points); uploads site/ + install.sh + fragment; install.sh refuses if the
live Caddy config differs from disk (API drift), backs up main config + fragment + site,
installs files (no pruning), adds the exact import only if neither import exists,
validates, reloads, rolls back on failure. Finally it requests the site with the .env
login and prints LOGIN_VERIFIED=200 or throws.

After deploying, always run the live suite (section 13) and the hash/neighbour check.

Backups (each holds the state BEFORE that deploy; newest first):
| Backup | Taken | Holds |
| --- | --- | --- |
| agentrocko-kdPSEQ0s | 10-05 18:36 | site with How it runs + Download, before Projects |
| agentrocko-7xwTwnBJ | 10-05 17:48 | motion version, before How it runs/Download |
| agentrocko-JJxaDgJw | 10-05 17:23 | static redesign, before motion |
| agentrocko-Owwo6W48 | 10-05 16:49 | static redesign + correct fragment |
| agentrocko-kcKA2ywL | 10-05 16:48 | redesign + BOM-broken fragment — never restore its fragment |
| agentrocko-XboXuMay | 10-05 16:43 | Codex's final design + last good Codex-era fragment |
| agentrocko-vaMOaD3D | 10-05 01:54 | Codex pre-branding-deploy state |
| agentrocko-gcEGbgBu | 10-05 00:42 | Codex pre-branding design checkpoint |
| agentrocko-Dh89PJio / -17QemyQ1 | 10-04 | Codex early setup / password fix |
Do not delete backups. Rollback needs an explicit user request (or a failed authorized
deploy): inspect read-only first, restore Agent Rocko public files via the normal scoped
path, never blindly restore an old shared Caddyfile, never rotate the password as a side
effect. Installs don't prune, so removed files linger harmlessly (e.g. old assets).

---------------------------------------------------------------------------------------

## 12. Security and headers (Caddy fragment)

basic_auth bcrypt on every path; headers: X-Robots-Tag noindex,nofollow,noarchive;
Cache-Control no-store; X-Content-Type-Options nosniff; X-Frame-Options DENY;
Referrer-Policy no-referrer; Permissions-Policy camera=(),microphone=(),geolocation=();
HSTS max-age=86400; Server header removed; dotfiles 404. CSP:
`default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`.
Consequences: no inline styles/scripts, no fetch/XHR (the projects page is pre-rendered;
it never calls GitHub from the browser), no external images/fonts. Outbound links to
github.com are plain navigations (allowed) with rel="noreferrer". Making the site public
or adding forms/embeds/analytics needs the user's decision and a security review.

---------------------------------------------------------------------------------------

## 13. Local preview, tests and QA

Environment: Python 3.13, Playwright (Chromium) and Pillow installed; bcrypt available.

```powershell
# 1. preview (loopback only, production-like CSP); check port 18765 is free first
python ./tests/preview_server.py --port 18765          # run in background

# 2. full suite against the preview (dummy credentials are fine locally)
$env:ROCKO_PREVIEW_ORIGIN = 'http://127.0.0.1:18765'; $env:ROCKO_PREVIEW_USERNAME = 'local'; $env:ROCKO_PREVIEW_PASSWORD = 'unused-local-preview'
$env:ROCKO_PREVIEW_SCREENSHOTS = Join-Path ([IO.Path]::GetTempPath()) ('agentrocko-local-' + [guid]::NewGuid().ToString('N'))
python ./tests/check_preview.py

# 3. design screenshots (reduced motion = final state; --motion waits for the intro)
python ./tests/capture_views.py <out-dir> [--page projects/] [--motion] [--sizes 1440x900,390x844]
```
Live suite (reads .env privately; never echo it):
```powershell
$credentialFields = @{}
foreach ($credentialLine in Get-Content -LiteralPath './.env' -Encoding UTF8) { if ($credentialLine -match '^([A-Z_]+)=(.*)$') { $credentialFields[$Matches[1]] = $Matches[2] } }
$env:ROCKO_PREVIEW_USERNAME = $credentialFields['PREVIEW_USERNAME']; $env:ROCKO_PREVIEW_PASSWORD = $credentialFields['PREVIEW_PASSWORD']
$env:ROCKO_PREVIEW_ORIGIN = 'https://agentrocko.com'
$env:ROCKO_PREVIEW_SCREENSHOTS = Join-Path ([IO.Path]::GetTempPath()) ('agentrocko-live-' + [guid]::NewGuid().ToString('N'))
python ./tests/check_preview.py
```
Hash / neighbour check after deploys:
```powershell
ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes aivrar@160.153.177.57 'systemctl is-active caddy; sha256sum /etc/caddy/Caddyfile; cd /var/www/agentrocko && sha256sum index.html style.css site.js projects/index.html'
Get-FileHash ./site/index.html, ./site/style.css, ./site/site.js, ./site/projects/index.html -Algorithm SHA256
curl.exe -s -o NUL -w "anon %{http_code}`n" https://agentrocko.com/projects/; curl.exe -s -o NUL -w "www %{http_code}`n" https://www.agentrocko.com/; curl.exe -s -o NUL -w "fliporium %{http_code}`n" https://fliporium.com/
```
Stop your own preview server when done (only kill the python process you started).

check_preview.py covers: anonymous 401 (site, JS, art, font, /projects/) with Basic
challenge; viewports 1440x1000, 1920x1080, 1024x900, 390x844, 320x740; title; h1;
no horizontal overflow; mascot natural size and src; favicon; headline not overlapping
Rocko and within 120px of it (>800px); every section but the last at least one screen
tall (no seams); fonts; noindex/no-store headers; CTA scroll; tabs click + keyboard;
Download nav (when the desktop nav is visible); idea link opens BUILD; motion off then
back on (choice persists per session); mobile menu Escape/focus/link; projects page at
1440 and 390 (title, h1, catalog count = stat, GitHub hrefs, Games filter count + status,
A–Z sort, footer link to / and back); public 200s and private 404s (/.env,
/deploy/install.sh, branding path); reduced motion (disabled toggle, "Motion reduced",
reveal opacity 1, scroll-behavior auto); no-JS (all three workflow panels, toggle
hidden); zero external requests; zero console/page errors.

---------------------------------------------------------------------------------------

## 14. Toolchain notes for this machine

- Shells: PowerShell 5.1 (primary) and Git Bash. Read text with `Get-Content -Encoding UTF8`
  (default ANSI shows mojibake; do not "fix" valid UTF-8 punctuation).
- Git Bash rewrites arguments starting with "/" into Windows paths (e.g. "/projects/");
  pass relative forms or use PowerShell.
- Complex Python in a Bash heredoc sometimes fails on quoting; write the script to the
  scratchpad and run it. Prefer exact, asserted string replacements for multi-line edits.
- The Edit tool needs a fresh Read after a file changed on disk (sed/python edits).

---------------------------------------------------------------------------------------

## 15. Lessons learned / gotchas (each cost real time once)

1. **BOM in the password hash (fixed).** Windows PowerShell 5.1 creates native-process
   stdin writers from [Console]::InputEncoding; on a UTF-8 console that encoding has a
   3-byte BOM, which got hashed into the password and locked the site for ~5 minutes on
   2026-10-05 (16:43–16:48 UTC). Proven with bcrypt (hash matched BOM+password). Fix in
   deploy.ps1: BOM-less input encoding for the run, refusal if a preamble remains, and
   the LOGIN_VERIFIED check. Keep all three.
2. **No `2>&1` around deploy.ps1** (see section 11).
3. **IntersectionObserver ignores a fully clip-path-hidden target** — a clip-path reveal
   never fired. Headings use a retracting cover pseudo-element instead. Don't switch back.
4. **CSS mask-image with the mascot URL downloads the 1.7 MB PNG a second time** (CORS-
   mode fetch + no-store). The scan uses an inline SVG clipPath polygon instead.
5. **Sticky "stacking cards" were rejected**: they break anchor jumps to covered
   sections, keyboard focus visibility and find-in-page. The depth effect is drift + dim.
6. **`transform` conflicts**: reveal classes animate `transform`; depth drift uses the
   separate `translate` property; hover tilt uses `rotate`. Keep them separate.
7. **Motion-off must snap**: without killing transitions, half-run reveals were captured
   mid-way after toggling motion off.
8. **Unbreakable text widens auto grid tracks** → use minmax(0,1fr) tracks / min-width 0.
9. **Five nav links + Projects need room**: menu button below 1080px; nav numbers hidden
   below 1320px. Re-check header widths if nav items change.
10. **Screenshot artifacts**: element or full-page screenshots taller than the viewport
    show the sticky header and "Skip to content" mid-image. Not real bugs.
11. **Tests and persistence**: Playwright `to_have_class("motion-off")` matches the full
    class string, so body must only ever carry motion-enabled/motion-off; page classes go
    on <html> (e.g. `page-projects`). The motion choice persists, so tests re-enable it.
12. **Inline SVG + CSP**: presentation attributes (width, stroke, stop-color) are allowed;
    style attributes are not.
13. **Footer rows** must wrap on phones (projects footer has three items).

---------------------------------------------------------------------------------------

## 16. History

Codex era (2026-10-04 → 10-05 early, session 019fba40-ed73-7700-8a55-c8c7550089fd,
started from E:/fliporium): first conversations were about Fliporium/RustDesk and the
shared VPS. Then: built the static site ("Field Manual 001": graphite/paper/cobalt,
Barlow + Plex), Caddy fragment, scoped deploy with backups, password protection; fixed a
CRLF-in-password bug; generated a "signal engine" sculpture (now unused); ran a branding
exploration (10 styles, then 5 hybrids from 01's illustration + 04's cyborg integration +
the real photo; no headset), user chose concept 15 ("this is the winner"); integrated it
as hero/logo/favicon; wrote the original handoff.

Claude Code session (2026-10-05):
1. **Redesign (layout).** User: bad spacing between headline and Rocko; on big windows
   the split sections show seams. Fixed with max width, height-driven Rocko, width-fitted
   headline, sticky header, full-screen panels, footer-fill. Added Fig. 1 callouts,
   split CTA, numbered nav with current-section underline, 11px labels, larger headings.
   Deploy exposed the BOM bug → fixed deploy.ps1, redeployed, login restored.
2. **Motion pass.** "More dynamic … without going overboard": intro sequence, scan,
   callout draw, port glow, head tilts, heading/rule/list reveals, workflow runs, scroll
   depth, footer pop-up. Fixed: reveal never firing (clip-path), double image download
   (mask), motion-off mid-states, footer wordmark clipping.
3. **How it runs + Download.** Read the app's README, distribution plan and ADR 0038;
   added section 03 (Fig. 2 + tagged facts) and 05 (placeholder release shelf,
   instructions, requirements, checksum command, FAQ). User gave github.com/aivrar (don't
   log in). Fixed overflow from the code line and FAQ/heading layout.
4. **Projects page.** Generator + curated config, /projects/ with hero stats, featured
   spec sheets, filterable catalog, roots section; cross links both ways; shared site.js
   made page-safe; tests extended to both pages.
5. **This handoff** (plus tests/capture_views.py and AGENTS.md refresh).

---------------------------------------------------------------------------------------

## 17. Waiting on the user / parked ideas

Questions asked, not yet answered:
- Projects: keep the top-five-by-stars featured set, or hand-pick? Hide or demote any repo
  (e.g. Rave Life, a 90s drug-empire sim, is shown as-is)? Show the profile README repo?
- Mention "built on Portable Linux in a Box (MIT)" on the main page too? (Only the
  projects page says it now.)
- Before release: licence, hosting (GitHub Releases vs Hugging Face), code signing,
  confirmed requirements; then fill the Download slots (version/size/SHA-256/links).

Parked by the user "to think on later" — do not start unprompted:
- A photo of the real Rocko next to "inspired by the real Rocko" (rockoReal.png is private).
- Real app screenshots / short screen recording for Inside Rocko.
- A deeper "How Rocko works" page (local vs optional online behaviour, once verified).
- Simplified favicon / small-size mark (the full illustration blurs at 16px).
- Compressed image derivatives (the 1.7 MB PNG; user said not now).

Other optional polish (not requested): a real semibold Plex Sans file; dark-to-cream
contrast audit of small labels (no WCAG certification has been done); public-launch work
(remove auth, metadata, social preview) only when the user decides to launch.

---------------------------------------------------------------------------------------

## 18. Checkpoint verification (2026-10-05, end of session)

- [x] Live = local for index.html, style.css, site.js, projects/index.html, mascot.
- [x] Mascot byte-identical to selected master (240c8bf3…).
- [x] Anonymous 401 everywhere incl. /projects/; .env login 200; www 301; Fliporium 200.
- [x] Shared Caddyfile hash unchanged; Caddy v2.11.3 active.
- [x] Local + live suites pass (7 viewport runs, reduced motion, no-JS, no external
      requests, no errors).
- [x] .env git-ignored; no commits made; app untouched; rejected branding untouched.
- [x] Preview server stopped; port 18765 free.

---------------------------------------------------------------------------------------

## 19. Local copy update (2026-10-26; not deployed)

- User requested replacement of filler copy on the website only. `site/index.html` now
  describes Chat/Canvas, agent work and review, creative media and video with concrete
  examples, and clarifies planned installation and unreleased download details.
- Local `site/index.html` SHA-256: F78A933AF1CB2A2F6F6E5B5DE725CAD1490CD06505995441EFD35D6A3E0FA544.
  Its pre-edit SHA-256 was 5EAB0EB389E3EA51F1CB2287346E687FADD0CFAD0AD1D9B5A3373C0F8D559FFA.
- This is a LOCAL change only. The live hashes in section 1 still describe the previous
  checkpoint; local and live index.html are expected to differ until an authorized deploy.
- The staged site passed `check_preview.py`: five main-page viewports, two projects-page
  viewports, reduced motion, no-JS, zero external requests, and zero console errors.
  Desktop and mobile review captures were inspected under `manual/website-copy-review/`.
- The mascot remained byte-identical. The desktop app and server were not changed. Do not
  deploy just to refresh the handoff; publish only when the user asks.

---------------------------------------------------------------------------------------

## 20. Website copy refinement (2026-10-26; not deployed)

- User requested less cheesy, more direct copy on the website only. Revised headings,
  workflows, development and download text on the main page; revised the projects-page
  introduction, featured section and footer in its generator template.
- Local main index SHA-256: 1714E9AA361835CD8E3638DA999ACD0312B750A2FE7DEA4B0FF3A76B0918F0FB.
  Local generated projects index SHA-256: 089727A6D8A97C94AB1F41FCD93F5DA4FA491BE1520AF755E98E9699C9475317.
  These pages have not been deployed; the live hashes in section 1 describe the earlier
  checkpoint. Do not deploy without the user's request.
- The projects generator ran in the review copy using anonymous public GitHub data as of
  26 Oct 2026. It refreshed statistics and added hermes-on-amd, psychedelia-studio and
  scoop-bucket under More; curation was not changed. Featured projects are described as
  selected, not promised to remain ranked by stars.
- The staged pages passed check_preview.py at five main-page and two projects-page
  viewports, plus reduced motion and no-JS checks; no external requests or console errors.
  Desktop and mobile screenshots of both pages were inspected. The test's Build link
  selector was updated so it no longer depends on the old text.
- The desktop app and live server were not changed. The approved mascot remains unchanged.


---------------------------------------------------------------------------------------

## 21. Expanded website content (2026-10-26; not deployed)

- User requested the complete content audit be saved and worked through. See
  WEBSITE-CONTENT-AUDIT.md and WEBSITE-SCREENSHOT-NOTES.md in the website directory.
- Main page now explains the audience, connections, Chat/Canvas, coordinated work,
  creative tools, Media and video projects; distinguishes observed source behavior from
  release plans; and replaces speculative download slots with a release status and FAQ.
  Source review is dated and does not establish that every capability is release-ready.
- The projects template and curation now include readable descriptions for all 31
  projects, including Hermes on AMD and Scoop Bucket, and categories for the three newly
  observed repos. The generated page was built with the anonymous public metadata snapshot
  in manual/website-copy-review/public-repos-2026-10-26.json. README documents refreshing.
- Local SHA-256: index.html 910BB83F98046411280AF253B9B6A681FE29126A33B7512DE5F133AAE4A4B6D7;
  style.css F67323C1061EE1BF2DBCF7956A5CA2AA81E8E577F38E6DF228E524026EAC127C;
  projects/index.html C0078D92CDCD6A542BE6D32A7EAEF84508BB327912BD148B6708722E5BFB9F87.
  Local pages and CSS differ from the live section 1 checkpoint; no deployment occurred.
- Reviewed local preview passed five main-page and two projects-page viewports, including
  tab navigation, FAQ opening, curated descriptions, reduced motion, no-JS, zero external
  requests and zero console errors. Desktop and mobile captures of both pages were inspected.
- Actual app screenshots, verified release/package details, support/documentation channels,
  source location/license, and public-launch settings still depend on future evidence or
  decisions. User explicitly deferred actual app screenshots. The app and server were not
  changed; the approved mascot remains byte-identical. Publish only when asked.


---------------------------------------------------------------------------------------

## 22. Audit follow-through (2026-10-26; not deployed)

- Changed the hero headline and document title to explain the product; renamed the first
  navigation destination Overview; added four fuller example paths and troubleshooting FAQ.
  Workspace claims remain sourced from the dated manual and labeled as development examples.
- Corrected the earlier assumption that Agent Rocko source will be public. The historical
  distribution plan leaves open the possibility that code stays private; publication,
  location and license have not been announced. This supersedes prior handoff language
  that called public source a settled plan.
- WEBSITE-CONTENT-AUDIT.md now records all 45 item dispositions and identifies release-
  dependent work, including real app screenshots, verified release/package/requirements,
  actual support and documentation destinations, and source/license decisions.
- Local index SHA-256: FF12B350177A4909AC0990D533C080805C7051D02A009AF5B4B129A9066C58FE;
  local style SHA-256: 50F9B21F65DD1EAC950D77DC6C51379972F9FCA02E1C9CEEC599B0FDA0464ACF. The local projects page
  remains at section 21's hash. The live website remains unchanged; publish only when asked.
- The reviewed local preview passed five main-page and two projects-page sizes, four example
  paths, FAQ interaction, reduced motion, no-JS, zero external requests and zero errors;
  desktop and mobile captures were inspected. Mascot remains byte-identical. The desktop
  app and server were not changed.


---------------------------------------------------------------------------------------

## 23. Main hero copy (2026-10-26; not deployed)

- User asked to replace filler on the left side of the first panel, keeping Rocko and the
  callouts. Updated eyebrow, headline, description and CTA only in that panel; adjusted
  the main headline width ratio to 6 for its measured 5.97em first line. The projects
  page retains its own ratio. Mascot and callout markup and artwork were not changed.
- Local index SHA-256: 84AB364D9AF6856F517D05AB695CDB71F651BF7B5C644D5310EDA6AE8193EFD8;
  local style SHA-256: 77B7FAF7F21F694D71D620B3AAB8E1A165140F87C443021F8D8BA9783F2FDA9A. This is a local draft;
  the live site still has the earlier version and may be deployed only on request.
- Full preview checks passed at five main and two projects viewports, including no-JS,
  reduced motion, zero external requests and zero errors. Desktop and phone hero captures
  were inspected. The desktop app and server were not changed.

---------------------------------------------------------------------------------------

## 24. Published website and standing preference (2026-10-26)

- User: "you MUST ALWAYS publish". Website edits should be locally reviewed, tested and
  published unless the user says otherwise. This supersedes previous "publish only when
  asked" language; do not deploy solely to resume or update the handoff.
- Ran deploy/deploy.ps1 and received LOGIN_VERIFIED=200. Backup of the prior live site:
  /var/backups/agentrocko-2mdOrcAl. Sections 19–23 document historical local-only stages;
  their website changes are now published.
- Live and local website SHA-256: index.html
  84AB364D9AF6856F517D05AB695CDB71F651BF7B5C644D5310EDA6AE8193EFD8;
  style.css 77B7FAF7F21F694D71D620B3AAB8E1A165140F87C443021F8D8BA9783F2FDA9A;
  site.js 00281683ABE8C9C401BE26834880C24D778763EA3D288620946AD113AACC5D0B;
  projects/index.html C0078D92CDCD6A542BE6D32A7EAEF84508BB327912BD148B6708722E5BFB9F87;
  mascot 240C8BF376C8511B324EDF632C9B7B99457E5A6C1311F6D8DB406A22AD7F44F1.
- Live check_preview.py passed five main-page and two project-page sizes, reduced motion,
  no-JS, zero external requests and zero errors. Anonymous projects request returned 401;
  www redirected 301; Fliporium returned 200; Caddy was active and its shared Caddyfile
  stayed 691454bd105816d9f26dd0ff9faa59a5b46828953b08a5fbeabbcf11cc6089e7.
- The desktop application was not started, built, deployed or modified.

---------------------------------------------------------------------------------------

## 25. Inside Rocko tidy-up (2026-10-26; published)

- User liked the tabbed explorer but asked to double-check its wording and make the
  material beneath “A closer look” neater and shorter. Tightened the three tab summaries,
  retained their illustrative workflows, and replaced the repetitive long guide and four
  extra paths with five concise responsive summaries. The audit notes this choice.
- Deployed with LOGIN_VERIFIED=200; backup /var/backups/agentrocko-fqlecVhq. Live/local
  index.html SHA-256 A76649F47ADC83CF11BF5304E5ACA4BEF60D770D6A2FD14B73589E8A8A9FF340;
  style.css 684CC6AF0F43718A8F1D9B3B647142E4BB22477DE9B6F4B4A9DE73FC1852C284.
  Other published hashes remain as in section 24; that section describes its checkpoint.
- Local and live suites passed all five main and two project viewports, reduced motion,
  no-JS, zero external requests and zero errors. Desktop, tablet and phone section views
  and Build/Create tab views were inspected. Anonymous projects request returned 401,
  www 301, Fliporium 200; Caddy active and shared Caddyfile hash unchanged. Mascot was
  unchanged. The desktop app was not started or modified.

---------------------------------------------------------------------------------------

## 26. The manual at /manual/ (2026-10-30; published)

User request: post the manual, link it from the home menu and other prominent places, and
treat this as the foundation for a beautiful manual. Text lives in `manual/book/*.md`
(private, source of truth; the manual folder also holds its own audit tool and notes).

- Generator: `python ./tools/manual/build_manual.py` (needs the `markdown` package, 3.10.2
  here). Writes site/manual/index.html (landing), site/manual/<chapter>/index.html for 18
  chapters (start-here, 00-16) and site/manual/search-index.js (loaded as a script because
  the CSP forbids fetch). It refuses to write if a link, anchor, tag or inline style/handler
  is wrong. Raw HTML in the Markdown is disabled on purpose (the book contains literal
  `<time>`-style text). H2 headings keep the older Tester tab names in the Markdown so
  anchors stay valid; the generator shows current tab labels via its DISPLAY table.
- Reading model: each page brief becomes a boxed "In plain words" callout (always shown),
  a "Where to find it" line, a collapsed "Details and controls" block and, inside it, a
  collapsed "Technical notes" block (Route/Section/Renderer and "Source read"). A Quick
  read / Full detail switch (localStorage `agentrocko-manual-mode`) opens or closes all
  details; anchors into closed details open them. Search is client-side over 429 entries.
- Styling: site/manual/manual.css loads after style.css (paper reading area, ink sidebar
  header and footer). Landing reuses the hero, stat grid, panels and footer of the site.
  Chapter pages carry class `page-manual` on <html>.
- Links added: main page desktop and mobile nav ("Manual"), hero text link "New here? Read
  the manual", a footer teaser "User manual", and the FAQ answer "Where can I get help?";
  projects page nav and mobile nav (template and output edited identically, not rebuilt,
  so GitHub numbers did not change).
- tests/check_preview.py now also covers /manual/ at 1440, 390 and 320 widths: landing,
  chapter count, task list, search, link crawl, Quick/Full modes and persistence, an anchor
  into a closed details block, sidebar and rail, no-JS fallback, and the nav links.
- Deployed with LOGIN_VERIFIED=200; backup /var/backups/agentrocko-3JgI8Kec. Live suite
  passed (all earlier viewports plus the manual); live equals local for index.html
  015d42e47069, style.css 9f9275660154, projects/index.html 7c8c9e747fd9, manual/index.html
  03a123538f5b, manual.css 6bcaea857709, manual.js 5e398e26923b; site.js 00281683abe8 and
  the mascot 240c8bf376c8 unchanged. Caddyfile hash unchanged; anonymous /manual/ 401;
  www 301; Fliporium 200.
- To refresh after editing the book: run the manual's own audit
  (`python -I manual/tools/audit_manual.py`), the generator, preview, the suite, then deploy.
- Honest limits: the manual is a source reading of the development app (nothing was run, no
  screenshots); "Technical notes" show app source file names behind the password; plain
  boxes are summaries written from the chapters. Parked: separate wide-margin "side notes",
  screenshots, per-chapter figure art, print stylesheet.

---------------------------------------------------------------------------------------

## 27. Manual: CLI updates are now the user's choice (2026-10-31; published)

Since 2026-10-30 the manual describes the development tree, not the Tester. Removed the
"updates on every startup" wording from chapters 11 and 08, renamed the button to "Install or
update selected CLIs" (up to ten minutes per CLI), added the "Switch <name> to <version>" row,
and corrected the Background worker slots row. Strings were read from
src/agent_rocko/ui/settings-workspaces.js, runtime-update-panel.js, setup-options.js and
endpoint-settings.js. Once the app's Source54 is in the tree, chapter 08's "Update history is
full" line needs a clause: old check and CLI records clear by themselves, so that message then
appears only when every record left is a native or deferred one.

- Deployed with LOGIN_VERIFIED=200; backup /var/backups/agentrocko-qje2uH24. Local suite passed.
- The first live suite run exited 1 with its error text discarded by my own redirect, so that
  failure's cause is unknown. A rerun with nothing changed exited 0. Keep stderr in a file.
- Live equals local: index.html 015d42e47069, style.css 9f9275660154, site.js 00281683abe8,
  projects/index.html 7c8c9e747fd9, manual/11-settings cd881588639a, manual/08-models
  7ecd35d08791, search-index.js 9d4cfcabb11c. Caddyfile hash unchanged; caddy active;
  anonymous 401 on /projects/ and /manual/; www 301; Fliporium 200.
- A preview server left by an earlier session holds port 18765 (python tests/preview_server.py,
  pid 22036). It was not started this session and was left alone; port 18766 was used.
