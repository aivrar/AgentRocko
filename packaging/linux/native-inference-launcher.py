#!/usr/bin/env python3
"""AR-owned tqLLM / released Magnitude ICN launcher; standard library only."""

import argparse
import json
import os
import re
from pathlib import Path
import signal
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


def validate_magnitude_allocation(allocation, *, expected_gpu, vram_bytes, ram_bytes):
    """Validate the released API's CUDA and optional `system` RAM domains."""
    if not isinstance(allocation, dict):
        raise ValueError("allocation must be an object")
    context = allocation.get("contextWindowTokens")
    domains = allocation.get("memoryDomains")
    if type(context) is not int or not 512 <= context <= 2097152:
        raise ValueError("context allocation is invalid")
    if not isinstance(domains, list) or not 1 <= len(domains) <= 2:
        raise ValueError("memory domain inventory is invalid")
    gpu_domains = {expected_gpu}
    if isinstance(expected_gpu, str) and expected_gpu.startswith("cuda:"):
        try:
            gpu_domains.add("device-memory:uuid:" + uuid.UUID(expected_gpu[5:]).hex)
        except ValueError:
            pass  # Older opaque test/device IDs have only their exact name.
    budgets = {"gpu": vram_bytes, "system": ram_bytes}
    seen = set()
    for row in domains:
        if not isinstance(row, dict):
            raise ValueError("memory domain must be an object")
        domain = row.get("memoryDomainId")
        if domain == "system":
            identity = "system"
        elif isinstance(domain, str) and domain in gpu_domains:
            identity = "gpu"
        else:
            raise ValueError("unknown or duplicate memory domain")
        if identity in seen:
            raise ValueError("unknown or duplicate memory domain")
        seen.add(identity)
        amounts = [row.get(key) for key in ("modelBytes", "contextBytes", "computeBytes", "auxiliaryBytes")]
        if any(type(value) is not int or value < 0 for value in amounts):
            raise ValueError("memory accounting must contain non-negative integers")
        budget = budgets[identity]
        if type(budget) is not int or budget < 0 or sum(amounts) > budget:
            raise ValueError("host RAM allocation exceeds its reservation" if domain == "system"
                             else "GPU allocation exceeds its reservation")
    if "gpu" not in seen:
        raise ValueError("selected GPU allocation is missing")
    return context


def magnitude_allocation_diagnostic(allocation):
    """Only recognized domain IDs and numeric counters, never arbitrary prose."""
    domains = allocation.get("memoryDomains", []) if isinstance(allocation, dict) else []
    if not isinstance(domains, list):
        return []
    result = []
    for row in domains[:4]:
        if not isinstance(row, dict):
            continue
        domain = row.get("memoryDomainId")
        safe = {"id": domain if isinstance(domain, str) and re.fullmatch(r"system|cuda:[A-Za-z0-9-]{1,80}|device-memory:uuid:[0-9a-f]{32}", domain) else "unrecognized"}
        for key in ("modelBytes", "contextBytes", "computeBytes", "auxiliaryBytes"):
            value = row.get(key)
            safe[key] = value if type(value) is int and 0 <= value <= 2**63-1 else None
        result.append(safe)
    return result


def arguments():
    parser = argparse.ArgumentParser()
    for name in ("model", "model-id", "gpu", "state"):
        parser.add_argument("--" + name, required=True)
    for name in ("port", "context", "capacity", "vram-budget-mib"):
        parser.add_argument("--" + name, type=int, required=True)
    parser.add_argument("--kv", choices=("q8",), default="q8")
    parser.add_argument("--gpu-reserve-mib", type=int, default=2048)
    parser.add_argument("--prefill-chunk", type=int, default=256)
    parser.add_argument("--gemm-rows", type=int, default=2048)
    parser.add_argument("--graph-cache", type=int, default=32)
    parser.add_argument("--max-output-tokens", type=int, default=4096)
    parser.add_argument("--prompt-cache", choices=("on", "off"), default="on")
    parser.add_argument("--reasoning", choices=("on", "off"), default="off")
    parser.add_argument("--reasoning-budget", type=int, default=512)
    parser.add_argument("--draft")
    parser.add_argument("--vocabulary")
    parser.add_argument("--repository")
    parser.add_argument("--revision")
    parser.add_argument("--filename")
    parser.add_argument("--model-view-root")
    parser.add_argument("--load-timeout", type=int, default=900)
    return parser.parse_args()


