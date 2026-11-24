"""A durable clean result cannot certify a newly composed lifecycle."""
import json
import time
import pytest
from agent_rocko.distro_containment import DistroProcessContainment, DistroShutdownCoordinator, DistroShutdownIncomplete


@pytest.mark.parametrize('current_failure', [False, True])
def test_reused_distro_identity_stops_current_participants_and_keeps_history(tmp_path, current_failure):
    class Setup:
        participant_id='component-setup-jobs'
        def __init__(self, fail=False): self.calls=0;self.fail=fail
        def stop(self):
            self.calls+=1
            if self.fail: raise RuntimeError('exact installer cleanup remains pending')
            return {'controller_stopped':True}
    database=tmp_path/'containment.sqlite3'
    old=Setup()
    previous=DistroShutdownCoordinator(DistroProcessContainment(database,distro_instance_id='same-distro'),[old])
    clean=previous.shutdown('shutdown-same',started_at_ns=time.time_ns())
    current=Setup(current_failure)
    containment=DistroProcessContainment(database,distro_instance_id='same-distro')
    now=DistroShutdownCoordinator(containment,[current])
    if current_failure:
        with pytest.raises(DistroShutdownIncomplete):
            now.shutdown('shutdown-same',started_at_ns=clean.completed_at_ns+1)
        assert current.calls==1
        assert not now.load_shutdown_receipt('shutdown-same').clean
        current.fail=False
    # Run ownership, not clock ordering, is the replay boundary.
    result=now.shutdown('shutdown-same',started_at_ns=clean.started_at_ns)
    assert result.clean and result!=clean
    assert current.calls==1+int(current_failure)
    replay=DistroShutdownCoordinator(containment,[current]).shutdown('shutdown-same',started_at_ns=time.time_ns())
    assert replay==result and current.calls==1+int(current_failure)
    db=containment._connect()
    try:
        history=db.execute('SELECT receipt_json FROM distro_shutdown_attempts ORDER BY attempt_number').fetchall()
    finally:db.close()
    assert len(history)==2+int(current_failure)
    assert json.loads(bytes(history[0]['receipt_json']))==clean.as_dict()
