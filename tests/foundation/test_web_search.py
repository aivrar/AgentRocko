"""TQ web search transfer: reviewed pinned target, donor parser, approval-gated."""

from __future__ import annotations

import pytest

from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.mediated_web_requests import (
    DEFAULT_MEDIATED_WEB_USER_AGENT,
    MediatedWebRequestError,
    MediatedWebTransportResponse,
    ReviewedWebTarget,
)
from agent_rocko.web_search import (
    DONOR_BROWSER_USER_AGENT,
    DUCKDUCKGO_FRESHNESS_TARGETS,
    DUCKDUCKGO_TARGET,
    WebSearchRunner,
    effective_query,
    normalize_result_href,
    normalize_search_domains,
    parse_search_results,
)

from .test_mediated_web_requests import PUBLIC_ADDRESS, _admitted

RESULTS_HTML = """
<div class="result"><h2><a rel="nofollow" class="result__a" href="https://docs.example.org/guide">Guide &amp; <b>Docs</b></a></h2>
<a class="result__snippet" href="https://docs.example.org/guide">How to   configure <b>WSL</b>.</a></div>
<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fblog.example.com%2Fpost%3Fid%3D7&amp;rut=x">Wrapped</a></h2></div>
<div class="result"><h2><a class="result__a" href="https://duckduckgo.com/settings">Chrome link</a></h2></div>
<div class="result"><h2><a class="result__a" href="javascript:alert(1)">Script</a></h2></div>
<div class="result"><h2><a class="result__a" href="https://user:pw@evil.example/">Credentials</a></h2></div>
<div class="result"><h2><a class="result__a" href="https://docs.example.org/guide">Duplicate</a></h2></div>
"""
CHALLENGE_HTML = """<html><title>DuckDuckGo</title><div class="anomaly-modal__modal">
<p>Unfortunately, bots use DuckDuckGo too. Please complete the following challenge to confirm
this search was made by a human.</p></div></html>"""


class _Transport:
    def __init__(self, body: str) -> None:
        self.body = body.encode("utf-8")
        self.calls = []

    def fetch(self, target, url, *, cancellation=None):
        self.calls.append((target, url))
        return MediatedWebTransportResponse(200, url, "text/html", self.body, 0, (PUBLIC_ADDRESS,))


def test_parser_keeps_safe_unique_public_results_with_snippets():
    results, challenge = parse_search_results(RESULTS_HTML, 20, [])
    assert challenge == ""
    assert results == [
        {"title": "Guide & Docs", "url": "https://docs.example.org/guide", "snippet": "How to configure WSL."},
        {"title": "Wrapped", "url": "https://blog.example.com/post?id=7", "snippet": ""},
    ]
    assert parse_search_results(RESULTS_HTML, 1, [])[0] == results[:1]
    assert parse_search_results(RESULTS_HTML, 20, ["blog.example.com"])[0] == results[1:]


def test_challenge_page_is_reported_not_silently_empty():
    results, challenge = parse_search_results(CHALLENGE_HTML, 20, [])
    assert results == [] and challenge == "anomaly-modal"


@pytest.mark.parametrize("href,expected", [
    ("https://a.example/x#frag", "https://a.example/x"),
    ("/l/?uddg=https%3A%2F%2Fb.example%2F", "https://b.example/"),
    ("https://duck.com/anything", ""),
    ("ftp://c.example/", ""),
    ("", ""),
])
def test_result_links_are_unwrapped_and_restricted_to_public_http(href, expected):
    assert normalize_result_href(href) == expected


def test_query_and_domain_filters_are_bounded():
    assert normalize_search_domains(["site:Docs.Example.org", "https://blog.example.com/x", "docs.example.org"]) == [
        "docs.example.org", "blog.example.com"]
    assert effective_query("  wsl   gpu ", ["a.example"]) == "wsl gpu (site:a.example)"
    for bad in (["not a domain"], ["a.example"] * 1 + [f"d{i}.example" for i in range(6)]):
        with pytest.raises(MediatedWebRequestError):
            normalize_search_domains(bad)
    with pytest.raises(MediatedWebRequestError):
        effective_query("   ", [])
    with pytest.raises(MediatedWebRequestError):
        effective_query("x" * 501, [])


