import hashlib

from agent_rocko import orchestration_workflow_plan as M


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _g():
    assert hasattr(M, 'context_tier') and hasattr(M, 'compact_task_request')


def _w(i, r, d):
    return {'workload_id': i, 'capsule_id': i, 'role': r, 'routing_phase': 'w', 'prompt': 'p', 'depends_on': d, 'max_output_tokens': 9}


def test_tiers():
    _g()
    for t, v in ((8192, 'tight'), (8193, 'small'), (32768, 'small'), (32769, 'normal'), (None, 'normal'), (True, 'normal')):
        assert M.context_tier(t) == v


def test_identity():
    _g()
    for x in ({'content': 1}, 's', {'content': 'a' * 620}):
        assert M.compact_task_request(x) is x


def test_multibyte_cut():
    _g()
    t = 'x' * 599 + chr(233) * 201
    r = M.compact_task_request({'content': t})
    assert r['content'] == 'x' * 599 and r['content_bytes'] == 1001 and r['content_sha256'] == _h(t)


def test_tight_prompt():
    _g()
    q = 'R' * 2000
    d = _h(q)
    o = {'kind': 'user_message', 'stream_id': 's', 'event_id': 'e', 'event_hash': '0' * 64, 'capsule_id': 'c'}
    a = {'artifact_id': 'sha256:' + d, 'sha256': d, 'size_bytes': 2000, 'media_type': 'text/plain; charset=utf-8', 'relative_path': 'blobs/sha256/' + d[:2] + '/' + d}
    rv = _w('rv', 'reviewer', ['wa'])
    ctx = M.make_context('wf', 0, [_w('wa', 'worker', []), rv], {}, [], original_request={'origin': o, 'artifact': a})
    p, h = {}, {}
    for c in (None, 4096, 32768):
        p[c], h[c] = M.evidence_prompt(rv, {'wa': {'artifact': {'sha256': _h('A')}}}, ctx, read_artifact=lambda x: q if x['sha256'] == d else 'A', context_tokens=c)
    assert h[None] == h[4096] == h[32768] == [_h('A')]
    assert p[None] == p[32768] and q in p[None] and 'R' * 601 not in p[4096]
    assert '"content_bytes":2000' in p[4096] and len(p[None]) - len(p[4096]) >= 1000
