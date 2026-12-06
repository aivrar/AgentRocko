"""Exact release selection stays separate from a changing upstream and installs."""
import hashlib
import json
from urllib.error import HTTPError

import pytest

from agent_rocko.native_cli_updates import NativeCliUpdateError
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.upstream_component_releases import (
    FrozenComponentReleaseSelections, OptionalComponentReleaseResolver,
    UpstreamReleaseUnavailable, validate_resolved_release,
)


class Fetcher:
    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def fetch(self, url, *, accept, timeout_seconds):
        assert accept == 'application/json' and timeout_seconds == 3
        self.urls.append(url)
        if url.endswith("/releases/latest") and url not in self.responses:
            raise HTTPError(url, 404, "No stable release", {}, None)
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return json.dumps(response).encode()


def resolver(responses):
    fetcher = Fetcher(responses)
    return OptionalComponentReleaseResolver(fetcher=fetcher, clock=lambda: 123), fetcher


def test_stable_release_resolves_tag_instead_of_moving_target_and_saved_retry_is_offline():
    api = 'https://api.github.com/repos/Comfy-Org/ComfyUI'
    service, fetcher = resolver({
        api + '/releases/latest': {'tag_name': 'v0.42.1', 'target_commitish': 'master',
                                   'draft': False, 'prerelease': False},
        api + '/commits/v0.42.1': {'sha': 'a' * 40},
    })
    original = service.resolve('omni.comfyui')
    assert original['version'] == '0.42.1' and original['revision'] == 'a' * 40
    assert original['channel'] == 'stable'
    assert original['source_url'].endswith('/archive/' + 'a' * 40 + '.tar.gz')
    fetcher.responses.clear()
    assert validate_resolved_release(json.loads(json.dumps(original))) == original
    assert len(fetcher.urls) == 2


def test_magnitude_scoped_release_tag_keeps_its_exact_ref_and_readable_version():
    api='https://api.github.com/repos/magnitudedev/magnitude'
    service,fetcher=resolver({api+'/releases/latest':{'tag_name':'@magnitudedev/cli@0.2.9','draft':False,'prerelease':False},
        api+'/commits/%40magnitudedev%2Fcli%400.2.9':{'sha':'d'*40}})
    chosen=service.resolve('inference.magnitude')
    assert chosen['version']=='0.2.9'
    assert chosen['upstream_ref']=='@magnitudedev/cli@0.2.9'
    assert chosen['revision']=='d'*40 and len(fetcher.urls)==2
    assert validate_resolved_release(json.loads(json.dumps(chosen)))==chosen


def test_source_only_fork_is_honestly_default_branch_and_explicit_revision_never_asks_for_latest():
    api = 'https://api.github.com/repos/Niko1221/Strata'
    service, fetcher = resolver({api + '/commits?per_page=1': [{'sha': 'b' * 40}],
                                 api + '/commits/release%2Ftest': {'sha': 'c' * 40}})
    current = service.resolve('inference.strata')
    assert current['channel'] == 'default_branch' and current['revision'] == 'b' * 40
    exact = service.resolve('inference.strata', ref='release/test')
    assert exact['channel'] == 'explicit' and exact['revision'] == 'c' * 40
    assert fetcher.urls[-1].endswith('/commits/release%2Ftest')


def test_beellama_updates_resolve_the_original_publisher_not_another_fork():
    api = 'https://api.github.com/repos/Anbeeld/beellama.cpp'
    service, fetcher = resolver({
        api + '/releases/latest': {'tag_name': 'v0.4.9', 'draft': False, 'prerelease': False},
        api + '/commits/v0.4.9': {'sha': 'a' * 40},
    })
    chosen = service.resolve('inference.beellama')
    assert chosen['source_url'] == 'https://github.com/Anbeeld/beellama.cpp/archive/' + 'a' * 40 + '.tar.gz'
    assert all('/Anbeeld/beellama.cpp/' in url for url in fetcher.urls)


def test_expert_cache_proposal_cannot_silently_update_to_stock_or_a_moving_branch():
    from agent_rocko.optional_native_releases import OptionalNativeReleases
    service, fetcher = resolver({})
    assert not OptionalNativeReleases.supports('inference.llama-cpp.expert-cache')
    for ref in (None, 'master'):
        with pytest.raises(UpstreamReleaseUnavailable, match='bundled tested version'):
            service.resolve('inference.llama-cpp.expert-cache', ref=ref)
    assert fetcher.urls == []


