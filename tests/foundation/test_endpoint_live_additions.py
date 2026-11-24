"""New saved routes go live without replacing any serving executor."""
import threading

import pytest

from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from .test_endpoint_configuration_service import context, manager, route, save


def bound(tmp_path, *, first=None):
    owner = manager(tmp_path)
    save(owner, [route()] if first is None else [first])
    pool = owner.load_pool()
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.endpoint_pool = pool
    owner.bind_live_routes(resolver)
    return owner, pool, resolver


def add(owner, *, ref="endpoint:second", command="add-second", **changes):
    return handle_endpoint_configuration(owner, context(), {
        "action": "endpoints.update", "route": route(route_ref=ref, **changes),
        "expected_revision": owner.store.snapshot()["revision"], "command_id": command})


def test_new_saved_route_is_live_without_request_or_replacing_serving_pool(tmp_path, monkeypatch):
    owner, pool, resolver = bound(tmp_path)
    original = pool.executor("endpoint:example")
    monkeypatch.setattr(original.adapter, "execute",
        lambda *args, **kwargs: pytest.fail("Saving must not invoke a provider"))
    result = add(owner)
    assert result["apply_mode"] == "additive_live"
    assert resolver.endpoint_pool is pool and pool.executor("endpoint:example") is original
    assert resolver.resolve("endpoint:second", capsule_id="child", dispatch_id="next").context_tokens == 8192
    status = owner.status()
    assert not status["restart_required"] and status["loaded_revision"] == 2
    assert owner.loaded_routes_sha256 == owner.store.snapshot()["routes_sha256"]
    replay = handle_endpoint_configuration(owner, context(), {
        "action": "endpoints.update", "route": route(route_ref="endpoint:second"),
        "expected_revision": 1, "command_id": "add-second"})
    assert replay == result
    assert len(pool.configured_model_routes()) == 2


@pytest.mark.parametrize("state", ["inflight", "cooldown"])
def test_addition_preserves_pinned_old_permit_or_cooldown(tmp_path, monkeypatch, state):
    owner, pool, resolver = bound(tmp_path, first=route(usage_policy="free_tier"))
    pinned = resolver.resolve("endpoint:example", capsule_id="child", dispatch_id="admitted")
    old = pool.executor("endpoint:example")
    entered, release = threading.Event(), threading.Event()
    results = []
    worker = None
    if state == "inflight":
        def execute(*args, **kwargs):
            entered.set()
            assert release.wait(5)
            return "original completion"
        monkeypatch.setattr(old.adapter, "execute", execute)
        worker = threading.Thread(target=lambda: results.append(pinned.execute(None)))
        worker.start()
        assert entered.wait(2)
    else:
        def limited(*args, **kwargs):
            raise ModelProviderError("upstream_status", "synthetic rate limit", status_code=429)
        monkeypatch.setattr(old.adapter, "execute", limited)
        with pytest.raises(ModelProviderError):
            pinned.execute(None)
    try:
        assert add(owner)["apply_mode"] == "additive_live"
        assert pool.executor("endpoint:example") is old and pinned.delegate is old
        row = next(r for r in pool.route_statuses() if r["route_ref"] == "endpoint:example")
        assert row["available_capacity"] == 0
        assert row["active_invocation_count"] == int(state == "inflight")
        if state == "cooldown":
            assert row["cooldown_seconds"] > 0
    finally:
        release.set()
        if worker is not None:
            worker.join(5)
    if worker is not None:
        assert results == ["original completion"]
        assert old.status("endpoint:example")["available_capacity"] == 1


def test_future_provider_budget_cannot_authorize_live_activation(tmp_path, monkeypatch):
    owner, pool, _ = bound(tmp_path)
    monkeypatch.setattr(owner, "settings_preview", lambda *args, **kwargs: ({"example": 2, "new-provider": 1}, []))
    result = add(owner, provider_id="new-provider")
    assert result["saved"]["revision"] == 2 and result["apply_mode"] == "restart_required"
    assert owner.status()["restart_required"]
    assert len(pool.configured_model_routes()) == 1
    assert owner.provider_limits == {"example": 2}


