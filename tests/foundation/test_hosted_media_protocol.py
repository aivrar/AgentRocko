"""Billing boundaries, bounded uploads, and polling without duplicate effects."""
import base64
from io import BytesIO
import json
import time
from types import SimpleNamespace
import urllib.error

import pytest

from agent_rocko.hosted_media_contracts import normalize_request, PROVIDER_ROOTS
from agent_rocko import hosted_media_transport as http
from agent_rocko.hosted_media_worker import execute
from agent_rocko.provider_credentials import ProviderCredentialAuthority


def request(**updates):
    return {'provider': 'xai', 'kind': 'image', 'mode': 'generate', 'prompt': 'A blue shape',
            'credential_ref': 'xai:test', 'billing_confirmed': True, **updates}


def test_request_refuses_billing_provider_and_source_mismatches():
    for change in [dict(billing_confirmed=False), dict(credential_ref='openai:wrong'),
                   dict(settings={'count': True}), dict(mode='edit'),
                   dict(source_artifact_ids=['sha256:'+'a'*64]), dict(timeout_seconds=0),
                   dict(settings={'unsupported': 1})]:
        with pytest.raises(ValueError):
            normalize_request(request(**change))
    with pytest.raises(ValueError, match='retired'):
        normalize_request(request(provider='openai', credential_ref='openai:test', kind='video'))
    with pytest.raises(ValueError, match='resolution'):
        normalize_request(request(kind='video', settings={'resolution': '1080p'}))
    value = normalize_request(request(provider='openai', credential_ref='openai:test', settings={'size': '3840x2160'}))
    assert value['settings']['size'] == '3840x2160'
    with pytest.raises(ValueError, match='size'):
        normalize_request(request(provider='openai', credential_ref='openai:test', model='gpt-image-1', settings={'size': '3840x2160'}))


class Response(BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {'Content-Length': str(len(data))}


def test_multipart_streams_exact_length_and_file_bytes(tmp_path, monkeypatch):
    source = tmp_path/'input'
    content = b'A' * (http.CHUNK_BYTES * 3 + 1)
    source.write_bytes(content)
    seen = []
    def opened(req, timeout):
        assert not isinstance(req.data, bytes)
        chunks = list(req.data)
        assert max(map(len, chunks)) <= http.CHUNK_BYTES
        body = b''.join(chunks)
        assert len(body) == int(req.get_header('Content-length'))
        assert content in body and b'name="image[]"' in body and b'filename="input.png"' in body
        assert req.get_header('Authorization') == 'Bearer private-api-key'
        seen.append(req.full_url)
        return Response(b'{"ok":true}')
    monkeypatch.setattr(http, '_opener', lambda: SimpleNamespace(open=opened))
    assert http.request_multipart('openai', '/images/edits', 'private-api-key',
        fields=[('prompt', 'shape')], files=[('image[]', source, 'image/png')],
        deadline=time.monotonic()+10, cancelled=lambda:False) == {'ok': True}
    assert seen == ['https://api.openai.com/v1/images/edits']


def test_post_failure_is_not_replayed_or_leaked(monkeypatch):
    seen = []
    def fail(req, timeout):
        seen.append(req)
        raise urllib.error.HTTPError(req.full_url, 503, 'private-api-key', {}, BytesIO(b'private-api-key'))
    monkeypatch.setattr(http, '_opener', lambda: SimpleNamespace(open=fail))
    with pytest.raises(http.HostedMediaHTTPError) as error:
        http.request_json('xai','POST','/images/generations','private-api-key',payload={},
                          deadline=time.monotonic()+10,cancelled=lambda:False)
    assert len(seen)==1 and not error.value.retryable
    assert 'private-api-key' not in str(error.value)


def test_asset_redirect_rejects_other_hosts_and_never_sends_api_keys(tmp_path, monkeypatch):
    def redirect(req, timeout):
        assert req.get_header('Authorization') is None
        raise urllib.error.HTTPError(req.full_url,302,'redirect',{'Location':'https://example.com/file'},BytesIO())
    monkeypatch.setattr(http,'_opener',lambda:SimpleNamespace(open=redirect))
    with pytest.raises(ValueError, match='xAI'):
        http.download_xai_asset('https://vidgen.x.ai/test.mp4',tmp_path/'result',maximum=100,
                                deadline=time.monotonic()+10,cancelled=lambda:False)
    assert not (tmp_path/'result').exists()


def fixture(tmp_path, req):
    root = tmp_path/'job'
    root.mkdir()
    vault = ProviderCredentialAuthority(tmp_path/'vault')
    vault.save(req['provider'],'test','private-api-key',base_url=PROVIDER_ROOTS[req['provider']])
    return root, {'operation_id':'hosted-test','request':normalize_request(req),
                  'vault_root':str(vault.root),'sources':[],'resume_request_id':None}


def test_image_worker_publishes_verified_identity_without_credentials(tmp_path):
    root, doc = fixture(tmp_path,request())
    image = b'\x89PNG\r\n\x1a\n'+b'image-payload'
    def call(provider, method, path, key, **kwargs):
        assert method=='POST' and path=='/images/generations'
        assert key=='private-api-key' and kwargs['payload']['n']==1
        return {'data':[{'b64_json':base64.b64encode(image).decode()}]}
    execute(root,doc,transport=SimpleNamespace(request_json=call))
    result = json.loads((root/'result.json').read_text())
    assert (root/'output-0').read_bytes()==image
    assert result['outputs'][0]['size_bytes']==len(image)
    assert all(b'private-api-key' not in p.read_bytes() for p in root.iterdir())


def test_video_resume_polls_existing_id_and_transient_get_never_resubmits(tmp_path):
    root, doc = fixture(tmp_path,request(kind='video'))
    doc['resume_request_id']='existing-request'
    calls=[]
    def call(provider, method, path, key, **kwargs):
        calls.append((method,path))
        assert method=='GET' and path=='/videos/existing-request'
        if len(calls)==1:
            raise http.HostedMediaHTTPError(503,retryable=True)
        return {'status':'done','video':{'url':'https://vidgen.x.ai/complete.mp4'}}
    def download(url,path,**kwargs):
        path.write_bytes(b'\x00\x00\x00\x20ftypisom'+b'content')
    execute(root,doc,transport=SimpleNamespace(request_json=call,download_xai_asset=download),sleep=lambda _:None)
    assert calls==[('GET','/videos/existing-request')]*2
    assert json.loads((root/'result.json').read_text())['remote_request_id']=='existing-request'


def test_worker_keeps_remote_identity_on_failed_poll_without_resubmission(tmp_path):
    root, doc = fixture(tmp_path,request(kind='video'))
    calls=[]
    def call(provider, method, path, key, **kwargs):
        calls.append(method)
        return {'request_id':'known-request'} if method=='POST' else {'status':'failed'}
    with pytest.raises(ValueError,match='reported failed'):
        execute(root,doc,transport=SimpleNamespace(request_json=call))
    assert calls==['POST','GET']
    assert json.loads((root/'progress.json').read_text())['remote_request_id']=='known-request'
    assert not (root/'result.json').exists()
