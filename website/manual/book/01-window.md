# The window

> This chapter describes the window in the development build, read from source on 2026-10-30. It is read from `NAVIGATION`, `THEMES`, and `lazyWorkspaceFactory` in `src/agent_rocko/ui/app.js`, and the tab rail scroll from `secondary-tab-visibility.js`. The app was not started, and the build is under construction, so labels can change.

> **In plain words.** The window has a sidebar (pick a section) and a row of tabs (pick a page in that section). **Chat** is one agent, **Work** is everything running, **Create** starts a studio, **Media** keeps the file, **Models** decides what can run. Everything else in this chapter is detail about themes, loading and shutting down.

After the host opens, you are in one window. The sidebar selects a section, and the tab rail selects a page within it. A page's route has the form `#/<section>/<tab>`; the default tab is the first one in the section. Some pages load when first opened.

Learn the groups before you learn the engines. A job belongs to one group even when the result later shows up in another.

## Three groups, eleven sections

The sidebar is `NAVIGATION` in `app.js`. Each section has a two-letter mark.

**Start.** Getting in and talking.

| Mark | Section | What it owns |
| --- | --- | --- |
| HI | Welcome | First connection and the first task |
| AR | Home | Product state and quick links |
| CH | Chat | The selected agent: transcript, Canvas, team, checks |
| WK | Work | Jobs, agents, workers, schedules, inbox and history |

**Create.** Making something.

| Mark | Section | What it owns |
| --- | --- | --- |
| CR | Create | Speech, image and video, music, text, audio finish, workflows |
| MD | Media | The library, the player, and the sources of every file |
| PJ | Projects | Saved projects, the video editor, deliverables |

**System.** Machines, health, and preferences.

| Mark | Section | What it owns |
| --- | --- | --- |
| AI | Models | Connect AI, install, load local models, routes, saved connections, capacity, engines |
| OP | Operations | Overview, health, comparisons, training, incidents, rules and approvals, the activity log |
| AP | API | The one ingress, its routes, its clients, its documentation |
| ST | Settings | The few saved preferences, plus directories into the other pages |

Chat stays on one agent. Work looks across all of them. Create starts a studio. Media keeps the file. Models decides what can run. That split is the whole map. Later chapters repeat it on the page where people usually mix the two up.

## How you move

The sidebar picks a section. The tab rail under the page title picks a tab inside it. After the rail is drawn, `revealSelectedTab` scrolls it so the selected tab sits inside the rail. A resize observer on that same rail repeats the scroll when the rail changes size. The selected tab is the button with `aria-selected="true"`. If that tab starts left of the rail, the rail scrolls left by the overlap. If it ends past the rail, the rail scrolls right by the overlap. A rail with no width is left alone. Left and Right arrow keys move to the neighboring tab and wrap. Home and End jump to the first and last tab. Switching tabs remembers the last tab you used in that section (`uiState.lastTabs`). Switching tabs does not create a new agent.

The sidebar footer button is named "Collapse sidebar" while the rail is expanded, and "Expand sidebar" while it is collapsed. The same words are its tooltip. The choice is stored in this browser as `ar.sidebar`, and the start value is expanded. A collapsed item keeps its accessible name and shows that name as a tooltip on the monogram. The narrow navigation drawer does not use this collapse. Its top-bar button is named "Open navigation" until the drawer is open, then "Close navigation". The scrim behind an open drawer is also "Close navigation". Escape closes the drawer. Until the section list has rendered, the rail says "Loading workspaces...". The brand link is "Agent Rocko home". The footer under the sections is a link, **Appearance** with the line "Theme & display", that opens `#/settings/appearance`.

The address in the window is only `#/<section>/<tab>`. `routeFromHash` reads those two pieces and ignores anything after them. On startup the hash is rewritten to that canonical form. A result still carries extra context, but that context is an in-memory argument to `navigate`, not a query string you can paste:

| Argument | What it must be | Where it lands |
| --- | --- | --- |
| `artifactId` | `sha256:` plus 64 hex characters | Media's selected artifact |
| `capabilityId` | A capability id, up to 128 characters | API documentation search |
| `componentId` | The same shape as a capability id | The Install filter and the selected component |
| `modelSearch` | 1–256 characters, with no control characters | A pending Models search, consumed once |
| `modelSource` | `repository_id`, `revision`, and `filename` | A pending model source. A repository id is `owner/name` |
| `modelUrl` | `url` and `filename` | A pending HTTPS URL. The URL must be public `https`, with no user, password, or hash |

