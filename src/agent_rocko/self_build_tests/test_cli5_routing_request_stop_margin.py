"""CLI5: _request_stop reserves cooperative reply headroom before the request deadline."""

from __future__ import annotations

import threading
import unittest
from unittest import mock

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.orchestrator_application_services import _request_stop


class _Clock:
    def __init__(self, now_ns: int) -> None:
        self.now_ns = now_ns

    def __call__(self) -> int:
        return self.now_ns


def _context(*, deadline_monotonic_ns=None, cancel_event=None):
    return ApplicationServiceContext(
        request_id="cli5-request-stop",
        principal=ApplicationPrincipal.internal("cli5-tester", ("orchestrators:read",)),
        deadline_monotonic_ns=deadline_monotonic_ns,
        cancel_event=cancel_event,
    )


class TestCli5RoutingRequestStopMargin(unittest.TestCase):
    def test_five_second_deadline_yields_with_500ms_headroom(self):
        now_ns = 1_000_000_000_000
        clock = _Clock(now_ns)
        context = _context(
            deadline_monotonic_ns=now_ns + 5_000_000_000,
            cancel_event=threading.Event(),
        )
        with mock.patch("time.monotonic_ns", clock):
            should_yield = _request_stop(context)
            clock.now_ns = now_ns + 4_000_000_000
            self.assertFalse(should_yield())
            clock.now_ns = now_ns + 4_600_000_000
            self.assertTrue(should_yield())
            self.assertLess(clock.now_ns, now_ns + 5_000_000_000)

    def test_short_deadline_caps_margin_at_one_quarter_remaining(self):
        now_ns = 1_000_000_000_000
        clock = _Clock(now_ns)
        context = _context(
            deadline_monotonic_ns=now_ns + 40_000_000,
            cancel_event=threading.Event(),
        )
        with mock.patch("time.monotonic_ns", clock):
            should_yield = _request_stop(context)
            clock.now_ns = now_ns + 20_000_000
            self.assertFalse(should_yield())
            clock.now_ns = now_ns + 35_000_000
            self.assertTrue(should_yield())

    def test_expired_deadline_yields_immediately(self):
        now_ns = 1_000_000_000_000
        clock = _Clock(now_ns)
        context = _context(
            deadline_monotonic_ns=now_ns,
            cancel_event=threading.Event(),
        )
        with mock.patch("time.monotonic_ns", clock):
            should_yield = _request_stop(context)
            self.assertTrue(should_yield())

    def test_explicit_cancel_yields_immediately(self):
        now_ns = 1_000_000_000_000
        clock = _Clock(now_ns)
        cancel_event = threading.Event()
        context = _context(
            deadline_monotonic_ns=now_ns + 5_000_000_000,
            cancel_event=cancel_event,
        )
        with mock.patch("time.monotonic_ns", clock):
            should_yield = _request_stop(context)
            clock.now_ns = now_ns + 1_000_000_000
            self.assertFalse(should_yield())
            cancel_event.set()
            self.assertTrue(should_yield())

    def test_none_signal_returns_none(self):
        context = _context()
        self.assertIsNone(context.effective_cancellation)
        self.assertIsNone(_request_stop(context))

    def test_no_deadline_tracks_signal_is_set(self):
        cancel_event = threading.Event()
        context = _context(cancel_event=cancel_event)
        should_yield = _request_stop(context)
        self.assertFalse(should_yield())
        cancel_event.set()
        self.assertTrue(should_yield())


def test_cli5_routing_request_stop_margin():
    for name in (
        "test_five_second_deadline_yields_with_500ms_headroom",
        "test_short_deadline_caps_margin_at_one_quarter_remaining",
        "test_expired_deadline_yields_immediately",
        "test_explicit_cancel_yields_immediately",
        "test_none_signal_returns_none",
        "test_no_deadline_tracks_signal_is_set",
    ):
        getattr(TestCli5RoutingRequestStopMargin(name), name)()


if __name__ == "__main__":
    unittest.main()
