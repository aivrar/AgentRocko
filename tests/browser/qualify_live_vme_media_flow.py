"""Qualify native VME audio through Media, Canvas, and Video Editor UI paths.

The caller owns an already-running native Agent Rocko WebView2 exposed through
loopback CDP.  This bounded replay uses the in-process NumPy VME renderer; it
does not install components, download models, open another browser, or use a
model provider.
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import psutil
from playwright.sync_api import Page, sync_playwright

from qualify_full_ui import BrowserDiagnostics, require, wait_for_shell


PRODUCT_HOSTS = {"127.0.0.1", "localhost"}
PRODUCT_PORT = 10190


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-endpoint", default="http://127.0.0.1:9229")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    return parser.parse_args()


def product_page(pages: list[Page]) -> Page:
    for page in pages:
        parsed = urlparse(page.url)
        if (
            parsed.scheme == "http"
            and parsed.hostname in PRODUCT_HOSTS
            and parsed.port == PRODUCT_PORT
        ):
            return page
    raise AssertionError("Agent Rocko WebView2 exposed no loopback product page")


def navigate(page: Page, route: str) -> None:
    parsed = urlparse(page.url)
    host = parsed.hostname if parsed.hostname in PRODUCT_HOSTS else "127.0.0.1"
    page.goto(
        f"http://{host}:{PRODUCT_PORT}/#/{route}",
        wait_until="domcontentloaded",
    )
    wait_for_shell(page)


def labeled_control(page: Page, label: str, selector: str):
    shell = page.locator("label.creator-field").filter(
        has=page.locator("span.creator-field-label").filter(
            has_text=re.compile(f"^{re.escape(label)}$")
        )
    )
    exact = shell.locator(selector)
    require(exact.count() == 1, f"Expected one {label!r} {selector} control")
    return exact


def canvas_control(page: Page, label: str, selector: str):
    form = page.locator("form.canvas-editor-form")
    shell = form.locator("label.canvas-editor-field").filter(
        has=page.locator("span.canvas-editor-label").filter(
            has_text=re.compile(f"^{re.escape(label)}$")
        )
    )
    exact = shell.locator(selector)
    require(exact.count() == 1, f"Expected one Canvas {label!r} control")
    return exact


class ResourceSampler:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._logical_cpu_count = max(psutil.cpu_count() or 1, 1)
        self._native_processes: list[psutil.Process] = []
        self._vmmem_processes: list[psutil.Process] = []
        for process in psutil.process_iter(("name",)):
            try:
                name = str(process.info["name"] or "").lower().removesuffix(".exe")
                if name == "agentrocko":
                    self._native_processes.append(process)
                    self._native_processes.extend(process.children(recursive=True))
                elif name in {"vmmem", "vmmemwsl"}:
                    self._vmmem_processes.append(process)
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
        self._native_processes = list({item.pid: item for item in self._native_processes}.values())
        for process in [*self._native_processes, *self._vmmem_processes]:
            try:
                process.cpu_percent(interval=None)
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
        self.samples = 0
        self.host_cpu_samples: list[float] = []
        self.native_cpu_samples: list[float] = []
        self.vmmem_cpu_samples: list[float] = []
        self.peak_cpu_percent = 0.0
        self.minimum_available_ram_bytes = psutil.virtual_memory().available
        self.peak_vmmem_working_set_bytes = 0
        self.peak_native_working_set_bytes = 0

    def start(self) -> None:
        psutil.cpu_percent(interval=None)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(0.25):
            self.samples += 1
            host_cpu = psutil.cpu_percent(interval=None)
            native_cpu = self._process_cpu(self._native_processes)
            vmmem_cpu = self._process_cpu(self._vmmem_processes)
            self.host_cpu_samples.append(host_cpu)
            self.native_cpu_samples.append(native_cpu)
            self.vmmem_cpu_samples.append(vmmem_cpu)
            self.peak_cpu_percent = max(self.peak_cpu_percent, host_cpu)
            self.minimum_available_ram_bytes = min(
                self.minimum_available_ram_bytes,
                psutil.virtual_memory().available,
            )
            self.peak_native_working_set_bytes = max(
                self.peak_native_working_set_bytes,
                self._process_rss(self._native_processes),
            )
            self.peak_vmmem_working_set_bytes = max(
                self.peak_vmmem_working_set_bytes,
                self._process_rss(self._vmmem_processes),
            )

    def _process_cpu(self, processes: list[psutil.Process]) -> float:
        total = 0.0
        for process in processes:
            try:
                total += process.cpu_percent(interval=None)
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
        return total / self._logical_cpu_count

    @staticmethod
    def _process_rss(processes: list[psutil.Process]) -> int:
        total = 0
        for process in processes:
            try:
                total += process.memory_info().rss
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
        return total

    @staticmethod
    def _mean(values: list[float]) -> float:
        return 0.0 if not values else round(sum(values) / len(values), 2)

    @staticmethod
    def _percentile_95(values: list[float]) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = round(0.95 * (len(ordered) - 1))
        return round(ordered[index], 2)

    @staticmethod
    def _longest_high_run(values: list[float], threshold: float = 90.0) -> int:
        longest = current = 0
        for value in values:
            if value >= threshold:
                current += 1
                longest = max(longest, current)
            else:
                current = 0
        return longest

    def finish(self) -> dict[str, int | float]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        return {
            "samples": self.samples,
            "peak_host_cpu_percent": round(self.peak_cpu_percent, 2),
            "mean_host_cpu_percent": self._mean(self.host_cpu_samples),
            "p95_host_cpu_percent": self._percentile_95(self.host_cpu_samples),
            "host_samples_at_or_above_90_percent": sum(
                value >= 90.0 for value in self.host_cpu_samples
            ),
            "longest_host_run_at_or_above_90_percent": self._longest_high_run(
                self.host_cpu_samples
            ),
            "peak_agent_rocko_native_cpu_percent": round(
                max(self.native_cpu_samples, default=0.0), 2
            ),
            "mean_agent_rocko_native_cpu_percent": self._mean(
                self.native_cpu_samples
            ),
            "peak_vmmem_cpu_percent": round(
                max(self.vmmem_cpu_samples, default=0.0), 2
            ),
            "mean_vmmem_cpu_percent": self._mean(self.vmmem_cpu_samples),
            "minimum_available_ram_bytes": self.minimum_available_ram_bytes,
            "peak_agent_rocko_native_working_set_bytes": self.peak_native_working_set_bytes,
            "peak_vmmem_working_set_bytes": self.peak_vmmem_working_set_bytes,
        }


def json_inspector(page: Page) -> dict[str, object]:
    value = json.loads(page.locator("pre.creator-json").inner_text())
    require(isinstance(value, dict), "Creative result inspector is not an object")
    return value


def main() -> int:
    args = arguments()
    started_at_ns = time.time_ns()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    sampler = ResourceSampler()
    sampler.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(args.cdp_endpoint)
            pages = [page for context in browser.contexts for page in context.pages]
            page = product_page(pages)
            diagnostics = BrowserDiagnostics(page)
            page.get_by_text("Ready", exact=True).first.wait_for(timeout=60_000)

            navigate(page, "create/audio")
            page.get_by_role("tab", name="Soundtrack Composer", exact=True).click()
            page.get_by_role("heading", name="Soundtrack Composer", exact=True).wait_for(
                timeout=30_000
            )
            page.wait_for_function(
                """() => [...document.querySelectorAll('label.creator-field')].some((field) =>
                  field.querySelector('.creator-field-label')?.textContent?.trim() === 'Style'
                  && field.querySelectorAll('select option').length === 51
                )""",
                timeout=30_000,
            )

            style = labeled_control(page, "Style", "select")
            style_options = style.locator("option")
            require(style_options.count() == 51, "VME UI did not expose all 51 recipes")
            style_values = style_options.evaluate_all(
                "options => options.map(option => option.value)"
            )
            require("riser" in style_values, "Transferred NumPy riser recipe is absent")
            style.select_option("riser")

            ranges = {
                "Duration (seconds)": ("1", "600", "0.1"),
                "Tempo (BPM)": ("20", "320", "0.1"),
                "Seed": ("0", str(2**32 - 1), "1"),
                "Bass presence": ("0", "1", "0.01"),
                "Lead focus": ("0", "1", "0.01"),
                "Drum punch": ("0", "1", "0.01"),
                "Pad space": ("0", "1", "0.01"),
                "Master gain (dB)": ("-6", "3", "0.1"),
            }
            observed_ranges: dict[str, dict[str, str | None]] = {}
            for label, expected in ranges.items():
                control = labeled_control(page, label, "input")
                observed = tuple(control.get_attribute(name) for name in ("min", "max", "step"))
                require(observed == expected, f"{label} range differs: {observed!r}")
                observed_ranges[label] = dict(zip(("min", "max", "step"), observed))

            finish = labeled_control(page, "Finish profile", "select")
            finish_values = finish.locator("option").evaluate_all(
                "options => options.map(option => option.value)"
            )
            require(
                finish_values
                == ["balanced", "bass_forward", "melody_forward", "soft_bed", "punchy"],
                "VME finish-profile options differ",
            )
            labeled_control(page, "Duration (seconds)", "input").fill("1")
            labeled_control(page, "Seed", "input").fill("4242")
            finish.select_option("punchy")

            check = page.get_by_role("button", name="Check composition", exact=True)
            check.click()
            page.wait_for_function(
                "() => document.querySelector('pre.creator-json')?.textContent?.includes('\\\"status\\\": \\\"planned\\\"')",
                timeout=30_000,
            )
            preview = json_inspector(page)
            require(preview.get("status") == "planned", "VME preflight did not stay dry-run")
            require(preview.get("renders_audio") is False, "VME preflight rendered audio")
            require(
                preview.get("downloads_dependencies") is False,
                "VME preflight downloaded dependencies",
            )
            plan = preview.get("plan")
            require(isinstance(plan, dict), "VME preflight omitted its plan")
            require(plan.get("backend") == "numpy", "VME UI selected a non-NumPy backend")
            require(plan.get("duration_s") == 1, "VME duration input crossed its route")
            require(plan.get("seed") == 4242, "VME seed input crossed its route")

            generate = page.get_by_role("button", name="Generate audio", exact=True)
            require(generate.is_enabled(), "VME Generate remained gated after exact preflight")
            with page.expect_response(
                lambda response: (
                    response.request.method == "POST"
                    and urlparse(response.url).path == "/api/ui/v1/vme/audio"
                ),
                timeout=120_000,
            ) as response_info:
                generate.click()
            response = response_info.value
            require(response.status == 200, f"VME generation returned HTTP {response.status}")
            page.wait_for_function(
                "() => document.querySelector('pre.creator-json')?.textContent?.includes('riff_wave_passed')",
                timeout=120_000,
            )
            result = json_inspector(page)
            artifact = result.get("artifact")
            validation = result.get("technical_validation")
            require(isinstance(artifact, dict), "VME generation omitted its artifact")
            require(isinstance(validation, dict), "VME generation omitted validation")
            require(
                validation.get("media_signature") == "riff_wave_passed",
                "VME output failed RIFF/WAVE validation",
            )
            require(artifact.get("media_type") == "audio/wav", "VME output is not WAV")
            require(
                artifact.get("producer") == "agent-rocko.vme.audiogen",
                "VME output crossed producer authority",
            )
            artifact_id = str(artifact.get("artifact_id"))
            require(artifact_id.startswith("sha256:"), "VME artifact identity is invalid")

            navigate(page, "media/library")
            page.get_by_role("heading", name="Media Library", exact=True).wait_for(
                timeout=30_000
            )
            search = page.locator('input.media-filter-control[type="search"]')
            search.fill(artifact_id)
            search.press("Enter")
            card = page.locator("button.media-artifact-card")
            card.first.wait_for(timeout=30_000)
            require(card.count() == 1, "Exact VME artifact filter did not yield one card")
            card.click()
            page.get_by_text(artifact_id, exact=True).first.wait_for(timeout=30_000)

            page.get_by_role("button", name="Open Player", exact=True).click()
            page.get_by_role("button", name="Load media", exact=True).click()
            audio = page.locator("audio.media-player-native")
            audio.wait_for(timeout=30_000)
            require(
                audio.get_attribute("data-artifact-id") == artifact_id,
                "Shared Player opened the wrong artifact",
            )
            page.wait_for_function(
                "artifactId => { const n = document.querySelector('audio.media-player-native'); return n?.dataset.artifactId === artifactId && n.readyState >= 1; }",
                arg=artifact_id,
                timeout=30_000,
            )
            rate = page.locator("label.media-player-rate select")
            require(rate.count() == 1, "Player exposed an ambiguous speed control")
            require(rate.locator("option").count() == 7, "Player speed catalog differs")
            rate.select_option("1.5")
            loop = page.get_by_role("button", name="Loop off", exact=True)
            loop.click()
            page.get_by_role("button", name="Loop on", exact=True).click()
            page.get_by_role("button", name="Stop", exact=True).click()
            page.get_by_role("button", name="Unload media", exact=True).click()
            require(audio.count() == 0, "Player retained media after explicit unload")

            page.get_by_role("button", name="Open Library", exact=True).click()
            page.get_by_text(artifact_id, exact=True).first.wait_for(timeout=30_000)
            page.get_by_role("button", name="Add on Canvas", exact=True).click()
            page.locator("div.canvas-workspace-mount").wait_for(timeout=30_000)
            page.get_by_role("button", name="Add", exact=True).click()
            kind = canvas_control(page, "Node kind", "select")
            require(kind.input_value() == "artifact", "Canvas did not inherit Media selection")
            identity = canvas_control(page, "Artifact identity", "input")
            require(identity.input_value() == artifact_id, "Canvas inherited the wrong artifact")
            canvas_control(page, "Label", "input").fill("Qualified VME audio")
            page.get_by_role("button", name="Add node", exact=True).click()
            page.get_by_text(artifact_id, exact=True).first.wait_for(timeout=30_000)
            nodes = page.locator("article.canvas-workspace-node.kind-artifact").filter(
                has_text=artifact_id
            )
            require(nodes.count() >= 1, "Canvas did not render the artifact node")
            nodes.last.click()
            page.get_by_role("button", name="Load bounded preview", exact=True).click()
            canvas_audio = page.locator("audio.canvas-artifact-media")
            canvas_audio.wait_for(timeout=30_000)
            require(
                canvas_audio.get_attribute("src") is not None,
                "Canvas audio preview did not receive a content route",
            )

            navigate(page, "media/library")
            search = page.locator('input.media-filter-control[type="search"]')
            search.fill(artifact_id)
            search.press("Enter")
            page.locator("button.media-artifact-card").first.click()
            page.get_by_text(artifact_id, exact=True).first.wait_for(timeout=30_000)
            page.get_by_role("button", name="Use in Video Editor", exact=True).click()
            page.get_by_text(
                "Register the selected shared artifact in this project", exact=True
            ).wait_for(timeout=30_000)
            page.get_by_text(artifact_id, exact=True).first.wait_for(timeout=30_000)

            page.screenshot(
                path=str(args.screenshot), full_page=False, animations="disabled"
            )
            diagnostics.wait_for_quiescence(page)
            diagnostics.require_clean()
            evidence = {
                "schema_version": 1,
                "qualification": "native-vme-audio-media-canvas-video-editor",
                "started_at_ns": started_at_ns,
                "completed_at_ns": time.time_ns(),
                "controlled_surface": "native-agent-rocko-webview2",
                "created_external_browser": False,
                "model_provider_used": False,
                "downloads_performed": False,
                "gpu_required": False,
                "style_count": len(style_values),
                "selected_style": "riser",
                "finish_profiles": finish_values,
                "input_ranges": observed_ranges,
                "preview": preview,
                "generation": result,
                "artifact_id": artifact_id,
                "media_player": {"loaded": True, "unloaded": True},
                "canvas": {"artifact_node_added": True, "audio_preview_loaded": True},
                "video_editor": {"shared_artifact_handoff_visible": True},
                "diagnostics": diagnostics.as_dict(),
                "screenshot": str(args.screenshot.resolve()),
            }
            evidence["resources"] = sampler.finish()
            args.evidence.write_text(
                json.dumps(evidence, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            print(json.dumps(evidence, indent=2, sort_keys=True))
    finally:
        if not sampler._stop.is_set():
            sampler.finish()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
