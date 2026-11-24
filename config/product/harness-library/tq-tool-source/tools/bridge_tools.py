"""Bridge tools: GPU status, service management, presets.
Wraps existing bridge infrastructure so the agent can manage models and GPUs."""
import json
import logging
import os

from agent.agent_tools import register_tool

log = logging.getLogger("bridge.tools.bridge_tools")

# Tier 9 (T9-2 / M-dead-2): legacy service-start/stop tools. The
# fleet controller (``fleet_load_model`` / ``fleet_unload_model``) is
# the supported path now; these direct wrappers predate fleet, lack
# its port-allocation + GPU-routing logic, and several profile
# denylists explicitly block them. Gate behind ``TQ_LEGACY_SERVICE_TOOLS=1``
# so a fresh agent doesn't even see them in its tool list. Operators
# who depend on them (e.g., custom scripts calling /api/agent/tools)
# opt in via env, which keeps the sharp edges available without
# surprising new setups.
_LEGACY_SERVICE_TOOLS_ENABLED = os.environ.get(
    "TQ_LEGACY_SERVICE_TOOLS", "").strip().lower() in ("1", "true", "yes", "on")


@register_tool(
    "check_gpus",
    "Check GPU status — VRAM usage, temperature, and availability. "
    "Use this to determine if there's room to load a new model.",
    category="system",
)
def check_gpus() -> str:
    """Return GPU status from nvidia-smi."""
    from bridge_common import detect_gpus
    gpus = detect_gpus()
    if not gpus:
        return "No GPUs detected (nvidia-smi not available)"
    lines = []
    for g in gpus:
        free = g["vram_total"] - g["vram_used"]
        pct = (g["vram_used"] / g["vram_total"] * 100) if g["vram_total"] > 0 else 0
        lines.append(
            f"GPU {g['id']}: {g['name']} — "
            f"{g['vram_used']}MB / {g['vram_total']}MB ({pct:.0f}% used, {free}MB free) "
            f"temp={g['temp']}C"
        )
    return "\n".join(lines)


if _LEGACY_SERVICE_TOOLS_ENABLED:
    @register_tool(
        "start_model_service",
        "DEPRECATED: Use fleet controller instead. Start an inference service "
        "(load a model). Services started here are registered in fleet for "
        "visibility but fleet-native start is preferred. Gated behind "
        "TQ_LEGACY_SERVICE_TOOLS=1; unsupported for new agents.",
        category="system",
        parallel_safe=False,
    )
    def start_model_service(service_name: str, cmd: str, distro: str = "") -> str:
        """Start a model service in WSL. Deprecated: prefer fleet controller."""
        log.warning("start_model_service is deprecated — prefer fleet controller. "
                    "service=%s", service_name)
        # Validate command before passing to service layer
        from shared.service_base import validate_cmd_base
        err = validate_cmd_base(cmd)
        if err:
            return json.dumps({"error": f"Command validation failed: {err}"})
        from bridge_common import DISTRO
        from shared.service_facade import start_service
        distro = distro or DISTRO
        result = start_service(service_name, cmd)
        return json.dumps(result)


    @register_tool(
        "stop_model_service",
        "DEPRECATED: Use fleet controller instead. Stop a running inference "
        "service (unload a model). Gated behind TQ_LEGACY_SERVICE_TOOLS=1.",
        category="system",
        parallel_safe=False,
    )
    def stop_model_service(service_name: str) -> str:
        """Stop a running service. Deprecated: prefer fleet controller."""
        log.warning("stop_model_service is deprecated — prefer fleet controller. "
                    "service=%s", service_name)
        from shared.service_facade import stop_service
        result = stop_service(service_name)
        return json.dumps(result)


@register_tool(
    "list_presets",
    "List saved model configuration presets. Each preset contains a known-good "
    "model launch configuration.",
    category="system",
)
def list_presets() -> str:
    """List available presets."""
    import os
    from bridge_common import _script_dir
    presets_file = os.path.join(_script_dir, "presets.json")
    if not os.path.exists(presets_file):
        return "No presets saved yet."
    try:
        with open(presets_file, encoding="utf-8") as f:
            presets = json.load(f)
        if not presets:
            return "Presets file is empty."
        lines = []
        for name, config in presets.items():
            lines.append(f"  {name}: {json.dumps(config)[:200]}")
        return f"{len(presets)} preset(s):\n" + "\n".join(lines)
    except (OSError, json.JSONDecodeError, AttributeError, TypeError) as e:
        return f"Error reading presets: {e}"


@register_tool(
    "service_status",
    "Check the status of running inference services (which models are loaded).",
    category="system",
)
def service_status() -> str:
    """Check status of all services."""
    from shared.service_facade import get_all_services
    services = get_all_services()
    if not services:
        return "No services running."
    lines = []
    for name, info in services.items():
        status = info.get("status", "unknown")
        log_lines = info.get("log_lines", 0)
        lines.append(f"  {name}: {status} (logs: {log_lines} lines)")
    return "\n".join(lines)
