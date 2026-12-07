# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `main` (current source) | Yes |
| `0.2.x` (current release line) | Yes |
| Older snapshots, portable builds and tags (`0.1.x` and earlier) | No |

Fixes go to `main` first and ship in the next `0.2.x` source update or portable build. Older builds should update rather than expect backports.

## Reporting a Vulnerability

**Do not open public GitHub issues, pull requests or discussions for security vulnerabilities.**

- Preferred: use GitHub Private Vulnerability Reporting at <https://github.com/aivrar/AgentRocko/security/advisories/new> when it is available for this repository.
- Otherwise, contact the repository maintainer privately through GitHub, ask for a private channel, and do not include exploit details in the first public-facing message.

Agent Rocko's built-in `[ar-bug]` / `[ar-fix]` reporting tools post publicly. Do not use them for security issues.

## What to Include

- The affected component, file or endpoint, and the version or commit (`git rev-parse HEAD`, or the portable build stamp).
- The platform: Windows WSL2 portable, Linux rootless Podman, or source checkout.
- Step-by-step reproduction, with a minimal proof of concept if possible.
- The impact you observed or expect: what an attacker gains, and which privileges or local access they need.
- Any suggested fix or mitigation.

Strip secrets, tokens, personal paths and private data from logs before sending them.

## Response Expectations

- We aim to acknowledge reports within a few days and to share an initial triage assessment after that.
- We will keep you informed while a fix is developed, and agree a coordinated disclosure date with you.
- Please give us reasonable time to release a fix before disclosing publicly. With your consent, we will credit you in the advisory.

## Security Scope

**In scope:**

- The local loopback HTTP ingress (`127.0.0.1:10190` by default), the first-party web UI and its session handling, artifact and media serving, and the Content Security Policy and CSRF protections.
- Mediated tool execution and authorization:
  - Approval Cards and plan-hash binding.
  - Orchestrator permission levels and master/sub-orchestrator boundaries.
  - Upward-permission and restart/update restrictions.
- In-chat secret detection and encrypted secret vaulting, plus secret and path scrubbing in outbound GitHub contributions.
- CLI agent and job sandboxing, the browser and Live Browser isolation, and SSRF and URL-fetch guards.
- The native Windows guardian and runtime host (`AgentRocko.exe` / `AgentRockoRuntime.exe`), source and runtime update and replacement paths, the setup bootstrapper, and the Linux launcher (`agent-rocko.sh`).
- Optional-component install, verification and recovery paths (hash and lock checking).

**Out of scope:**

- Vulnerabilities in third-party model APIs, hosted providers, or third-party CLIs (for example vendor coding-agent CLIs). Report those to their vendors.
- Third-party ComfyUI custom nodes, models, LoRAs or workflows that a user installs or imports themselves.
- Model output content, prompt-injection outcomes that need the user to approve an action explicitly, and social engineering.
- Attacks that need prior administrator/root access or physical access to the machine, or a deliberately exposed listener that the user configured off loopback without authentication.
- Denial of service against your own local instance.