def test_transient_metadata_timeout_gets_one_short_retry_without_changing_the_resolved_target():
    api='https://api.github.com/repos/Anbeeld/beellama.cpp'
    service, fetcher=resolver({api+'/releases/latest':{'tag_name':'v0.4.8','draft':False,'prerelease':False},
        api+'/commits/v0.4.8':{'sha':'a'*40}})
    original=fetcher.fetch
    attempts=[]
    def fetch(url,**kwargs):
        attempts.append(url)
        if len(attempts)==1:
            raise NativeCliUpdateError('metadata read failed')from TimeoutError('temporary connect timeout')
        return original(url,**kwargs)
    fetcher.fetch=fetch
    value=service.resolve('inference.beellama')
    assert value['revision']=='a'*40
    assert attempts==[api+'/releases/latest',api+'/releases/latest',api+'/commits/v0.4.8']


def test_cancellation_prevents_metadata_retry_and_public_error_remains_actionable():
    from agent_rocko.component_application_services import _application_error
    cancelled=[False]
    service,fetcher=resolver({})
    calls=[]
    def fetch(url,**kwargs):
        calls.append(url);cancelled[0]=True
        raise NativeCliUpdateError('metadata read failed')from TimeoutError('temporary')
    fetcher.fetch=fetch
    with pytest.raises(UpstreamReleaseUnavailable,match='cancelled'):
        service.resolve('inference.beellama',cancelled=lambda:cancelled[0])
    assert len(calls)==1
    public=_application_error(UpstreamReleaseUnavailable('Cannot resolve the upstream release. Retry the check.',reason='lookup_failed'))
    assert public.code=='components.upstream_unavailable'and public.status==503
    assert 'Retry the check'in str(public)


@pytest.mark.parametrize('reason,code,status',[
    ('not_supported','components.upstream_not_supported',409),
    ('invalid_metadata','components.upstream_not_supported',409),
    ('cancelled','components.cancelled',409),
])
def test_permanent_policy_and_cancellation_never_look_like_a_temporary_outage(reason,code,status):
    from agent_rocko.component_application_services import _application_error
    public=_application_error(UpstreamReleaseUnavailable('Known release refusal',reason=reason))
    assert public.code==code and public.status==status


@pytest.mark.parametrize('component,ref,url,response', [
    ('sdk.lmstudio-python', None, 'https://pypi.org/pypi/lmstudio/json', {'info': {'version': '1.6.0'}}),
    ('comfy.templates', '0.11.89', 'https://pypi.org/pypi/comfyui-workflow-templates/0.11.89/json',
     {'info': {'version': '0.11.89'}}),
    ('sdk.lmstudio-js', None, 'https://registry.npmjs.org/@lmstudio%2Fsdk/latest',
     {'version': '2.2.0', 'dist': {'tarball': 'https://registry.npmjs.org/@lmstudio/sdk/-/sdk-2.2.0.tgz'}}),
])
def test_official_package_resolutions_freeze_version_not_latest(component, ref, url, response):
    service, fetcher = resolver({url: response})
    document = service.resolve(component, ref=ref)
    assert document['revision'] == document['version'] and 'latest' not in document['source_url']
    assert document['channel'] == ('explicit' if ref else 'stable')
    assert fetcher.urls == [url]


@pytest.mark.parametrize('response', [OSError('offline'), NativeCliUpdateError('offline'), [], {'draft': True, 'prerelease': False},
                                      {'draft': False, 'prerelease': True}])
def test_offline_and_unstable_releases_never_silently_use_bundled_version(response):
    service, fetcher = resolver({'https://api.github.com/repos/vllm-project/vllm/releases/latest': response})
    with pytest.raises(UpstreamReleaseUnavailable, match='No version was installed'):
        service.resolve('inference.vllm-isolated')
    assert len(fetcher.urls) == 1


def test_cancel_between_release_and_commit_prevents_second_request():
    api = 'https://api.github.com/repos/Comfy-Org/ComfyUI'
    service, fetcher = resolver({api + '/releases/latest': {'tag_name': 'v1.0', 'draft': False, 'prerelease': False}})
    with pytest.raises(UpstreamReleaseUnavailable, match='cancelled'):
        service.resolve('omni.comfyui', cancelled=lambda: bool(fetcher.urls))
    assert len(fetcher.urls) == 1


