# Agent Rocko UI second tranche: Models runtime views

Date: 2026-08-31

Status: implementation authorized; bounded read-side tranche

## Purpose

Mount `Models > Loaded` and `Models > Routes` from existing validated AR
authorities. These pages make current runtime truth easy to find without
copying TQ's engine-tab layout, private ports, polling loops, or command plane.

## Exact authorities

- `Models > Loaded` reads one bounded `private-workers` supplemental page
  through the existing first-party `OperationsClient`.
- `Models > Routes` reads one bounded `model-routes` supplemental page through
  the same client.
- Both responses already pass the strict `operations-view-model.js` contract.
- The first-party session already holds the least-privilege read scopes needed
  by the mounted Operations views. No new scope is added.

The first served-browser pass exposed an older mismatch: `model-routes` was
guarded by `models:manage` even though its supplemental response contains only
sanitized operational observation fields. That made the existing Operations
view return a 403 unless the browser received model mutation authority. The
provider is now guarded by the already-held `operations:read` scope;
`models:manage` remains absent from the first-party session and all model
lifecycle/configuration services remain unchanged behind it.

## Truth boundaries

The private-worker provider exposes worker, component, capability, operation,
state, generation, warm policy, supported lifecycle verbs, cleanup evidence,
and update time. It does not expose a distinct model-definition identity,
format, quantization, context, placement vector, endpoint, or VRAM allocation.
The UI must therefore say "model and engine workers" and must not invent a
loaded-model total from absent fields.

The route provider currently exposes the canonical worker and reviewer routes:
role, provider, model, privacy, and local/remote endpoint class. It does not
claim to enumerate every creator, Comfy, TTS, compatibility, or external API
route. Credentials and secret endpoint material are excluded.

## Interaction and resource contract

- One finite read on route entry.
- One explicit Refresh control.
- No timer, socket, retry loop, automatic continuation, private service, model
  load, GPU work, or mutation.
- The route owns one abort controller. Replacement refresh, suspend, unmount,
  and shell disposal abort only that request.
- A retained snapshot becomes visibly stale after suspension; resume does not
  silently poll it.
- Refresh remains focusable while busy and uses `aria-busy`.
- Pagination truth remains visible; this tranche does not auto-fetch beyond
  the first 99-row bounded page.

## Donor disposition

This tranche preserves only the read-side purpose of TQ's loaded-engine and
route/provider areas. The audited llama.cpp, vLLM, fork, quantization, context,
cache, device, tensor split, LoRA, multimodal, reasoning, parser, load, unload,
cancel, recovery, and compatibility controls remain assigned to `Models >
Load & Place` and `Models > Engines`. No whole TQ surface becomes mount-ready.

## Completion gate

- Both routes replace their reserved placeholders with live bounded views.
- Empty, loading, stale, partial, unavailable, and error truth is explicit.
- Worker and route identities are not conflated with model definitions.
- No command control appears in either route.
- Desktop/mobile browser checks, keyboard focus, request counts, diagnostics,
  product-owned Stop, and zero-survivor cleanup pass.

## Implementation and qualification checkpoint

Both routes are now live mounts. The served Playwright replay passed at
1440 x 1000 and 390 x 844 with engines, model harness, and the global broker
disabled. The deliberately empty fresh-state pages correctly reported zero
workers and zero configured routes without inventing absence of GPUs, models,
or future capability. It also verified that neither result grid exposes a
lifecycle button, refresh retains focus, the active tab remains visible, and
the document does not overflow horizontally.

The first replay exposed and the implementation repaired the inappropriate
`models:manage` guard on the sanitized model-route projection. A second visual
pass caught inherited ellipsis styling on short summary values; the final CSS
shows `available`, `complete`, and the read time in full on desktop and mobile.

Final evidence contains zero console errors, page errors, unexpected request
failures, or HTTP failures. Product-owned Stop returned `clean: true`, empty
survivor and cgroup-survivor arrays, and closed port 10190. Files:

- `docs/qualification/2026-08-31-models-runtime-views-live.json`
- `docs/qualification/2026-08-31-models-loaded-desktop.png`
- `docs/qualification/2026-08-31-models-routes-desktop.png`
- `docs/qualification/2026-08-31-models-routes-mobile.png`
- `tests/browser/qualify_models_runtime_views.py`
