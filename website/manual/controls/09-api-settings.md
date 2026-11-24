# API and Settings controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/api/server

File: `src/agent_rocko/ui/app.js`

### `renderApiServer` · line 8063

## #/api/routes

File: `src/agent_rocko/ui/app.js`

### `renderApiRoutes` · line 8207

**Client calls**

- discover


### `renderApiRoutesSnapshot` · line 8092

**Headings**

- Reading the capability catalog...
- The API catalog is unavailable.

## #/api/clients

File: `src/agent_rocko/ui/app.js`

### `renderApiClients` · line 8269

**Client calls**

- discover


### `renderApiClientsSnapshot` · line 8214

**Headings**

- Reading authorization truth...
- Client authorization is unavailable.
- Local UI session
- Capability-derived access

## #/api/documentation

File: `src/agent_rocko/ui/app.js`

### `renderApiDocumentation` · line 8387

**Client calls**

- manifest
- openApi
- examples


### `renderApiDocumentationSnapshot` · line 8276

**Headings**

- Reading generated contracts...
- Generated API documentation is unavailable.

## #/settings/general

File: `src/agent_rocko/ui/app.js`

### `renderGeneralSettings` · line 1040

**Headings**

- Welcome guide
- One settings home, with explicit scope

## #/settings/appearance

File: `src/agent_rocko/ui/app.js`

### `renderAppearance` · line 8443

**Buttons**

- Reset appearance

**Headings**

- Choose the workspace character

## #/settings/intelligence|creation|system|advanced

File: `src/agent_rocko/ui/settings-workspaces.js`

### `createRenderer` · line 577

**Buttons**

- Refresh

**Client calls**

- updates
- panel
- readEffective
- discover
- firstRun
- state
- capabilities
- readTelemetryStorage
- reportError
- readHarnessStorage
- manifest

## #/settings/accounts

File: `src/agent_rocko/ui/connector-accounts.js`

### `createConnectorAccountsPanel` · line 131

**Headings**

- Accounts

**Client calls**

- status
- manage

## #/settings/system updates

File: `src/agent_rocko/ui/runtime-update-panel.js`

### `createRuntimeUpdatePanel` · line 14

**Accessible names**

- Submitting runtime update request
- Checking runtime release metadata

**Client calls**

- request

## #/settings/storage

File: `src/agent_rocko/ui/host-storage-panel.js`

### `createHostStoragePanel` · line 69

**Buttons**

- Review cache cleanup
- Clear browser cache

**Headings**

- Desktop browser cache


### `createArtifactBudgetPanel` · line 4

**Buttons**

- Inspect budgets
- Save budgets

**Headings**

- Saved media budgets


### `createSpeechCachePanel` · line 105

**Buttons**

- Review caches
- Clear reviewed files

**Headings**

- Speech temporary files
