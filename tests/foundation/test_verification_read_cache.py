"""Large integrity reads retain exact checks without retaining a model-sized cache."""
import hashlib
import os

import pytest
from agent_rocko import inference_model_resolution as models
from agent_rocko import isolated_python_runtime as runtimes


@pytest.mark.parametrize('reader', ['model', 'runtime'])
@pytest.mark.parametrize('hint_fails', [False, True])
def test_integrity_reader_retires_only_consumed_ranges(tmp_path,monkeypatch,reader,hint_fails):
    payload=b'0123456789abcdef'*(640*1024)+b'end'
    path=tmp_path/'large.bin';path.write_bytes(payload)
    calls=[]
    def advice(fd,offset,length,kind):
        calls.append((os.fstat(fd).st_size,offset,length,kind))
        if hint_fails:raise OSError('unsupported filesystem')
    monkeypatch.setattr(os,'posix_fadvise',advice,raising=False)
    monkeypatch.setattr(os,'POSIX_FADV_DONTNEED',4,raising=False)
    if reader=='model':
        size,digest=models._hash_file(path)
        assert size==len(payload)
    else:
        digest=runtimes._digest_file(path)
    assert digest==hashlib.sha256(payload).hexdigest()
    assert calls, 'large verification retained every consumed page'
    assert all(size==len(payload) and 0<=offset<len(payload) and 0<length<=8*1024**2
               and offset+length<=len(payload) and kind==4 for size,offset,length,kind in calls)
    assert sum(call[2] for call in calls)==len(payload)
    assert [call[1] for call in calls]==[0,8*1024**2]
    assert path.read_bytes()==payload


def test_small_verification_keeps_cache_and_unsupported_platform_keeps_validation(tmp_path,monkeypatch):
    path=tmp_path/'small';path.write_bytes(b'small')
    def unexpected(*args):pytest.fail('small file cache was retired')
    monkeypatch.setattr(os,'posix_fadvise',unexpected,raising=False)
    monkeypatch.setattr(os,'POSIX_FADV_DONTNEED',4,raising=False)
    assert models._hash_file(path)[1]==runtimes._digest_file(path)==hashlib.sha256(b'small').hexdigest()
    monkeypatch.delattr(os,'posix_fadvise')
    payload=b'large!!!'*(1024*1024+1);path.write_bytes(payload)
    assert models._hash_file(path)[1]==runtimes._digest_file(path)==hashlib.sha256(payload).hexdigest()
