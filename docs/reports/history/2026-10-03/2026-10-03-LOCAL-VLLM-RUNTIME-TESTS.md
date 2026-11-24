# Local vLLM runtime tests and engine update status

2026-10-03. Follow-up to `2026-10-03-LOCAL-INFERENCE-READINESS.md` and C421–C422.
Evidence: `artifacts/maintenance/local-vllm-enable-20261003/`.

## Result

The existing qualified vLLM wheel ran through AR's fleet, private worker,
containment and resource broker without an app build, pip installation, package
patch or new model download. Four concurrent 16K-configured slots passed with
ordinary KV cache. TurboQuant also started, but one of four workers invented a
file path, so that case is **not qualified as passing**.

These are operator-run runtime/tool-protocol checks on Qwen2.5-0.5B-Instruct,
not autonomous coding or Qwen 27B qualification. The already-downloaded exact
nine-file checkpoint came from Rocko's earlier UI search/review/download run.
These short tool requests and roughly 23 KB evidence requests do not prove four
simultaneous nearly-full 16K prompts. Runtime logs accept max_model_len=16384 and
max_num_seqs=4; the fleet's context_readback is null for this backend.

## Qualified files and registration

The distro already contained vLLM `0.28.0+agentrocko.1`, CPython 3.14.7 and all
11 required roots at their qualified versions. Only `inference.vllm` was absent
from component state. The new explicit maintenance helper:

- verifies the current catalog, exact dependency-group state and direct Python;
- uses SharedPythonGraph's locked-wheel hash/metadata verifier;
- compares all 4,834 vLLM payload files (757,778,057 bytes) to that wheel's RECORD;
- checks the console entrypoint, rejects links/changed/missing files, streams
  bounded file reads and requires an unchanged reviewed digest;
- commits only the vLLM component through the public CAS install transaction.

`registration-review.json` and `registration-applied.json` contain the proof and
before-state. The qualified version/ref/groups were registered at revision 49
from revision 48. No dependency-group records changed. No absent-component guard
was removed, fake build receipt created, or frozen rootfs selection modified.

**This is a maintenance/test registration, not durable installed activation.**
`startup-projection.json` shows that the active immutable build includes the two
required groups but did not select the vLLM component. Normal app startup restores
that selection and clears this registration. The helper and its help text make
this limitation explicit. Enabling vLLM durably still needs a supported component
lifecycle delivery; this run does not claim that delivery happened.

Manual helper, inside the distro with AR's direct Python:

```text
python3 -B <source>/packaging/linux/register_preinstalled_vllm.py --output <new-review.json>
python3 -B <source>/packaging/linux/register_preinstalled_vllm.py --output <new-result.json> --confirm-sha256 <review_sha256>
```

It only registers already-present qualified files; it cannot install or upgrade
an absent/different wheel. Evidence outputs must be new files. No package-manager
operation, listener, model import or product build occurs during verification.

## Two real startup failures fixed in source

1. The newer vLLM runner required UVA, unavailable by default in this WSL setup.
   AR now selects vLLM's supported `VLLM_USE_V2_MODEL_RUNNER=0` on Linux kernels
   whose release identifies WSL. Other hosts and llama.cpp launches are unchanged.
2. The FlashInfer sampler attempted CUDA JIT compilation despite eager mode and
   failed because nvcc/the CUDA toolkit was absent. On Linux, when neither nvcc
   on PATH nor `/usr/local/cuda/bin/nvcc` is available, AR selects the supported
   `VLLM_USE_FLASHINFER_SAMPLER=0` native sampler. Compiler-equipped hosts retain
   vLLM's default. No installed vLLM package was modified.

The two failed runs and full logs are retained separately; the passing retry has
a fresh case/state identity. Neither failure was retried unchanged.

## Actual live results

| Configuration | Startup | Outcome | Peak 3090 use |
| --- | ---: | --- | ---: |
| Ordinary KV, 4 × 16K | 149.2 s | Four exact tool calls and four exact markers; combined 2.61 s | 7,573 MiB |
| Native TurboQuant 4-bit, 4 × 16K | 150.7 s | Three exact tool/marker pairs; fourth call invented `/home/user/workers/worker.py` | 7,635 MiB |

