"""Public source text must not be displaced by presentation markup."""
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.browser_control import (
    BrowserControlInvalidRequest, _PlaywrightSessionDriver, _find_playwright_executable,
)
from agent_rocko.web_page_reader import WebPageReader
from agent_rocko.web_research import MAX_HTML, PageText
from .test_browser_control import _context, _runtime
from .test_browser_control_extras import _ExtrasFactory, _ExtrasDriver


@pytest.fixture(scope="module")
def chromium():
    playwright = pytest.importorskip("playwright.sync_api")
    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    executable = str(edge) if edge.is_file() else _find_playwright_executable()
    if not executable:
        pytest.skip("An already-installed browser is required; never download one")
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=executable, headless=True)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def source(chromium):
    page = chromium.new_page()
    page.route("**/*", lambda route: route.abort())
    driver = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    driver._page = page

    class Source:
        closed = False
        def open_session(self, context, **kwargs):
            return {"session_id": "fixture"}
        def navigate(self, context, **kwargs):
            assert kwargs["policy"] == "public" and not kwargs["confirm_private"]
            return {"url": "about:blank", "http_status": 200}
        def extract_html(self, context, *, session_id, timeout_seconds, **kwargs):
            return driver.extract_html(**kwargs)
        def close_session(self, context, session_id):
            self.closed = True

    facade = Source()
    try:
        yield page, driver, facade
    finally:
        page.close()


def test_reader_keeps_article_after_large_attributes_without_mutating_page(source):
    page, driver, facade = source
    article = '<main><h1>Reference</h1><p>Exact caf\u00e9 and \u96ea evidence.</p><a href="/guide?x=1&amp;y=2">Source link</a></main>'
    markup = '<div class="' + ('presentation ' * 45000) + '"><svg><path d="M0 0 ' + ('L1 1 ' * 1000) + '"></path><text>Diagram label</text></svg></div>'
    page.set_content(markup + article + '<script type="application/json">hidden evidence</script>')
    before = page.content()
    full = driver.extract_html(max_bytes=MAX_HTML, wait_ms=0)
    assert full['html_truncated'] and 'Exact caf' not in full['html']
    context = SimpleNamespace(invocation_id='read', workload_id='fixture', operation_id='fixture', cancellation=None)
    result = WebPageReader(facade)(context, {'url': 'https://example.com/guide'})
    assert result['text'] == 'Reference Exact caf\u00e9 and \u96ea evidence. Source link'
    assert not result['html_truncated'] and not result['truncated']
    assert result['source_text_sha256'] == hashlib.sha256(result['text'].encode()).hexdigest()
    assert result['section_index']['headings'][0]['title'] == 'Reference'
    assert result['untrusted_external_content'] and facade.closed
    compact = driver.extract_html(max_bytes=MAX_HTML, wait_ms=0, source_only=True)
    parser = PageText(); parser.feed(compact['html'])
    assert parser.links == [('/guide?x=1&y=2', 'Source link', False)]
    assert 'Diagram label' in parser.text() and 'hidden evidence' not in parser.text()
    assert page.content() == before
    assert driver.extract_html(max_bytes=MAX_HTML, wait_ms=0) == full


def test_compaction_keeps_utf8_cap_and_reports_incomplete_source(source):
    page, driver, _ = source
    page.set_content('<main><h2>Long source</h2><p>' + '\u96ea' * 200000 + '</p></main>')
    result = driver.extract_html(max_bytes=MAX_HTML, wait_ms=0, source_only=True)
    assert result['html_truncated'] and result['untrusted_external_content']
    assert len(result['html'].encode()) <= MAX_HTML and '\ufffd' not in result['html']
    assert result['source_markup_compacted'] is True


def test_runtime_dispatches_source_mode_without_changing_default_or_owner(tmp_path):
    class Driver(_ExtrasDriver):
        def extract_html(self, *, source_only=False, **kwargs):
            return {**super().extract_html(**kwargs), 'mode': source_only}
    class Factory(_ExtrasFactory):
        def open_session(self, **kwargs):
            driver = Driver(); self.drivers.append(driver); return driver
    factory = Factory(); runtime = _runtime(tmp_path, factory); ctx = _context()
    sid = runtime.open_session(ctx, viewport=(640, 480))['session_id']
    try:
        args = dict(session_id=sid, max_bytes=2048, wait_ms=0, timeout_seconds=2)
        assert runtime.extract_html(ctx, **args)['mode'] is False
        assert runtime.extract_html(ctx, **args, source_only=True)['mode'] is True
        with pytest.raises(BrowserControlInvalidRequest):
            runtime.extract_html(ctx, **args, source_only='true')
    finally:
        runtime.close_session(ctx, sid)
    assert factory.drivers[0].closed
