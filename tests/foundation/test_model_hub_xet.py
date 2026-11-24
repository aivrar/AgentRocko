import hashlib
import os
import sys
from types import ModuleType, SimpleNamespace

import pytest

from agent_rocko.model_hub_download_worker import DownloadRejected, _hash_prefix
from agent_rocko.model_hub_xet import try_xet_download

PAYLOAD = b'creative-model-test'
SHA = hashlib.sha256(PAYLOAD).hexdigest()
REV = 'a' * 40
URL = f'https://huggingface.co/Test/Speech/resolve/{REV}/model.bin'


def fixture_sdk(monkeypatch, metadata, transferred=PAYLOAD):
    monkeypatch.setattr(os, 'environ', dict(os.environ))
    calls = []
    hub = ModuleType('huggingface_hub')
    def read(url, **kwargs):
        calls.append(('metadata', url, kwargs))
        return metadata
    hub.get_hf_file_metadata = read
    download = ModuleType('huggingface_hub.file_download')
    def transfer(**kwargs):
        calls.append(('transfer', kwargs))
        kwargs['incomplete_path'].write_bytes(transferred)
    download.xet_get = transfer
    tqdm_auto = ModuleType('tqdm.auto')
    tqdm_auto.tqdm = type('Progress', (), {})
    for name, module in [('hf_xet', ModuleType('hf_xet')), ('huggingface_hub', hub), ('huggingface_hub.file_download', download), ('tqdm.auto', tqdm_auto)]:
        monkeypatch.setitem(sys.modules, name, module)
    return calls


def metadata(**overrides):
    return SimpleNamespace(**{
        'commit_hash': REV, 'size': len(PAYLOAD), 'etag': SHA,
        'xet_file_data': SimpleNamespace(refresh_route=f'https://huggingface.co/api/models/Test/Speech/xet-read-token/{REV}'),
        **overrides,
    })


def run(tmp_path, events, **overrides):
    return try_xet_download(URL, tmp_path / 'model.bin', **{
        'maximum_bytes': 1024, 'expected_size': len(PAYLOAD), 'expected_sha256': SHA,
        'token': 'hf_SyntheticXet123', 'hash_prefix': _hash_prefix,
        'emit': lambda event, **values: events.append({'event': event, **values}),
        'rejected': DownloadRejected, **overrides,
    })


def test_xet_publishes_verified_file_without_second_full_file_cache(monkeypatch, tmp_path):
    calls = fixture_sdk(monkeypatch, metadata())
    events = []
    assert run(tmp_path, events)
    assert (tmp_path / 'model.bin').read_bytes() == PAYLOAD
    assert not (tmp_path / 'model.bin.part').exists()
    assert calls[0][2]['token'] == 'hf_SyntheticXet123'
    assert calls[1][1]['incomplete_path'] == tmp_path / 'model.bin.part'
    assert events == [{'event': 'transport', 'transport': 'xet', 'reason': 'reviewed_xet_metadata_validated'}]
    assert os.environ['HF_XET_NUM_CONCURRENT_RANGE_GETS'] == '4'
    assert os.environ['HF_XET_HIGH_PERFORMANCE'] == '0'


@pytest.mark.parametrize('bad', [metadata(commit_hash='b' * 40), metadata(size=100), metadata(etag='f' * 64), metadata(xet_file_data=SimpleNamespace(refresh_route='https://other.example/token'))])
def test_xet_rejects_changed_review_or_foreign_token_refresh_before_transfer(monkeypatch, tmp_path, bad):
    calls = fixture_sdk(monkeypatch, bad)
    with pytest.raises(DownloadRejected):
        run(tmp_path, [])
    assert len(calls) == 1
    assert not (tmp_path / 'model.bin').exists()


def test_xet_never_publishes_corrupt_payload(monkeypatch, tmp_path):
    fixture_sdk(monkeypatch, metadata(), transferred=b'x' * len(PAYLOAD))
    with pytest.raises(DownloadRejected, match='digest'):
        run(tmp_path, [])
    assert not (tmp_path / 'model.bin').exists()
    assert (tmp_path / 'model.bin.part').exists()


def test_xet_missing_optional_package_reports_https_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(os, 'environ', dict(os.environ))
    monkeypatch.setitem(sys.modules, 'hf_xet', None)
    events = []
    assert not run(tmp_path, events)
    assert events == [{'event': 'transport', 'transport': 'https', 'reason': 'optional_xet_packages_absent'}]