Both runs used the same small checkpoint, GPU memory utilization 0.30, an 8 GiB
VRAM lease, eager mode, disabled prefix caching and the Hermes tool parser.
The fixed GPU allocation means these peak totals do not measure TurboQuant's
per-token storage saving or prove its advantage over ordinary KV.

The failed TurboQuant assertion prevented the probe's outer calls list being
assigned. No evidence was discarded: all seven durable invocations were exported
read-only from AR's real invocation ledger, including the rejected fixture call
and the three completed pairs. No model rerun was needed. Both successful and
TurboQuant invocation databases are retained for independent review. The helper
now captures each failed worker for future runs. `vllm_probe.executed.py`
preserves exactly the script used live; the corrected `vllm_probe.py` was not
rerun against a model merely to improve evidence formatting.

The malformed path was generated by the model; the transport parsed a real
read_file call. No unsafe fixture read was executed. This single comparison does
not establish whether quantization, batching or small-model variability caused
the deviation. Do not replace it with a blanket claim that TurboQuant is broken.

## Cleanup and tests

- Final registration regression file: 12 passed. It covers corruption, missing
  files, links/traversal, changed revision, incompatible version/groups/Python
  graph and preservation of unrelated component records.
- Final runner/cache/launch suite: 73 passed. Ruff is clean.
- Earlier 12/71-case runs overlap these results; do not add them to totals.
- Final source self-audit records five source/test files and exact originals.
  The helper's last changes after its tests were docstrings describing the
  immutable-startup limitation; executable behavior did not change.
- Both fleet shutdowns were clean with zero active processes and leases.
  vLLM's resource tracker warned about one semaphore per successful startup;
  final observation proves the two named semaphores were removed.
- Final own test process count: zero. 3090: zero MiB. 3060 outside workload:
  1,707 MiB; it was not changed or stopped. No global WSL shutdown was issued.
- The small model remains cached; the existing Qwen 27B/projector remain intact.

The first Windows verifier tests caught a path-stat/fstat ctime semantic
difference. Verification now compares each descriptor's ctime consistently and
compares file identity/size/mtime across the descriptor and path. All 12 cases
pass. A byte-edit assertion stopped the first WSL insertion before changing
source; the corrected unique insertion preserves every unchanged line's bytes.

## Engine updates: current capability and remaining work

`optional-components.json` uses qualified targets and `explicit_check` for these
engines. Models → Install/updates compares installed state with those catalog
targets. Qualified native bundles have their reviewed install path; optional
source-build forks require their build/qualification path. CLI startup updaters
are separate, and upstream_cli_updates only supplies CLI upstream checks.

**There is no general inference-engine “install latest upstream” updater today.**
A new llama.cpp/fork/vLLM release is not automatically a qualified target. Runtime
argv, cache formats and the shared Python/CUDA graph must stay compatible. A
vLLM wheel can avoid compilation, but some optional runtime kernels may JIT
compile; this test avoided the FlashInfer sampler's toolkit requirement.

Next, in scope:

1. Durable optional vLLM delivery and a restart check. Do not counterfeit the
   immutable selection or perform an unapproved whole-app build to claim success.
2. Explicit upstream inference-engine update discovery/qualification path, if
   requested; preserve compatibility rather than running unbounded pip upgrades.
3. Measured cold-start reduction: both healthy starts still cost about 150 s.
4. Larger-model/cache quality and near-full context tests when material to the
   intended worker pool. The existing stock/Buun Qwen 27B results remain valid
   and were not rerun. No additional fork was added.

Primary upstream references:

- [vLLM GPU installation and prebuilt wheels](https://docs.vllm.ai/en/latest/getting_started/installation/gpu/)
- [vLLM environment controls](https://docs.vllm.ai/en/stable/configuration/env_vars/)
- Actual installed source: vllm/envs.py, vllm/v1/worker/gpu_worker.py,
  vllm/v1/worker/gpu/buffer_utils.py and vllm/v1/sample/ops/topk_topp_sampler.py.
  Their supported control paths were read before changing AR's launch compiler.
