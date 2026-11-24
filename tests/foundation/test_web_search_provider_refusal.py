"""A provider refusal is actionable, bounded, and never a successful search."""
from types import SimpleNamespace

import pytest

from agent_rocko import mediated_web_requests as web
from agent_rocko.web_search import WebSearchRunner
from .test_mediated_web_requests import PUBLIC_ADDRESS, _admitted


@pytest.mark.parametrize("status,browser", [(202, True), (429, False), (503, True)])
def test_http_refusal_reaches_search_with_recovery_hint_and_releases_activity(
    tmp_path, monkeypatch, status, browser
):
    calls = []

    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            calls.append("request")

        def getresponse(self):
            # No body/header reader: rejected response content must not leak.
            return SimpleNamespace(status=status)

        def close(self):
            calls.append("close")

    monkeypatch.setattr(web, "_PinnedHttpsConnection", Connection)
    broker, _receipt, context, now = _admitted(tmp_path)
    transport = web.PinnedHttpsWebTransport(resolver=lambda *_: (PUBLIC_ADDRESS,))
    runner = WebSearchRunner(broker, transport=transport, clock_ns=lambda: now + 1,
                             browser=object() if browser else None)
    with pytest.raises(web.MediatedWebRequestError) as caught:
        runner(context, {"query": "copy.replace", "domains": ["docs.python.org"]})
    message = str(caught.value)
    assert f"DuckDuckGo search returned HTTP {status}" in message
    assert "no search results" in message
    assert ("explicit alternative provider" in message) is browser
    assert ("No browser research runtime" in message) is (not browser)
    if status in (202, 429):
        assert "Do not keep changing the query" in message
    assert calls == ["request", "close"], "No hidden retries or provider switch"
    assert broker.activity_bindings(active_only=True) == ()
