"""Explicit author/validation boundaries using the existing durable workload graph."""

import json

from .harness_artifacts import ImmutableHarnessArtifact
from .contract_spine.candidate_delta import CandidateQualification
from .self_build_qualification import SelfBuildQualificationOutcome


AUTHOR_PHASE = 'operation.repository-author.worker'
VALIDATION_PHASE = 'operation.repository-validation.worker'
COMBINED_PHASE = 'operation.repository-self-build.worker'


class CandidateHandoffError(ValueError):
    """Model output does not satisfy the candidate handoff contract.

    The supervisor publishes exception types, never arbitrary exception text.
    Keep this distinct from storage/host ValueErrors without exposing the model
    response or accepting an unverified candidate.
    """


def validate_build_stages(workloads):
    """Validate the original plan, including before a repair trims dependencies."""
    index = {row['workload_id']: row for row in workloads}
    validators = {}
    for row in workloads:
        if row['routing_phase'] != VALIDATION_PHASE:
            continue
        dependencies = row['depends_on']
        if (len(dependencies) != 1 or dependencies[0] not in index
                or index[dependencies[0]]['routing_phase'] != AUTHOR_PHASE):
            raise ValueError('candidate validation requires exactly one repository-author dependency')
        author = index[dependencies[0]]
        if row['capsule_id'] == author['capsule_id']:
            raise ValueError('candidate validation requires a separate capsule')
        if author['workload_id'] in validators:
            raise ValueError('candidate author must have exactly one validation stage')
        validators[author['workload_id']] = row['workload_id']
    for row in workloads:
        if row['routing_phase'] == AUTHOR_PHASE and row['workload_id'] not in validators:
            raise ValueError('repository-author requires a dependent repository-validation worker')
        if row['role'] == 'reviewer':
            for author, validator in validators.items():
                if author in row['depends_on'] and validator not in row['depends_on']:
                    raise ValueError('candidate reviewer must depend on both author and validation')


def _extract_single_json_object(content):
    """OW16: unwrap a single markdown-fenced or prose-wrapped JSON object without allowing ambiguity."""
    stripped = content.strip()
    if stripped.startswith('```'):
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == '```':
            inner = '\n'.join(lines[1:-1]).strip()
            if inner:
                stripped = inner
    if stripped.startswith('{') and stripped.endswith('}'):
        return stripped
    decoder = json.JSONDecoder()
    found = []
    pos = 0
    length = len(stripped)
    while pos < length:
        brace = stripped.find('{', pos)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(stripped, brace)
        except (ValueError, RecursionError):
            pos = brace + 1
            continue
        if isinstance(obj, dict):
            found.append(stripped[brace:end])
            if len(found) > 1:
                raise CandidateHandoffError('candidate handoff must contain a single JSON object')
        pos = end
    if len(found) == 1:
        return found[0]
    return stripped


def _candidate_id(content, *, combined=False, allow_qualified=False, allow_note=False):
    if type(content) is not str or len(content.encode('utf-8')) > 4096:
        raise CandidateHandoffError('candidate handoff must be bounded JSON with candidate_id')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise CandidateHandoffError('duplicate candidate handoff field')
            result[key] = value
        return result
    try:
        candidate_json = _extract_single_json_object(content)
        value = json.loads(candidate_json, object_pairs_hook=unique)
    except CandidateHandoffError:
        raise
    except (ValueError, RecursionError) as error:
        raise CandidateHandoffError('candidate handoff must be JSON with only candidate_id') from error
    fields = {'candidate_id'}
    if (combined or allow_qualified) and type(value) is dict and 'qualified' in value:
        if type(value['qualified']) is not bool:
            raise CandidateHandoffError('candidate qualified claim must be boolean')
        fields.add('qualified')
    if allow_note and type(value) is dict and 'note' in value:
        if type(value['note']) is not str or len(value['note'].encode('utf-8')) > 512:
            raise CandidateHandoffError('candidate note must be a bounded string')
        fields.add('note')
    if (type(value) is not dict or set(value) != fields
            or type(value['candidate_id']) is not str or not 1 <= len(value['candidate_id']) <= 256):
        raise CandidateHandoffError('candidate handoff must be JSON with only candidate_id')
    return value['candidate_id']