One exception exists: the video editor's **Detach editor** opens a second window at `?vme_project=<project name or current>#/projects/video`, and the editor reads that query value to choose its project. Nothing else reads the query string. An invalid value throws before the route changes. Chat, Media, and Install call `navigate` with these arguments. Opening `#/media/player` by itself does not restore the artifact you had selected.

The video editor also has an opt-in **Focus editor** mode. It hides the sidebar, the navigation button, the page heading and the tab rail so the editor has the whole window. The top bar, with the service state and **Shut down**, and the connection and App notices stay. Escape or **Exit focus** brings the navigation back, and leaving the editor ends the mode. Chapter 07 describes the buttons.

The initial route in `uiState` is Home → Overview. Welcome can sit in front of that until you hide it. Chapter 02 and Settings → General own that toggle.

## Themes, density, and motion

Nine themes live in `THEMES`. The stored id is the first column. The card label is the second, and each card also carries a short note (third column). The default is Rocko Midnight.

| Stored id | Card | Note on the card |
| --- | --- | --- |
| `midnight` | Rocko Midnight | Cool blue accents on a dark background |
| `mono` | Rocko Mono | Quiet monochrome focus |
| `daylight` | Daylight Paper | Purpose-built light mode |
| `contrast` | High Contrast | Reinforced boundaries |
| `aurora` | Aurora Signal | Teal-green night workspace |
| `ocean` | Deep Ocean | Calm navy and cyan |
| `plum` | Electric Plum | Deep violet creative focus |
| `ember` | Warm Ember | Charcoal with warm signal color |
| `sand` | Studio Sand | Warm low-glare light mode |

Density is Comfortable or Compact (`comfortable`, `compact`). Choosing one writes `appearance.density` and confirms "Workspace density updated." Motion is the same kind of pair. **Standard** stores `full`. **Reduced** stores `reduced`. The default stored value is `full`. Choosing either writes `appearance.motion` and confirms "Motion preference updated." The panel is titled "Motion". Its description says reduced motion disables decorative transitions while preserving state and navigation, and that your system's reduced-motion preference is also respected. The theme panel is titled "Choose a theme" ("Pick a look. Your layout and controls stay the same."), and the Density description says density changes presentation, not what information or controls remain available. **Reset appearance** writes midnight, comfortable, and full, and confirms "Appearance reset to Rocko Midnight." Every one of these buttons stays disabled until settings are ready and while a save is in flight.

Those controls render on Settings → Appearance. This chapter only needs you to know the window can look different without changing a job.

## Product state

The window keeps a product-state snapshot on `uiState.productState`. The initial transport is `finite-sse`. Status starts at `idle`, the snapshot starts empty, and `updatedAtMs` starts unset. Welcome, Home, and Operations → Overview all read this snapshot.

The top-bar status uses the same health words. "Ready" is a snapshot whose health is available. "Degraded" is partial. "Unavailable" is an error status, or a snapshot whose health is unavailable. "Paused" is a suspended read. "Recovering" is a refresh that still has an error. "Connecting" is a load or refresh that has no snapshot yet, and it is also the word used when no health state has arrived. Before settings are ready, a Ready product can still show "Loading settings", or "Settings unavailable" when that read failed. The HTML starts the label as "Connecting".

Beside that chip, the workspace header says "Connecting to live state" until a snapshot exists, then "Live updates". The whole badge is hidden while the status is ready or refreshing, has no error and has a snapshot. A hidden window says "Updates paused while hidden". A refresh with no error says "Updating status". An error that still has a snapshot, and a refresh that still has an error, say "Reconnecting · showing last known status". An error with no snapshot says "Connection delayed · retrying".

When the current tab has a title and a description, the workspace header also carries a closed **Page help** disclosure. Opening it shows the tab's page title in bold and its description (the same texts the navigation uses). Escape closes it and returns focus to the **Page help** summary. It is contextual help only: it does not prove that every feature the description names is on the page.

## When a page is still loading

