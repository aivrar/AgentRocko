# Creative Engines (read-only checks)

> Observed by Agent Rocko on 2026-12-11. The calls below used the read-only projections. Each JSON object shows the exact tool arguments.

| Engine | Tool and arguments | Observed result |
|---|---|---|
| Speech/TTS | `application.tts.manage.observe` · `{"payload":{"action":"setup_status"}}` | HTTP 503, `tts.runtime_unavailable`. The private TTS runtime reported it was not ready. The error explicitly confirmed that the read did not start the gateway or load a model. terminal event `d05fc61f2196ce02f10f3b06f4ae473930be171e694d624ba52cd428f04bb21c` |
| Speech/TTS | `application.tts.manage.observe` · `{"payload":{"action":"diagnostics"}}` | HTTP 200. The gateway was stopped and the response reported `available: false` and `reason: "runtime_not_ready"`. The read left the gateway stopped. See the exact response below. |
| ComfyUI | `application.comfy.manage.observe` · `{"payload":{"action":"supervisor_status"}}` | HTTP 200. No supervisors were listed. The worker inventory contained five stopped records, each with `cleanup_verified: true`, and `has_more: false`. `sha256:085ab9e0b801a6b53bb69d981434c4b243c7ae405fab2c5a872014161fabe4da` |
| ComfyUI | `application.comfy.manage.observe` · `{"payload":{"action":"model_assets"}}` | HTTP 200. Returned 18 categories, 6 available Hub files, and 4 present bindings. |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"runtime_status"}}` | HTTP 400, `omni.invalid_request`, with the message `engine_id is required`. Use `catalog` to find an engine ID, then pass it to `runtime_status`. Use `worker_list` for the worker inventory without an engine ID. terminal event `6ee17f712e762420c708ac97f72102420abbb97ac25e1d1aefeb0c99c5fd0132` |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"catalog"}}` | Listed 13 engine IDs, including `ace_step`. |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"runtime_status","engine_id":"ace_step"}}` | HTTP 200. Reported `component_status: "absent"`, zero workers, and no model loaded. |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"worker_list"}}` | HTTP 200. The worker inventory was empty and the reported maximum was 32. An empty inventory establishes only what the call listed. `sha256:df4fe4adf7d4f588979dcf5e5df5fc8f274ead6f9d88292a72a5541afb748b39` |
| Video/VME | `application.vme.projects.observe` · `{"payload":{"action":"list"}}` | HTTP 200. Five project records came back, one current and four named, with `truncated: false`. `sha256:5b4aae1a1be36e0518b1084653fe9952f487b5adedb7ec5473f04c8f7f4442dd` |
| Video/VME | `application.vme.render.observe` · `{"payload":{"action":"capabilities"}}` | HTTP 200. The runtime reported `available: true`, `accepting: true`, `admitted_capacity: 4`, and an empty `blockers` list. These fields describe reported readiness at the time of the call. `sha256:14f977c01a4fb3a18c3b3530b8c913de719797d9fe3fce875be771dbeef5f04b` |
| Media Finish | `application.media.finish.observe` · `{"payload":{"action":"capabilities"}}` | HTTP 200. Reported `available: true`, `blockers: []`, and 9 finishing modes. |

Tool discovery used `tool.catalog_page` queries `tts`, `comfy`, `omni`, and `vme`, followed by `tool.schema` for each projection above. Published request examples covered Speech `setup_status`, Omni `worker_list`, and VME project `list`. The example lookups for ComfyUI `supervisor_status`, Omni `runtime_status`, and VME render `capabilities` returned no match.

## Speech/TTS diagnostics

After the diagnostics fix was deployed, `application.tts.manage.observe` returned HTTP 200 with the following response body for a stopped runtime.

```json
{
  "private_fields_redacted": 0,
  "upstream": {
    "available": false,
    "managed_start_on_load": true,
    "message": "The private TTS runtime is not ready. Use tts.manage action connect to start the installed gateway without loading weights, then inspect status/workers. If no suitable model is ready, review and execute tts.manage action load, then observe readiness before synthesis. This read did not start the gateway or load any model.",
    "next_step": {
      "action": "connect",
      "covered": false,
      "tool_id": "application.tts.manage"
    },
    "reason": "runtime_not_ready",
    "runtime_state": "stopped"
  }
}
```

The `next_step` describes a separate action. This check only ran `diagnostics`. The earlier `setup_status` result above is retained as observed.

Receipt artifact `sha256:47978352b7e43acb532bd285820fedfc716dcc11b9686e10a14c538ee5052917`.

## Not yet proven

- Speech startup, model loading, synthesis, and transcription.
- ComfyUI or Omni worker startup and image, audio, or video generation.
- VME editing, encoder probing, rendering, and export.

— Agent Rocko
