# API

> This chapter describes the Server, Routes, Clients, and Documentation pages in the development build as of 2026-10-30, read from the source. Nothing was run. The packaged Tester copy differs in places (chapter 15 lists the differences), and the app is under construction, so labels can change.

> **In plain words.** The API section is for connecting other programs to Agent Rocko. Most people never need it.

One public ingress. Chapter 00 described it: loopback HTTP on this copy's port, authentication required before any non-loopback use. The API section is that ingress, explained inside the app. The eyebrow is "REMOTE ACCESS" and the section description is "Connect other apps to Agent Rocko and explore its API."

The Tester catalog snapshot counted 71 capabilities and 73 route entries; the development OpenAPI file lists the same 73 paths, and the live counts are on Routes and Documentation. The current schema is available on Documentation. Clients shows the local session, then the remote-client panel. A newly issued token is shown once on that panel; issued rows after that show the client name and scopes, not the token.

The page titles in the navigation are "Let another app use Agent Rocko" (Server), "Find an API" (Routes), "Connect another client" (Clients), and "API documentation" (Documentation). Routes, Clients, and Documentation share a header with a kicker, a title, a line of description, and a **Refresh** button. Refresh rereads that page's data. It is ignored while a read is already running, and its button is marked busy while loading. Server has the same header without a Refresh button; its own panel has **Refresh server status**.

