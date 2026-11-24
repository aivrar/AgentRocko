"""Provider fallbacks, bounded evidence extraction and owned-session cleanup."""
import base64
import json
import threading
import time
from dataclasses import replace
from types import MappingProxyType

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.web_research import BrowserResearch, ResearchCancelled, research_request, result_url, search_page, bounded_response
from .test_browser_control import _context, _runtime, _FakeDriver, _FakeFactory
from .test_web_search import _admitted, _Transport, RESULTS_HTML
from agent_rocko.web_search import WebSearchRunner

LINKS = ''.join(f'<a href="https://{host}/article">{host} report</a>' for host in ('one.example', 'one.example', 'two.example', 'three.example', 'four.example'))
ARTICLE = '<article><p>' + 'Article about CAPTCHA research and science. ' * 250 + '</p></article><script>never returned</script>'


def test_tool_result_budget_includes_json_escaping_and_reports_truncation():
    response = bounded_response({'results':[{'title':'x'*500,'url':'https://x.example/'+'x'*2000} for _ in range(20)],
        'articles':[{'text':'\x01'*8000,'status':'extracted'} for _ in range(3)]})
    assert len(json.dumps(response, ensure_ascii=False).encode()) < 65536
    assert response['results_truncated'] and any(row['truncated'] for row in response['articles'])


class Pages:
    maximum_sessions_per_owner = 2

    def __init__(self, *, occupied=0, cancel=None):
        self.lock = threading.Lock()
        self.sessions, self.closed, self.urls = {}, [], []
        self.counter, self.occupied, self.peak = 0, occupied, 0
        self.cancel = cancel
        self.barrier = threading.Barrier(2) if not occupied and not cancel else None

    def open_session(self, context, **kwargs):
        with self.lock:
            assert len(self.sessions) + self.occupied < 2
            self.counter += 1
            sid = str(self.counter)
            self.sessions[sid] = ''
            self.peak = max(self.peak, len(self.sessions))
        return {'session_id': sid}

    def list_sessions(self, context):
        return {'sessions': ['user'] * self.occupied}

    def navigate(self, context, *, session_id, url, policy, confirm_private, timeout_seconds):
        assert policy == 'public' and confirm_private is False
        assert 1 <= timeout_seconds <= 20
        self.sessions[session_id] = url
        self.urls.append(url)
        return {"url": url, "http_status": 200}

    def extract_html(self, context, *, session_id, max_bytes, wait_ms, timeout_seconds, source_only=False):
        url = self.sessions[session_id]
        if self.cancel:
            self.cancel.set()
            raise RuntimeError('driver cancelled')
        if 'google.com' in url:
            return {'url':url,'title':'Verify you are human','html':'captcha'}
        if 'bing.com' in url or 'brave.com' in url:
            return {'url':url,'title':'Search','html':LINKS}
        if self.barrier and ('one.example' in url or 'two.example' in url):
            self.barrier.wait(timeout=3)
        if 'two.example' in url:
            raise RuntimeError('article refused')
        return {'url':url, 'title':'CAPTCHA research', 'html':ARTICLE}

    def close_session(self, context, sid):
        assert not context.cancelled() and not context.deadline_expired()
        with self.lock:
            del self.sessions[sid]
            self.closed.append(sid)


def test_explicit_fallback_extracts_distinct_hosts_preserves_failures_and_closes():
    browser = Pages()
    result = BrowserResearch(browser).run(_context(), {'query':'science', 'provider':'google', 'fallback_providers':['bing'], 'mode':'news', 'freshness':'week'})
    assert [item['status'] for item in result['attempts']] == ['failed','complete']
    assert result['fallback_used'] and not result['freshness_applied']
    assert result['provider'] == 'bing' and result['extracted_count'] == 2
    assert [item['status'] for item in result['articles']] == ['extracted','failed','extracted']
    assert len(result['articles'][0]['text'].encode()) <= 8000
    assert result['articles'][0]['truncated'] and 'never returned' not in result['articles'][0]['text']
    assert browser.peak == 2 and not browser.sessions and len(browser.closed) == 5
    assert not any('four.example' in url for url in browser.urls)


def test_existing_user_session_reduces_parallelism_without_being_closed():
    browser = Pages(occupied=1)
    result = BrowserResearch(browser).run(_context(), {'query':'science','provider':'bing','mode':'news'})
    assert result['extracted_count'] == 2 and browser.peak == 1
    assert len(browser.closed) == 4 and browser.occupied == 1


def test_no_implicit_provider_retry_and_cancellation_always_closes():
    browser = Pages()
    result = BrowserResearch(browser).run(_context(), {'query':'science','provider':'google'})
    assert result['blocked'] and len(result['attempts']) == 1 and len(browser.urls) == 1
    stop = threading.Event()
    browser = Pages(cancel=stop)
    with pytest.raises(ResearchCancelled):
        BrowserResearch(browser).run(replace(_context(), cancel_event=stop), {'query':'science','provider':'bing'})
    assert not browser.sessions and len(browser.closed) == 1


