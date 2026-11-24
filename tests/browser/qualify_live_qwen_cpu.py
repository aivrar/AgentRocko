"""Qualify one bounded Qwen GGUF route through the native Agent Rocko UI.

The caller owns an already-running Agent Rocko desktop process whose WebView2
was started with CDP on loopback.  This script never launches another browser.
The exact qualified stock llama.cpp archive is CPU-only; GPU qualification must
use a separately locked GPU-capable runtime rather than claiming acceleration.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import psutil
from playwright.sync_api import Page, sync_playwright

from qualify_full_ui import open_primary_workspace, require, wait_for_route


REPOSITORY = "bartowski/Qwen3.8-27B-GGUF"
REVISION = "f0eec4a4bb4975114a030d048952d83c0a53c034"
FILENAME = "Qwen3.8-27B-Q4_K_M.gguf"
SHA256 = "e103abf9d914d1d7b2f2592f055f2759a71195c350a01c135f71aaae86bca52b"
INSTANCE_ID = "qwen3.8-27b-q4-k-m"
SERVED_MODEL_ID = "bartowski/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q4_K_M"
ROLE_LABELS = (
    "Orchestrator",
    "Planner",
    "Worker",
    "Coder",
    "Researcher",
    "Reviewer",
    "Browser",
    "Media",
    "Auxiliary",
    "Verification",
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    parser.add_argument("--capacity", type=int, default=1)
    parser.add_argument("--load", action="store_true")
    parser.add_argument("--infer", action="store_true")
    return parser.parse_args()


def field(page: Page, label: str):
    locator = page.get_by_label(label, exact=False)
    require(locator.count() == 1, f"Expected one {label!r} field, found {locator.count()}")
    return locator


def configure(
    page: Page,
    *,
    capacity: int,
) -> None:
    require(1 <= capacity <= 64, "Qwen route capacity must be between 1 and 64")
    field(page, "Engine preset").select_option("local.llama-cpp-stock")
    field(page, "GGUF source").select_option("huggingface_file")
    values = {
        "Instance ID": INSTANCE_ID,
        "Served model ID": SERVED_MODEL_ID,
        "Private worker port": "18500",
        "Concurrent capacity": str(capacity),
        "Shared context tokens": "4096",
        "Repository ID": REPOSITORY,
        "Exact commit revision": REVISION,
        "Repository filename": FILENAME,
        "Verified file SHA-256": SHA256,
        "CPU millicores": "2000",
        "RAM MiB": "28672",
        "Process slots": "1",
        "Disk read MiB/s": "0",
        "Disk write MiB/s": "0",
        "Network receive MiB/s": "0",
        "Network send MiB/s": "0",
        "Threads": "2",
    }
    for label, value in values.items():
        field(page, label).fill(value)
    field(page, "Batch size").select_option("512")
    for role in ROLE_LABELS:
        control = page.locator("label.status-chip").filter(has_text=role).get_by_role(
            "checkbox"
        )
        require(control.count() == 1, f"Expected one {role} role control")
        control.check()
    field(page, "Enable tool template").check()
    field(page, "Reasoning mode").select_option("auto")


class ResourceSampler:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.samples: list[dict[str, float | int]] = []

    def start(self) -> None:
        psutil.cpu_percent(interval=None)
        self._thread.start()

    def stop(self) -> dict[str, float | int]:
        self._stop.set()
        self._thread.join(timeout=5)
        require(not self._thread.is_alive(), "Resource sampler did not stop")
        require(bool(self.samples), "Resource sampler captured no samples")
        return {
            "sample_count": len(self.samples),
            "peak_cpu_percent": max(float(item["cpu_percent"]) for item in self.samples),
            "minimum_available_ram_bytes": min(
                int(item["available_ram_bytes"]) for item in self.samples
            ),
            "peak_used_ram_bytes": max(
                int(item["used_ram_bytes"]) for item in self.samples
            ),
        }

    def _run(self) -> None:
        while not self._stop.wait(0.5):
            memory = psutil.virtual_memory()
            self.samples.append(
                {
                    "observed_at_ns": time.time_ns(),
                    "cpu_percent": psutil.cpu_percent(interval=None),
                    "available_ram_bytes": int(memory.available),
                    "used_ram_bytes": int(memory.used),
                }
            )


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[dict[str, object]] = []
    load_body: dict[str, object] | None = None
    inference_body: dict[str, object] | None = None
    resources: dict[str, float | int] | None = None

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
        pages = [page for context in browser.contexts for page in context.pages]
        page = next((item for item in pages if "10190" in item.url), None)
        require(page is not None, "Agent Rocko WebView2 exposed no product page")
        require(
            page.url.startswith(("http://localhost:10190/", "http://127.0.0.1:10190/")),
            f"Unexpected native product origin: {page.url}",
        )
        page.on(
            "console",
            lambda message: console_errors.append(message.text)
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "response",
            lambda response: bad_responses.append(
                {"status": response.status, "url": response.url}
            )
            if response.status >= 400
            else None,
        )

        open_primary_workspace(page, "models", "Models", narrow_navigation=False)
        page.locator("#tab-models-load").click()
        wait_for_route(page, "models", "load")
        page.get_by_role("button", name="Review load", exact=True).wait_for(
            timeout=30_000
        )
        configure(
            page,
            capacity=args.capacity,
        )
        require(field(page, "Stable GPU reservations").is_disabled(), "Stock CPU runtime exposed GPU reservations")
        require(field(page, "GPU layers").is_disabled(), "Stock CPU runtime exposed GPU layers")
        require(field(page, "GPU layers").input_value() == "0", "Stock CPU runtime did not fix GPU layers at zero")
        require(field(page, "Tensor split").is_disabled(), "Stock CPU runtime exposed tensor split")
        review = page.get_by_role("button", name="Review load", exact=True)
        with page.expect_response(
            lambda response: urlparse(response.url).path == "/api/ui/v1/models/fleet",
            timeout=30_000,
        ) as review_info:
            review.click()
        review_response = review_info.value
        review_body = review_response.json()
        require(review_response.status == 200, f"Load review returned HTTP {review_response.status}")
        require(review_body.get("ok") is True, "Load review was rejected")
        load_button = page.get_by_role("button", name="Load reviewed route", exact=True)
        load_button.wait_for(timeout=30_000)
        review_text = page.locator("section.models-preflight").inner_text()
        require("Runtime\nllama_cpp / stock" in review_text, "Review lost stock runtime identity")
        require("Model size\n16.6 GiB" in review_text, "Review lost exact Qwen model size")
        require("Automatic download\nNo" in review_text, "Review claimed a model download")
        require("Automatic install\nNo" in review_text, "Review claimed an engine install")

        if args.load:
            field(page, "I reviewed this exact plan and want to load the model route").check()
            sampler = ResourceSampler()
            sampler.start()
            print("Native Qwen load submitted; resource sampling is active.", flush=True)
            try:
                with page.expect_response(
                    lambda response: urlparse(response.url).path
                    == "/api/ui/v1/models/fleet",
                    timeout=600_000,
                ) as load_info:
                    load_button.click()
                load_response = load_info.value
                load_body = load_response.json()
                require(
                    load_response.status == 200,
                    f"Reviewed Qwen load returned HTTP {load_response.status}",
                )
                require(load_body.get("ok") is True, "Reviewed Qwen load was rejected")
            finally:
                resources = sampler.stop()
            route = (load_body or {}).get("result", {}).get("route", {})
            require(route.get("state") == "ready", "Loaded Qwen route is not ready")
            require(route.get("published") is True, "Loaded Qwen route was not published")
            require(route.get("private_endpoint_exposed") is False, "Private worker endpoint leaked")

        if args.infer:
            page.locator("#tab-models-playground").click()
            wait_for_route(page, "models", "playground")
            page.get_by_label("Callable model ID", exact=False).wait_for(
                timeout=30_000
            )
            field(page, "Callable model ID").select_option(
                "local.qwen3.8-27b-q4-k-m"
            )
            field(page, "System instruction").fill(
                "You are a deterministic Agent Rocko qualification probe."
            )
            page.get_by_label("Prompt", exact=True).fill(
                "Reply with exactly AR-QWEN-OK and nothing else."
            )
            field(page, "Session identity").fill("native-qwen-direct-probe")
            # Qwen3.8 may account for a short internal reasoning prefix even when
            # the requested visible answer is tiny.  Keep this bounded while
            # leaving enough room for the complete qualification token.
            field(page, "Maximum output tokens").fill("128")
            field(page, "Temperature").fill("0")
            page.get_by_role("button", name="Review exact request", exact=True).click()
            field(page, "Run this exact direct inference request").check()
            run = page.get_by_role("button", name="Run direct inference", exact=True)
            with page.expect_response(
                lambda response: urlparse(response.url).path
                == "/api/ui/v1/models/inference",
                timeout=600_000,
            ) as inference_info:
                run.click()
            inference_response = inference_info.value
            inference_body = inference_response.json()
            require(
                inference_response.status == 200,
                f"Direct Qwen inference returned HTTP {inference_response.status}",
            )
            require(inference_body.get("ok") is True, "Direct Qwen inference was rejected")
            content = (
                inference_body.get("result", {})
                .get("result", {})
                .get("content", "")
            )
            require("AR-QWEN-OK" in content, "Direct Qwen response lost the probe token")
            page.locator("section.creator-result-panel").last.wait_for(timeout=30_000)

        screenshot_target = (
            page.locator("section.creator-result-panel").last
            if args.infer
            else page.locator("section.models-preflight")
        )
        screenshot_target.scroll_into_view_if_needed()
        page.screenshot(path=str(args.screenshot), full_page=False, animations="disabled")
        require(not console_errors, f"Console errors: {console_errors}")
        require(not page_errors, f"Page errors: {page_errors}")
        require(not bad_responses, f"Bad HTTP responses: {bad_responses}")
        evidence = {
            "schema_version": 1,
            "qualification": "native-qwen-gguf-bounded-cpu-load",
            "started_at_ns": started_at_ns,
            "completed_at_ns": time.time_ns(),
            "controlled_surface": "native-agent-rocko-webview2",
            "created_external_browser": False,
            "codex_used": False,
            "model": {
                "repository_id": REPOSITORY,
                "revision": REVISION,
                "filename": FILENAME,
                "sha256": SHA256,
            },
            "launch_controls": {
                "instance_id": INSTANCE_ID,
                "capacity": args.capacity,
                "context_tokens": 4096,
                "cpu_millicores": 2000,
                "ram_mib": 28672,
                "threads": 2,
                "batch_size": 512,
                "gpu_layers": 0,
                "gpu_reservations": [],
                "roles": [item.lower() for item in ROLE_LABELS],
            },
            "review": review_body.get("result"),
            "load": None if load_body is None else load_body.get("result"),
            "inference": (
                None if inference_body is None else inference_body.get("result")
            ),
            "resources": resources,
            "diagnostics": {
                "console_errors": console_errors,
                "page_errors": page_errors,
                "bad_responses": bad_responses,
            },
            "screenshot": str(args.screenshot.resolve()),
        }
        args.evidence.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
