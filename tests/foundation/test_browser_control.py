"""Focused fake-driver checks for the bounded product browser runtime."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from types import SimpleNamespace

import pytest

import agent_rocko.browser_control as browser_control_module
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.browser_control import (
    BrowserBackendAvailability,
    BrowserControlForbidden,
    BrowserControlRuntime,
    BrowserControlShutdownParticipant,
    BrowserNavigationPolicy,
    BrowserNavigationRejected,
    DefaultBrowserDriverFactory,
    build_browser_control_application_service_binding,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


class _FakeDriver:
    backend_id = "playwright"

    def __init__(
        self,
        *,
        block_snapshots: bool = False,
        events: list[str] | None = None,
        close_clean: bool = True,
    ) -> None:
        self.closed = False
        self.actions: list[tuple[str, str, dict[str, object]]] = []
        self.navigations: list[tuple[str, str]] = []
        self.active = 0
        self.maximum_active = 0
        self.lock = threading.Lock()
        self.snapshot_entered = threading.Event()
        self.snapshot_release = threading.Event()
        self.events = events
        self.close_clean = close_clean
        if not block_snapshots:
            self.snapshot_release.set()

    def navigate(
        self, url: str, *, policy: str, timeout_ms: int
    ) -> Mapping[str, object]:
        self.navigations.append((url, policy))
        return {
            "url": url,
            "title": "Example",
            "navigation_policy": policy,
            "http_status": 200,
            "timeout_ms": timeout_ms,
        }

    def snapshot(
        self, *, include_text: bool, max_nodes: int
    ) -> Mapping[str, object]:
        with self.lock:
            self.active += 1
            self.maximum_active = max(self.maximum_active, self.active)
        self.snapshot_entered.set()
        self.snapshot_release.wait(timeout=5)
        try:
            nodes = [
                {
                    "handle_key": "k_0123456789abcdef_1",
                    "role": "button",
                    "name": "Continue",
                    "kind": "interactive",
                },
                {
                    "handle_key": "k_0123456789abcdef_2",
                    "role": "heading",
                    "name": "Example heading" if include_text else "Example",
                    "kind": "semantic",
                    "level": 2,
                },
            ][:max_nodes]
            return {
                "nodes": nodes,
                "truncated": False,
                "url": "https://example.com/",
                "title": "Example",
                "viewport": {"width": 1280, "height": 800},
            }
        finally:
            with self.lock:
                self.active -= 1

    def act(
        self,
        handle_key: str,
        action: str,
        arguments: Mapping[str, object],
        *,
        timeout_ms: int,
    ) -> Mapping[str, object]:
        self.actions.append((handle_key, action, dict(arguments)))
        return {"url": "https://example.com/next", "title": "Next"}

    def screenshot(self, *, full_page: bool, timeout_ms: int) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + b"bounded-fake-png"

    def close(self) -> bool:
        self.closed = True
        if self.events is not None:
            self.events.append("driver.close")
        self.snapshot_release.set()
        return self.close_clean


class _FakeFactory:
    def __init__(
        self,
        *,
        available: bool = True,
        block_snapshots: bool = False,
        events: list[str] | None = None,
        open_error: Exception | None = None,
        close_clean: bool = True,
        block_open: bool = False,
    ):
        self.available = available
        self.block_snapshots = block_snapshots
        self.events = events
        self.open_error = open_error
        self.close_clean = close_clean
        self.open_entered = threading.Event()
        self.open_release = threading.Event()
        if not block_open:
            self.open_release.set()
        self.drivers: list[_FakeDriver] = []

    def availability(self) -> tuple[BrowserBackendAvailability, ...]:
        return (
            BrowserBackendAvailability(
                "playwright",
                self.available,
                "test",
                self.available,
                "fake backend available" if self.available else "fake backend absent",
            ),
        )

    def open_session(self, *, viewport, navigation_policy):
        self.open_entered.set()
        self.open_release.wait(timeout=5)
        if self.open_error is not None:
            raise self.open_error
        driver = _FakeDriver(
            block_snapshots=self.block_snapshots,
            events=self.events,
            close_clean=self.close_clean,
        )
        self.drivers.append(driver)
        return driver


class _FakeResourceBroker:
    def __init__(
        self,
        *,
        admitted: bool = True,
        events: list[str] | None = None,
    ) -> None:
        self.admitted = admitted
        self.events = events if events is not None else []
        self.requests = []
        self.receipts = {}
        self.active_activities: set[str] = set()
        self.stopped_activities: set[str] = set()
        self.released: set[str] = set()

    def admit(self, request, *, now_ns):
        self.events.append("lease.admit")
        self.requests.append(request)
        if not self.admitted:
            return SimpleNamespace(
                admitted=False,
                receipt=None,
                reason="insufficient_resources",
                replayed=False,
            )
        receipt = SimpleNamespace(
            lease_id=f"lease-{len(self.receipts) + 1}",
            fencing_token=1,
            request=request,
            expires_at_ns=now_ns + request.lease_duration_ns,
        )
        self.receipts[receipt.lease_id] = receipt
        return SimpleNamespace(
            admitted=True,
            receipt=receipt,
            reason=None,
            replayed=False,
        )

    def renew(
        self,
        *,
        lease_id,
        fencing_token,
        owner_instance_id,
        now_ns,
        lease_duration_ns,
    ):
        del fencing_token, owner_instance_id
        receipt = self.receipts[lease_id]
        receipt.expires_at_ns = now_ns + lease_duration_ns
        self.events.append("lease.renew")
        return receipt

    def bind_activity(
        self,
        receipt,
        *,
        activity_kind,
        activity_id,
        now_ns,
    ):
        del activity_kind, now_ns
        self.events.append("activity.bind")
        self.active_activities.add(activity_id)
        return SimpleNamespace(lease_id=receipt.lease_id, status="active")

    def confirm_activity_stopped(
        self,
        *,
        lease_id,
        fencing_token,
        owner_instance_id,
        operation_id,
        activity_kind,
        activity_id,
        now_ns,
        reason,
    ):
        del (
            lease_id,
            fencing_token,
            owner_instance_id,
            operation_id,
            activity_kind,
            now_ns,
            reason,
        )
        if activity_id in self.active_activities:
            self.events.append("activity.stop")
            self.active_activities.remove(activity_id)
            self.stopped_activities.add(activity_id)
        elif activity_id not in self.stopped_activities:
            raise RuntimeError("unknown activity")
        return SimpleNamespace(status="stopped"), SimpleNamespace(status="active")

    def release(
        self,
        *,
        lease_id,
        fencing_token,
        owner_instance_id,
        operation_id,
        now_ns,
        reason,
        forced=False,
    ):
        del fencing_token, owner_instance_id, operation_id, now_ns, reason, forced
        if self.active_activities:
            raise RuntimeError("activity still active")
        if lease_id not in self.released:
            self.events.append("lease.release")
            self.released.add(lease_id)
        return SimpleNamespace(status="released")


def _context(principal_id: str = "alice") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        f"request-{principal_id}",
        ApplicationPrincipal.internal(principal_id, ("browser:control",)),
    )


def _runtime(tmp_path, factory=None, **kwargs) -> BrowserControlRuntime:
    resource_broker = kwargs.pop("resource_broker", None) or _FakeResourceBroker()
    return BrowserControlRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        driver_factory=factory or _FakeFactory(),
        navigation_policy=BrowserNavigationPolicy(
            ("http://127.0.0.1:10190",),
            resolver=lambda host, port: ("93.184.216.34",),
        ),
        resource_broker=resource_broker,
        owner_instance_id="instance-browser-test",
        **kwargs,
    )


def _real_resource_broker(tmp_path) -> GlobalResourceBroker:
    total = ResourceVector(
        4_000,
        4 * 1024**3,
        64,
        256 * 1024**2,
        256 * 1024**2,
        {},
        256 * 1024**2,
        0,
        {},
    )
    empty = ResourceVector(0, 0, 0, 0, 0, {}, 0, 0, {})
    return GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(total, empty, empty),
    )


def test_navigation_policy_separates_public_and_exact_private_origins():
    addresses = {
        "example.com": ("93.184.216.34",),
        "internal.example": ("127.0.0.1",),
    }
    policy = BrowserNavigationPolicy(
        ("http://127.0.0.1:10190",),
        resolver=lambda host, port: addresses[host],
    )

    public = policy.validate("https://example.com/path", policy="public")
    assert public.origin == "https://example.com"
    assert public.resolved_addresses == ("93.184.216.34",)
    with pytest.raises(BrowserNavigationRejected, match="non-global"):
        policy.validate("http://internal.example", policy="public")
    private = policy.validate(
        "http://127.0.0.1:10190/api/v1/system/health",
        policy="private_exact",
    )
    assert private.origin == "http://127.0.0.1:10190"
    with pytest.raises(BrowserNavigationRejected, match="exactly configured"):
        policy.validate("http://127.0.0.1:10191/", policy="private_exact")
    with pytest.raises(BrowserNavigationRejected, match="credentials"):
        policy.validate("https://user:secret@example.com", policy="public")


def test_sessions_are_owner_scoped_bounded_and_cleanly_closed(tmp_path):
    factory = _FakeFactory()
    runtime = _runtime(
        tmp_path,
        factory,
        maximum_sessions=2,
        maximum_sessions_per_owner=1,
    )
    opened = runtime.open_session(_context("alice"), viewport=(1280, 800))
    assert runtime.list_sessions(_context("alice"))["session_count"] == 1
    assert runtime.list_sessions(_context("bob"))["session_count"] == 0
    with pytest.raises(BrowserControlForbidden, match="another principal"):
        runtime.close_session(_context("bob"), opened["session_id"])
    with pytest.raises(Exception, match="owner session capacity"):
        runtime.open_session(_context("alice"), viewport=(1280, 800))

    assert runtime.close_session(_context("alice"), opened["session_id"])["clean"]
    assert factory.drivers[0].closed


def test_binding_uses_generation_scoped_refs_and_explicit_effect_confirmation(tmp_path):
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    opened = binding.handler(context, {"action": "session.open"})
    session_id = opened["session_id"]
    navigated = binding.handler(
        context,
        {
            "action": "navigate",
            "session_id": session_id,
            "url": "https://example.com/",
        },
    )
    assert navigated["refs_invalidated"] is True
    snapshot = binding.handler(
        context,
        {"action": "snapshot", "session_id": session_id, "include_text": True},
    )
    assert snapshot["refs_generation"] == 1
    assert snapshot["nodes"][0]["ref"] == "s1-n1"
    first_hash = snapshot["snapshot_sha256"]

    with pytest.raises(ApplicationServiceError) as rejected:
        binding.handler(
            context,
            {
                "action": "interact",
                "session_id": session_id,
                "ref": "s1-n1",
                "interaction": "click",
            },
        )
    assert rejected.value.code == "browser.forbidden"

    acted = binding.handler(
        context,
        {
            "action": "interact",
            "session_id": session_id,
            "ref": "s1-n1",
            "interaction": "click",
            "confirm": True,
        },
    )
    assert acted["refs_invalidated"] is True
    with pytest.raises(ApplicationServiceError) as stale:
        binding.handler(
            context,
            {
                "action": "interact",
                "session_id": session_id,
                "ref": "s1-n1",
                "interaction": "click",
                "confirm": True,
            },
        )
    assert stale.value.code == "browser.stale_reference"

    second = binding.handler(
        context,
        {"action": "snapshot", "session_id": session_id, "include_text": True},
    )
    assert second["refs_generation"] == 2
    assert second["nodes"][0]["ref"] == "s2-n1"
    assert second["snapshot_sha256"] == first_hash
    runtime.close_session(context, session_id)


def test_private_navigation_requires_both_exact_origin_and_confirmation(tmp_path):
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    session_id = binding.handler(context, {"action": "session.open"})["session_id"]

    with pytest.raises(ApplicationServiceError) as confirmation:
        binding.handler(
            context,
            {
                "action": "navigate",
                "session_id": session_id,
                "url": "http://127.0.0.1:10190/health",
                "navigation_policy": "private_exact",
            },
        )
    assert confirmation.value.code == "browser.forbidden"
    accepted = binding.handler(
        context,
        {
            "action": "navigate",
            "session_id": session_id,
            "url": "http://127.0.0.1:10190/health",
            "navigation_policy": "private_exact",
            "confirm_private": True,
        },
    )
    assert accepted["navigation_policy"] == "private_exact"
    runtime.close_session(context, session_id)


def test_screenshot_is_an_immutable_artifact_and_never_an_exposed_path(tmp_path):
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    session_id = binding.handler(context, {"action": "session.open"})["session_id"]

    first = binding.handler(
        context,
        {"action": "screenshot", "session_id": session_id, "full_page": True},
    )
    second = binding.handler(
        context,
        {"action": "screenshot", "session_id": session_id, "full_page": False},
    )
    assert first["content_exposed_as_path"] is False
    assert "path" not in first
    assert first["artifact"]["media_type"] == "image/png"
    assert first["artifact"]["artifact_id"] == second["artifact"]["artifact_id"]
    assert runtime.artifact_store.verify(first["artifact"]["artifact_id"])
    runtime.close_session(context, session_id)


def test_one_worker_serializes_concurrent_calls_and_shutdown_is_complete(tmp_path):
    factory = _FakeFactory(block_snapshots=True)
    runtime = _runtime(tmp_path, factory)
    context = _context()
    session_id = runtime.open_session(context, viewport=(1280, 800))["session_id"]
    results: list[Mapping[str, object]] = []

    def snapshot() -> None:
        results.append(
            runtime.snapshot(
                context,
                session_id=session_id,
                include_text=False,
                max_nodes=10,
                max_text_bytes=4096,
                timeout_seconds=5,
            )
        )

    first = threading.Thread(target=snapshot)
    second = threading.Thread(target=snapshot)
    first.start()
    assert factory.drivers[0].snapshot_entered.wait(timeout=2)
    second.start()
    time.sleep(0.05)
    factory.drivers[0].snapshot_release.set()
    first.join(timeout=3)
    second.join(timeout=3)
    assert len(results) == 2
    assert factory.drivers[0].maximum_active == 1

    receipt = BrowserControlShutdownParticipant(runtime).stop()
    assert receipt["clean"] is True
    assert receipt["remaining_cleanup_count"] == 0
    assert receipt["remaining_worker_count"] == 0
    assert receipt["remaining_resource_count"] == 0
    assert runtime.availability()["lifecycle_state"] == "draining"


def test_unavailable_optional_stack_is_truthful_and_does_not_launch(tmp_path):
    factory = _FakeFactory(available=False)
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)

    assert binding.status_provider().availability == "unavailable"
    with pytest.raises(Exception, match="unavailable"):
        runtime.open_session(_context(), viewport=(1280, 800))
    assert factory.drivers == []


def test_executable_does_not_make_an_unqualified_package_version_available(
    monkeypatch,
):
    monkeypatch.setattr(
        browser_control_module,
        "_package_version",
        lambda _distribution: "1.61.0",
    )
    monkeypatch.setattr(
        browser_control_module,
        "_find_playwright_executable",
        lambda: "C:/verified/chromium.exe",
    )

    unsupported = DefaultBrowserDriverFactory(
        "playwright"
    ).availability()[0]
    assert unsupported.available is False
    assert unsupported.executable_verified is True
    assert "outside the qualified" in unsupported.reason

    monkeypatch.setattr(
        browser_control_module,
        "_package_version",
        lambda _distribution: "1.60.0",
    )
    supported = DefaultBrowserDriverFactory("playwright").availability()[0]
    assert supported.available is True


def test_playwright_auto_discovery_uses_package_browser_revision(tmp_path, monkeypatch):
    root = tmp_path / "ms-playwright"
    for revision in ("1223", "1427"):
        executable = (
            root
            / f"chromium_headless_shell-{revision}"
            / "chrome-headless-shell-linux64"
            / "chrome-headless-shell"
        )
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"browser")
        executable.chmod(0o755)
    monkeypatch.delenv("AR_PLAYWRIGHT_EXECUTABLE", raising=False)
    monkeypatch.setattr(browser_control_module, "_playwright_cache_roots", lambda: (root,))
    monkeypatch.setattr(
        browser_control_module,
        "_playwright_browser_revisions",
        lambda: {"chromium": "1223", "chromium-headless-shell": "1223"},
    )

    assert browser_control_module._find_playwright_executable() == str(
        root
        / "chromium_headless_shell-1223"
        / "chrome-headless-shell-linux64"
        / "chrome-headless-shell"
    )
    (
        root
        / "chromium_headless_shell-1223"
        / "chrome-headless-shell-linux64"
        / "chrome-headless-shell"
    ).unlink()
    assert browser_control_module._find_playwright_executable() is None


def test_invalid_backend_selection_is_unavailable_without_launch():
    factory = DefaultBrowserDriverFactory("not-a-backend")

    availability = factory.availability()

    assert len(availability) == 1
    assert availability[0].available is False
    assert "configuration is invalid" in availability[0].reason


def test_catalog_binding_is_reachable_remotely_only_with_browser_scope(tmp_path):
    runtime = _runtime(tmp_path)
    registry = build_application_service_registry(
        (build_browser_control_application_service_binding(runtime),)
    )
    route = registry.resolve_route("POST", "/api/v1/browser/actions")
    assert route is not None
    assert route.capability_id == "browser.control"
    allowed = ApplicationServiceContext(
        "request-remote-allowed",
        ApplicationPrincipal(
            "remote-user",
            "http",
            ("browser:control",),
            True,
            True,
        ),
    )
    denied = ApplicationServiceContext(
        "request-remote-denied",
        ApplicationPrincipal("remote-user", "http", (), True, True),
    )

    accepted = registry.invoke(
        "browser.control", allowed, {"action": "session.list"}
    )
    rejected = registry.invoke(
        "browser.control", denied, {"action": "session.list"}
    )

    assert accepted.ok
    assert accepted.as_dict()["result"]["session_count"] == 0
    assert rejected.status == 403
    assert rejected.error_code == "capability.forbidden"


def test_h2_denial_fails_before_browser_worker_start(tmp_path):
    events: list[str] = []
    broker = _FakeResourceBroker(admitted=False, events=events)
    factory = _FakeFactory(events=events)
    runtime = _runtime(
        tmp_path,
        factory,
        resource_broker=broker,
    )

    with pytest.raises(Exception, match="resource admission was rejected"):
        runtime.open_session(_context(), viewport=(1280, 800))

    assert events == ["lease.admit"]
    assert factory.drivers == []
    assert runtime.list_sessions(_context())["session_count"] == 0


def test_missing_h2_authority_blocks_capability_without_launch(tmp_path):
    factory = _FakeFactory()
    runtime = BrowserControlRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        driver_factory=factory,
        navigation_policy=BrowserNavigationPolicy(
            resolver=lambda _host, _port: ("93.184.216.34",)
        ),
        owner_instance_id="instance-browser-test",
    )

    availability = runtime.availability()
    assert availability["available"] is False
    assert availability["lifecycle_state"] == "blocked"
    assert availability["resource_governance"]["available"] is False
    with pytest.raises(Exception, match="unavailable"):
        runtime.open_session(_context(), viewport=(1280, 800))
    assert factory.drivers == []


def test_invalid_private_origin_configuration_blocks_only_browser(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("AR_BROWSER_PRIVATE_ORIGINS", "file:///not-an-origin")
    factory = _FakeFactory()
    runtime = BrowserControlRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        driver_factory=factory,
        resource_broker=_FakeResourceBroker(),
        owner_instance_id="instance-browser-test",
    )

    availability = runtime.availability()
    assert availability["available"] is False
    assert availability["lifecycle_state"] == "blocked"
    assert availability["navigation_configuration_valid"] is False
    assert factory.drivers == []


def test_h2_cleanup_is_process_first_bounded_and_replay_safe(tmp_path):
    events: list[str] = []
    broker = _FakeResourceBroker(events=events)
    factory = _FakeFactory(events=events)
    runtime = _runtime(
        tmp_path,
        factory,
        resource_broker=broker,
    )

    opened = runtime.open_session(_context(), viewport=(1280, 800))
    receipt = opened["resource_lease"]
    assert receipt["status"] == "active"
    request = broker.requests[0]
    assert request.workload_kind == "tool"
    assert request.admission_class.name == "batch"
    assert request.requested.cpu_millicores == 1_000
    assert request.requested.ram_bytes == 1024**3
    assert request.requested.process_slots == 8

    closed = runtime.close_session(_context(), opened["session_id"])
    assert closed["resource_lease"] == {
        "lease_id": receipt["lease_id"],
        "status": "released",
    }
    assert events == [
        "lease.admit",
        "activity.bind",
        "driver.close",
        "activity.stop",
        "lease.release",
    ]

    participant = BrowserControlShutdownParticipant(runtime)
    assert participant.stop()["clean"] is True
    assert participant.stop()["clean"] is True
    assert events.count("activity.stop") == 1
    assert events.count("lease.release") == 1


def test_real_h2_broker_records_and_releases_exact_session_activity(tmp_path):
    broker = _real_resource_broker(tmp_path)
    runtime = _runtime(
        tmp_path,
        _FakeFactory(),
        resource_broker=broker,
    )

    opened = runtime.open_session(_context(), viewport=(1280, 800))
    lease_id = opened["resource_lease"]["lease_id"]
    active = broker.activity_bindings(active_only=True)
    assert broker.lease_view(lease_id).status == "active"
    assert len(active) == 1
    assert active[0].activity_kind == "browser_session"
    assert active[0].activity_id == opened["session_id"]

    runtime.close_session(_context(), opened["session_id"])

    assert broker.lease_view(lease_id).status == "released"
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.activity_bindings()[0].status == "stopped"


def test_active_session_renews_exact_h2_lease_before_work(tmp_path):
    broker = _FakeResourceBroker()
    runtime = _runtime(
        tmp_path,
        _FakeFactory(),
        resource_broker=broker,
    )
    opened = runtime.open_session(_context(), viewport=(1280, 800))
    receipt = broker.receipts[opened["resource_lease"]["lease_id"]]
    previous_expiry = receipt.expires_at_ns
    receipt.expires_at_ns = max(time.time_ns(), 1) + 1

    runtime.snapshot(
        _context(),
        session_id=opened["session_id"],
        include_text=False,
        max_nodes=10,
        max_text_bytes=4096,
        timeout_seconds=5,
    )

    assert "lease.renew" in broker.events
    assert receipt.expires_at_ns > previous_expiry
    runtime.close_session(_context(), opened["session_id"])


def test_owner_worker_expires_idle_session_before_h2_lease(tmp_path):
    broker = _FakeResourceBroker()
    factory = _FakeFactory()
    runtime = _runtime(
        tmp_path,
        factory,
        resource_broker=broker,
        session_ttl_seconds=1,
    )
    opened = runtime.open_session(_context(), viewport=(1280, 800))
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not factory.drivers[0].closed:
        time.sleep(0.05)

    assert factory.drivers[0].closed
    assert opened["session_id"] not in broker.active_activities
    assert broker.released == {opened["resource_lease"]["lease_id"]}
    assert runtime.list_sessions(_context())["session_count"] == 0


def test_cancelled_operation_closes_worker_then_h2_activity_and_lease(tmp_path):
    events: list[str] = []
    broker = _FakeResourceBroker(events=events)
    factory = _FakeFactory(block_snapshots=True, events=events)
    runtime = _runtime(
        tmp_path,
        factory,
        resource_broker=broker,
    )
    opened = runtime.open_session(_context(), viewport=(1280, 800))
    cancel_event = threading.Event()
    context = ApplicationServiceContext(
        "request-cancelled-browser",
        ApplicationPrincipal.internal("alice", ("browser:control",)),
        cancel_event=cancel_event,
    )
    errors: list[BaseException] = []

    def snapshot() -> None:
        try:
            runtime.snapshot(
                context,
                session_id=opened["session_id"],
                include_text=False,
                max_nodes=10,
                max_text_bytes=4096,
                timeout_seconds=5,
            )
        except BaseException as exc:
            errors.append(exc)

    call = threading.Thread(target=snapshot)
    call.start()
    assert factory.drivers[0].snapshot_entered.wait(timeout=2)
    cancel_event.set()
    time.sleep(0.1)
    factory.drivers[0].snapshot_release.set()
    call.join(timeout=3)

    assert len(errors) == 1
    assert "cancelled" in str(errors[0])
    assert events[-3:] == ["driver.close", "activity.stop", "lease.release"]
    assert runtime.list_sessions(_context())["session_count"] == 0


def test_browser_init_failure_releases_already_bound_h2_activity(tmp_path):
    events: list[str] = []
    broker = _FakeResourceBroker(events=events)
    runtime = _runtime(
        tmp_path,
        _FakeFactory(events=events, open_error=RuntimeError("driver failed")),
        resource_broker=broker,
    )

    with pytest.raises(Exception, match="could not start"):
        runtime.open_session(_context(), viewport=(1280, 800))

    assert events == [
        "lease.admit",
        "activity.bind",
        "activity.stop",
        "lease.release",
    ]
    assert BrowserControlShutdownParticipant(runtime).stop()["clean"] is True


def test_cancelled_session_initialization_closes_and_releases_h2(tmp_path):
    events: list[str] = []
    broker = _FakeResourceBroker(events=events)
    factory = _FakeFactory(events=events, block_open=True)
    runtime = _runtime(
        tmp_path,
        factory,
        resource_broker=broker,
    )
    cancel_event = threading.Event()
    context = ApplicationServiceContext(
        "request-cancelled-open",
        ApplicationPrincipal.internal("alice", ("browser:control",)),
        cancel_event=cancel_event,
    )
    errors: list[BaseException] = []

    def open_session() -> None:
        try:
            runtime.open_session(context, viewport=(1280, 800))
        except BaseException as exc:
            errors.append(exc)

    call = threading.Thread(target=open_session)
    call.start()
    assert factory.open_entered.wait(timeout=2)
    cancel_event.set()
    time.sleep(0.1)
    factory.open_release.set()
    call.join(timeout=3)

    assert len(errors) == 1
    assert "cancelled" in str(errors[0])
    assert events[-3:] == ["driver.close", "activity.stop", "lease.release"]
    assert BrowserControlShutdownParticipant(runtime).stop()["clean"] is True


def test_unclean_browser_close_retains_fenced_h2_lease(tmp_path):
    events: list[str] = []
    broker = _FakeResourceBroker(events=events)
    runtime = _runtime(
        tmp_path,
        _FakeFactory(events=events, close_clean=False),
        resource_broker=broker,
    )
    opened = runtime.open_session(_context(), viewport=(1280, 800))

    with pytest.raises(Exception, match="did not complete cleanly"):
        runtime.close_session(_context(), opened["session_id"])

    assert events == ["lease.admit", "activity.bind", "driver.close"]
    assert broker.active_activities == {opened["session_id"]}
    assert broker.released == set()
    assert runtime.availability()["orphaned_resource_count"] == 1
    with pytest.raises(Exception, match="survived bounded shutdown"):
        BrowserControlShutdownParticipant(runtime).stop()


def test_invalid_preview_origins_rejected_without_unhandled_value_error(tmp_path):
    from agent_rocko.application_services import ApplicationServiceError
    from agent_rocko.browser_control import build_browser_control_application_service_binding
    from agent_rocko.task_browser_permissions import permits

    # 1. Authorization helper returns False instead of raising ValueError on malformed preview_origins.
    for bad in (["ftp://example.com"], ["not-a-url"], "http://127.0.0.1:3000"):
        assert permits(
            None,
            None,
            {"action": "session.open", "preview_origins": bad},
            {"browser_origins": ("http://127.0.0.1:3000",)},
            frozenset(),
        ) is False

    # 2. Browser application service rejects malformed preview_origins with structured 4xx (not unhandled ValueError/500).
    runtime = _runtime(tmp_path, _FakeFactory())
    binding = build_browser_control_application_service_binding(runtime)
    for bad in (["ftp://bad.example"], "http://127.0.0.1:3000"):
        with pytest.raises(ApplicationServiceError) as exc_info:
            binding.handler(_context(), {"action": "session.open", "preview_origins": bad})
        assert 400 <= exc_info.value.status < 500
    assert BrowserControlShutdownParticipant(runtime).stop()["clean"] is True
