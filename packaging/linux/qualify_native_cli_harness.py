#!/usr/bin/env python3
"""Qualify one optional native CLI through AR's canonical routed chat path."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent_rocko.contract_spine import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelRoute
from agent_rocko.native_cli_provider import (
    CONFIGURED_DEFAULT_MODEL,
    CodexCliModelAdapter,
    GrokCliModelAdapter,
)
from agent_rocko.operation_debug_log import OperationDebugLog


EXPECTED_RESPONSE = "AR_CLI_ROUTE_OK"


class _NeverReviewer:
    route = ModelRoute(
        "qualification.never-reviewer",
        "http://127.0.0.1:1/v1",
        "never-reviewer",
    )

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("ordinary chat must not dispatch the reviewer")


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", required=True, choices=("codex", "grok"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--executable")
    parser.add_argument("--model", default=CONFIGURED_DEFAULT_MODEL)
    parser.add_argument("--timeout-seconds", type=float, default=300)
    return parser.parse_args()


def _version(executable: str) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [executable, "--version"],
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error_type": type(exc).__name__}
    text = (completed.stdout or completed.stderr)[:8192].decode(
        "utf-8", errors="replace"
    ).strip()
    return {
        "ok": completed.returncode == 0,
        "exit_code": completed.returncode,
        "text": text,
    }


def _readiness(provider: str, executable: str) -> dict[str, Any]:
    command = (
        [executable, "login", "status"]
        if provider == "codex"
        else [executable, "models"]
    )
    try:
        completed = subprocess.run(
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=45,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ready": False, "error_type": type(exc).__name__}
    text = (completed.stdout + completed.stderr)[:16384].decode(
        "utf-8", errors="replace"
    ).strip()
    lowered = text.lower()
    ready = completed.returncode == 0 and (
        "logged in" in lowered
        if provider == "codex"
        else "not authenticated" not in lowered
    )
    return {
        "ready": ready,
        "exit_code": completed.returncode,
        "text": text,
    }


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def main() -> int:
    arguments = _arguments()
    state_root = arguments.state_root.resolve(strict=False)
    workspace = state_root / "workspace"
    scratch = state_root / "scratch"
    workspace.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    executable = arguments.executable or arguments.provider
    adapter_type = CodexCliModelAdapter if arguments.provider == "codex" else GrokCliModelAdapter
    record: dict[str, Any] = {
        "schema_version": 1,
        "qualified_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "provider": arguments.provider,
        "requested_model": arguments.model,
        "local_model_loaded": False,
        "gpu_inference_used": False,
        "expected_response": EXPECTED_RESPONSE,
        "state_root": str(state_root),
        "status": "failed",
    }
    try:
        adapter = adapter_type(
            model=arguments.model,
            executable=executable,
            workspace_root=workspace,
            scratch_root=scratch,
            timeout_seconds=arguments.timeout_seconds,
        )
        record["cli_version"] = _version(adapter.executable)
        record["readiness"] = _readiness(
            arguments.provider, adapter.executable
        )
        if not record["readiness"]["ready"]:
            record["status"] = "blocked"
            record["error"] = {
                "type": "NativeCliNotReady",
                "code": "authentication_unavailable",
                "message": (
                    "native CLI is installed but is not authenticated for inference"
                ),
            }
            _write_json(arguments.output.resolve(strict=False), record)
            print(json.dumps(record, ensure_ascii=False, sort_keys=True))
            return 2
        runtime = ModelHarnessRuntime(
            HarnessEventStore(state_root / "events.sqlite3"),
            adapter,
            reviewer=_NeverReviewer(),
            artifact_root=state_root / "artifacts",
            debug_log=OperationDebugLog(state_root / "logs"),
        )
        session = SessionIdentity(
            SESSION_IDENTITY_SCHEMA_VERSION,
            "agent_rocko",
            "native-cli-qualification",
            f"{arguments.provider}-qualification",
            f"{arguments.provider}-chat",
        )
        streamed: list[dict[str, Any]] = []
        outcome = runtime.chat(
            session,
            request_id=f"{arguments.provider}-routing-qualification-v1",
            prompt=(
                f"Return exactly the single token {EXPECTED_RESPONSE} and nothing else."
            ),
            on_stream_event=lambda event: streamed.append(
                {
                    "sequence": event.sequence,
                    "event_type": event.event_type,
                    "delta": event.delta,
                    "observed_model": event.observed_model,
                    "finish_reason": event.finish_reason,
                }
            ),
        )
        events = runtime.store.read_stream(session_stream_id(session))
        route_event = next(
            event
            for event in events
            if event.event_type == "model.execution.routing-bound"
        )
        result = outcome.result
        checks = {
            "exact_response": result.content.strip() == EXPECTED_RESPONSE,
            "canonical_stream_valid": runtime.store.verify_stream(
                session_stream_id(session)
            )[0]
            == len(events),
            "orchestrator_role_bound": route_event.payload["routing_receipt"][
                "role"
            ]["role_id"]
            == "orchestrator.primary",
            "no_skill_instructions_selected": route_event.payload[
                "routing_receipt"
            ]["selected_skills"]
            == [],
            "provider_route_bound": route_event.payload["routing_receipt"][
                "route"
            ]["provider_id"]
            == adapter.route.provider_id,
            "stream_matches_result": [item["delta"] for item in streamed]
            == [result.content],
        }
        record.update(
            {
                "status": "passed" if all(checks.values()) else "failed",
                "checks": checks,
                "route": route_event.payload["routing_receipt"],
                "result": result.as_dict(),
                "stream_events": streamed,
                "canonical_event_count": len(events),
                "canonical_stream_id": session_stream_id(session),
                "debug_log_root": str(runtime.debug_log.log_root),
                "replayed": outcome.replayed,
                "usage_semantics": {
                    "native_usage_scope": "cumulative_native_turn",
                    "outer_request_bytes": result.request_bytes,
                    "native_internal_context_peak_observed": False,
                    "observed_model_verified": (
                        result.observed_model != CONFIGURED_DEFAULT_MODEL
                    ),
                },
            }
        )
    except BaseException as exc:
        record["error"] = {
            "type": type(exc).__name__,
            "code": getattr(exc, "code", None),
            "message": str(exc),
        }
    _write_json(arguments.output.resolve(strict=False), record)
    print(json.dumps(record, ensure_ascii=False, sort_keys=True))
    return 0 if record["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
