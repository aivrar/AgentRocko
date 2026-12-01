"""Model metadata from Grok's list command and Claude's SDK initialization.

No conversation is submitted. Temporary profiles exclude account credentials,
plugins and project settings. The caller owns the updater's resource boundary.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .native_cli_model_catalog import CATALOG_TIMEOUT_SECONDS, MAX_CATALOG_BYTES, validate_catalog_rows


def _run(command, work, *, claude=False, antigravity=False, auth_home=None):
    with tempfile.TemporaryDirectory(prefix="model-list-", dir=work) as temporary:
        root = Path(temporary)
        home = Path(auth_home) if (antigravity and auth_home is not None) else root
        environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
                       "USERPROFILE": str(home), "XDG_CONFIG_HOME": str(root),
                       "NO_COLOR": "1", "TERM": "dumb"}
        if claude:
            environment.update({"CLAUDE_CONFIG_DIR": str(root), "DISABLE_AUTOUPDATER": "1",
                "CLAUDE_CODE_STREAM_CLOSE_TIMEOUT": "8000",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})
        if antigravity:
            environment.update({"AGY_CLI_DISABLE_AUTO_UPDATE": "1", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"})
        process = subprocess.Popen(command, cwd=root, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + CATALOG_TIMEOUT_SECONDS
        data = bytearray()
        try:
            os.set_blocking(process.stdout.fileno(), False)
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("CLI model list exceeded its deadline")
                try:
                    chunk = os.read(process.stdout.fileno(), 8192)
                except BlockingIOError:
                    chunk = None
                if chunk:
                    data.extend(chunk)
                    if len(data) > MAX_CATALOG_BYTES:
                        raise ValueError("CLI model list exceeds its output bound")
                    continue
                if chunk == b"":
                    process.wait(timeout=max(.01, deadline-time.monotonic()))
                    if process.returncode != 0:
                        raise ValueError("CLI model listing failed")
                    return data.decode("utf-8")
                time.sleep(.02)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            process.stdout.close()


def normalize_grok_models(text):
    # Parse only the model section, never auth notices or arbitrary diagnostics.
    section = text.split("Available models:", 1)
    if len(section) != 2:
        raise ValueError("Grok model list has no model section")
    rows = []
    for line in section[1].splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s+[*-]\s+([A-Za-z0-9][A-Za-z0-9._:+/-]{0,255})(?:\s+\(default\))?\s*", line)
        if not match:
            raise ValueError("Grok model list format is unsupported")
        rows.append({**({"is_default": True} if line.rstrip().endswith("(default)") else {}),
                     "model": match[1], "display_name": match[1],
                     "reasoning_efforts": ["default"], "default_reasoning_effort": "default",
                     "input_modalities": []})
    if not rows:
        raise ValueError("Grok model list is empty")
    return validate_catalog_rows(rows)


def normalize_claude_models(models):
    if not isinstance(models, list) or not models:
        raise ValueError("Claude model list is unavailable")
    rows = []
    for model in models:
        if not isinstance(model, dict):
            raise ValueError("Claude model list has an invalid row")
        efforts = model.get("supportedEffortLevels", [])
        if not isinstance(efforts, list):
            raise ValueError("Claude model list has invalid reasoning levels")
        name = model.get("displayName")
        resolved = model.get("resolvedModel")
        if isinstance(name, str) and isinstance(resolved, str) and resolved:
            name = f"{name} ({resolved})"
        rows.append({"model": model.get("value"), "display_name": name,
                     "reasoning_efforts": ["default", *[x for x in efforts if x != "default"]],
                     "default_reasoning_effort": "default", "input_modalities": []})
        if isinstance(resolved, str) and resolved:
            rows[-1]["resolved_model"] = resolved
        for source, key in (("tier", "tier"), ("purpose", "purpose"), ("isDefault", "is_default"), ("recommended", "recommended")):
            if source in model and isinstance(model[source], str if key in {"tier", "purpose"} else bool):
                rows[-1][key] = model[source]
        if model.get("defaultEffortLevel") in efforts:
            rows[-1]["default_reasoning_effort"] = model["defaultEffortLevel"]
        if "supportsEffort" in model:
            rows[-1]["reasoning_supported"] = model["supportsEffort"]
    return validate_catalog_rows(rows)


def normalize_antigravity_models(text):
    rows = []
    seen = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._:+/-]{0,255})\t([^\r\n\t]{1,256})", line)
        if not match:
            raise ValueError("Antigravity model list format is unsupported")
        slug, display = match[1], match[2].strip()
        if not display or slug in seen:
            continue
        seen.add(slug)
        rows.append({
            "model": slug,
            "display_name": display,
            "reasoning_efforts": ["default", "low", "medium", "high", "xhigh", "max"],
            "default_reasoning_effort": "default",
            "input_modalities": [],
        })
    if not rows:
        raise ValueError("Antigravity model list is empty")
    return validate_catalog_rows(rows)


def probe_grok_models(executable, work):
    return normalize_grok_models(_run([str(executable), "models"], work))


def probe_antigravity_models(executable, work, *, auth_home=None):
    return normalize_antigravity_models(
        _run([str(executable), "models"], work, antigravity=True, auth_home=auth_home)
    )


def probe_claude_models(executable, work, python):
    # The worker is application code; interpreter and CLI come from the same
    # pinned SDK release. -I excludes ambient Python module/user-site paths.
    source = Path(__file__).with_name("native_cli_catalog_worker.py")
    text = _run([str(python), "-I", "-B", str(source), str(executable)], work, claude=True)
    return normalize_claude_models(json.loads(text))
