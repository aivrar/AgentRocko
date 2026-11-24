"""Public source pages: evidence, isolation, legacy catalogs and finite authority."""
from dataclasses import replace
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.browser_control import BrowserNavigationRejected
from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolError, MediatedToolPermissionDenied
from agent_rocko.mediated_web_requests import MediatedWebRequestError
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.web_page_reader import WebPageReader
from agent_rocko.web_research import PageText, ResearchCancelled
from agent_rocko.web_search import WebSearchRunner
from . import test_task_execution_authorization as permissions
from .test_public_research_permission import search_invocation
from .test_public_research_workflow import setup
from .test_web_research import Pages as ResearchPages, ARTICLE, ResearchFactory
from .test_browser_control import _runtime
from .test_web_search import _admitted, _Transport, RESULTS_HTML
from .test_workflow_task_requirements import create_from_user

task = permissions.task
URL = 'https://docs.example.org/guide'


class Pages(ResearchPages):
    def navigate(self, context, **kwargs):
        super().navigate(context, **kwargs)
        return {'http_status': 200, 'url': kwargs['url']}


def test_pages_reassemble_exact_utf8_text_and_hash_each_returned_page(tmp_path):
    _, _, context, _ = _admitted(tmp_path)
    browser = Pages(occupied=1)
    read = WebPageReader(browser)
    text, offset, hashes = '', 0, set()
    while True:
        page = read(context, {'url': URL, 'start_char': offset})
        assert len(page['text'].encode()) <= 8000
        assert page['text_sha256'] == hashlib.sha256(page['text'].encode()).hexdigest()
        assert page['untrusted_external_content']
        text += page['text']
        hashes.add(page['source_text_sha256'])
        offset = page['next_start_char']
        if offset is None:
            break
    parser = PageText(); parser.feed(ARTICLE)
    assert text == parser.text(article=True)
    assert hashes == {hashlib.sha256(text.encode()).hexdigest()}
    assert not browser.sessions and len(browser.closed) == 2 and browser.occupied == 1


@pytest.mark.parametrize('change', [
    {'url': 'file:///etc/passwd'}, {'url': 'https://user:password@docs.example.org/'},
    {'url': 'https://docs.example.org:8443/'}, {'url': 'https://docs.example.org/\nprivate'},
    {'url': 'https://docs.example.org/' + 'é' * 1100}, {'session_id': 'someone-elses'},
    {'start_char': True}, {'timeout_seconds': 121},
])
def test_bad_inputs_do_not_open_a_browser(tmp_path, change):
    _, _, context, _ = _admitted(tmp_path)
    browser = Pages(occupied=1)
    with pytest.raises(MediatedWebRequestError):
        WebPageReader(browser)(context, {'url': URL, **change})
    assert not browser.urls and browser.counter == 0


def test_public_policy_rejects_private_targets_and_closes_owned_runtime(tmp_path):
    _, _, context, _ = _admitted(tmp_path / 'admission')
    factory = ResearchFactory()
    browser = _runtime(tmp_path / 'browser', factory)
    with pytest.raises(BrowserNavigationRejected):
        WebPageReader(browser)(context, {'url': 'http://127.0.0.1/'})
    assert len(factory.drivers) == 1 and factory.drivers[0].closed
    assert not factory.drivers[0].navigations


@pytest.mark.parametrize('ending', ['challenge', 'cancel', 'driver_error'])
def test_failure_and_cancellation_do_not_keep_a_browser_alive(tmp_path, ending):
    _, _, context, _ = _admitted(tmp_path)
    stop = threading.Event()
    browser = Pages(occupied=1, cancel=stop if ending == 'cancel' else None)
    url = 'https://google.com/search' if ending == 'challenge' else 'https://two.example/article'
    with pytest.raises((MediatedWebRequestError, RuntimeError)):
        WebPageReader(browser)(replace(context, cancellation=stop), {'url': url})
    assert browser.closed == ['1'] and not browser.sessions
    stop.set()
    with pytest.raises(ResearchCancelled):
        WebPageReader(browser)(replace(context, cancellation=stop), {'url': URL})
    assert browser.counter == 1


def test_escaped_unicode_result_fits_contract_and_hashes_only_returned_text(tmp_path):
    _, _, context, _ = _admitted(tmp_path)
    class UnicodePages(Pages):
        def extract_html(self, context, **kwargs):
            return {'url': URL, 'title': 'Title', 'html': '<main>' + ('é\x01' * 6000) + '</main>',
                    'html_truncated': True}
    page = WebPageReader(UnicodePages(occupied=1))(context, {'url': URL})
    assert len(page['text'].encode()) <= 8000 and page['html_truncated'] and page['truncated']
    assert len(json.dumps(page).encode()) < 60 * 1024
    assert page['text_sha256'] == hashlib.sha256(page['text'].encode()).hexdigest()
    assert page['text_sha256'] != page['source_text_sha256']