def test_pending_edit_is_not_confused_with_an_addition(tmp_path):
    owner, pool, _ = bound(tmp_path)
    assert add(owner, ref="endpoint:example", command="edit-old", context_tokens=16384)["apply_mode"] == "restart_required"
    assert add(owner)["apply_mode"] == "restart_required"
    assert pool.executor("endpoint:example").context_tokens == 8192
    with pytest.raises(LookupError):
        pool.executor("endpoint:second")


def test_rotated_loaded_credential_prevents_mixed_versions(tmp_path):
    owner = manager(tmp_path)
    metadata = owner.credentials.save("example", "bound", "synthetic-old", base_url="https://example.test/v1")
    save(owner, [route(credential_ref="example:bound")])
    pool = owner.load_pool()
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.endpoint_pool = pool
    owner.bind_live_routes(resolver)
    old = pool.executor("endpoint:example")
    owner.credentials.save("example", "bound", "synthetic-new", base_url="https://example.test/v1", expected_version=metadata["version"])
    assert add(owner, credential_ref="example:bound")["apply_mode"] == "restart_required"
    assert pool.executor("endpoint:example") is old and len(pool.configured_model_routes()) == 1
    assert owner.status()["restart_required"]


def test_new_credential_is_folded_into_live_bookkeeping(tmp_path):
    owner, pool, _ = bound(tmp_path)
    metadata = owner.credentials.save("example", "new", "synthetic-key", base_url="https://example.test/v1")
    assert add(owner, credential_ref="example:new")["apply_mode"] == "additive_live"
    assert owner.loaded_credential_versions["example:new"] == metadata["version"]
    assert not owner.status()["restart_required"]
    assert pool.executor("endpoint:second").context_tokens == 8192


def test_other_owner_conflict_never_breaks_inventory(tmp_path, monkeypatch):
    owner, pool, resolver = bound(tmp_path)
    read = resolver.configured_model_routes
    monkeypatch.setattr(resolver, "configured_model_routes",
        lambda: read() + [{"route_ref": "endpoint:second"}])
    assert add(owner)["apply_mode"] == "restart_required"
    assert [r["route_ref"] for r in pool.configured_model_routes()] == ["endpoint:example"]
    refs = [r["route_ref"] for r in resolver.configured_model_routes()]
    assert len(refs) == len(set(refs))


def test_staging_failure_leaves_whole_serving_pool_unchanged(tmp_path, monkeypatch):
    owner, pool, _ = bound(tmp_path)
    before = pool.executor("endpoint:example")
    factory = pool._adapter_factory
    calls = []
    def stage(route, **kwargs):
        calls.append(route.model)
        if len(calls) == 2:
            raise ValueError("private synthetic credential message")
        return factory(route, **kwargs)
    monkeypatch.setattr(pool, "_adapter_factory", stage)
    result = handle_endpoint_configuration(owner, context(), {
        "action": "endpoints.save",
        "routes": [route(), route(route_ref="endpoint:second"), route(route_ref="endpoint:third")],
        "expected_revision": 1, "command_id": "two-new"})
    assert result["saved"]["revision"] == 2 and result["apply_mode"] == "restart_required"
    assert [r["route_ref"] for r in pool.configured_model_routes()] == ["endpoint:example"]
    assert pool.executor("endpoint:example") is before
    assert owner.status()["live_activation_failure"] == "ValueError"
    assert "private synthetic" not in str(owner.status())


@pytest.mark.parametrize("changes", [
    {"endpoint": "http://127.0.0.1:12345/v1", "privacy": "local_only"},
    {"ref": "endpoint:primary"},
])
def test_local_or_loaded_primary_addition_stays_restart_only(tmp_path, changes):
    owner, pool, _ = bound(tmp_path)
    owner.startup_environment["AR_HARNESS_PRIMARY_ROUTE_REF"] = "endpoint:primary"
    assert add(owner, **changes)["apply_mode"] == "restart_required"
    assert len(pool.configured_model_routes()) == 1


