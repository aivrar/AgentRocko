"""Bounded, candidate-scoped reads of the evidence already used in preparation."""
import json
import re

from .harness_artifacts import ImmutableHarnessArtifact


def candidate_provenance(service, candidate_id, *, document, offset=0, limit=2048):
    from .production_self_build import _canonical_json, _hash

    if document not in {'assessment', 'proposal', 'preparation', 'source'}:
        raise ValueError('document must be assessment, proposal, preparation or source')
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 16384:
        raise ValueError('offset and limit must be bounded character counts')
    # _review_plan below already loads and verifies the entire sealed tree.
    # Read the hash-checked journal without doing that expensive scan twice.
    journal = service._read_journal(candidate_id)
    plan, build = service._review_plan(candidate_id)
    reference = journal['request_sha256']
    if not isinstance(reference, str) or re.fullmatch('[0-9a-f]{64}', reference) is None:
        raise ValueError('candidate proposal reference failed integrity verification')
    if document == 'assessment':
        value = service.assessment(plan.gap_assessment_sha256)
    elif document == 'proposal':
        artifact = journal.get('proposal_artifact')
        if artifact is None:
            # Older typed authors already saved these exact content-addressed bytes.
            # Only the journal's verified request hash may select the legacy blob.
            # Source278: the store says where it holds these bytes (a file or its side database).
            held = service.artifact_store.reference_for(reference, media_type='application/json')
            if held is None:
                return dict(candidate_id=candidate_id, document=document, available=False,
                    proposal_ref=reference, reason='Legacy preparation did not retain proposal bytes')
            artifact = held.as_dict()
        raw = service.artifact_store.read(ImmutableHarnessArtifact(**artifact))
        value = json.loads(raw)
        if (not isinstance(value, dict) or _hash(value) != reference or value.get('operation_id') != plan.operation_id
                or value.get('proposer_capsule_id') != plan.proposer_capsule_id
                or value.get('gap_assessment_sha256') != plan.gap_assessment_sha256
                or value.get('arguments', {}).get('expected_base_tree_sha256') != plan.base_tree_sha256):
            raise ValueError('saved proposal differs from candidate preparation')
    elif document == 'preparation':
        raw = service.artifact_store.read(ImmutableHarnessArtifact(**journal['preparation_artifact']))
        value = json.loads(raw)
        if value != journal['prepared'] or value['plan_sha256'] != plan.sha256():
            raise ValueError('saved preparation differs from candidate journal')
    else:
        current = service.assembler.inspect_base()
        value = dict(prepared_base_tree_sha256=build.base_tree_sha256,
            current_base_tree_sha256=current.tree_sha256,
            matches_prepared_base=current.tree_sha256 == build.base_tree_sha256,
            semantics='Read-time source observation; not an installation or future identity guarantee')
    content = _canonical_json(value).decode('utf-8')
    if offset > len(content):
        raise ValueError('offset exceeds evidence length')
    end = min(offset + limit, len(content))
    return dict(candidate_id=candidate_id, document=document, available=True,
        proposal_ref=reference, assessment_sha256=plan.gap_assessment_sha256,
        plan_sha256=plan.sha256(), content_sha256=_hash(value),
        format='json', offset=offset, content=content[offset:end],
        total_characters=len(content), complete=end == len(content),
        next_offset=None if end == len(content) else end)