def test_old_catalogs_and_backend_result_fingerprints_stay_exact(tmp_path):
    broker, _, context, now = _admitted(tmp_path)
    search = WebSearchRunner(broker, transport=_Transport(RESULTS_HTML), clock_ns=lambda: now + 1)
    old = MediatedBackendToolCatalog((search.binding(),))
    new = MediatedBackendToolCatalog((search.binding(), WebPageReader(Pages(occupied=1)).binding()))
    for version in range(1, 66):
        legacy = default_mediated_tool_registry(backend_tool_catalog=old, discovery_version=version)
        current = default_mediated_tool_registry(backend_tool_catalog=new, discovery_version=version)
        assert current.catalog_sha256 == legacy.catalog_sha256
        with pytest.raises(MediatedToolError):
            current.resolve('web.read_page', '1.0.0')
    entry = current.resolve('web.search', '1.1.0')
    assert entry.handler(context, {'query': 'source'})['backend']['catalog_sha256'] == old.catalog_sha256
    latest = default_mediated_tool_registry(backend_tool_catalog=new, discovery_version=66)
    assert latest.resolve('web.read_page', '1.0.0')


@pytest.mark.parametrize('version,allowed', [(37, True), ('current', False), ('current', True)])
def test_only_new_explicit_grants_cover_pages_and_revocation_still_wins(task, monkeypatch, version, allowed):
    scenario, runtime, authority = task
    if version != 'current':
        monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    authority.grant(permissions.USER, capsule_id='rocko', request_id='requirements-user', prompt=permissions.PROMPT,
        options={'mode': 'full_auto', 'max_effects': 2, 'allow_public_research': allowed})
    create_from_user(scenario, runtime, permissions.PROMPT)
    original = scenario.worker.reply
    checked = []
    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            invocation = search_invocation(scenario, document)
            invocation.tool_id, invocation.arguments = 'web.read_page', {'url': URL}
            approval = authority.authorize(invocation)
            if version == 'current' and allowed:
                assert approval is not None
                authority.revoke(permissions.USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(invocation, previous=approval)
            else:
                assert approval is None
                assert authority.status(permissions.USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            checked.append(True)
        return original(document)
    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted' and checked == [True]
    permissions._clear(scenario.broker)


def test_search_and_page_reads_share_budget_in_real_recursive_mediation(tmp_path, monkeypatch):
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    old = scenario.fabric.backend_tool_catalog_provider()
    browser = Pages(occupied=1)
    scenario.fabric.backend_tool_catalog_provider = lambda: MediatedBackendToolCatalog(
        (*old.bindings, WebPageReader(browser).binding()))
    authority = scenario.fabric.task_execution_authority
    authority.grant(permissions.USER, capsule_id='rocko', request_id='requirements-user', prompt=permissions.PROMPT,
        options={'mode': 'full_auto', 'max_effects': 2, 'allow_public_research': True})
    create_from_user(scenario, runtime, permissions.PROMPT)
    original, calls = scenario.worker.execute, []
    def execute(request, **kwargs):
        calls.append(request)
        result = original(request, **kwargs)
        assert 'web_read_page' in {tool.name for tool in request.tools}
        if len(calls) <= 3:
            name, args = ('web_search', {'query': 'source'}) if len(calls) == 1 else ('web_read_page', {'url': URL})
            return replace(result, content='', finish_reason='tool_calls', tool_calls=(
                ModelToolCall(f'lookup-{len(calls)}', name, args),))
        evidence = '\n'.join(m.content for m in request.messages if m.role == 'tool')
        assert 'source_text_sha256' in evidence and 'action_limit_reached' in evidence
        return result
    scenario.worker.execute = execute
    assert scenario.run()['status'] == 'accepted'
    assert len(transport.calls) == 1 and len(browser.urls) == 1 and not browser.sessions
    assert authority.status(permissions.USER, capsule_id='rocko')['grants'][0]['effects_used'] == 2
    assert scenario.run()['status'] == 'accepted' and len(calls) == 4 and len(browser.urls) == 1
    permissions._clear(scenario.broker)


@pytest.mark.parametrize('status', [404, 500, None, True])
def test_readable_error_page_is_not_evidence_and_session_is_closed(tmp_path, status):
    _, _, context, _ = _admitted(tmp_path)
    class ErrorPages(Pages):
        def navigate(self, context, **kwargs):
            return {**super().navigate(context, **kwargs), 'http_status': status}
        def extract_html(self, *args, **kwargs):
            pytest.fail('HTTP failure must stop before extracting readable error content')
    browser = ErrorPages(occupied=1)
    with pytest.raises(MediatedWebRequestError, match='HTTP status'):
        WebPageReader(browser)(context, {'url': URL})
    assert browser.closed == ['1'] and not browser.sessions


def test_success_status_is_bound_to_the_extracted_navigation(tmp_path):
    _, _, context, _ = _admitted(tmp_path)
    browser = Pages(occupied=1)
    assert WebPageReader(browser)(context, {'url': URL})['http_status'] == 200
    class ChangedPages(Pages):
        def extract_html(self, *args, **kwargs):
            return {**super().extract_html(*args, **kwargs), 'url': 'https://other.example/' }
    browser = ChangedPages(occupied=1)
    with pytest.raises(MediatedWebRequestError, match='changed navigation'):
        WebPageReader(browser)(context, {'url': URL})
    assert browser.closed == ['1'] and not browser.sessions