def test_cancellation_during_staging_keeps_committed_save_but_no_live_route(tmp_path, monkeypatch):
    owner, pool, _ = bound(tmp_path)
    stopped = [False]
    ctx = context()
    ctx.cancelled = lambda: stopped[0]
    factory = pool._adapter_factory
    def stage(*args, **kwargs):
        adapter = factory(*args, **kwargs)
        stopped[0] = True
        return adapter
    monkeypatch.setattr(pool, "_adapter_factory", stage)
    result = handle_endpoint_configuration(owner, ctx, {
        "action": "endpoints.update", "route": route(route_ref="endpoint:second"),
        "expected_revision": 1, "command_id": "cancel-staged"})
    assert result["saved"]["revision"] == 2 and result["apply_mode"] == "restart_required"
    assert len(owner.store.snapshot()["routes"]) == 2
    assert [r["route_ref"] for r in pool.configured_model_routes()] == ["endpoint:example"]
    assert owner.status()["restart_required"]


def test_status_of_saved_primary_does_not_construct_adapter_or_fetch_secret(tmp_path, monkeypatch):
    owner = manager(tmp_path)
    owner.credentials.save('example', 'bound', 'synthetic-secret', base_url='https://example.test/v1')
    save(owner, [route(credential_ref='example:bound')])
    saved = owner.harness_settings.snapshot()
    owner.harness_settings.save({**saved['settings'], 'primary_route_ref': 'endpoint:example'},
        expected_revision=0, command_id='set-primary', actor_id='operator')
    owner.load_pool()
    metadata_calls = []
    read_metadata = owner.credentials.list
    def metadata():
        metadata_calls.append(True)
        return read_metadata()
    monkeypatch.setattr(owner.credentials, 'list', metadata)
    monkeypatch.setattr(owner.credentials, 'get_for_endpoint',
        lambda *a, **k: pytest.fail('Status must not fetch a primary secret'))
    monkeypatch.setattr('agent_rocko.endpoint_configuration_service.EndpointModelPool',
        lambda *a, **k: pytest.fail('Status must not construct an adapter'))
    status = owner.status()
    assert status['harness']['error'] is None
    assert status['loaded_revision'] == 1 and not status['restart_required']
    assert len(metadata_calls) == 1


def test_status_returns_coherent_loaded_snapshot_while_addition_is_staged(tmp_path, monkeypatch):
    owner, pool, _ = bound(tmp_path)
    entered, release, read_done = threading.Event(), threading.Event(), threading.Event()
    create = pool._adapter_factory
    errors, values = [], []
    def stage(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return create(*args, **kwargs)
    monkeypatch.setattr(pool, '_adapter_factory', stage)
    def writer():
        try: add(owner)
        except BaseException as error: errors.append(error)
    def reader():
        try: values.append(owner.status())
        except BaseException as error: errors.append(error)
        finally: read_done.set()
    write_thread = threading.Thread(target=writer)
    read_thread = threading.Thread(target=reader)
    write_thread.start()
    try:
        assert entered.wait(2)
        read_thread.start()
        assert read_done.wait(1), 'Status was blocked by the writer mutation lock'
        assert len(values) == 1
        # Save committed, new executor not yet published: pending, never false-ready.
        assert values[0]['saved']['revision'] == 2
        assert values[0]['loaded_revision'] == 1 and values[0]['restart_required']
    finally:
        release.set()
        write_thread.join(5)
        if read_thread.ident is not None: read_thread.join(5)
    assert not write_thread.is_alive() and not read_thread.is_alive() and not errors
    assert owner.status()['loaded_revision'] == 2 and not owner.status()['restart_required']


@pytest.mark.parametrize('change', ['deleted', 'rebound'])
def test_metadata_status_still_reports_primary_credential_drift(tmp_path, monkeypatch, change):
    owner = manager(tmp_path)
    key = owner.credentials.save('example', 'bound', 'synthetic-secret', base_url='https://example.test/v1')
    save(owner, [route(credential_ref='example:bound')])
    saved = owner.harness_settings.snapshot()
    owner.harness_settings.save({**saved['settings'], 'primary_route_ref': 'endpoint:example'},
        expected_revision=0, command_id='set-primary', actor_id='operator')
    owner.load_pool()
    if change == 'deleted':
        owner.credentials.delete('example:bound', expected_version=key['version'])
    else:
        owner.credentials.save('example', 'bound', 'synthetic-new', base_url='https://other.test/v1',
                               expected_version=key['version'])
    monkeypatch.setattr(owner.credentials, 'get_for_endpoint',
        lambda *a, **k: pytest.fail('Advisory status must not fetch a secret'))
    status = owner.status()
    assert status['restart_required'] and status['harness']['error'] is not None
