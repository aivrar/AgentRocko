"""Source276: CLI route values saved as null are automatic and resolve in one place; reply sizing goes by route."""
import json
import os
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_configuration import normalize_endpoint_configurations
from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.gateway_cli_routes import AUTOMATIC_START, GatewayCliRoutes, default_routes, normalize_routes
from agent_rocko.mediated_model_tools import mediated_tool_schema_reservation_bytes
from agent_rocko.model_context_budget import context_limits
from agent_rocko.model_harness_runtime import reply_token_target
from agent_rocko.model_provider import ModelRoute, ModelRouteBusy, OpenAICompatibleModelAdapter
from agent_rocko.model_route_execution import _ExternalModelExecutor
from agent_rocko.model_route_selection import select_model_route

SONNET = "claude-sonnet-5-5"


@pytest.fixture
def no_role_roots(monkeypatch):
    for name in ("AR_HARNESS_WORKER_CLI_ROOT", "AR_HARNESS_REVIEWER_CLI_ROOT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def real_adapters(monkeypatch):
    import agent_rocko.harness_bootstrap as harness_bootstrap
    monkeypatch.setattr(harness_bootstrap, "_cli_environment", lambda *args, **kwargs: {})
    monkeypatch.setattr(harness_bootstrap, "_native_mcp_executable", lambda: None)


def _report(executor, window=1_000_000, output=128_000):
    """The Claude adapter's own recording path, as after a real answer."""
    executor.adapter._record_reported_limits(
        {"model_usage": [{"model": SONNET, "numbers": {"contextWindow": window, "maxOutputTokens": output}}]}, SONNET)


def test_default_rows_are_saved_automatic_and_every_consumer_gets_ints(tmp_path, no_role_roots):
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    assert all(row[key] is None for row in owner.snapshot()["routes"] for key in AUTOMATIC_START)
    # cap1: a live-bound login (Codex, Claude) starts at 2, a copied one (Grok, Antigravity) at 1.
    starts = {"model-route:cli/codex": 2, "model-route:cli/grok": 1, "model-route:cli/claude": 2,
              "model-route:cli/antigravity": 1}
    for status in owner.route_statuses():
        start = starts[status["route_ref"]]
        assert (status["context_tokens"], status["capacity"], status["available_capacity"]) == (32768, start, start)
    routes = owner.configured_model_routes()
    assert {r["route_ref"]: (r["context_tokens"], r["capacity"]) for r in routes} == {
        ref: (32768, start) for ref, start in starts.items()}
    picked = select_model_route({"candidate_route_refs": [r["route_ref"] for r in routes], "role": "worker",
                                 "minimum_context_tokens": 32768, "privacy": "remote_allowed"},
                                routes=routes, statuses=owner.route_statuses())
    assert all(row["eligible"] for row in picked["candidates"]), "automatic routes must not drop out of selection"


def _schema_room(executor):
    return mediated_tool_schema_reservation_bytes(executor, max_output_tokens=4096)


# route_limits.record_report writes a report only under an fcntl lock (AR's server runs in its Linux distro).
@pytest.mark.skipif(os.name != "posix", reason="reported limits are recorded only with fcntl file locking")
def test_a_report_sets_the_ceiling_while_the_working_size_waits_for_the_person(tmp_path, no_role_roots, real_adapters):
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True)
    claude = owner.executor("model-route:cli/claude")
    assert claude.context_tokens == 32768 and claude.model_output_tokens is None
    assert claude.adapter.timeout_seconds == 180  # the adapter's own timer gets the resolved value too
    today = _schema_room(claude)
    _report(claude)
    # The report is the ceiling (admission, required content); what a call fills stays at today's size.
    assert context_limits(claude)[:2] == (32768, 1_000_000) and claude.model_output_tokens == 128_000
    assert {r["context_tokens"] for r in owner.route_statuses()} == {32768}
    assert _schema_room(claude) == today, "a 1M report must not grow the optional parts by itself"
    assert owner.snapshot()["reported_context"] == {"codex": None, "grok": None, "claude": 1_000_000,
                                                    "antigravity": None}, (
        "Settings reads the key the adapter recorded under")
    # Raising the working size is the person's choice, and the optional parts grow with it.
    owner.configure([dict(default_routes()[2], context_tokens=262144)])
    raised = owner.executor("model-route:cli/claude")
    assert context_limits(raised)[:2] == (262144, 1_000_000) and _schema_room(raised) > today


