"""Bind delegated requirements to the exact canonical user event, without new authority."""
import hashlib
import json
import re

from .harness_event_store import session_stream_id
from .harness_artifacts import ImmutableHarnessArtifact

MAX_TASK_BYTES = 256 * 1024


def validate_task_request(value):
    if type(value) is not dict or set(value) != {'origin', 'artifact'}:
        raise ValueError('invalid original task fields')
    origin, artifact = value['origin'], value['artifact']
    if (type(origin) is not dict or set(origin) != {
            'kind', 'stream_id', 'event_id', 'event_hash', 'capsule_id'}
            or origin['kind'] != 'user_message'
            or any(type(v) is not str or not v or len(v) > 256 for v in origin.values())
            or re.fullmatch(r'[0-9a-f]{64}', origin['event_hash']) is None):
        raise ValueError('invalid original task origin')
    if (type(artifact) is not dict or set(artifact) != {
            'artifact_id', 'sha256', 'size_bytes', 'media_type', 'relative_path'}
            or type(artifact['sha256']) is not str
            or re.fullmatch(r'[0-9a-f]{64}', artifact['sha256']) is None
            or type(artifact['size_bytes']) is not int
            or not 1 <= artifact['size_bytes'] <= MAX_TASK_BYTES):
        raise ValueError('invalid original task artifact')
    digest = artifact['sha256']
    if (artifact['artifact_id'] != 'sha256:' + digest
            or artifact['relative_path'] != f'blobs/sha256/{digest[:2]}/{digest}'
            or artifact['media_type'] != 'text/plain; charset=utf-8'):
        raise ValueError('invalid original task artifact identity')
    return json.loads(json.dumps(value))


def bind_task_request(fabric, delivery_journal, continuation):
    """Called only after the admission boundary has resolved owned continuation lineage."""
    origin = continuation.get('origin')
    if origin is None:
        origin = delivery_journal.root(continuation['root_id'])['origin']
    if type(origin) is dict and origin.get('kind') in {'manual_workflow', 'mailbox_wake'}:
        return None
    prompt = _canonical_task(fabric, origin)
    artifact = fabric.artifact_store.put_text(prompt)
    return validate_task_request({'origin': dict(origin), 'artifact': artifact.as_dict()})


def preview_task_request(fabric, delivery_journal, continuation):
    """Read canonical task context without publishing an artifact or reserving delivery."""
    origin = continuation.get('origin')
    if origin is None:
        origin = delivery_journal.root(continuation['root_id'])['origin']
    if type(origin) is dict and origin.get('kind') in {'manual_workflow', 'mailbox_wake'}:
        return None, None
    prompt = _canonical_task(fabric, origin)
    raw = prompt.encode('utf-8')
    digest = hashlib.sha256(raw).hexdigest()
    artifact = dict(artifact_id='sha256:' + digest, sha256=digest, size_bytes=len(raw),
                    media_type='text/plain; charset=utf-8',
                    relative_path=f'blobs/sha256/{digest[:2]}/{digest}')
    return validate_task_request({'origin': dict(origin), 'artifact': artifact}), prompt


def _canonical_task(fabric, origin):
    # Validate origin shape before indexed lookup; the reference is made only from host bytes.
    if type(origin) is not dict or set(origin) != {
            'kind', 'stream_id', 'event_id', 'event_hash', 'capsule_id'}:
        raise ValueError('invalid original task origin')
    capsule = fabric._chat_capsule(origin['capsule_id'])
    if origin['stream_id'] != session_stream_id(capsule.session):
        raise ValueError('original task capsule and stream differ')
    event = fabric.event_store.read_event(origin['stream_id'], origin['event_id'])
    if (event is None or event.event_type != 'chat.user.message'
            or event.event_hash != origin['event_hash'] or origin['kind'] != 'user_message'):
        raise ValueError('original task canonical event differs')
    prompt = event.payload.get('content')
    if type(prompt) is not str or not prompt.strip() or len(prompt.encode('utf-8')) > MAX_TASK_BYTES:
        raise ValueError('original task is empty or exceeds its byte bound')
    return prompt


def verify_bound_task_request(fabric, delivery_journal, config):
    if 'original_request' not in config:
        return
    reference = validate_task_request(config['original_request'])
    if delivery_journal is None:
        raise ValueError('original task lacks its continuation journal')
    root = delivery_journal.validate_workflow(config)
    if reference['origin'] != root['origin']:
        raise ValueError('original task differs from its owned continuation root')
    prompt = _canonical_task(fabric, reference['origin'])
    try:
        raw = fabric.artifact_store.read(ImmutableHarnessArtifact(**reference['artifact']))
    except OSError as exc:
        raise ValueError('original task artifact is unavailable') from exc
    if raw != prompt.encode('utf-8'):
        raise ValueError('original task artifact differs from its canonical event')


def task_request_evidence(value, read_artifact):
    reference = validate_task_request(value)
    content = read_artifact(reference['artifact'])
    if type(content) is not str:
        raise ValueError('original task artifact must contain text')
    raw = content.encode('utf-8')
    if (len(raw) != reference['artifact']['size_bytes']
            or hashlib.sha256(raw).hexdigest() != reference['artifact']['sha256']):
        raise ValueError('original task artifact content differs')
    return {**reference, 'content': content}