def launch_tqllm(args, root, environment):
    # Respect the admitted allocation on any GPU size, rather than treating a
    # 2-GiB free reserve as permission to consume the rest of a large GPU.
    observation = subprocess.run(
        [
            "nvidia-smi",
            "--id=" + args.gpu,
            "--query-gpu=memory.total",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    total = int(observation.stdout.strip())
    if not 1 <= args.vram_budget_mib <= total:
        raise RuntimeError("tqLLM reserved VRAM does not match the selected device")
    reserve = max(args.gpu_reserve_mib, total - args.vram_budget_mib)
    command = [
        str(root / "runtime/bin/tqserve"),
        "--model",
        args.model,
        "--host",
        "127.0.0.1",
        "--port",
        str(args.port),
        "--name",
        args.model_id,
        "--context",
        str(args.context),
        "--np",
        str(args.capacity),
        "--kv",
        args.kv,
        "-fitl",
        "off",
        "-fitt",
        str(reserve),
        "-ub",
        str(args.prefill_chunk),
        "--gemm-rows",
        str(args.gemm_rows),
        "--graph-cache",
        str(args.graph_cache),
        "--prompt-cache",
        args.prompt_cache,
        "--max-tokens",
        str(args.max_output_tokens),
        "--reasoning",
        args.reasoning,
        "--reasoning-budget",
        str(args.reasoning_budget),
        "--reasoning-answer-reserve",
        "0",
    ]
    if args.draft:
        if not args.vocabulary:
            raise RuntimeError("tqLLM draft is missing its verified vocabulary")
        command.extend(("-md", args.draft, "--draft-vocab", args.vocabulary))
    print(
        json.dumps(
            {
                "phase": "model_loading",
                "engine": "tqllm",
                "total_context": args.context,
                "capacity": args.capacity,
                "free_reserve_mib": reserve,
            }
        ),
        flush=True,
    )
    os.execve(command[0], command, environment)


def launch_magnitude(args, root, environment):
    state = Path(args.state)
    source = Path(args.model).resolve(strict=True)
    if (
        not args.repository
        or not args.revision
        or not args.filename
        or not args.model_view_root
    ):
        raise RuntimeError("Magnitude requires exact Model Library coordinates")
    if args.model_id != "hf:" + args.repository + "/" + args.filename:
        raise RuntimeError("Magnitude model ID differs from the selected file")
    model_view = Path(args.model_view_root)
    view = (
        model_view
        / "hub"
        / ("models--" + args.repository.replace("/", "--"))
        / "snapshots"
        / args.revision
    )
    link = view / args.filename
    view.mkdir(parents=True, exist_ok=True)
    if model_view.stat().st_dev != source.stat().st_dev:
        raise RuntimeError(
            "Magnitude model view must use the same Linux volume as its weights"
        )
    if link.exists():
        if link.is_symlink() or not os.path.samefile(link, source):
            raise RuntimeError(
                "Magnitude retained model view does not match the selected weights"
            )
    else:
        link.parent.mkdir(parents=True, exist_ok=True)
        os.link(source, link)
    api_version = 1
    meta_json = root / "runtime/ar-runtime-meta.json"
    meta_has_api_version = False
    if meta_json.is_file():
        try:
            meta_doc = json.loads(meta_json.read_text(encoding="utf-8"))
            if isinstance(meta_doc, dict) and type(meta_doc.get("apiVersion")) is int:
                api_version = meta_doc["apiVersion"]
                meta_has_api_version = True
        except Exception:
            pass
    install_json = root / "runtime/installation.json"
    install_arg = install_json
    if install_json.is_file():
        try:
            install_doc = json.loads(install_json.read_text(encoding="utf-8"))
            if isinstance(install_doc, dict):
                if (
                    not meta_has_api_version
                    and type(install_doc.get("apiVersion")) is int
                ):
                    api_version = install_doc["apiVersion"]
                if set(install_doc) - {"schemaVersion", "nativeBuild"}:
                    sanitized = {
                        key: install_doc[key]
                        for key in ("schemaVersion", "nativeBuild")
                        if key in install_doc
                    }
                    sanitized_path = state / "installation.json"
                    sanitized_path.write_text(
                        json.dumps(sanitized), encoding="utf-8"
                    )
                    install_arg = sanitized_path
        except Exception:
            pass
    instance_name = "ar-" + state.name
    command = [
        str(root / "runtime/bin/magnitude-inference"),
        "serve",
        "--bind",
        "127.0.0.1:" + str(args.port),
        "--instance-id",
        instance_name,
        "--installation",
        str(install_arg),
        "--model-store",
        str(model_view if api_version >= 2 else (state / "models")),
        "--cache-root",
        str(state / "cache"),
    ]
    if api_version < 2:
        command.extend(["--hf-cache", str(model_view / "hub")])
    environment.update(
        HOME=str(state),
        XDG_CACHE_HOME=str(state / "cache"),
        XDG_DATA_HOME=str(state / "data"),
        XDG_CONFIG_HOME=str(state / "config"),
    )
    base = "http://127.0.0.1:" + str(args.port)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    child = None
    owned_instance = None
    stopping = False
    deadline = time.monotonic() + args.load_timeout

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True
        raise InterruptedError("native inference stop requested")

    def http(path, payload=None, timeout=5):
        if child is None or child.poll() is not None:
            raise RuntimeError("owned Magnitude process stopped")
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            base + path, data=data, headers={"Content-Type": "application/json"}
        )
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise RuntimeError("Magnitude response exceeded its bound")
            return json.loads(raw) if raw else None

    def pause(phase):
        if stopping or time.monotonic() >= deadline:
            raise TimeoutError(
                "Magnitude " + phase + " exceeded the reviewed load deadline"
            )
        if child.poll() is not None:
            raise RuntimeError("owned Magnitude process stopped during " + phase)
        time.sleep(0.5)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        child = subprocess.Popen(command, env=environment)
        print(
            json.dumps({"phase": "model_inventory", "engine": "magnitude"}), flush=True
        )
        discovery_path = "/api/v1/discovery/models"
        while True:
            try:
                try:
                    result = http(discovery_path)
                except urllib.error.HTTPError as err:
                    if err.code == 404 and discovery_path == "/api/v1/discovery/models":
                        discovery_path = "/api/v1/local-models"
                        result = http(discovery_path)
                    else:
                        raise
                models = result.get("models") if isinstance(result, dict) else None
                selected = [
                    row
                    for row in (models if isinstance(models, list) else ())
                    if isinstance(row, dict) and row.get("id") == args.model_id
                ]
                if any(
                    isinstance(row.get("state"), dict)
                    and row["state"].get("_tag") == "Failed"
                    for row in selected
                ):
                    raise RuntimeError(
                        "Magnitude could not inventory the selected model"
                    )
                available = [
                    row
                    for row in selected
                    if (
                        (
                            isinstance(row.get("state"), dict)
                            and row["state"].get("_tag") == "Ready"
                        )
                        or (discovery_path == "/api/v1/local-models" and "state" not in row)
                    )
                ]
                if len(available) == 1:
                    break
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
            pause("model inventory")
        plan = http(
            "/api/v1/models/"
            + urllib.parse.quote(args.model_id, safe="")
            + "/load-plan",
            {},
        )
        expected_device = "cuda:" + args.gpu.removeprefix("GPU-")
        required = plan.get("requiredMemoryBytes") if isinstance(plan, dict) else None
        device = plan.get("device") if isinstance(plan, dict) else None
        if (
            not isinstance(device, dict)
            or device.get("id") != expected_device
            or type(required) is not int
            or required > args.vram_budget_mib * 1024**2
        ):
            raise RuntimeError(
                "Magnitude load plan exceeds the admitted GPU or VRAM allocation"
            )
        print(
            json.dumps(
                {
                    "phase": "model_loading",
                    "engine": "magnitude",
                    "required_bytes": required,
                    "context": plan.get("contextWindowTokens"),
                }
            ),
            flush=True,
        )
        # A lost response is uncertain admission: observe this same server/model
        # rather than issuing a second load request.
        try:
            http("/api/v1/instances", {"modelId": args.model_id})
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise RuntimeError(
                    "Magnitude refused the model admission request"
                ) from error
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        while True:
            try:
                result = http("/api/v1/instances")
            except OSError as error:
                if stopping or (isinstance(error, urllib.error.HTTPError) and error.code < 500):
                    raise
                pause("model loading")
                continue
            instances = result.get("instances", [])
            if len(instances) > 1:
                raise RuntimeError("Magnitude returned unexpected extra instances")
            if instances:
                instance = instances[0]
                if instance.get("modelId") != args.model_id or not instance.get(
                    "id", ""
                ).startswith("instance-" + instance_name + "-"):
                    raise RuntimeError(
                        "Magnitude instance does not belong to this load"
                    )
                owned_instance = instance["id"]
                lifecycle = instance.get("lifecycle", {})
                if lifecycle.get("_tag") == "Ready":
                    allocation = lifecycle.get("allocation", {})
                    try:
                        validate_magnitude_allocation(allocation, expected_gpu=expected_device,
                            vram_bytes=args.vram_budget_mib * 1024**2,
                            ram_bytes=int(environment.get("AR_HOST_RAM_BUDGET_BYTES", "0")))
                    except ValueError as error:
                        print(json.dumps({"phase": "allocation_rejected", "domains": magnitude_allocation_diagnostic(allocation)}), flush=True)
                        raise RuntimeError(
                            "Magnitude allocation differs from its admitted memory domain: " + str(error)
                        ) from error
                    print(
                        json.dumps(
                            {
                                "phase": "ready",
                                "engine": "magnitude",
                                "instance_id": owned_instance,
                                "allocation": allocation,
                            }
                        ),
                        flush=True,
                    )
                    break
                if lifecycle.get("_tag") in {"Failed", "Stopped"}:
                    raise RuntimeError("Magnitude model load did not reach ready")
            pause("model loading")
        return child.wait()
    finally:
        if child is not None and child.poll() is None:
            if owned_instance is not None:
                try:
                    http(
                        "/api/v1/instances/"
                        + urllib.parse.quote(owned_instance, safe="")
                        + "/stop",
                        {},
                    )
                except (urllib.error.URLError, TimeoutError, OSError):
                    pass
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        if link.exists() and not link.is_symlink() and os.path.samefile(link, source):
            link.unlink()


def main():
    args = arguments()
    root = Path(__file__).resolve().parents[1]
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    environment = {
        **os.environ,
        "LD_LIBRARY_PATH": str(root / "runtime/lib")
        + ":"
        + str(root / "runtime/runtime"),
        "CUDA_VISIBLE_DEVICES": args.gpu,
        "HF_HUB_OFFLINE": "1",
    }
    if Path(__file__).name == "tqllm":
        launch_tqllm(args, root, environment)
    else:
        return launch_magnitude(args, root, environment)


if __name__ == "__main__":
    raise SystemExit(main())
