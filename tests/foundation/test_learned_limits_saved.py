"""Source332a (item 1, baby step 5 with the hosted endpoints): a context window learned from a refusal and a learned
tokens-per-minute ceiling are saved (gateway/route-limits.json, by endpoint and model) and survive a restart. The
saved connection number stays the ceiling: a learned window only ever lowers it. No call is made to find either one.

Before: both were held in memory only (model_request_context._LEARNED_WINDOWS, model_route_cooling._ceilings), so a
restart forgot them and the next call met the same refusal again. What is a stand-in, and only that: the route, the
request and the refusal's words. The restart is a real second child process reading what the first one saved.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_rocko import model_request_context as request_context
from agent_rocko import model_route_cooling as cooling
from agent_rocko import route_limits
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute

ROUTE = ModelRoute("stand-in.hosted", "https://hosted.example.invalid/v1", "stand-in-model", "remote_allowed")
OTHER_MODEL = ModelRoute("stand-in.hosted", "https://hosted.example.invalid/v1", "other-model", "remote_allowed")
TPM_REFUSAL = json.dumps({"error": {"message": "Request too large for stand-in-model: tokens per minute (TPM): "
                                               "Limit 30000, Requested 41000."}})


def _request():
    return ModelRequest("learned", (ModelMessage("user", "hello"),), stream=False)


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setattr(request_context, "_LEARNED_WINDOWS", {})
    monkeypatch.setattr(cooling, "_ceilings", {})
    request_context.use_limits_root(tmp_path)
    yield tmp_path
    request_context._LIMITS_ROOT.clear()


def _restart():
    """What a restart forgets: everything held in memory."""
    request_context._LEARNED_WINDOWS.clear()
    cooling._ceilings.clear()
    route_limits._CACHE.clear()


def test_a_learned_window_survives_a_restart_and_only_ever_lowers(saved):
    assert request_context.learn_window(ROUTE, _request(), 40000) is True
    _restart()
    assert request_context.learned_window(ROUTE) == 40000
    assert request_context.learned_window(OTHER_MODEL) is None, "kept by model"
    assert request_context.learn_window(ROUTE, _request(), 60000) is False, "a bigger window never replaces it"
    assert request_context.learn_window(ROUTE, _request(), 30000) is True
    _restart()
    assert request_context.learned_window(ROUTE) == 30000
    text = (saved / "gateway" / "route-limits.json").read_text(encoding="utf-8")
    assert "stand-in-model" in text and "hosted.example.invalid" in text


def test_a_tokens_per_minute_ceiling_survives_a_restart(saved):
    assert request_context.learn_refusal(ROUTE, _request(), 413, TPM_REFUSAL) is None
    _restart()
    assert cooling.ceiling("stand-in.hosted") is None, "review F5: never the lowest of the provider's models"
    assert cooling.ceiling("stand-in.hosted", "stand-in-model") == 30000
    assert cooling.ceiling("stand-in.hosted", "other-model") is None
    assert cooling.ceiling("another.provider") is None


def test_a_report_written_beside_a_learned_window_keeps_both(saved):
    request_context.learn_window(ROUTE, _request(), 40000)
    key = route_limits.limits_key("claude_agent_sdk", saved / "login", "sonnet")
    assert route_limits.record_report(saved, key, observed_model="claude-sonnet", context_window=200000,
                                      max_output_tokens=32000)
    _restart()
    assert request_context.learned_window(ROUTE) == 40000, "a report's rewrite of the file kept the learned entry"
    assert route_limits.reported_limits(saved, key)["context_window"] == 200000
    learned = route_limits.learned_key(ROUTE.provider_id, ROUTE.endpoint_origin, ROUTE.model, None)
    assert route_limits.reported_limits(saved, learned) is None, "a learned entry is never read as a report"


def test_a_changed_report_forgets_the_saved_window_of_that_login(saved):
    request_context.learn_window(ROUTE, _request(), 40000, "login-a")
    request_context.learn_window(ROUTE, _request(), 40000, "login-b")
    request_context.forget_learned_window(ROUTE, "login-a")
    _restart()
    assert request_context.learned_window(ROUTE, "login-a") is None
    assert request_context.learned_window(ROUTE, "login-b") == 40000


def test_without_a_root_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(request_context, "_LEARNED_WINDOWS", {})
    request_context._LIMITS_ROOT.clear()
    assert request_context.learn_window(ROUTE, _request(), 40000) is True
    assert request_context.learned_window(ROUTE) == 40000
    assert not any(tmp_path.iterdir())


CHILD = r'''
import json, sys
from agent_rocko import model_request_context as context
from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
context.use_limits_root(sys.argv[1])
route = ModelRoute("stand-in.hosted", "https://hosted.example.invalid/v1", "stand-in-model", "remote_allowed")
request = ModelRequest("learned", (ModelMessage("user", "hello"),), stream=False)
if sys.argv[2] == "learn":
    print(json.dumps([context.learn_window(route, request, 40000),
                      context.learn_refusal(route, request, 413, sys.argv[3])]))
else:
    print(json.dumps([context.learned_window(route), cooling.ceiling("stand-in.hosted", "stand-in-model")]))
'''


def test_real_child_a_restart_reads_what_the_last_run_learned(tmp_path):
    source = str(Path(request_context.__file__).resolve().parents[1])
    environment = {**os.environ, "PYTHONPATH": source}

    def run(*arguments):
        done = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path), *arguments], capture_output=True,
                              text=True, timeout=60, env=environment, check=True)
        return json.loads(done.stdout.strip().splitlines()[-1])

    assert run("learn", TPM_REFUSAL) == [True, None]
    assert run("read") == [40000, 30000]


ELSEWHERE = ModelRoute("stand-in.hosted", "https://other.example.invalid/v1", "stand-in-model", "remote_allowed")


def _taught(route):
    assert request_context.learn_window(route, _request(), 24000) is True
    assert request_context.learn_refusal(route, _request(), 413, TPM_REFUSAL) is None


def _ceiling(route):
    return cooling.ceiling(route.provider_id, route.model, route.endpoint_origin)


def test_a_ceiling_is_applied_by_its_whole_key_in_memory_and_after_a_restart(saved):
    # Review F5 (a). Before: a ceiling with no model asked was the lowest of the provider's, and one model's ceiling
    # was applied on every endpoint of the provider.
    request_context.learn_refusal(ROUTE, _request(), 413, TPM_REFUSAL)
    for _ in range(2):
        assert _ceiling(ROUTE) == 30000
        assert _ceiling(ELSEWHERE) is None, "another endpoint of the provider"
        assert _ceiling(OTHER_MODEL) is None, "another model"
        assert cooling.ceiling("stand-in.hosted") is None
        _restart()


def test_a_person_s_save_of_the_endpoint_forgets_what_refusals_taught_there(saved):
    # Review F5 (b), a way back up. Before: a learned window or ceiling stayed for good once saved.
    from agent_rocko.endpoint_configuration import EndpointConfigurationStore
    _taught(ROUTE)
    _taught(ELSEWHERE)
    store = EndpointConfigurationStore(saved / "endpoints")
    row = {"route_ref": "endpoint:hosted", "provider_id": "stand-in.hosted", "endpoint": ROUTE.endpoint,
           "model": "stand-in-model", "privacy": "remote_allowed", "context_tokens": 65536, "credential_ref": None}
    store.replace([row], expected_revision=0, command_id="save-1", actor_id="operator")
    for _ in range(2):
        assert request_context.learned_window(ROUTE) is None and _ceiling(ROUTE) is None
        assert request_context.learned_window(ELSEWHERE) == 24000 and _ceiling(ELSEWHERE) == 30000, "kept"
        _restart()


def test_a_verified_connection_check_forgets_what_refusals_taught_on_that_endpoint(saved, monkeypatch):
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_connection_check import payload, setup
    from .test_endpoint_model_discovery import context
    checked = ModelRoute("example", "https://example.test/v1", "current", "remote_allowed")
    _taught(checked)
    m, seen = setup(saved, monkeypatch)
    assert handle_endpoint_configuration(m, context(), payload(model_ids=["current"]))["verified"]
    _restart()
    assert request_context.learned_window(checked) is None and _ceiling(checked) is None


def test_a_window_the_provider_s_model_list_reports_replaces_a_learned_one(saved, monkeypatch):
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_model_discovery import context, manager, request, transport
    listed = ModelRoute("example", "https://example.test/v1", "model-a", "remote_allowed")
    unlisted = ModelRoute("example", "https://example.test/v1", "model-b", "remote_allowed")
    _taught(listed)
    _taught(unlisted)
    transport(monkeypatch, {"data": [{"id": "model-a", "context_length": 32768}, {"id": "model-b"}]})
    handle_endpoint_configuration(manager(saved), context(), request())
    for _ in range(2):
        assert request_context.learned_window(listed) == 32768, "the provider's own number replaces it"
        assert request_context.learned_window(unlisted) == 24000, "no number listed: kept"
        assert _ceiling(listed) == 30000, "a ceiling is not a window: kept"
        _restart()
