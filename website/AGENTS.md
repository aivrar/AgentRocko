# Website-session entry point

This guidance applies to E:/AgentRocko/website and its descendants.

## Read before working

Read SESSION_HANDOFF.md completely at the start of every website session. It is the
single, current source of truth: live state and hashes, the user's preferences, server
access, file map, page structure, design system, deploy/rollback runbook, test commands,
lessons learned, and what is waiting on the user. Section 0 is a five-minute resume path.
Then inspect the files relevant to the new request (README.md and design/ART-DIRECTION.md
hold supporting notes).

## Non-negotiable project boundaries

- Website: static HTML/CSS/vanilla JS on the existing GoDaddy VPS at agentrocko.com.
  Three areas: / (main Agent Rocko site), /projects/ (generated GitHub showcase) and
  /manual/ (the user manual, generated from manual/book by tools/manual/build_manual.py).
- The Agent Rocko desktop app is NOT going online. Do not expose or deploy it, start
  its services, rebuild executables, or change its icons for website work.
- Keep password protection/noindex unless the user explicitly changes that choice.
- Approved mascot is concept 15 (fluffy cyborg Rocko, no headset). site/assets/rocko-mascot.png
  must stay byte-identical. Preserve the user's rejected-branding folders.
- Only site/ is published. AGENTS.md, SESSION_HANDOFF.md, README.md, .env, branding/,
  design/, tests/, tools/, deploy/ and rockoReal.png are private.
- site/projects/index.html is generated: edit tools/projects/ (template or projects.json)
  and run `python ./tools/projects/build_projects.py`, never hand-edit the output.
- site/manual/index.html, site/manual/<chapter>/index.html and site/manual/search-index.js are
  generated: edit the Markdown in manual/book/ (the source of truth) and run
  `python ./tools/manual/build_manual.py`. Only manual.css and manual.js are hand-written.
- GitHub (github.com/aivrar): anonymous public reads only. Never log in, push or create repos.
- Never print/copy/commit passwords or private-key contents. .env is git-ignored.
- Shared VPS serves other projects. Preserve Fliporium, other services and the shared Caddyfile.
- Do not deploy just to resume or refresh the handoff; follow the new user request.
- website/ is tracked in the parent AgentRocko repository (website/.env stays git-ignored).
  Do not commit or push website changes unless the user asks.
- Parked ideas in the handoff are not authorization to implement them.

## First server access check

Tested account/IP: aivrar@160.153.177.57, port 22. Native OpenSSH:
C:/WINDOWS/System32/OpenSSH/ssh.exe. Accepted key: C:/Users/chris/.ssh/id_rsa (never read it).

~~~powershell
ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes aivrar@160.153.177.57 'systemctl is-active caddy'
~~~

Do not disable host-key checking. Troubleshooting, backups and rollback: handoff 4 and 11.

## Deploying website edits

The user instructed on 2026-10-26: "you MUST ALWAYS publish". Publish authorized
website changes after local review and testing unless the user says otherwise. This
does not authorize a deployment merely to resume a session or refresh the handoff.

From this directory in PowerShell, run `./deploy/deploy.ps1` plainly — never with `2>&1`.
It must end with `LOGIN_VERIFIED=200`. Then run the live test suite and the hash/neighbour
check from handoff section 13.

## Working habits

Use -Encoding UTF8 for PowerShell text reads. Make exact, scoped edits. Start the local
preview, run tests/check_preview.py, look at screenshots (tests/capture_views.py) before
publishing. Keep SESSION_HANDOFF.md current when material state changes.