def test_the_timeout_and_capacity_in_use_come_from_the_resolver(tmp_path, no_role_roots):
    class Adapter:
        route = object()
        def execute(self, request, **kwargs):
            return "answer"
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: Adapter())
    seen = []
    attempt = owner.line.attempt
    owner.line.attempt = lambda *args, **kwargs: (seen.append(kwargs["call_timeout_seconds"]), attempt(*args, **kwargs))[1]
    assert owner.executor("model-route:cli/grok").execute(None) == "answer"
    owner.configure([dict(default_routes()[1], timeout_seconds=300)])
    assert owner.executor("model-route:cli/grok").execute(None) == "answer"
    assert seen == [180, 300]
    owner._active[owner.executor("model-route:cli/grok").key] = 1  # one call in flight on an automatic capacity
    with pytest.raises(ModelRouteBusy):
        owner.executor("model-route:cli/grok").execute(None)


def test_old_rows_read_each_old_default_as_automatic_and_the_file_waits_for_a_save(tmp_path, no_role_roots):
    codex, grok, claude, _ = default_routes()  # Saved before Antigravity: its row is added in memory only.
    old = [dict(codex, context_tokens=32768, capacity=1, timeout_seconds=180),
           dict(grok, context_tokens=65536, capacity=1, timeout_seconds=180),
           dict(claude, context_tokens=32768, capacity=1, timeout_seconds=300)]
    path = tmp_path / "gateway/cli-routes.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(old), encoding="utf-8")
    before = path.read_bytes()
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    rows = {r["id"]: (r["context_tokens"], r["capacity"], r["timeout_seconds"]) for r in owner.snapshot()["routes"]}
    assert rows == {"codex": (None, None, None), "grok": (65536, None, None), "claude": (None, None, 300),
                    "antigravity": (None, None, None)}
    note = owner.snapshot()["automatic_note"]
    assert "codex, grok, claude" in note and len(note) <= 512
    assert path.read_bytes() == before, "loading never rewrites the person's file"
    assert owner.snapshot()["configuration_error"] is None
    # Saving writes the versioned shape; a number typed after that stays typed, even one equal to an old default.
    owner.configure([dict(r, context_tokens=32768) if r["id"] == "codex" else r for r in owner.snapshot()["routes"]])
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 2 and saved["routes"][0]["context_tokens"] == 32768
    assert saved["routes"][0]["capacity"] is None and owner.snapshot()["automatic_note"] is None
    reopened = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    assert reopened.snapshot()["routes"][0]["context_tokens"] == 32768 and reopened.snapshot()["automatic_note"] is None


@pytest.mark.parametrize("document", [{"schema_version": 3, "routes": []}, {"routes": []}, "routes"])
def test_an_unknown_saved_shape_is_reported_and_left_alone(tmp_path, no_role_roots, document):
    path = tmp_path / "gateway/cli-routes.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    assert owner.snapshot()["routes"] == [] and "invalid" in owner.snapshot()["configuration_error"]
    assert json.loads(path.read_text(encoding="utf-8")) == document


def test_null_is_automatic_but_zero_and_true_are_refused(tmp_path, no_role_roots):
    row = default_routes()[0]
    assert normalize_routes([row], tmp_path) == [row]
    for key in AUTOMATIC_START:
        for bad in (0, True, "32768"):
            with pytest.raises(ValueError, match="must be between"):
                normalize_routes([dict(row, **{key: bad})], tmp_path)
    claude = default_routes()[2]
    pair = [claude, dict(claude, id="claude-review", profile="reviewer", capacity=1)]
    with pytest.raises(ValueError, match="share the same capacity"):
        normalize_routes(pair, tmp_path)  # automatic and typed 1 are different settings for one login
    # Loading runs a shared login at the lower capacity in use and stores it as a number (auditor 223121), so a later
    # automatic value can't lift a login past what the person typed.
    assert [r["capacity"] for r in normalize_routes(pair, tmp_path, clamp=True)] == [1, 1]
    assert [r["capacity"] for r in normalize_routes(pair[::-1], tmp_path, clamp=True)] == [1, 1]
    typed_four = [claude, dict(claude, id="claude-review", profile="reviewer", capacity=4)]
    assert [r["capacity"] for r in normalize_routes(typed_four, tmp_path, clamp=True)] == [1, 1]


