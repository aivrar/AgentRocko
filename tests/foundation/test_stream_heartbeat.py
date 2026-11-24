"""Source308b: an open event stream that has been quiet for a while gets a comment line (": keepalive"), so the idle
limit between the app and the page doesn't close a long call's stream. The page's parser skips comment lines. Nothing
is written after the stream's last event but the terminal one; a failed heartbeat write ends the heartbeat."""
import time

from agent_rocko import served_ui
from agent_rocko.application_services import (ApplicationCapabilityStatus, ApplicationServiceDefinition,
    ApplicationServiceRegistry, ApplicationServiceRoute, ApplicationServiceStreamEvent)
from agent_rocko.remote_ingress import RemoteIngressAuthority
from agent_rocko.served_ui import make_server, make_server_from_checkpoint
from .test_served_ui import RunningServer, _driver, _open_ui_session, _ui_headers

KEEPALIVE = b": keepalive\n\n"


def _registry(scopes):
    def quiet_between(_context, _payload, emit):
        assert emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "first"}))
        time.sleep(0.6)  # a quiet stretch: six heartbeat intervals
        assert emit(ApplicationServiceStreamEvent(2, "content.delta", {"delta": "second"}))
        return {"finish_reason": "stop"}
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition("harness.chat", "Stream one chat turn.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/harness/chat"),), required_scopes=scopes,
            execution_boundaries=("external_provider",), operation_modes=("streaming",)),
        lambda _context, _payload: {},
        lambda: ApplicationCapabilityStatus("harness.chat", "available", "ready", "verified", True),
        quiet_between)
    registry.freeze()
    return registry


def _recording(monkeypatch):
    """A short interval, and every heartbeat the server makes, kept for the check."""
    monkeypatch.setattr(served_ui, "STREAM_HEARTBEAT_SECONDS", 0.1)
    made = []

    class Recorded(served_ui._StreamHeartbeat):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)
    monkeypatch.setattr(served_ui, "_StreamHeartbeat", Recorded)
    return made


def _check(body, made):
    # The stream's heartbeat was stopped and joined (not left to die on a closed socket).
    assert len(made) == 1 and made[0]._stop.is_set() and not made[0]._thread.is_alive()
    first, second = body.index(b'"delta":"first"'), body.index(b'"delta":"second"')
    assert KEEPALIVE in body[first:second]  # the quiet stretch was filled
    assert KEEPALIVE not in body[:first]  # only after the stream opened
    completed = body.index(b"event: response.completed")
    assert completed > second and KEEPALIVE not in body[completed:]
    assert b'"finish_reason":"stop"' in body[completed:]


def test_a_quiet_remote_stream_gets_heartbeats_between_its_events(tmp_path, monkeypatch):
    made = _recording(monkeypatch)
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    token = authority.issue_credential("client.one", "operator-one", ("harness:chat",)).bearer_token
    headers = {"Authorization": f"Bearer {token}", "X-Agent-Rocko-Request-Id": "request-heartbeat",
               "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()), "Accept": "text/event-stream"}
    with RunningServer(make_server(_driver(tmp_path), port=0, application_services=_registry(("harness:chat",)),
                                   remote_ingress_authority=authority)) as running:
        status, body = running.request("POST", "/api/v1/harness/chat", {}, headers)
    assert status == 200
    _check(body, made)


def test_a_quiet_page_stream_gets_heartbeats_between_its_events(tmp_path, monkeypatch):
    from agent_rocko.first_party_ui import load_first_party_ui_owner
    made = _recording(monkeypatch)
    _driver(tmp_path)
    with RunningServer(make_server_from_checkpoint(
            tmp_path / "repository-slice.json", port=0, application_services=_registry(("system:read",)),
            ui_owner_principal_id=load_first_party_ui_owner(tmp_path / "state"))) as running:
        _, session, cookie, _ = _open_ui_session(running)
        headers = {**_ui_headers(running, "page-heartbeat", cookie=cookie, csrf=session["csrf_token"],
                                 mutation=True), "Accept": "text/event-stream", "Content-Type": "application/json"}
        status, body = running.request("POST", "/api/ui/v1/harness/chat", {}, headers)
    assert status == 200, body[:300]
    _check(body, made)


class _Writes:
    def __init__(self, fail=False):
        self.fail, self.writes, self.flushes = fail, [], 0

    def write(self, data):
        self.writes.append(data)
        if self.fail:
            raise BrokenPipeError("the page went away")

    def flush(self):
        self.flushes += 1


def test_a_failed_heartbeat_write_ends_the_heartbeat():
    wfile = _Writes(fail=True)
    heartbeat = served_ui._StreamHeartbeat(wfile, interval=0.01)
    heartbeat.start()
    heartbeat._thread.join(2)
    assert not heartbeat._thread.is_alive() and wfile.writes == [KEEPALIVE]  # one try, then it stops on its own


def test_nothing_is_written_once_the_heartbeat_is_stopped():
    wfile = _Writes()
    heartbeat = served_ui._StreamHeartbeat(wfile, interval=0.01)
    heartbeat.start()
    deadline = time.monotonic() + 2
    while len(wfile.writes) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    heartbeat.stop()
    count = len(wfile.writes)
    time.sleep(0.1)
    assert count >= 2 and len(wfile.writes) == count and not heartbeat._thread.is_alive()
    assert set(wfile.writes) == {KEEPALIVE}