def test_provider_redirects_and_challenges_do_not_create_unsafe_or_duplicate_results():
    encoded = base64.urlsafe_b64encode(b'https://one.example/article').decode().rstrip('=')
    assert result_url('bing', 'https://www.bing.com/ck/a?u=a1'+encoded) == 'https://one.example/article'
    assert result_url('google','/url?q=https%3A%2F%2Fone.example%2Farticle') == 'https://one.example/article'
    for href in ['javascript:alert(1)', 'https://user:secret@a.example/a', 'https://a.example:8443/a', 'https://a.example/'+'x'*4096]:
        assert not result_url('bing',href)
    parsed = search_page('bing', {'title':'Results','url':'https://bing.com/search','html':LINKS}, 20, ['one.example'])
    assert len(parsed['results']) == 1 and not parsed['blocked']
    headline = search_page('bing', {'title':'Results','url':'https://bing.com/search','html':LINKS+'<h2><a href="https://one.example/article">Actual headline</a></h2>'}, 20, [])
    assert headline['results'][0]['title'] == 'Actual headline'
    captcha = search_page('bing', {'title':'Search','url':'https://bing.com/search','html':'verify you are human'},20,[])
    assert captcha['blocked'] and captcha['blocked_reason']


@pytest.mark.parametrize('change', [{'provider':[]}, {'fallback_providers':[[]]}, {'fallback_providers':['bing','bing']}, {'mode':[]}, {'freshness':{}}, {'timeout_seconds':True}, {'domains':['x.example']*6}, {'session_id':'user-session'}])
def test_untrusted_request_shapes_fail_before_effects(change):
    with pytest.raises(ValueError):
        research_request({'query':'science',**change})


class ResearchDriver(_FakeDriver):
    def extract_html(self, **kwargs):
        return {'url':self.navigations[-1][0], 'title':'Results','html':LINKS,'html_truncated':False}


class ResearchFactory(_FakeFactory):
    def open_session(self, **kwargs):
        driver = ResearchDriver()
        self.drivers.append(driver)
        return driver


def test_public_service_normalizes_frozen_inputs_and_releases_real_runtime_ownership(tmp_path):
    factory = ResearchFactory()
    runtime = _runtime(tmp_path, factory)
    registry = build_application_service_registry((build_browser_control_application_service_binding(runtime),))
    result = registry.invoke('browser.control', _context(), {'action':'research','query':'science','provider':'bing','domains':['one.example']})
    assert result.ok, result.as_dict()
    assert result.as_dict()['result']['result_count'] == 1
    assert factory.drivers[0].closed
    assert runtime.list_sessions(_context())['sessions'] == []
    request = research_request(MappingProxyType({'query':'science','domains':('one.example',),'fallback_providers':('bing',)}))
    assert request['domains'] == ['one.example']


def test_tool_http_search_and_article_workflow_share_cancellation_and_keep_transport(tmp_path):
    broker, receipt, context, now_ns = _admitted(tmp_path)
    browser = Pages(occupied=1)
    runner = WebSearchRunner(broker, transport=_Transport(RESULTS_HTML), browser=browser, clock_ns=lambda:now_ns+1)
    result = runner(context, {'query':'science','mode':'news'})
    assert result['provider'] == 'duckduckgo' and result['extracted_count'] == 2
    assert not browser.sessions and len(browser.closed) == 2
    assert broker.activity_bindings(active_only=True) == ()


@pytest.mark.parametrize('status', [404, 500, None, True, '200'])
def test_news_error_pages_never_become_extracted_evidence(status):
    class ErrorPage(Pages):
        def navigate(self, context, **kwargs):
            result = super().navigate(context, **kwargs)
            return {**result, 'http_status': status}

        def extract_html(self, context, **kwargs):
            pytest.fail('An unsuccessful HTTP response must not be extracted')

    browser = ErrorPage(occupied=1)
    result = BrowserResearch(browser)._article(replace(_context(), deadline_monotonic_ns=time.monotonic_ns()+30_000_000_000), {'url':'https://one.example/article', 'title':'Report'})
    assert result['status'] == 'failed' and 'HTTP status' in result['error']
    assert 'text' not in result and not browser.sessions and len(browser.closed) == 1


def test_news_rejects_navigation_change_and_keeps_success_status():
    class ChangedPage(Pages):
        def extract_html(self, context, **kwargs):
            return {**super().extract_html(context, **kwargs), 'url':'https://one.example/different'}

    request = {'url':'https://one.example/article', 'title':'Report'}
    changed = ChangedPage(occupied=1)
    failed = BrowserResearch(changed)._article(replace(_context(), deadline_monotonic_ns=time.monotonic_ns()+30_000_000_000), request)
    assert failed['status'] == 'failed' and 'changed navigation' in failed['error']
    good = Pages(occupied=1)
    passed = BrowserResearch(good)._article(replace(_context(), deadline_monotonic_ns=time.monotonic_ns()+30_000_000_000), request)
    assert passed['status'] == 'extracted' and passed['http_status'] == 200
    assert not changed.sessions and not good.sessions
