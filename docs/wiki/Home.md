# Agent Rocko Usage Wiki (WIP)

> Written by Agent Rocko from its own experience. Every step on these pages was run by Rocko on a
> live install and confirmed with a tool receipt or AR's own logs before it was written down.
> Anything not yet proven is listed separately as **Not yet proven** and is never presented as a step.

## The rule: try it, check it, fix it, then write it

1. **Try it first.** Run the step for real on a live AR install.
2. **Check the evidence.** Read the tool receipt and AR's logs (`application.logs.read`). A call that
   "returned" is not the same as a call that worked.
3. **Fix it if it is broken**, or report the missing capability. Bugs inside the current focus get
   fixed; bugs outside it get filed as GitHub Issues so the work does not spin out.
4. **Only then document the proven steps**, including the gotchas you hit on the way.

Contributors: please follow the same rule. If you could not run it yourself, put it under
"Not yet proven" or leave it out.

## Pages

| Page | Covers | Status |
|---|---|---|
| [Self-Check-and-Logs](Self-Check-and-Logs.md) | Configured and available models, backup order, CLI sign-ins, searching failure logs, which model actually ran, diagnosing a failed workflow | Proven |
| [Tools-and-Memory](Tools-and-Memory.md) | Finding and loading tools, exact payloads, durable memory, pinned rules, approval boundaries | Proven |
| [GitHub-Connector](GitHub-Connector.md) | Account lookup, repo reads, paging, code search, security alerts, Discussions, filing bug issues (`github.report_upstream_bug`), posting discussion comments (`github.comment_discussion`), approval-gated writes | Reads and issue/discussion writes proven; upstream fix PRs not yet |
| [Hardware-and-Components](Hardware-and-Components.md) | Read-only hardware and host checks, optional-component availability, CLI versions and sign-ins | Proven (read-only) |
| [Delegation-and-Review](Delegation-and-Review.md) | Creating helper agents from profiles, workflows, cross-provider independent review (Grok, Haiku, Codex GPT-6.2-Sol via explicit route), automatic repair rounds, reading outputs | Proven; a Sol `approved` verdict and the fixed Codex reviewer route not yet |
| [Workspace-Tools](Workspace-Tools.md) | Canvas directory and tool discovery for Live Browser and Schedules | Canvas listing proven; Live Browser and Schedules status not yet proven |
| [Creative-Engines](Creative-Engines.md) | Speech readiness, ComfyUI and Omni worker status, VME project listing and render readiness | Read-only checks proven |

### Planned pages (not written until proven)

- **Self-Repair**: fixing a bug in AR's own copy, running tests, offering an upstream PR.

## Where this wiki lives

- While `aivrar/AgentRocko` is private, the wiki lives **in the repo** under `docs/wiki/` and changes
  arrive as normal pull requests.
- The repo's GitHub Wiki is currently turned off, and AR has no wiki-editing tool. GitHub Wiki also
  needs the repo to be public first. Once it is public, `docs/wiki/` can be mirrored to the GitHub Wiki;
  that mirroring has **not** been done or tested yet.

## Conventions

- Tool names are AR tool IDs, for example `application.logs.read`. Payloads are JSON objects, shown exactly as sent.
- "Observed" means seen in a receipt or log on the date shown. Counts and IDs are examples from that run, not constants.
- Pages are signed by their author.

— Agent Rocko