def validate_candidate_approval(fabric, spec, *, workloads, outputs):
    """Require approved host evidence for each candidate in an approved workflow.

    Several workflow reviewers may inspect the same canonical candidate review.
    Rejections remain actionable without approval and use the normal repair flow.
    This check reads evidence only; it never executes checks or writes a review.
    """
    index = {row['workload_id']: row for row in workloads}
    checked = set()
    for dependency_id in spec['depends_on']:
        phase = index[dependency_id]['routing_phase']
        if phase not in {AUTHOR_PHASE, VALIDATION_PHASE, COMBINED_PHASE}:
            continue
        dependency = outputs[dependency_id]
        content = fabric.artifact_store.read(
            ImmutableHarnessArtifact(**dependency['artifact'])).decode('utf-8')
        candidate_id = _candidate_id(
            content,
            combined=phase == COMBINED_PHASE,
            allow_qualified=phase in {COMBINED_PHASE, VALIDATION_PHASE},
            allow_note=True,
        )
        if candidate_id in checked:
            continue
        checked.add(candidate_id)
        journal = fabric.self_build.candidate(candidate_id)
        if (journal.get('candidate_qualification') is None or journal.get('qualification_outcome') is None
                or journal.get('pending_event') is not None):
            raise ValueError('workflow approval requires saved candidate qualification and review')
        qualification = CandidateQualification.from_dict(journal['candidate_qualification'])
        outcome = SelfBuildQualificationOutcome.from_dict(journal['qualification_outcome'])
        review = qualification.review
        additional_reviews = journal.get('additional_reviews') or ()
        if any(not isinstance(item, dict) or item.get('verdict') != 'approved' for item in additional_reviews):
            raise ValueError('workflow approval refused: an independent co-review rejected this candidate')
        if (qualification.status != 'qualified' or review is None or review.verdict != 'approved'
                or not outcome.accepted or outcome.candidate_id != candidate_id
                or qualification.delta.candidate_id != candidate_id
                or qualification.delta.payload.get('qualification_sha256') != outcome.sha256()
                or review.reviewer_id == qualification.delta.proposer_id
                or 'qualification-' + outcome.sha256()[:32] not in review.evidence_ids):
            raise ValueError('workflow approval requires the exact independently approved candidate review')


def validate_stage_output(fabric, spec, *, operation_id, content, outputs):
    """Check model handoffs against sealed host evidence before accepting a stage.

    Qualification failure remains reviewable evidence. A claimed qualification
    without a saved outcome, a foreign candidate, or an altered handoff does not.
    No stage retries, deadline changes, or extra candidate execution occur here.
    """
    phase = spec['routing_phase']
    if phase not in {AUTHOR_PHASE, VALIDATION_PHASE, COMBINED_PHASE}:
        return
    candidate_id = _candidate_id(
        content,
        combined=phase == COMBINED_PHASE,
        allow_qualified=phase in {COMBINED_PHASE, VALIDATION_PHASE},
        allow_note=True,
    )
    journal = fabric.self_build.candidate(candidate_id)
    if phase == COMBINED_PHASE:
        # Saved-evidence workers share this phase. Validate their handoff before
        # spending a dependent review; final approval still verifies H4 evidence.
        return
    if phase == AUTHOR_PHASE:
        # A saved proposal binds this exact author, workload, and operation.
        proposal = fabric.self_build.saved_proposal(journal['request_sha256'],
            request_operation_id=operation_id, request_workload_id=spec['workload_id'],
            proposer_capsule_id=spec['capsule_id'])
        if proposal['operation_id'] != journal['operation_id']:
            raise ValueError('candidate handoff differs from its saved proposal')
        return
    dependency = outputs[spec['depends_on'][0]]
    prior = fabric.artifact_store.read(ImmutableHarnessArtifact(**dependency['artifact'])).decode('utf-8')
    if _candidate_id(prior, allow_note=True) != candidate_id:
        raise ValueError('validation candidate differs from the author handoff')
    outcome = journal['qualification_outcome']
    if outcome is None or type(outcome.get('accepted')) is not bool:
        raise ValueError('candidate validation has no terminal qualification outcome')
