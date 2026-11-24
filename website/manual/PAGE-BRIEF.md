# Page brief

Use this shape for every route. Keep the headings. If a heading has nothing in source, write "The renderer does not show this" and name the file. That is better than a guess.

```markdown
## <Tab label>

Route: `#/<section>/<tab>`
Section: <Start|Create|System> / <section label>
Renderer: `<file>` · `<function or factory>`
Opened from: <previous pages that link here>

### What this page is for

Two or three sentences in the product's own terms. Start from the navigation
title and description, then correct them if the renderer does something else.

### What you see

Regions from top to bottom: status, selectors, lists, inspectors, primary
actions. Name empty, loading, and error regions when the renderer has them.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| ... | ... | ... |

### What happens next

Where the result goes: Chat, an artifact, a project revision, a loaded model,
a receipt. Name the route.

### Requires

Components, engines, or a connected model this page needs. Use catalog ids
from CATALOG.md. Say when the page still opens without them.

### Source read

- `path`
- `path`
```

## How to find the controls

1. Open the matching section in `controls/`. The route heading names the file and the function line.
2. Copy those labels into the Controls table. For what the control changes, read [WRITER-FACTS.md](WRITER-FACTS.md) first. It already records Home's quick links, the Welcome toggle, the four settings keys, the Omni verb, Soundtrack Composer, the Capacity team panel, and the video command modules.
3. Open the listed function only when the harvest or the facts file does not say what the control changes, when it is disabled, or which label a variable builds.
4. If a client method is the effect (`ttsClient`, `omniClient`, `vmeClient`, `applicationClient`, `componentsClient`), open the matching `*-client.js` and describe the action in user language. Mention the HTTP path only in the API chapter.
5. A label that appears in neither `controls/` nor [WRITER-FACTS.md](WRITER-FACTS.md) is still unwritten. Read it from source. Do not guess it.

Lazy workspaces show "Opening workspace…" and, on failure, "Workspace could not open" with Retry. That state belongs in the window chapter and can be referenced from later pages.

## Words to keep stable

Use the labels in `NAVIGATION`: Welcome, Home, Chat, Work, Create, Media, Projects, Models, Operations, API, Settings, and the tab labels in [UI-PAGES.md](UI-PAGES.md). The product calls the selected agent an orchestrator. Master Rocko is the durable top orchestrator. A capsule is that orchestrator's owned scope. An artifact id looks like `sha256:` plus 64 hex characters.

Say "qualified in the catalog" when you mean `qualification_status`. Say "installed" only when you are describing the user's machine or the `default_installed` flag. Say "verified" only for Omni's MiniMax Music 3 confidence field, unless you have read the same word on another engine.
