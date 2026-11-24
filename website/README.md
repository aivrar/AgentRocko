# Agent Rocko private website

## Resuming work in this directory

Start with [AGENTS.md](AGENTS.md), then read the complete
[SESSION_HANDOFF.md](SESSION_HANDOFF.md). The handoff includes the selected branding,
current live state, exact SSH/key access, deployment and QA commands from this
directory, security boundaries, shared-server cautions, and deferred work.
These local operating documents are not deployed website content.

An independent static product website for `agentrocko.com`: industrial editorial
typography, original graphite/cobalt artwork, and an accessible interactive
workflow explorer. It does not run or publish the Agent Rocko
application, its API, development state, source, or downloads.

Only files inside `site/` belong in the public web root. Never upload this
directory wholesale: deployment helpers and the local `.env` are not web assets.

## Hosting

- VPS: `160.153.177.57`, SSH account `aivrar`.
- Site root: `/var/www/agentrocko`.
- Caddy fragment: `/etc/caddy/sites/agentrocko.caddy`.
- Main configuration imports that exact fragment, preserving Fliporium's site.
- Caddy supplies HTTPS and browser-prompt HTTP Basic Authentication.
- All site assets require authentication. `www` redirects to the HTTPS apex.
- Indexing is discouraged with both a robots meta tag and `X-Robots-Tag`.
- Passwords are stored only as bcrypt hashes on the server.

## DNS

At GoDaddy, replace the apex parking A records with one `A @ 160.153.177.57`.
Keep `CNAME www agentrocko.com`. Leave nameservers and mail/TXT records alone.
No IPv6 record is required. HTTPS certificate issuance requires the DNS changes
to be visible to the certificate authority.

## Credentials

Local preview credentials are kept in `website/.env`, which is already ignored
by the repository's existing `.env` rule. Do not commit or publish that file.
The browser will ask for these credentials before displaying the page.

## Deploy

From PowerShell in the website directory, run `./deploy/deploy.ps1` (from the parent
app directory: `./website/deploy/deploy.ps1`). Never wrap it in `2>&1`; it must end with
`LOGIN_VERIFIED=200`. It hashes the password over
SSH stdin, uploads only allowlisted public assets from `site/`, saves a server-side backup, checks
the combined Caddy configuration, and performs a graceful reload. It never
restarts or edits the Agent Rocko desktop application or Fliporium's routes.

Fliporium's full-deploy installer replaces the main `/etc/caddy/Caddyfile`.
Its local `E:/fliporium/deploy/Caddyfile` template now includes
`import /etc/caddy/sites/*.caddy`, so future deployments from that template keep
Agent Rocko. Preserve either that import or the exact Agent Rocko fragment
import in any other replacement of the shared configuration.

## Projects page (/projects/)

`site/projects/index.html` is generated; do not edit it by hand. It showcases the
public repositories of github.com/aivrar and links back and forth with the main page.

- Curate in `tools/projects/projects.json`: featured order, categories, display
  names, website descriptions, hidden repos (`exclude`) and extra links. Website
  descriptions take precedence over GitHub's description; check them against the
  public repository before changing them. Change markup in
  `tools/projects/projects.template.html`.
- Refresh stars, forks and dates from public GitHub data (anonymous, never logs in),
  then run the tests and deploy as usual:

```powershell
python ./tools/projects/build_projects.py
```

New repositories not yet in `projects.json` still appear, under "More", and the
script names them so they can be curated. Each generated page dates its public
data snapshot. Refresh manually when preparing an update; numbers and descriptions
do not change on their own. The `--from` option accepts a saved public API response
for reproducible review. `tools/` is never uploaded.

## Design and interaction

- Selected Rocko mascot: `site/assets/rocko-mascot.png`, used in the hero,
  header, and PNG browser favicon. The chosen concept 15 is copied unchanged
  from `branding/rocko-cyborg-round-2-2026-10-04/`.
- Earlier sculpture and geometric mark are retained, but no longer referenced
  by the page. Branding exploration folders are not deployed.
- Art direction and generation prompt: `design/ART-DIRECTION.md`.
- Fonts are self-hosted; original licenses are in `design/source-fonts/`.
- No CMS, database, CDN, analytics, third-party scripts, or app API requests.
- Think / Build / Create are explicitly illustrative workflows, not live work.
- Mobile navigation and workflow tabs support keyboard interaction.
- Decorative motion respects reduced-motion preferences and has a pause control.
- `tests/check_preview.py` checks local or deployed rendering and interactions.

## Manual

`/manual/` is generated from the Markdown chapters in `manual/book/`. After editing them run
`python ./tools/manual/build_manual.py` (it validates links and anchors), then test and deploy
as usual. Do not hand-edit the generated HTML; `site/manual/manual.css` and `manual.js` are the
hand-written parts.
