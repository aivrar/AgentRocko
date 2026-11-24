# Agent Rocko UI first tranche: Models > Install

Date: 2026-08-31

Status: implementation authorized and started

## Non-negotiable boundary

This tranche continues from the existing Agent Rocko browser-native shell. It
does not rebuild the portable distro, install a component, download a model,
start an engine, load a model, use a GPU, or add another server or public port.
It uses the canonical first-party application-service client through Agent
Rocko's one ingress.

The first page is a truthful read-only optional-capability catalog plus a
no-effect selection preflight. Lifecycle mutations follow only after their
individual command, progress, cancellation, cleanup, and recovery contracts
are mounted.

## Records pulled into the implementation context

The implementation is governed together by:

- `docs/reports/history/2026-08-31-AR-UI-DISCUSSION-COMPACTION-HANDOFF.md`;
- `docs/reports/ui/2026-08-31-AR-PRE-UI-DESIGN-CONVERSATION.md`;
- `docs/reports/ui/2026-08-29-AR-FOUR-DISTRO-UI-INTEGRATION-BLUEPRINT.md`;
- `docs/reports/ui/2026-08-29-AR-UI-THEME-VISUALIZATION-RESEARCH-AND-DIRECTION.md`;
- `config/migration/ui-control-transfer-ledger.json`;
- the TQ, TTS, Omni, and Linux VME donor UI audits under `docs/migrations`;
- the TQ shadow-dashboard inventory and the six Operations prototype records;
- the optional-component catalog, state, dependency, planning, transaction,
  and update contracts already owned by AR.

Current transfer truth remains explicit: there are 37 inventoried donor
surfaces, 15 narrow exact mappings, and no whole donor surface is mount-ready.
This new AR page does not falsely claim that the full TQ Model Hub, a donor
installer, a loader, or a creator UI has transferred.

The authoritative VME donor remains the Linux UI at
`E:/video-maker-editor/web`; the separate Windows build remains excluded. The
correct Linux VME snapshot is 38 files, 1,701,505 bytes, 792 unique IDs, and
678 controls; its aggregate `path|bytes|sha256` digest is
`b0178e93b2b61ddbfb4639610eaab76a13f4054c692551f84779a36d4b3b61a7`.
The six shadow prototypes contain 45 internal views and 74 literal JSX
controls. VME and selected shadow-dashboard sources must be frozen before
their own visual adaptations begin; neither blocks this Models tranche.

## Page purpose

`Models > Install` answers five questions without surprise:

1. What optional capabilities does this one AR distro know about?
2. What is already installed, and what is merely available?
3. Can AR install the selected capability with a qualified path today?
4. What download, build, shared-dependency, license, hardware, and cost impact
   is known or still unknown?
5. What exactly would be selected by a preflight, while executing nothing?

The page must always state the base contract: one direct Python 3.14.7,
no default virtual environment, lean base, on-demand activation, and no
unselected download or automatic start.

## Bounded wireframe

```text
+ Models / Install --------------------------------------------------------+
| OPTIONAL CAPABILITIES                         [Refresh authoritative state]|
| Lean base | Python 3.14.7 direct | no default venv | no automatic work    |
+-------------------------------------------------------------------------+
| Search [________________]  Kind [All v]  State [All v]  Cost [All v]      |
+-------------------------------+------------------------------------------+
| 35 bounded capability rows    | Selected capability                      |
| [state] vLLM                  | name, ID, kind, description               |
| [state] Codex CLI             | installed / installability / target       |
| [state] ComfyUI               | download / install / build estimates      |
| [state] TTS engines ...       | dependencies and shared-once groups       |
|                               | capabilities                              |
| empty-filter explanation      | license / hardware / cost unknowns        |
|                               | exact blockers                            |
+-------------------------------+------------------------------------------+
| Selection preflight: no commands, downloads, installs, starts, or loads  |
| [Review selected impact]  result digest / readiness / blockers            |
+-------------------------------------------------------------------------+
```

On a narrow screen, the catalog becomes one column and the selected inspector
follows it. The selected row remains visibly selected. Search and filters are
ordinary labels and controls, keyboard usable, and never icon-only.

## Controls in this narrow tranche

| AR control | Source of truth | Effect |
| --- | --- | --- |
| Search | browser-local over the bounded first-run projection | none |
| Kind filter | exact `offer.kind` values | none |
| State filter | installed status plus installability | none |
| Expense filter | exact `offer.expensive` value | none |
| Capability row | one of at most 512 schema-bounded offers | selects inspector only |
| Refresh | `components.read`, action `first_run` | one finite read |
| Review selected impact | `components.read`, action `plan` | plan only; executes no commands |

No periodic poller is added. Route entry performs one finite read. Refresh is
explicit. The route owns one abort controller; hiding, unmounting, or disposing
the shell aborts the request. A returned plan must say `executes_commands:
false`; anything else is rejected as unsafe UI data.

## Progressive disclosure

