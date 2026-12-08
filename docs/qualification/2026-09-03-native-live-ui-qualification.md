# Native live UI qualification checkpoint — 2026-09-03

This checkpoint records the first broad live qualification of the actual
Agent Rocko Windows application and its attached WebView2. It does not describe
an external Chrome surrogate. The product remained one Linux distro, one
public application ingress on port 10190, and one direct CPython 3.14.7 without
a venv. Port 9229 was enabled temporarily only so Playwright could control the
native WebView during qualification.

## Accepted UI coverage

- The current UI source suite passes **225/225** tests.
- The native full-UI pass visited all **53/53** declared routes, exercised all
  **nine** themes, performed **42** safe representative control interactions,
  and observed **109** application requests with no bad response, console
  error, page error, or request failure. Rapid switching covered 12 primary
  navigation clicks and 46 local-tab clicks without multiple active tabs,
  horizontal overflow, or reserved-state leakage.
- Dropdown, typed input, spinner, confirmation, exact-identity, abort,
  navigation, and route-variable contracts are covered by the 225-test client
  gate. Effectful live checks were kept separate from no-effect control checks.
- The native application screenshots were inspected at original resolution.
  The final Qwen stopped-state, VME-to-Video-Editor handoff, Grok completed work,
  and full-UI views are readable and show no clipping or layout collision.

Authoritative records are
`2026-09-03-native-full-ui.json`,
`2026-09-03-native-full-ui.png`, and
`2026-09-03-native-qwen-release-reconciled.png` in this directory.

## Grok role execution

The native UI ran Grok in every requested model-authored role without Codex:

- master/default orchestration: `grok-4.6`;
- sub-orchestrator chat: `grok-4.6`, exact response recorded;
- worker: `grok-4.6`;
- independent reviewer: `grok-4.5`.

The worker and reviewer completed the same managed operation, the reviewer
approved, and the final operation had two completed jobs, zero failed jobs,
zero indeterminate jobs, and no leaked resource ownership. No goal was created.
See `2026-09-03-native-grok-all-roles.json` and its PNG.

## Exact Qwen3.8 27B Q4 result

The exact downloaded model is:

- repository: `bartowski/Qwen3.8-27B-GGUF`;
- revision: `f0eec4a4bb4975114a030d048952d83c0a53c034`;
- file: `Qwen3.8-27B-Q4_K_M.gguf`;
- bytes: 17,772,537,440;
- SHA-256:
  `e103abf9d914d1d7b2f2592f055f2759a71195c350a01c135f71aaae86bca52b`.

The native UI reviewed and loaded generation 6 with capacity 5, exact model and
runtime identities, one contained worker, no automatic download, no automatic
install, no private endpoint exposure, and no shell. Direct native Qwen
inference had already returned the exact expected response. The qualified
llama.cpp b10621 runtime is CPU-only; its observed prompt ingestion was about
0.69 tokens/second under concurrent host load. Repeating a full worker/reviewer
operation on that same CPU runtime would have been a long timing exercise, not
new route proof, so it was deliberately not repeated.

The first interactive release found a real bounded-stop race: the large worker
crossed the supervisor's first stop verification window, then exited, but the
interactive release returned 503 and projected `stop_failed`. Product shutdown
already had an exact identity-aware fallback for this condition. Interactive
release now uses that same fallback, emits a recovery event, and commits the
stopped route only after exact cleanup. The focused fleet gate passes 11/11,
Ruff passes, and Python compilation passes. A clean native restart reconciled
the exact route to stopped, unpublished, zero processes, zero invocations, no
private listener, and no failure code. See
`2026-09-03-native-qwen-role-reload.json` and
`2026-09-03-native-qwen-release-reconciled.json`.

The user has authorized both detected GPUs for later AR qualification. That
authorization does not turn an unqualified donor CUDA build into an AR runtime.
The donor TQ CUDA llama build is old and does not match its donor repository
head, so it was not imported during UI testing. The next true Qwen performance
step is an exact qualified GPU llama.cpp component, not a longer CPU timeout.

## Real creative flow

The unified shared media Python graph was installed into the current
development distro with NumPy 2.4.6 and SciPy 1.18.1, without a venv or second
Python. The stable portable recovery candidate was not mutated.

The native VME flow passed end to end:

1. all 51 style recipes, five finish profiles, and exact numeric ranges were
   validated;
2. a no-effect plan selected the NumPy backend and performed no download;
3. an exact 176,444-byte RIFF/WAVE artifact was produced;
4. the artifact appeared in Media Library, loaded and unloaded in Player,
   passed into Canvas with a working bounded audio preview, and passed into the
   Video Editor.

The flow found and repaired two real defects. Content-addressed reuse could
return an immutable artifact originally created by an earlier operation; the
client now validates the new operation-owned artifact reference instead of
incorrectly requiring the immutable manifest's creator operation to change.
First-load VME capabilities and style reads are now sequential so the cold
registry is initialized once rather than raced by two parallel requests.
Focused VME UI tests pass 11/11. The live flow produced no bad responses,
console errors, page errors, or request failures. Its 148 resource samples had
zero host samples at or above 90% CPU, 48.49% mean host CPU, 72.9% peak host
CPU, 1.03% mean AR-native CPU, 0.92% mean `vmmem` CPU, and at least 47.48 GB
available RAM. See `2026-09-03-native-vme-media-flow.json` and its PNG.

TTS, Omni/Comfy inference engines, and additional creative models remain
honestly unavailable until their exact AR optional components are qualified.
Their UI control contracts and routes were exercised, but no pending donor
engine was presented as installed and no unqualified model was downloaded.

## Launch and ownership facts

For live native development qualification, launch the guardian with `--gui`.
The Grok executable values are already Linux interop paths and must cross
`WSLENV` without `/p` path translation:

`/mnt/c/Users/<user>/.grok/bin/grok.exe`

Use `grok-4.6` for worker/chat and `grok-4.5` for reviewer. Do not use `--help`
or `--status` as read-only probes on the generic runtime host: they are product
arguments and can create another instance. Guardian read-only state uses the
dedicated guardian control argument when explicitly needed.

Every AR-owned process created during launch correction was identified by
exact PID and command line, stopped, and followed by a cold named-distro
restart. The native Stop Everything receipt reported zero active leases, zero
active process bindings, no registered survivors, and no cgroup survivors.
The final running application owns only ingress 10190 and temporary test CDP
9229; model listener 18500 is absent. A final resource snapshot showed 21.46
MiB across the guardian/runtime host processes, 1.48 GiB `vmmem`, and 45.51
GiB free host RAM. GPU 1 (RTX 3090) was idle; GPU 0 activity was desktop/WebView
graphics rather than an AR model-compute process.

The final native Stop Everything request completed with HTTP 200. Its durable
receipt was clean across 13 participants with zero active leases, zero active
process bindings, no worker/process/cgroup survivors, no model-harness
exchange, and no remaining browser or model-download worker. The native window
closed before attached Playwright could deserialize the response body, so the
same authoritative receipt was read from the tell-all operation log. Guardian
exit code was zero. Final cleanup left no AR host process, no 10190/9229/18500
listener, no running WSL distribution, and no `vmmem` process.

This checkpoint does not claim all optional engines are installed, that the
retained portable contains the newly installed development-only media graph,
or that a qualified GPU inference component already exists.
