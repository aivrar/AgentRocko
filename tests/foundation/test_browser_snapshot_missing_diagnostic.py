from types import SimpleNamespace

import pytest

from agent_rocko.browser_snapshots import BrowserSnapshotStore


def test_missing_and_foreign_snapshot_ids_have_the_same_safe_reader_guidance():
    def missing(_):
        raise KeyError('artifact is missing')
    messages = []
    for require in (missing, lambda _: SimpleNamespace(producer='browser.snapshot',metadata={'owner':'another'}),
                    lambda _: SimpleNamespace(producer='other-service',metadata={})):
        with pytest.raises(ValueError) as failure:
            BrowserSnapshotStore(SimpleNamespace(require=require)).load('capsule/owner', 'sha256:'+'a'*64)
        messages.append(str(failure.value))
    assert len(set(messages)) == 1  # Do not reveal another owner's artifact presence.
    assert 'history.read refresh_execution' in messages[0]
    assert 'recall_execution, not snapshot.load' in messages[0]
