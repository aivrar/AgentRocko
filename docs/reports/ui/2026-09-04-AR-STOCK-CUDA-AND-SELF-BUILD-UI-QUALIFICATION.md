# Agent Rocko stock CUDA and self-build UI qualification

Date: 2026-09-04

## Outcome

The optional upstream/vanilla llama.cpp CUDA runtime was built from the exact
upstream b10621 commit, closed over its required CUDA user-space libraries,
and qualified locally without replacing the existing CPU-only component. A
real Qwen3.8 27B Q4 model was loaded on the RTX 3090 and returned the requested
visible answer `CUDA` through llama.cpp's OpenAI-compatible chat endpoint.

The native Agent Rocko WebView2 UI was then used to inspect its implementation
graph and exercise the managed self-build flow. Awareness, gap assessment, and
candidate proposal succeeded. The prepare step exposed a real JSON transport
bug: a nanosecond timestamp used in the proposal hash was emitted as a JSON
number, which JavaScript rounded beyond `Number.MAX_SAFE_INTEGER`. The backend
correctly rejected the changed hash instead of accepting a corrupted request.
The source now emits the hash-critical timestamp as an exact decimal string,
accepts that representation through preparation, and keeps legacy integer
input compatibility. Focused Python and JavaScript regression coverage was
added.

The already-running installed product predates that source fix. Consequently,
this pass does not claim that the native UI completed preparation or promoted
its own candidate. AR self-build is intentionally candidate-only and must not
mutate the active process in place. The corrected source must enter the next
deliberate portable build before the same native UI flow can finish honestly.

## CUDA component truth

- Component: `inference.llama-cpp.stock-cuda`
- Source: upstream llama.cpp release b10621, commit
  `c1d0e7a004015f23bc0233470b747b596f29b264`
- Build: Release, shared libraries, CUDA and CUDA flash attention enabled,
  Ampere architecture 86, native-host tuning disabled
- Compile concurrency: reduced and capped at two jobs under observed host load
- Runtime tree: 13 regular files, 833,908,672 bytes
- Runtime RPATH: `$ORIGIN`
- Dynamic library check: no unresolved libraries after the temporary CUDA
  toolchain was purged
- Host-common driver boundary: `/usr/lib/wsl/lib/libcuda.so.1`
- CPU fallback: preserved separately as `inference.llama-cpp.stock`
- Portable publication: not claimed; no upstream Linux CUDA release artifact
  exists for this pinned release and no fabricated download URL was introduced

The exact build recipe is
`artifacts/qa/llama-cpp-cuda/stock-cuda-build-recipe.json`. Closed file hashes
and machine-readable results are in
`artifacts/qa/llama-cpp-cuda/stock-cuda-qualification.json`.

## Real inference result

- Model: `bartowski/Qwen3.8-27B-GGUF`, `Qwen3.8-27B-Q4_K_M.gguf`
- Model size: 17,772,537,440 bytes
- Assigned device: RTX 3090 by stable UUID; the unrelated RTX 3060 workload was
  not touched
- Private listener: `127.0.0.1:18563`
- Context: 4,096 tokens; one slot; all model layers offloaded
- Health: `ok`
- Prompt: `Respond with exactly the single word CUDA.`
- Visible response: `CUDA`
- Measured generation: 35.61 tokens/second
- Peak observed assigned-GPU memory: 16,893 MiB
- Shutdown: server stopped, listener closed, process absent, and assigned GPU
  returned to 0 MiB

## Native UI self-awareness evidence

The live native UI reported Python 3.14.7, no default venv, harness enabled,
27 capsules, six unified domains, and self-build available. It assessed
`inference.llama-cpp.stock-cuda` against the CPU fallback, optional CUDA, and
stock-upstream requirements and correctly found a gap. Screenshots and the
captured UI state are under `artifacts/qa/llama-cpp-cuda/`.

The UI also showed an inaccurate positive implementation-integrity label when
the graph had generation zero and had not yet been refreshed. That display is
now truthful and has an explicit refresh action.

## Sub-orchestrators during a build

Sub-orchestrators are allowed to run while another build is active:

- The user can explicitly start one from the orchestration UI.
- The main/CEO orchestrator can create and delegate to one when its authority
  and the operation plan allow it.
- Each sub-orchestrator receives a scoped role, authorities, context,
  mailbox/work state, durable operation identity, and its own keyed canvas.
- Parallelism does not mean unbounded process creation. CPU-, RAM-, GPU-, and
  provider-heavy work is admitted by the global resource broker; work that
  cannot safely fit is queued or throttled.
- The manual CUDA compiler run in this qualification was outside the AR broker,
  so it was explicitly lowered to a two-job cap when host load was observed.

This preserves useful concurrency without recreating the resource leak and
machine-collapse failure mode that the project rules prohibit.

## Cleanup and warnings

The temporary compiler packages, CUDA development packages, package cache, and
exact temporary llama.cpp source/build directory were removed. The deleted
source/build cache is not locally recoverable, but the exact upstream commit
and complete recipe make it reproducible. The installed runtime and downloaded
test model were retained.

Agent Rocko was stopped through its native UI at the end of the pass. The
native window/CDP target closed before Playwright could consume the shutdown
response body, so no clean-receipt claim is made for this final stop. Independent
post-stop checks found no AgentRocko or AgentRockoRuntime process, no listener
on 10190, 9229, or 18563, and no llama-server process. The assigned RTX 3090
remained at 0 MiB; unrelated RTX 3060 use was left alone.

Upstream compilation produced two GCC 12 bounds-analysis warnings in untouched
initializer-list code; all affected objects linked. NCCL was absent, which only
limits multi-GPU optimization and was outside this deliberate single-GPU test.
OpenSSL was absent, so the private local test server had no HTTPS support; AR's
local application boundary does not require public TLS for this qualification.

## Next boundary

Do not begin the Buun/TurboQuant/TCQ, Rotor/RotorQuant, or Prism/Bonsai fork
work until this vanilla CUDA result and the honest self-build limitation above
are reviewed. The next portable build should include the timestamp and UI truth
fixes, after which the native UI self-build prepare/candidate flow should be
repeated before any promotion.
