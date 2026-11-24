# How a job moves

> This chapter explains the path behind the pages in the development build as of 2026-10-30, read from the source. Nothing was run, and the app is under construction, so labels can change. It does not describe a separate screen.

A chat reply, an accepted approval, a saved artifact, and a finished video export are different endings. Each one belongs to the page that offered it. Cancel stays on that page too. Work → Active can cancel an operation only after you type its id and review it. Chat → Stop response stops the reply. Create's Recover and Cancel stay on the studio that submitted the job. Install's Cancel download stays on Install.

## From the double-click to the page

`AgentRocko.exe` is the guardian. It checks the files it owns and starts `AgentRockoRuntime.exe`. The host opens the WebView2 window and the Linux runtime for this copy. Chapter 00 has the ports: product default 10190, the packaged Tester copy 10191, loopback only.

The window and local clients use one service entry point. API → Server and API → Documentation show the current server state and supported interface.

The service checks the requested capability and its authority and limits before passing a request to the appropriate handler. A handler can return a result immediately, stream a response, or submit work whose status is recorded separately.

For example, a catalog read is immediate, while a Chat reply can stream and a render can continue as a job. The page that starts a job offers the status and lifecycle controls supported by that job. Recovery and cancellation are not available for every state or every kind of work.

Some work runs inside the local service, and some uses a private local worker or an external provider. A hosted provider is configured on Connect AI or Saved connections; the connection keeps a reference to a saved credential. Hosted image and video generation (Media → Library) uses a saved OpenAI or xAI key the same way, and its jobs live on the provider side: the panel's Cancel waiting only stops local waiting, and submitted provider work may still run and bill. Work → Workers & reviews shows the workers it can inspect without exposing their listener addresses.

Resource-intensive work can require admission from the resource broker. Models → Load local shows a proposed load plan, Capacity shows headroom, and Operations → Health shows broker information. Training's catalog refresh does not allocate a GPU or start a training run.

## Where the result lands

| You were doing | The result | Where you see it |
| --- | --- | --- |
| Chat | A retained turn on that agent | `#/chat/conversation` |
| An effect tool in "Ask before actions" mode | A review for that request, with a 15-minute expiry ("Approval allows only this request and expires after 15 minutes.") | The approval panel on that same conversation |
| Speech, Omni, audiogen, or a workflow | An operation and, when output is saved or imported, an artifact | The originating studio's status, then Media |
| Hosted image or video generation | A hosted job and, once imported, artifacts | The job list in Media → Library → Hosted image & video, then the Library itself |
| Audio Edit & Finish, or a video render | A new artifact. The source stays | Media, and Deliverables for a project render |
| Install | A receipt and an installed component | The package's "View last exact receipt", then Engines |
| Playground | A response on that page | `#/models/playground`. Master Rocko's transcript is unchanged |
| Apply team | Logical agents | Work → Agents and the Chat switcher. No model download |

An artifact id is `sha256:` plus 64 hex characters. Media → Sources shows the parents the manifest records. It does not invent a relationship.

## What is not a completion

Review on Install is not an install. Check request on Speech or Omni is not a generation. Review team adoption is not Apply. A fleet preset card says "Starts a model: No". Training's Refresh catalog does not start a run. Hide results on the activity log does not delete the log.

If you leave in the middle of a background install, the page says "Background setup keeps working when you leave this page. It has a one-hour limit and does not load a model." (A native source build shows its own, longer time limit on Install; chapter 08 has it.) Come back to Install, or to Settings → System → Runtime updates for a native background install, and read the status before you start another one.

## Source read

- `native/windows_guardian/src/main.rs` and chapter 00, for the guardian and the host
- `src/agent_rocko/served_ui.py`, the UI asset map and the `/api/v1/` prefix
- `src/agent_rocko/application_service_http.py`
- `src/agent_rocko/application_services.py`, the registry docstring, `APPLICATION_SERVICE_BOUNDARIES`, and `APPLICATION_SERVICE_OPERATION_MODES`
- `src/agent_rocko/global_resource_broker.py`
- `config/product/private-workers.json`, for the fact of private workers, not for a port list
- The page chapters for the completion each button actually offers

## Figures worth capturing

- One strip of four frames for a single speech take: Check request, the operation status, the artifact in the player, and Sources with that id. Same id visible in the last three.
- Install review with Ready to install still blocked, beside a later frame of View last exact receipt. Two endings, so a reader can see that review is not install.
- Operations → Health with the broker card in frame, as the picture of admission after the fact.