The list shows only identity, kind, installed state, readiness, and a short
description. The inspector carries the depth:

- exact pinned target and qualification state;
- download, install, and build estimates, including honest unknowns;
- direct/shared/native/managed compatibility and shared-once dependency reuse;
- dependencies and exposed capabilities;
- license, hardware, and cost as known or unknown without optimistic guesses;
- all returned blocker codes and subjects, plus any omitted-blocker count;
- an independently labeled, digest-bearing no-effect preflight.

The UI does not use a disabled fake Install button. A blocked capability says
why. A ready capability says that lifecycle execution is deliberately not yet
mounted in this tranche.

## Donor disposition preserved

- TQ Model Hub search, repository/file traversal, downloads, progress,
  cancellation, repair, updates, and removal remain future exact transfers
  into Models > Library/Install. This catalog is not mislabeled Model Hub.
- The TQ vLLM install affordance is represented only as AR-owned optional
  component truth and planning. Its remaining 26 load/placement controls stay
  for Models > Load & Place / Engines.
- TTS and Omni setup cards converge into the same optional-component authority;
  their engine-specific creator and runtime controls remain in Create, Models,
  Work, Media, Operations, and Settings according to the transfer ledger.
- VME optional audio dependencies may appear in the catalog, but the coherent
  editor belongs under Projects > Video Editor and is not mounted here.
- Codex, Grok, browser tooling, inference engines, TTS engines, ComfyUI, and
  creator packs all remain opt-in.

## Visual and resource rules

Rocko Midnight remains the working baseline while Mono, Daylight, and High
Contrast remain available. New UI uses semantic tokens only. The first visual
pass raises existing 7-10px text to an 11px readable minimum; density may alter
spacing but never removes controls or meaning.

The page holds only the bounded projection and local filter state. It creates
no object URLs, workers, timers, sockets, model clients, donor pollers, or
hidden service processes. It releases listeners and aborts its exact request on
unmount.

## Completion gate for this tranche

- `Models > Install` is a real mounted route, not a reserved placeholder.
- First-party UI has read-only `components:read`, not `components:manage`.
- The catalog and inspector show honest state for every returned offer.
- Filters, selection, refresh, empty states, errors, and no-effect preflight
  behave without losing focus or leaking requests.
- Focused client, served-asset, scope, syntax, and browser checks pass.
- The donor transfer ledger remains conservative; no whole surface becomes
  mount-ready because of this foundation slice.

## First implementation checkpoint

The first source checkpoint now includes the mounted route, a strict finite
`ComponentsClient`, read-only first-party scope, filter/catalog/inspector
presentation, no-effect preflight, responsive semantic-token styles, and an
11px minimum replacing the shell's former 7-10px declarations.

Focused evidence at this checkpoint:

- 86 browser-module tests passed;
- 10 exact Python scope, served-asset, and transfer-ledger checks passed;
- Ruff, JavaScript syntax, and `git diff --check` passed;
- one isolated production `serve` composition returned the UI shell,
  `app.js`, the new client module, a first-party UI session, and the live
  first-run component projection: lean base, Python 3.14.7, no default venv,
  35 offers, and no automatic unselected work;
- the exact test server was stopped, port 10190 closed, and no matching Python
  process survived.

The app-hosted browser connector was not connected to this coding session.
That connector is distinct from AR's existing direct-Python Playwright path.
After the user called out that path, the installed Playwright 1.58.0/Chromium
145.0.7632.6 stack was verified through AR's browser adapter and used without
installing anything.

## Final bounded review closure

The post-implementation review found and closed the bounded issues in this
tranche: request cancellation during suspend, stale refresh/plan races,
response-to-request identity binding, focus preservation, the 681-765px filter
layout, muted-text contrast, the 11px typography floor, listbox keyboard
navigation, and preflight status announcements. Both Models controls remain
focusable while busy and expose `aria-busy`; no disabled-button focus trap
remains.

The final exact rerun passed six `ComponentsClient` tests, ten Python scope,
served-asset, and transfer-ledger tests, JavaScript syntax checks, Ruff, and
`git diff --check`. Port 10190 had zero listeners afterward. No portable
rebuild, model load, GPU job, dependency installation, or background service
was started for this closure.

The real served Playwright replay subsequently passed at 1440 x 1000 and
390 x 844. It verified all 35 unique offers, the Python 3.14.7/no-default-venv/
no-automatic-work contract, search, exact selection, a command-free preflight,
listbox keyboard movement, refresh focus, mobile navigation, and zero
horizontal overflow. Both browser contexts reported zero console errors, page
errors, unexpected request failures, or HTTP failures. Product-owned Stop
returned `clean: true`, empty survivor and cgroup-survivor arrays, and closed
port 10190. Evidence and screenshots are:

- `docs/qualification/2026-08-31-models-install-live.json`
- `docs/qualification/2026-08-31-models-install-desktop.png`
- `docs/qualification/2026-08-31-models-install-mobile.png`
- `tests/browser/qualify_models_install.py`
