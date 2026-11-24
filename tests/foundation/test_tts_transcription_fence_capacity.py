"""An admission cap must leave bounded room to prove absent uploads never ran."""
import asyncio

import pytest

from .test_tts_transcription_receipts import GEN, NAMESPACE, binding, gateway, pages, receipts as receipts


def token(generation, index):
    return 'asr-'+generation+'-'+f'{index:032x}'


def completed(store, module, index, *, ack=True):
    ident=token(GEN,index)
    async def infer(_worker,_path,_settings):
        assert store.observe(ident,NAMESPACE)['state']=='dispatched'
        return {'text':'A quiet garden.'}
    service,_=gateway(module,store,infer_override=infer)
    result=asyncio.run(service.submit(ident,binding(module),'.wav',pages()))
    if ack:
        store.acknowledge(ident,NAMESPACE,result['result_sha256'],'sha256:'+'f'*64)
    return ident


def test_full_admission_cap_still_fences_and_late_upload_never_reaches_worker(tmp_path,receipts,monkeypatch):
    monkeypatch.setattr(receipts,'MAX_ATTEMPTS',3)
    monkeypatch.setattr(receipts,'MAX_UNADMITTED_FENCES',2,raising=False)
    store=receipts.TranscriptionReceiptStore(tmp_path,GEN)
    for i in range(3):
        completed(store,receipts,i)
    ident=token(GEN,4)
    with pytest.raises(receipts.ReceiptError,match='receipt_capacity'):
        store.admit(ident,binding(receipts))
    assert store.fence_unadmitted(ident,binding(receipts))
    proof=store.observe(ident,NAMESPACE)
    assert proof['state']=='failed' and proof['reason_code']=='asr.not_dispatched'
    assert proof['worker_identity_sha256'] is None and not proof['result_retained']
    service,calls=gateway(receipts,store)
    assert asyncio.run(service.submit(ident,binding(receipts),'.wav',pages()))==proof
    assert not calls and not (tmp_path/(ident+'.wav')).exists()
    assert not store.fence_unadmitted(ident,binding(receipts))
    # Extra fence room never increases ordinary worker/input/result capacity.
    with pytest.raises(receipts.ReceiptError,match='receipt_capacity'):
        store.admit(token(GEN,5),binding(receipts))


def test_fence_reserve_exhaustion_is_bounded_and_preserves_existing_proofs(tmp_path,receipts,monkeypatch):
    monkeypatch.setattr(receipts,'MAX_ATTEMPTS',1)
    monkeypatch.setattr(receipts,'MAX_UNADMITTED_FENCES',2,raising=False)
    store=receipts.TranscriptionReceiptStore(tmp_path,GEN)
    completed(store,receipts,1)
    proofs=[]
    for i in (2,3):
        ident=token(GEN,i)
        assert store.fence_unadmitted(ident,binding(receipts))
        proofs.append(store.observe(ident,NAMESPACE))
    with pytest.raises(receipts.ReceiptError,match='receipt_capacity'):
        store.fence_unadmitted(token(GEN,4),binding(receipts))
    with pytest.raises(receipts.ReceiptError,match='attempt_unavailable'):
        store.observe(token(GEN,4),NAMESPACE)
    assert [store.observe(token(GEN,i),NAMESPACE) for i in (2,3)]==proofs


def test_fence_retirement_preserves_unknown_and_unacknowledged_old_results(tmp_path,receipts,monkeypatch):
    monkeypatch.setattr(receipts,'MAX_ATTEMPTS',3)
    # Zero reserve isolates the shared safe retirement behavior.
    monkeypatch.setattr(receipts,'MAX_UNADMITTED_FENCES',0,raising=False)
    store=receipts.TranscriptionReceiptStore(tmp_path,GEN)
    retired=completed(store,receipts,1)
    retained=completed(store,receipts,2,ack=False)
    unknown=token(GEN,3)
    store.admit(unknown,binding(receipts))
    store.dispatch(unknown,NAMESPACE,'d'*64)
    store.unsettled(unknown,NAMESPACE,before_dispatch=False)
    saved={ident:store.observe(ident,NAMESPACE,include_result=True) for ident in (retained,unknown)}
    later='e'*32
    restarted=receipts.TranscriptionReceiptStore(tmp_path,later)
    assert restarted.fence_unadmitted(token(later,4),binding(receipts))
    assert {ident:restarted.observe(ident,NAMESPACE,include_result=True) for ident in saved}==saved
    with pytest.raises(receipts.ReceiptError,match='attempt_unavailable'):
        restarted.observe(retired,NAMESPACE)
    with pytest.raises(receipts.ReceiptError,match='origin_unavailable'):
        restarted.admit(retired,binding(receipts))