def test_search_target_is_exact_and_only_it_uses_the_browser_user_agent():
    assert DUCKDUCKGO_TARGET.endpoint_url == "https://html.duckduckgo.com/html/"
    assert DUCKDUCKGO_TARGET.allowed_redirect_hosts == ("html.duckduckgo.com",)
    assert DUCKDUCKGO_TARGET.user_agent == DONOR_BROWSER_USER_AGENT
    plain = ReviewedWebTarget("fetch.example", "1.0.0", "d", "https://a.example/x", None,
                              ("a.example",), ("text/plain",))
    assert plain.user_agent is None and "user_agent" not in plain.as_dict()
    assert DEFAULT_MEDIATED_WEB_USER_AGENT == "Agent-Rocko-bounded-web/1"
    with pytest.raises(ValueError):
        ReviewedWebTarget("t.example", "1.0.0", "d", "https://a.example/x", None,
                          ("a.example",), ("text/plain",), user_agent="bad\nagent")


def test_search_runs_through_the_reviewed_runner_and_returns_structured_untrusted_results(tmp_path):
    broker, _receipt, context, now_ns = _admitted(tmp_path)
    transport = _Transport(RESULTS_HTML)
    runner = WebSearchRunner(broker, transport=transport, clock_ns=lambda: now_ns + 1)
    catalog = MediatedBackendToolCatalog((runner.binding(),))
    definition = runner.binding().definition
    assert definition.tool_id == "web.search" and definition.approval_required is True
    assert definition.effect == "external_effect" and catalog is not None
    result = runner(context, {"query": "configure wsl", "max_results": 5, "domains": ["docs.example.org"]})
    assert result["results"] == [{"title": "Guide & Docs", "url": "https://docs.example.org/guide",
                                  "snippet": "How to configure WSL."}]
    assert result["untrusted_external_content"] is True and result["blocked"] is False
    assert "content" not in result, "Raw HTML never reaches the model"
    target, url = transport.calls[0]
    assert target is DUCKDUCKGO_TARGET
    assert url == "https://html.duckduckgo.com/html/?q=configure+wsl+%28site%3Adocs.example.org%29"
    assert broker.activity_bindings(active_only=True) == ()


def test_search_reports_a_bot_challenge(tmp_path):
    broker, _receipt, context, now_ns = _admitted(tmp_path)
    runner = WebSearchRunner(broker, transport=_Transport(CHALLENGE_HTML), clock_ns=lambda: now_ns + 1)
    result = runner(context, {"query": "anything"})
    assert result["blocked"] is True and result["results"] == []
    assert "bot challenge" in result["blocked_reason"]
    with pytest.raises(MediatedWebRequestError):
        runner(context, {"query": "x", "max_results": 50})


def test_freshness_selects_an_exact_reviewed_target(tmp_path):
    broker, _receipt, context, now_ns = _admitted(tmp_path)
    transport = _Transport(RESULTS_HTML)
    runner = WebSearchRunner(broker, transport=transport, clock_ns=lambda: now_ns + 1)
    schema = runner.binding().definition.argument_schema
    assert list(schema["properties"]["freshness"]["enum"]) == ["day", "month", "week", "year"]
    result = runner(context, {"query": "wsl gpu", "freshness": "week"})
    assert result["freshness"] == "week" and result["result_count"] == 2
    target, url = transport.calls[0]
    assert target is DUCKDUCKGO_FRESHNESS_TARGETS["week"]
    assert url == "https://html.duckduckgo.com/html/?q=wsl+gpu&df=w"
    assert runner(context, {"query": "wsl gpu"})["freshness"] is None
    assert transport.calls[1][1] == "https://html.duckduckgo.com/html/?q=wsl+gpu"
    for bad in ("hour", "", 7):
        with pytest.raises(MediatedWebRequestError):
            runner(context, {"query": "x", "freshness": bad})


def test_fixed_query_is_reviewed_and_does_not_change_existing_targets():
    assert "fixed_query" not in DUCKDUCKGO_TARGET.as_dict()
    assert DUCKDUCKGO_FRESHNESS_TARGETS["day"].as_dict()["fixed_query"] == [["df", "d"]]
    base = dict(target_id="t.example", version="1.0.0", description="d",
                endpoint_url="https://a.example/x", query_parameter="q",
                allowed_redirect_hosts=("a.example",), allowed_content_types=("text/html",))
    for bad in ((("q", "x"),), (("df", "a b"),), (("df", "d"), ("df", "w")), ((("df", "d"),) * 5)):
        with pytest.raises(ValueError):
            ReviewedWebTarget(**base, fixed_query=bad)
