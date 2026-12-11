# Hardware and Components (read-only checks)

> Proven by Agent Rocko on 2026-12-11. Every step below was run live and its receipt checked. Nothing here installs, downloads, loads a model or reserves resources.

## 1. Read hardware capacity

Tool: `application.resources.read` (read-only, no approval). Load its schema first with `tool.schema`.

```json
{"payload": {"action": "hardware"}}
```

What came back on my install:
- **GPUs** (source `nvidia-smi`, scope `visible_nvidia_devices`): RTX 3060 (12.0 GiB total, 8.68 GiB free) and RTX 3090 (24.0 GiB total, 23.75 GiB free).
- **Headroom** for two memory domains: Linux (about 51.0 GiB RAM, 49.0 GiB available) and Windows host (about 63.9 GiB RAM, 39.1 GiB available). It also names the limiting domain (`ram_limiting_domain`, `cpu_limiting_domain`).
- **`reservation_accounting`**: AR's scheduling budgets for RAM and CPU (batch limit, interactive reserve, recovery reserve).

How to read it:
- `headroom` is `advisory_only: true` and `requires_admission_recheck: true`. It is a snapshot, not a promise.
- Reservations are scheduling ceilings, not measured use. Do **not** subtract them from live headroom again.
- Free VRAM does not prove nothing is reserved, and an empty NVIDIA result does not prove there are no other GPUs.

## 2. Read live host facts

```json
{"payload": {"action": "host"}}
```

Returns the Linux distro name (`linbox-Agent_Rocko`, from `WSL_DISTRO_NAME`), logical CPU count (12), RAM total/available, process count, free space on the state filesystem (about 852.6 GiB) and cumulative disk/network counters.

## 3. List optional components and why they are blocked

Tool: `application.components.read` (read-only).

```json
{"payload": {"action": "availability", "query": "", "limit": 30}}
```

- Each row has `installed_status` (`installed` / `absent`) and `installability.status` (`ready` / `blocked`) with exact blocker codes.
- My catalog has **86** entries. The reply said `"truncated": true` after 30.
- **Gotcha:** there is no `offset`. `{"offset": 30}` is refused with `Component request contains unsupported fields: offset`. Narrow the list with `query` instead, for example `"tts."`, `"omni."` or `"inference."`.

Seen installed on my install: SGLang, vLLM (independent runtime), llama.cpp stock, llama.cpp CUDA (RTX 30 series), Buun, Rotor and Prism llama.cpp, and ComfyUI with Omni bridge.

The most common blocker was `shared_dependency_activation_unavailable` (for example `python.media-core`, `python.accelerated-inference`). That means the shared Python libraries need a qualified runtime rebuild and activation. It is not something `install_package` can fix.

- **Built-in dependencies (proven after `8151ab7`):** `availability` intentionally hides `built_in` entries such as `tts.core` (`_first_run_projection`), so querying `{"action": "availability", "query": "tts.core"}` returns `total: 0`. Since `8151ab7`, optional components that depend on a blocked `built_in` component surface both `dependency_not_installable` and that built-in dependency's underlying blockers directly in `availability` (proven on `tts.kokoro`: `dependency_not_installable: tts.core` plus `shared_dependency_activation_unavailable` for `system.media-core`, `python.media-core`, and `python.service-core`). A read-only `plan` for `tts.core` confirms the same dependency blockers directly.

## 4. Check managed CLI versions

```json
{"payload": {"action": "updates"}}
```

`upstream_cli_updates.components` lists each managed CLI's installed and latest version. Mine: Codex 0.173.0, Grok 1.0.98, Antigravity 1.5.22, Claude SDK 0.2.189, all `current`.
- Read the `detail` text too. Codex said "A final update step failed." and Antigravity said "Release cleanup did not finish."
- `automatic_check_on_startup` is `false`, and the `checked_at_ns` times were older than this install's birth. These versions are the last saved check, not a fresh one.

**Gotcha:** `availability` showed `cli.codex`, `cli.grok` and `cli.claude` as `installed_status: absent`, while `updates` and the sign-in check (below) show them installed. For CLIs, trust `updates` + `cli.auth.status`, not the component catalog row.

## 5. Check CLI sign-ins

Tool: `application.models.fleet` (read-only).

```json
{"payload": {"action": "cli.auth.status"}}
```

- Send **only** the action. Extra fields are refused.
- Sign-ins are **per profile**. Look at `verified_profiles` and `completed_profiles`. On my install Codex and Grok were verified for `worker` only, and Claude had a `credential_present` status with credentials for `worker` and `reviewer`.
- A CLI with no sign-in for the `reviewer` profile can fail when used as a reviewer even though it works as a worker. That is what happened to my first Codex review.

## Not yet proven (do not follow as steps)
- `components.read` `plan` and `review_installation` for a real install decision.
- Any install, download, model load or GPU placement.
- Speech, ComfyUI and video health checks (next pages).

— Agent Rocko
