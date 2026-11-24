"""A slow diagnostic consumer must not monopolize production log writers."""
import threading
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko import operation_debug_log as module


def test_log_decode_releases_both_thread_and_process_writer_locks(tmp_path, monkeypatch):
    log=OperationDebugLog(tmp_path)
    def emit(logger, label):
        return logger.emit(level='INFO',event_type='test.step',component='test',message=label)
    emit(log,'before')
    parsing=threading.Event();release=threading.Event()
    original=module.json.loads
    def slow_decode(raw,*args,**kwargs):
        parsing.set()
        assert release.wait(3)
        return original(raw,*args,**kwargs)
    monkeypatch.setattr(module.json,'loads',slow_decode)
    results=[]
    reader=threading.Thread(target=lambda:results.append(log.tail()))
    reader.start()
    try:
        assert parsing.wait(2)
        # Same object checks its thread lock; another object checks file locking.
        writer=threading.Thread(target=lambda:(emit(log,'same'),emit(OperationDebugLog(tmp_path),'other')))
        writer.start();writer.join(1)
        assert not writer.is_alive()
    finally:
        release.set();reader.join(3)
    assert results and results[0][0]['message']=='before'