class _Sized:
    route = ModelRoute("deepseek", "https://api.example.test", "hosted-model", "remote_allowed")


@pytest.mark.parametrize("output, reserve, expected", [
    (None, None, 4096),        # nothing reported: the default, whatever the provider is called
    (128_000, None, 12288),    # a reported limit, held to what canonical output keeps
    (2048, None, 2048), (2048, 12288, 2048),
    (100, None, 100), (256, None, 256), (True, None, 4096), (0, None, 4096),  # any kept report counts
    (None, 12288, 16384),      # a reasoning reserve adds to the answer
    (128_000, 12288, 24576),
    (None, 40000, 32768),      # never past ModelRequest's bound
])
def test_the_reply_target_comes_from_the_route_not_its_name(output, reserve, expected):
    executor = _Sized()
    if output is not None:
        executor.model_output_tokens = output
    if reserve is not None:
        executor.reasoning_output_reserve = reserve
    assert reply_token_target(executor) == expected


@pytest.mark.parametrize("provider, effort, reserve", [("deepseek", None, 12288), ("deepseek", "high", 12288),
                                                        ("deepseek", "none", 0), ("groq", None, 0)])
def test_the_deepseek_reserve_is_its_connections_and_reaches_reply_sizing_through_the_pool(provider, effort, reserve):
    row = dict(route_ref="endpoint:fast", provider_id=provider, model="m", privacy="remote_allowed",
               context_tokens=1048576, capacity=1, credential_ref=None, timeout_seconds=120,
               endpoint="https://api.deepseek.com/v1" if provider == "deepseek" else "https://api.groq.com/openai/v1")
    if effort is not None:
        row["reasoning_effort"] = effort
    pool = EndpointModelPool(normalize_endpoint_configurations([row]), SimpleNamespace(), provider_limits={provider: 1})
    executor = _ExternalModelExecutor(pool.executor("endpoint:fast"))
    assert isinstance(executor.delegate.adapter, OpenAICompatibleModelAdapter)
    assert executor.reasoning_output_reserve == reserve
    assert reply_token_target(executor) == 4096 + reserve


def test_a_connection_merely_named_deepseek_gets_no_reserve():
    # Plain HTTP and local-only variants of the official host are refused by the adapter itself.
    adapter = OpenAICompatibleModelAdapter(ModelRoute("deepseek", "https://deepseek.example.test/v1", "m", "remote_allowed"))
    assert adapter.reasoning_output_reserve == 0 and reply_token_target(adapter) == 4096


@pytest.mark.parametrize("limit", [None, 1, 2048, 8192, 2**31-1, True, "2048", 0, 2**31])
def test_saved_output_limit_reaches_the_chat_executor(limit):
    row = dict(route_ref="endpoint:small", provider_id="example", model="m", privacy="remote_allowed",
               context_tokens=65536, endpoint="https://example.test/v1", max_output_tokens=limit)
    if limit is not None and (type(limit) is not int or not 1 <= limit < 2**31):
        with pytest.raises(ValueError, match="max_output_tokens"):
            normalize_endpoint_configurations([row])
        return
    saved = normalize_endpoint_configurations([row])
    assert saved[0].get("max_output_tokens") == limit
    assert ("max_output_tokens" in saved[0]) == (limit is not None)
    pool = EndpointModelPool(saved, SimpleNamespace(), provider_limits={"example": 1})
    executor = _ExternalModelExecutor(pool.executor("endpoint:small"))
    assert executor.model_output_tokens == limit
    assert reply_token_target(executor) == min(limit or 4096, 12288)