def test_saved_resolution_cannot_be_repointed_to_another_download_host_even_with_recomputed_hash():
    service, _ = resolver({'https://api.github.com/repos/Niko1221/Strata/commits?per_page=1': [{'sha': 'b' * 40}]})
    document = service.resolve('inference.strata')
    document['source_url'] = 'https://example.org/other.tar.gz'
    body = {key: value for key, value in document.items() if key != 'resolution_sha256'}
    document['resolution_sha256'] = hashlib.sha256(json.dumps(body, sort_keys=True,
        separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()).hexdigest()
    with pytest.raises(ValueError, match='authority'):
        validate_resolved_release(document)


def test_source_only_snapshot_cannot_be_relabelled_as_stable():
    service, _ = resolver({'https://api.github.com/repos/Niko1221/Strata/commits?per_page=1': [{'sha': 'b' * 40}]})
    document = service.resolve('inference.strata')
    document['channel'] = 'stable'
    with pytest.raises(ValueError, match='source policy'):
        validate_resolved_release(document)


def test_install_operation_replays_saved_target_after_restart_even_when_upstream_is_gone(tmp_path):
    url = 'https://api.github.com/repos/Niko1221/Strata/commits?per_page=1'
    service, fetcher = resolver({url: [{'sha': 'b' * 40}]})
    path = tmp_path / 'owned-jobs.sqlite3'
    original = FrozenComponentReleaseSelections(DurableJobDocumentStore(path), service)
    chosen = original.get_or_resolve('install-123', 'inference.strata')
    fetcher.responses.clear()
    restarted = FrozenComponentReleaseSelections(DurableJobDocumentStore(path), service)
    assert restarted.get_or_resolve('install-123', 'inference.strata') == chosen
    assert len(fetcher.urls) == 2
    with pytest.raises(ValueError, match='differs'):
        restarted.get_or_resolve('install-123', 'inference.tqllm')
    with pytest.raises(ValueError, match='differs'):
        restarted.get_or_resolve('install-123', 'inference.strata', ref='other')
    assert len(fetcher.urls) == 2


def test_concurrent_release_selection_keeps_first_committed_target(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    barrier = threading.Barrier(2)

    class ConcurrentResolver:
        def resolve(self, component_id, **kwargs):
            thread = threading.current_thread().name
            commit = hashlib.sha256(thread.encode()).hexdigest()[:40]
            service, _ = resolver({'https://api.github.com/repos/Niko1221/Strata/commits?per_page=1': [{'sha': commit}]})
            resolved = service.resolve(component_id)
            barrier.wait(timeout=10)
            return resolved

    path = tmp_path / 'owned-jobs.sqlite3'
    store = DurableJobDocumentStore(path)
    selection = FrozenComponentReleaseSelections(store, ConcurrentResolver())
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(selection.get_or_resolve, 'install-race', 'inference.strata') for _ in range(2)]
        first, second = [future.result(timeout=15) for future in futures]
    assert first == second


def test_registry_prerelease_headline_selects_newest_non_yanked_stable_release():
    url = 'https://pypi.org/pypi/lmstudio'
    service, fetcher = resolver({
        url + '/json': {'info': {'version': '2.0.0rc1'}, 'releases': {
            '2.0.0rc1': [{'yanked': False}], '1.8.0': [{'yanked': True}],
            '1.6.0': [{'yanked': False}], '1.5.0': [{'yanked': False}]}},
        url + '/1.6.0/json': {'info': {'version': '1.6.0', 'yanked': False}},
    })
    selected = service.resolve('sdk.lmstudio-python')
    assert selected['version'] == '1.6.0' and selected['channel'] == 'stable'
    assert fetcher.urls == [url + '/json', url + '/1.6.0/json']


def test_registry_with_only_prereleases_needs_an_explicit_choice():
    url = 'https://pypi.org/pypi/lmstudio'
    service, fetcher = resolver({
        url + '/json': {'info': {'version': '2.0.0rc1'}, 'releases': {'2.0.0rc1': [{'yanked': False}]}},
        url + '/2.0.0rc1/json': {'info': {'version': '2.0.0rc1'}},
    })
    with pytest.raises(UpstreamReleaseUnavailable, match='No version was installed'):
        service.resolve('sdk.lmstudio-python')
    selected = service.resolve('sdk.lmstudio-python', ref='2.0.0rc1')
    assert selected['channel'] == 'explicit' and selected['version'] == '2.0.0rc1'


def test_native_engine_prefers_stable_prebuilt_release_and_not_moving_branch():
    api = 'https://api.github.com/repos/ggml-org/llama.cpp'
    service, fetcher = resolver({api + '/releases/latest': {'tag_name': 'b12345', 'draft': False, 'prerelease': False},
        api + '/commits/b12345': {'sha': 'd' * 40}})
    selected = service.resolve('inference.llama-cpp.stock')
    assert selected['channel'] == 'stable' and selected['version'] == 'b12345'
    assert selected['revision'] == 'd' * 40
    assert len(fetcher.urls) == 2


@pytest.mark.parametrize('status', [403, 429, 500])
def test_release_api_failure_never_falls_through_to_another_channel(status):
    url = 'https://api.github.com/repos/Niko1221/Strata/releases/latest'
    error = NativeCliUpdateError('upstream refused')
    error.__cause__ = HTTPError(url, status, 'failed', {}, None)
    service, fetcher = resolver({url: error})
    with pytest.raises(UpstreamReleaseUnavailable):
        service.resolve('inference.strata')
    assert fetcher.urls == [url]


@pytest.mark.parametrize('oversized', [
    'large-json',
    'bounded-error',
    NativeCliUpdateError('CLI update response exceeds its byte bound'),
])
def test_oversized_commit_diff_falls_back_to_diff_free_commit_list(oversized):
    from agent_rocko.bounded_json import BoundedJsonError

    api = 'https://api.github.com/repos/turbo-tan/tqllm'
    commit_response = (
        {'sha': 'e' * 40, 'pad': 'x' * (1024 * 1024 + 64)}
        if oversized == 'large-json'
        else BoundedJsonError('durable JSON exceeds max_bytes')
        if oversized == 'bounded-error'
        else oversized
    )
    service, fetcher = resolver({
        api + '/releases/latest': {'tag_name': 'v2.0.0', 'draft': False, 'prerelease': False},
        api + '/commits/v2.0.0': commit_response,
        api + '/commits?sha=v2.0.0&per_page=1': [{'sha': 'e' * 40}],
    })
    resolved = service.resolve('inference.tqllm')
    assert resolved['version'] == '2.0.0'
    assert resolved['upstream_ref'] == 'v2.0.0'
    assert resolved['revision'] == 'e' * 40
    assert resolved['channel'] == 'stable'
    assert validate_resolved_release(json.loads(json.dumps(resolved))) == resolved
    assert fetcher.urls == [
        api + '/releases/latest',
        api + '/commits/v2.0.0',
        api + '/commits?sha=v2.0.0&per_page=1',
    ]


def test_oversized_explicit_ref_commit_falls_back_to_diff_free_commit_list():
    api = 'https://api.github.com/repos/turbo-tan/tqllm'
    service, fetcher = resolver({
        api + '/commits/v2.0.0': NativeCliUpdateError('CLI update response exceeds its byte bound'),
        api + '/commits?sha=v2.0.0&per_page=1': [{'sha': 'f' * 40}],
    })
    resolved = service.resolve('inference.tqllm', ref='v2.0.0')
    assert resolved['channel'] == 'explicit'
    assert resolved['version'] == 'v2.0.0'
    assert resolved['revision'] == 'f' * 40
    assert validate_resolved_release(resolved) == resolved
    assert fetcher.urls == [
        api + '/commits/v2.0.0',
        api + '/commits?sha=v2.0.0&per_page=1',
    ]


def test_non_oversized_commit_failure_does_not_fall_back_to_commit_list():
    api = 'https://api.github.com/repos/turbo-tan/tqllm'
    service, fetcher = resolver({
        api + '/releases/latest': {'tag_name': 'v2.0.0', 'draft': False, 'prerelease': False},
        api + '/commits/v2.0.0': NativeCliUpdateError('upstream refused'),
        api + '/commits?sha=v2.0.0&per_page=1': [{'sha': 'e' * 40}],
    })
    with pytest.raises(UpstreamReleaseUnavailable):
        service.resolve('inference.tqllm')
    assert fetcher.urls == [api + '/releases/latest', api + '/commits/v2.0.0']