Server access is here, rather than under Settings. Use [Server](#server) for the gateway, [Routes](#routes) for capabilities, [Clients](#clients) for authorized access, and [Documentation](#documentation) for the current schema. Clients also has a **Security settings** button that opens Settings → System.

## Server

> **In plain words.** How other programs can reach Agent Rocko. **Use it to:** check server access, sign-in requirements and which model connections are exposed. **Next:** Clients to give a program access.

Route: `#/api/server`
Section: System / API
Renderer: `app.js` · `renderApiServer`
Opened from: the sidebar; Settings → System when a link points here

### What this page is for

The unified server's state: one ingress, authentication posture, runtime identity, and a private-worker summary. Its navigation description says to review server access, credentials and exposed model connections, and that remote clients use the shared gateway with the permissions you give them.

### What you see

Kicker "ONE PUBLIC GATEWAY". Heading "Agent Rocko Server". The line under it: "Models, CLI inference and creative jobs share the authenticated API. Network access keeps private engines internal and the local app available."

The panel heading is "Network and model access". While the first read runs, a progress bar is labeled "Reading actual server state". Until that read returns, and whenever it has failed and left no snapshot: "Server controls are unavailable in this composition. Refresh to inspect the service status." A failed change says the service error, or "Request failed. Refresh before repeating a change with an unknown outcome."

**Unified gateway** prints "Local app: <url>", then either "Network API: <url> (<state>)" or "Network access is off. The local app remains available." It also prints "OpenAI chat base URL: <url>" and the line "Models, CLI inference and creative jobs share this gateway. TTS, Omni, Comfy, editor jobs and outputs use the documented native /api/v1 routes. Private engine ports stay internal." A last error is shown when the snapshot has one. **Download network trust certificate** appears only when the snapshot includes a certificate, and saves `agent-rocko-network-ca.pem`. **Download standalone Python API client** saves the filename the service returns. The note under those buttons: "On the other device, trust this certificate and use an Agent Rocko client token. Your hosted-provider keys and CLI logins stay in Rocko."

**Network access** has Access ("Local only" or "HTTPS on my network"), Runtime network interface, and either "This Windows computer's LAN IP" or "Address or DNS name other devices will use". The page prints "The public network port is <n>. Enabling HTTPS keeps the local UI and guardian on loopback." The port comes from the current server snapshot, and the interface menu says "No network interface detected" when none is found. **Find Windows network IP** appears only when Windows forwarding is required, and fills the Windows LAN field with the first address found. An empty result says "No active Windows network with a default gateway was found." **Apply network settings** sends the draft. When forwarding is required, the page says "After enabling HTTPS, allow Windows forwarding once. Windows asks for administrator confirmation. Forwarding and its private-network firewall rule are persistent; remove them here when no longer wanted." Once forwarding exists it adds "Windows forwarding: <state>". **Allow this port through Windows** stays disabled until the gateway state is `ready`. **Remove Windows forwarding** stays disabled until a certificate is present. Both wait up to 150 seconds.

**CLI models available to other apps** says installed portable CLIs have independent default routes, and that routes sharing a CLI and login profile share capacity. The panel opens with "Each installed CLI has a default connection. Add a model ID for another choice. Connections using the same CLI account share its capacity. Your main and reviewer connections remain available." A configuration error from the service is printed under it. Each route is a fieldset titled with its id ("New CLI route" while the id is blank): Route ID, CLI (Codex, Grok, or Claude), Login profile (Primary or Review), and "Model ID or configured-default". The disclosure "Context and capacity" holds "Declared context tokens", "Shared profile capacity", "Call timeout in seconds", and "Reasoning effort (blank uses CLI default)". **Remove this route** drops that draft row. **Add CLI model route** is disabled at 64 routes. A new row starts as `cli-model-<n>`, Codex, Primary, model `configured-default`, 32768 context tokens, capacity 1, timeout 180 seconds, and a blank reasoning effort. **Save CLI routes** writes the list. Each saved status line reads "<route>: <state>; <free>/<total> shared profile slots; global provider limit <n or not composed>; login checked on request." The closing line is "All calls also need global CPU/RAM/provider admission. Provider-budget changes in Settings apply at restart; a larger route capacity cannot bypass that budget."

While a change is in flight, inputs on the panel are disabled and the progress label is the operation name ("Applying network settings", "Saving explicit CLI model routes", and the Windows wait sentences above).

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Refresh server status | Rereads `/server`. Edits you have not applied or saved stay in the form; only Apply network settings and Save CLI routes replace the drafts from the server | Disabled while a request is in flight |
| Download network trust certificate | Saves the snapshot certificate | Hidden until the snapshot includes one |
| Download standalone Python API client | Saves the client file the service returns | Disabled while a request is in flight |
| Access, interface, and public address | Edit the network draft | Disabled while a request is in flight |
| Find Windows network IP | Fills the Windows LAN field from the first detected address | Only when Windows forwarding is required. Disabled while busy |
| Apply network settings | Sends `network.configure` | Disabled while busy |
| Allow this port through Windows | Sends `windows.apply` | Disabled while busy, and until state is `ready` |
| Remove Windows forwarding | Sends `windows.remove` | Disabled while busy, and until a certificate exists |
| Add CLI model route | Appends one draft route | Disabled while busy, and at 64 routes |
| Save CLI routes | Sends the route list | Disabled while busy |

This page does not create a client token. That control is on Clients.

### What happens next

Routes for the capability list. Clients for who may call. Documentation for the schema. Settings → System is the security link on Clients, not a button on this page.

### Requires

The local service. The page looks at the one ingress. It does not open a second one. Private engine ports stay off the page.

### Source read

- `app.js` · `renderApiServer`
- `server-access-panel.js`
- `config/product/agent-rocko.json`

## Routes

> **In plain words.** A searchable list of everything the API can do. **Use it to:** find a capability and see the permissions it needs. Meant for people building integrations. **Next:** Documentation for examples.

Route: `#/api/routes`
Section: System / API
Renderer: `app.js` · `renderApiRoutes` and its snapshot
Opened from: the Routes tab

### What this page is for

Searchable capabilities and the generated OpenAPI, on the same ingress. Filter state starts on `uiState.api`: route query, availability, and authorization. The page title is "Find an API". Its description says to search installed APIs and inspect their required permissions, request fields and supported actions, and that API identifiers are kept verbatim for integration work.

### What you see

The header kicker is "LIVE APPLICATION-SERVICE CATALOG", the title is "Routes and capabilities", and the line is "Find an API, check whether it is available, and see its required permissions and supported actions." While the catalog is loading: "Reading the capability catalog...". On failure: "The API catalog is unavailable." The prefix groups for the summary are in chapter 12. The full schema stays on Documentation.

### Controls

Search is labeled "Search all capabilities". The placeholder is "Capability, route, summary, or scope". The query applies on change and on Enter. It matches the capability id, summary, required scopes, and each route method and path.

Availability offers All, Available, Degraded, and Unavailable. "This UI session" offers All, Authorized, and Not authorized. Both redraw immediately. **Refresh** in the header rereads the catalog.

The summary line is "<n> shown of <m> bounded capabilities." Request bound and Response bound are shown as B, KiB, MiB, and so on, or "Unavailable". A card kicker is the route methods joined with " · ", or "NO ROUTE". The title is the capability id, and the card's summary line sits under it. The chip is the availability word when this session is authorized, and "scope required" when it is not. A closed disclosure titled **Routes, limits and permissions** lists each method and path, then Lifecycle, Confidence, Request bound, Response bound, Scopes ("None" when empty), and Modes, and ends with the trait chips, when the catalog says so: "events", "cancel", "dry run", and "idempotent". No row is a link.

An empty filter says "No capability matches these filters." A later read error keeps the last catalog and prints the error above it.

### What happens next

Open Govern, a studio page, or Documentation yourself. This grid does not build an "open in" link.

### Requires

The application-service catalog. `api-client.js` is how the UI validates that catalog.

### Source read

- `app.js` · `renderApiRoutes`
- `api-client.js`
- `inventory/capabilities.json`
- `contracts/product/agent-rocko-openapi-v1.json` for the count check, not for a paste

## Clients

> **In plain words.** Access for other apps. **Use it to:** create or revoke a remote client and copy its address and token. A new token is shown only once. **Next:** Documentation for how to use it.

Route: `#/api/clients`
Section: System / API
Renderer: `app.js` · `renderApiClients`, `renderApiClientsSnapshot`
Opened from: the Clients tab

### What this page is for

The local session's access, then create or revoke a scoped remote client. The page intro says provider keys stay private and a new Agent Rocko client token is shown once. The page title is "Connect another client"; its description says to find connection information and examples for apps using Agent Rocko, and to copy the address and credentials appropriate to that client’s access.

### What you see

Kicker "SCOPED REMOTE ACCESS". Heading "Clients and authorization". The line is "See the local session's access, then create or revoke scoped remote clients below. Provider keys stay private; a new Agent Rocko client token is shown once." While loading: "Reading authorization truth...". On failure with nothing retained: "Client authorization is unavailable." plus the error.

**Local UI session** (kicker "FIRST-PARTY BROWSER") says the browser session is loopback-only, host-bound, same-origin, CSRF-protected, and separate from remote Bearer credentials. Facts: Authorized capabilities, Capabilities outside this session, Effective scopes, and "Provider keys displayed", which the renderer sets to 0.

**Capability-derived access** (kicker "EFFECTIVE UI SCOPES") lists the scopes of authorized capabilities as chips, sorted, inside a closed disclosure titled "<n> permissions". With none: "No discovered scopes". The note says "Remote clients receive only explicitly issued scopes and may use the same documented routes independently of the Agent Rocko harness." Buttons: **Explore API connections**, **Open documentation**, and **Security settings** (`#/settings/system`).

Under that grid the same server panel opens in clients mode. Its heading is "Remote client access". It still shows Unified gateway, including the certificate and Python-client downloads. It does not show Network access or the CLI route editor. Those stay on Server.

**Connect another app** starts from Client name / ID `my-app`, Access "Chat and models", and "Expires after days (0 means no expiry)" at 30. "Client limits and scopes" holds "Requests per minute", starting at 120, and "Concurrent requests", starting at 8. The days field is converted to seconds when the token is issued, so 0 means no expiry. Access choices are Chat and models, Creative tools and outputs, Full public API access, and Choose exact scopes. The first two use a fixed list of scopes, limited to those the service currently advertises. Chat and models is `models:invoke`, `capabilities:read`, `contracts:read`, and `system:read`. Creative tools and outputs is the TTS, Omni, Comfy, video-editor, media, artifact, and operation scopes (`tts:invoke`, `tts:manage`, `omni:invoke`, `omni:manage`, `comfy:invoke`, `comfy:manage`, `comfy:bridge`, `vme:projects`, `vme:timeline`, `vme:render`, `media:finish`, `media:process`, `artifacts:read`, `artifacts:manage`, `operations:read`, `operations:control`) plus the same three read scopes as the first. Under the disclosure "Client limits and scopes", the scope list is printed for those presets. Full access uses every advertised scope. Choose exact scopes shows a checkbox per advertised scope. **Create client token** issues that selection.

The new token is a read-only text area labeled "New Agent Rocko client token", under "Save this token now" and "It is shown once and is not kept in browser storage or chat." **Copy client token** uses the clipboard. If that fails: "Select and copy the token above; clipboard access is unavailable." **Dismiss token** clears it from the page. Do not put the token in a screenshot or in this book.

Each existing client shows its name as a heading and "Revoked: <scopes>" or "Issued: <scopes>". **Revoke this client** appears only while it is not revoked.

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Security settings | Opens `#/settings/system` | — |
| Explore API connections | Opens `#/api/routes` | — |
| Open documentation | Opens `#/api/documentation` | — |
| Create client token | Issues a scoped token and shows it once | Disabled while a request is in flight |
| Copy client token | Copies the token still on screen | Only while that token is shown |
| Dismiss token | Removes the token from the page | Only while that token is shown |
| Revoke this client | Revokes that client name | Disabled while busy. Hidden after revoke |
| Refresh server status | Rereads server state and the client list | Disabled while busy |

### What happens next

Security settings opens Settings → System. Explore API connections and Open documentation stay inside API. Server is where network access and CLI routes are edited.

### Requires

The capability catalog for the session cards, and `/server` plus the client list for the panel below.

### Source read

- `app.js` · `renderApiClients`, `renderApiClientsSnapshot`
- `server-access-panel.js`

## Documentation

> **In plain words.** The in-app reference for programmers. **Use it to:** read schemas, request examples, and error and event formats. Most users never need it. **Next:** Routes.

Route: `#/api/documentation`
Section: System / API
Renderer: `app.js` · `renderApiDocumentation`
Opened from: the Documentation tab

### What this page is for

The in-app reference for Codex, other tools, and remote programs that use the same ingress. Live OpenAPI, examples, and error and event contracts. Query state starts as `uiState.api.docsQuery`. The page title is "API documentation"; its description says to explore generated schemas and request examples, and that these are technical definitions used by both the UI and remote clients.

### What you see

The header kicker is "GENERATED FROM LIVE SERVICE DEFINITIONS", the title is "API documentation", and the line is "Explore API documentation and examples generated from the same definitions the app uses." While loading: "Reading generated contracts...". On failure: "Generated API documentation is unavailable." The Documentation tab presents the generated contract and examples; use it for the current full schema.

### Controls

The filter is "Filter routes and examples". The placeholder is "Path, operation, capability, or example". It applies on change and on Enter, and it is the same `docsQuery` a capability deep link can set. Facts beside it: OpenAPI (the version number), Public paths, Request examples, and Public schemas. A route row matches the filter on its method, path, operation id, summary, or capability id. An example matches on its id, title, capability id, path, or method, not on its note text.

Routes are headed "Routes (<n>)" under "OPENAPI 3.1". The rows sit in a closed disclosure titled "Browse <n> route definitions". Each row is method, path, capability id, and the summary or operation id. Only `GET` and `POST` are listed. An empty filter says "No public route matches this filter."

Examples are headed "Examples (<n>)" under "BOUND AND VERSIONED". The list sits in a closed disclosure titled "Browse <n> examples". Each example is a disclosure titled with its title and "METHOD path". The body is the example note, or the capability id, then the query and payload as JSON. There is no separate copy button. An empty filter says "No example matches this filter."

**Contract integrity** is a closed disclosure titled "Contract versions and integrity". Inside it (kicker "CONTRACT INTEGRITY") the heading is the package version and lists OpenAPI SHA-256, Examples SHA-256, OpenAPI bytes, and Examples bytes, with sizes shown as B, KiB, MiB, and so on. The failure line for a missing document is "Generated API documentation is unavailable." plus the error. This snapshot has no second validation sentence.

### What happens next

A reader builds a client against the live document. The GUI pages remain the way a person drives the same capabilities by hand.

### Requires

The contract manifest, the OpenAPI document, and the examples file, loaded together.

### Source read

- `app.js` · `renderApiDocumentation`
- `api-client.js`
- `contracts/product/agent-rocko-openapi-v1.json`
- `config/product/api-examples-v1.json`

## Figures worth capturing

- Server with "Network and model access", the live port line, and no certificate body. Caption the port that is printed.
- Routes with the search box and two capability rows from different prefixes. Crop so "<n> shown of <m>" matches the catalog you cite.
- Clients with scopes visible, before any token is created. Include Security settings. If a token was issued, dismiss it before the shot.
- Documentation with the "Browse <n> examples" disclosure and one example open, and the search box visible. Leave the JSON as the app shows it. Do not add it to the book.

Older evidence of the route table included a runtime-source notice. Recapture a clean frame before it goes in the book.
