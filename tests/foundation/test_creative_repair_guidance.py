"""Actual repair failures get useful bounded advice without gaining permission."""
from agent_rocko.creator_production import _subtitle_readability_warnings
from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_product_application_services import _context


def test_caption_anchor_advice_and_alignment_limit_survive_callback_warning_cap():
    clips = [{'id': 'subtitle-'+str(n)+'-'+'a'*90, 'type': 'text',
              'source': 'subtitle', 'text': 'A very short spoken caption.', 'duration': .2}
             for n in range(12)]
    warning = _subtitle_readability_warnings({'timeline': {'clips': clips}})[0]
    visible = warning[:256]
    assert 'group adjacent captions' in visible
    assert 'never stretch cues' in visible
    assert 'does not verify transcription accuracy or speech alignment' in visible


def test_rejected_metadata_action_explains_bare_shape_and_next_read_is_unchanged(tmp_path):
    store = ProductArtifactStore(tmp_path/'artifacts')
    artifact = store.put_bytes(b'original speech anchors', media_type='text/plain', producer='repair-test')
    registry = build_core_product_application_services(lambda: {'status':'ready'}, artifact_store=store)
    context = _context('repair-metadata-read', 'artifacts:read')
    rejected = registry.invoke('artifacts.read', context, {'action':'metadata', 'artifact_id':artifact.artifact_id})
    assert not rejected.ok and rejected.error_code == 'artifacts.action_unsupported'
    assert 'pass only artifact_id, with no action' in rejected.error_message
    actual = registry.invoke('artifacts.read', context, {'artifact_id':artifact.artifact_id})
    assert actual.ok and actual.result['manifest']['sha256'] == artifact.sha256
    assert store.verify(artifact.artifact_id).sha256 == artifact.sha256
