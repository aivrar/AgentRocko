"""Cold, relocated harness state keeps evidence and never repeats uncertain work.

These are source-service checks, not a live backup API or installed-app restore.
The writer process exits before the complete state tree is copied, including WALs.
The original pathname is then removed so recovery cannot read the old location.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from .test_context_process_recovery import CHILD as CONTEXT_CHILD
from .test_workflow_process_recovery import CHILD as WORKFLOW_CHILD


ROOT = Path(__file__).resolve().parents[2]


def _child(script, root, *args, expected=0):
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(
        (str(ROOT / "src"), str(ROOT), *sys.path),
    ))
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(root), *args],
        cwd=ROOT, env=environment, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    return json.loads(result.stdout) if result.stdout.strip() else None


def _cold_restore(tmp_path, original):
    def manifest(root):
        return {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()
        }

    # Both paths are unique test-owned directories, never user or installed data.
    assert original.resolve() == (tmp_path / "original").resolve()
    restored = tmp_path / "restored"
    before = manifest(original)
    assert before
    shutil.copytree(original, restored)
    assert manifest(restored) == before
    original.rename(tmp_path / "offline-original")
    assert not original.exists()
    return restored


@pytest.mark.parametrize("case", ["repair", "uncertain"])
def test_cold_restore_workflow_evidence_and_pending_effect(tmp_path, case):
    original = tmp_path / "original"
    _child(WORKFLOW_CHILD, original, "interrupt", case, expected=82)
    restored = _cold_restore(tmp_path, original)
    result = _child(WORKFLOW_CHILD, restored, "resume", case)
    assert result["uncertain_work_not_repeated" if case == "uncertain" else "resources_clear"]
    print(json.dumps({"relocated_workflow": case, **result}))


@pytest.mark.parametrize("boundary", ["checkpoint", "prepared-reader"])
def test_cold_restore_exact_tool_context_and_no_duplicate_effect(tmp_path, boundary):
    original = tmp_path / "original"
    _child(CONTEXT_CHILD, original, "interrupt", boundary, expected=83)
    restored = _cold_restore(tmp_path, original)
    result = _child(CONTEXT_CHILD, restored, "resume", boundary)
    assert result["exact_context"] and result["effect_count"] == 1
    print(json.dumps({"relocated_context": boundary, **result}))


HISTORY_CHILD = r'''
import json
from pathlib import Path
import sys

from agent_rocko.context_checkpoint import (
    CheckpointAwareContextProjector, ContextCheckpointStore,
    build_verified_context_checkpoint,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
from agent_rocko.historical_archive import (
    HistoricalArchiveIndex, default_chat_history_binding,
)
from tests.foundation.test_context_checkpoint import _event_corpus, _session
from tests.foundation.test_historical_archive import (
    _append, _authority, _session as archive_session,
)

root, phase = Path(sys.argv[1]), sys.argv[2]
events = HarnessEventStore(root / 'events.sqlite3')
checkpoints = ContextCheckpointStore(events, ImmutableHarnessArtifactStore(root / 'artifacts'))
archive = HistoricalArchiveIndex(events, root / 'history.sqlite3')
session = _session()
private_session = archive_session('private-child')
bindings = [default_chat_history_binding(session_stream_id(session), 'rocko'),
            default_chat_history_binding(session_stream_id(private_session), 'private-child')]
authority = _authority('root-reader', 'rocko', session)

if phase == 'seed':
    corpus = _event_corpus(events)
    checkpoint = build_verified_context_checkpoint(
        corpus, checkpoint_id='portable-checkpoint', capsule_id='rocko', operation_id=None,
        parent_checkpoint_id=None, created_at_ns=2_000_000_000, trigger='recovery',
        summary='The recent context omits older conversation details.', max_projected_bytes=1600,
    )
    checkpoints.commit(checkpoint, session=session, stream_kind='session', operation_id=None,
                       command_id='portable-checkpoint-commit')
    omitted = next(row for row in corpus if row.event_id in checkpoint.omitted_event_ids
                   and row.event_type == 'chat.user.message')
    _append(events, private_session, 1, 'message private child: do not expose')
    for binding in bindings:
        archive.refresh(binding)
    (root / 'expected.json').write_text(json.dumps(dict(
        event_id=omitted.event_id, event_hash=omitted.event_hash,
        sequence=omitted.sequence, content=omitted.payload['content'],
    )), encoding='utf-8')
    print(json.dumps({'checkpoint_created': True, 'omitted_event': omitted.event_id}))
    raise SystemExit(0)

expected = json.loads((root / 'expected.json').read_text(encoding='utf-8'))
canonical_before = events.read_stream(session_stream_id(session))
projection = CheckpointAwareContextProjector(checkpoints, max_bytes=4096)(canonical_before)
assert expected['event_id'] not in projection.selected_event_ids
assert all(expected['content'] not in row.content for row in projection.messages)
assert projection.loss_receipt is not None
assert archive.verify()['ok']
hits = archive.search('message', authority=authority).hits
assert hits and all(row.capsule_id == 'rocko' for row in hits)
assert any(row.sequence == expected['sequence'] for row in hits)
document = archive.recall(stream_id=session_stream_id(session),
                          sequence=expected['sequence'], authority=authority)
assert document.content == expected['content'] and document.event_hash == expected['event_hash']
try:
    archive.recall(stream_id=session_stream_id(private_session), sequence=1, authority=authority)
except PermissionError:
    pass
else:
    raise AssertionError('Restore widened private-child history access')

# Search is a reconstructible index; canonical evidence and checkpoint blobs survive intact.
rebuilt = HistoricalArchiveIndex(events, root / 'rebuilt-history.sqlite3')
for binding in bindings:
    rebuilt.refresh(binding)
assert rebuilt.verify()['ok']
assert rebuilt.search('message', authority=authority).hits == hits
assert events.read_stream(session_stream_id(session)) == canonical_before
print(json.dumps({'omitted_history_recalled': True, 'checkpoint_verified': True,
                  'private_history_denied': True, 'search_rebuilt': True}))
'''


def test_cold_restore_recalls_compacted_history_without_widening_access(tmp_path):
    original = tmp_path / "original"
    _child(HISTORY_CHILD, original, "seed")
    restored = _cold_restore(tmp_path, original)
    result = _child(HISTORY_CHILD, restored, "restore")
    assert all(result.values())
    print(json.dumps({"relocated_archive": result}))
