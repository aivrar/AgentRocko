from __future__ import annotations

import hashlib
import json
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_rocko.contract_spine import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.harness_event_store import HarnessEventStore, operation_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelRoute, OpenAICompatibleModelAdapter
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.served_ui import LEGACY_LOOPBACK_REQUEST_HEADER, make_server


class RunningServer:
    def __init__(self, server: ThreadingHTTPServer) -> None:
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)


def _request(server: ThreadingHTTPServer, path: str, payload: dict):
    connection = HTTPConnection(*server.server_address, timeout=5)
    body = json.dumps(payload).encode("utf-8")
    connection.request(
        "POST",
        path,
        body,
        {
            "Content-Type": "application/json",
            LEGACY_LOOPBACK_REQUEST_HEADER: "1",
        },
    )
    response = connection.getresponse()
    result = response.status, json.loads(response.read())
    connection.close()
    return result


def _session(service_id: str, session_id: str) -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        service_id,
        "build-live",
        "instance-live",
        session_id,
    )


def test_real_provider_runtime_shared_ingress_and_restart_replay_compose(
    tmp_path: Path,
):
    worker_requests: list[dict] = []
    reviewer_requests: list[dict] = []
    worker_outputs = ["hello from the real adapter", "repository analysis"]

    class WorkerHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            worker_requests.append(payload)
            output = worker_outputs.pop(0)
            chunks = (
                json.dumps(
                    {
                        "model": "observed-worker",
                        "choices": [
                            {
                                "delta": {"content": output},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 3,
                            "total_tokens": 13,
                        },
                    },
                    separators=(",", ":"),
                ).encode("utf-8"),
            )
            body = b"".join(b"data: " + chunk + b"\n\n" for chunk in chunks)
            body += b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class ReviewerHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reviewer_requests.append(payload)
            content = json.dumps({
                "verdict": "approved", "summary": "evidence verified",
                "evidence_sha256": [hashlib.sha256(b"repository analysis").hexdigest()],
                "blocking_findings": [],
            })
            body = json.dumps(
                {
                    "model": "observed-reviewer",
                    "choices": [
                        {
                            "message": {"content": content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 4,
                        "total_tokens": 16,
                    },
                },
                separators=(",", ":"),
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    worker_server = ThreadingHTTPServer(("127.0.0.1", 0), WorkerHandler)
    reviewer_server = ThreadingHTTPServer(("127.0.0.1", 0), ReviewerHandler)
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("durable evidence", encoding="utf-8")
    checkpoint = RepositoryVerticalSliceOperation.create(
        tmp_path / "projection.json",
        _session("agent_rocko", "projection-session"),
        repository_root=str(tmp_path),
    )
    harness_session = _session("agent_rocko", "harness-session")
    database = tmp_path / "state" / "events.sqlite3"

    def runtime() -> ModelHarnessRuntime:
        worker = OpenAICompatibleModelAdapter(
            ModelRoute(
                "worker.live",
                f"http://127.0.0.1:{worker_server.server_address[1]}/v1",
                "worker-model",
            )
        )
        reviewer = OpenAICompatibleModelAdapter(
            ModelRoute(
                "reviewer.live",
                f"http://127.0.0.1:{reviewer_server.server_address[1]}/v1",
                "reviewer-model",
            )
        )
        return ModelHarnessRuntime(
            HarnessEventStore(database),
            worker,
            reviewer=reviewer,
            artifact_root=tmp_path / "state" / "artifacts",
        )

    chat_request = {
        "session": harness_session.as_dict(),
        "request_id": "chat-live-1",
        "prompt": "Say hello",
    }
    operation_request = {
        "session": harness_session.as_dict(),
        "operation_id": "operation-live-1",
        "request_id": "request-live-1",
        "objective": "Analyze the sample evidence",
        "inspection_paths": ["repository/sample.txt"],
        "start": True,
    }

    with RunningServer(worker_server), RunningServer(reviewer_server):
        first_runtime = runtime()
        with RunningServer(
            make_server(
                checkpoint,
                port=0,
                harness_runtime=first_runtime,
                harness_repository_root=tmp_path,
            )
        ) as ingress:
            chat_status, chat = _request(
                ingress.server, "/api/harness/chat", chat_request
            )
            operation_status, operation = _request(
                ingress.server,
                "/api/harness/operations/repository-analysis",
                operation_request,
            )

        assert chat_status == 200
        assert chat["result"]["content"] == "hello from the real adapter"
        assert chat["result"]["process_cpu_ms"] >= 0
        assert operation_status == 200
        assert operation["status"] == "completed"
        assert operation["review"]["verdict"] == "approved"
        assert len(worker_requests) == 2
        assert len(reviewer_requests) == 1

        restarted_runtime = runtime()
        replay_request = {**operation_request, "start": False}
        with RunningServer(
            make_server(
                checkpoint,
                port=0,
                harness_runtime=restarted_runtime,
                harness_repository_root=tmp_path,
            )
        ) as restarted_ingress:
            replay_status, replay = _request(
                restarted_ingress.server,
                "/api/harness/operations/repository-analysis",
                replay_request,
            )

        assert replay_status == 200
        assert replay["replayed"] is True
        assert len(worker_requests) == 2
        assert len(reviewer_requests) == 1
        assert restarted_runtime.store.verify_stream(
            operation_stream_id(harness_session, "operation-live-1")
        )[0] > 0
