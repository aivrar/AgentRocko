"""Optional no-network qualification for an already-installed Playwright stack.

This script never installs or downloads a browser.  It opens ``about:blank``,
captures one bounded semantic snapshot and one artifact-backed screenshot, and
then proves the worker closed.  It is intentionally separate from pytest so a
lean installation without the optional component remains green.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
)
from agent_rocko.browser_control import (
    BrowserControlRuntime,
    BrowserNavigationPolicy,
    DefaultBrowserDriverFactory,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _vector(
    cpu: int,
    ram: int,
    processes: int,
    io: int,
    network: int,
) -> ResourceVector:
    return ResourceVector(
        cpu,
        ram,
        processes,
        io,
        io,
        {},
        network,
        network,
        {},
    )


def _portable_temp_dir() -> str | None:
    candidate = os.environ.get("AR_TEMP_DIR") or os.environ.get("TEMP")
    if candidate and not candidate.lstrip().upper().startswith("C:"):
        Path(candidate).mkdir(parents=True, exist_ok=True)
        return candidate
    if ROOT.drive and not ROOT.drive.upper().startswith("C:"):
        fallback = Path(f"{ROOT.drive}/AgentRocko_tmp/temp")
        fallback.mkdir(parents=True, exist_ok=True)
        return str(fallback)
    if candidate:
        Path(candidate).mkdir(parents=True, exist_ok=True)
        return candidate
    return None


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="ar-browser-qualification-",
        dir=_portable_temp_dir(),
    ) as root:
        state_root = Path(root)
        resource_broker = GlobalResourceBroker(
            state_root / "resources.sqlite3",
            ResourceBudget(
                total=_vector(8_000, 16 * 1024**3, 128, 1024**3, 1024**3),
                interactive_reserve=_vector(0, 0, 0, 0, 0),
                recovery_reserve=_vector(0, 0, 0, 0, 0),
            ),
        )
        runtime = BrowserControlRuntime(
            ProductArtifactStore(state_root / "artifacts"),
            driver_factory=DefaultBrowserDriverFactory("playwright"),
            # No navigation occurs; this resolver is a fail-closed tripwire.
            navigation_policy=BrowserNavigationPolicy(
                resolver=lambda _host, _port: (_ for _ in ()).throw(
                    AssertionError("qualification unexpectedly attempted navigation")
                )
            ),
            resource_broker=resource_broker,
            owner_instance_id="browser-qualification-instance",
        )
        context = ApplicationServiceContext(
            "browser-qualification",
            ApplicationPrincipal.internal(
                "browser-qualification",
                ("browser:control",),
            ),
        )
        session = runtime.open_session(context, viewport=(800, 600))
        snapshot = runtime.snapshot(
            context,
            session_id=session["session_id"],
            include_text=False,
            max_nodes=10,
            max_text_bytes=4_096,
            timeout_seconds=10,
        )
        screenshot = runtime.screenshot(
            context,
            session_id=session["session_id"],
            full_page=False,
            timeout_seconds=10,
        )
        closed = runtime.close_session(context, session["session_id"])
        print(
            json.dumps(
                {
                    "backend_id": session["backend_id"],
                    "snapshot_node_count": snapshot["node_count"],
                    "screenshot_artifact_id": screenshot["artifact"]["artifact_id"],
                    "clean": closed["clean"],
                    "downloads_performed": False,
                    "network_navigation_performed": False,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