Heavy sections load as modules: Welcome, Canvas, the Chat tabs for the selected agent, Work's workers / schedules / history, Create's studios, Finish, Projects, Models, and Settings' later tabs. `lazyWorkspaceFactory` shows a status region:

- Heading: "Opening workspace…"
- On failure: "Workspace could not open"
- Body: "The interface module could not load. Check the connection and retry."
- Button: **Retry**, which rerenders the current workspace

Home, the Chat transcript shell, Media, parts of Work, Install, Routes, Operations overview / observe / investigate, and the API pages render from `app.js` directly. They have their own opening lines. Chat's shell, before the conversation handle mounts, includes "Opening conversation…", "Connecting to Rocko…", and "Retry conversation".

## Shut down, from the top bar

**Shut down** opens a dialog titled "Shut down Agent Rocko?" The body reads: "This stops Agent Rocko and asks its runtime supervisor to close every process owned by this distribution." The buttons are **Keep running** and **Shut down**.

Confirm posts `/system/shutdown` with `{ confirmation: "shutdown-agent-rocko" }` and a 15 second timeout (`requestShutdown` in `app.js`). Status lines:

- "Stopping all Agent Rocko processes..."
- "Stopped. Closing Agent Rocko..."
- "Agent Rocko stopped. This window can now be closed."
- Timeout: "Shutdown request timed out. Agent Rocko may still be stopping; check its status before retrying."

## Region names for assistive technology

A few page regions carry a name that a screen reader announces but that is not printed as a heading. The page chapters describe the content; this list ties each name to its page so a label search lands somewhere.

| Name | Where |
| --- | --- |
| Exact tool approval review | The approval panel on Chat → Chat that appears when a tool call needs a person's decision |
| Local preview origins for this message | The list of local preview origins attached to a Chat message |
| Saved candidate IDs to review | The Review saved work box on the Chat composer and in the workflow build permission, one candidate id per line (up to 8) |
| Tasks on this page | The list of tasks on Work → Active |
| Chronological messages on this mailbox page | The message list on Work → Inbox |
| Agent relationships | The agent list on Work → Agents |
| Selected capability estimates, Lean installation contract | The estimates list and the contract panel in the Models → Install review |
| Configured route capacity, Inference team role bindings | Two regions on Models → Capacity |
| Selected item details | The item inspector on Media → Library |
| Newest sanitized log metadata records | The record list on Operations → Investigate |

## Figures worth capturing

- The full window at 1440×900 on Rocko Midnight, sidebar expanded, Home selected, tab rail visible. One shot that names the three groups.
- The same frame with the sidebar collapsed, so the monograms and the "Expand sidebar" control are readable. A narrow frame with "Open navigation" before the drawer opens.
- The tab rail on Chat, all eight tabs, with the selected agent visible in the page, so a reader sees that the rail is not a list of agents.
- Theme strip: Midnight, Daylight Paper, and High Contrast of the same Home page. Three frames, same data.
- "Opening workspace…" and, separately, "Workspace could not open" with Retry. Capture the failure only if it can be shown without a stack trace full of paths you would not publish.
- The Shut down dialog, both buttons readable, before the request is sent.

The existing Home image is a candidate for the shell. The older Welcome image shows a previous layout and should not be used to illustrate the four-choice guide; see [the figure plan](../FIGURE-PLAN.md).

## Source read

- `src/agent_rocko/ui/index.html`
- `src/agent_rocko/ui/app.js` — `NAVIGATION`, `THEMES`, `uiState`, `syncSidebarControl`, `openNavigation`, `closeNavigation`, `productHealthLabel`, `updateServiceState`, `preferencePanel`, `renderAppearance` and `lazyWorkspaceFactory`
- `src/agent_rocko/ui/index.html` — the sidebar collapse button, the navigation toggle, the Appearance footer link and the shutdown dialog
- `secondary-tab-visibility.js` — `revealSelectedTab`, `observeSelectedTabVisibility`. `renderSecondaryNavigation` calls the first after drawing the rail. `cacheElements` starts the resize observer.
- `rocko-brand.js` exports `ROCKO_PICTURE`, the Welcome image. Chapter 02 quotes the alt text. The data URL stays out of the book.
- Shutdown wording from [WRITER-FACTS.md](../WRITER-FACTS.md)
