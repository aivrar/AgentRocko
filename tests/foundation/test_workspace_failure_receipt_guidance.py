"""A failed launch stays a failure without invented return-code/log evidence."""
from .test_workspace_commands import fixture, run


def test_failed_launch_guidance_does_not_promise_missing_fields(tmp_path, monkeypatch):
    _, native, services, context = fixture(tmp_path, monkeypatch)

    def fail():
        raise OSError('fixture launch failed')

    native.before_result = fail
    result = run(services, context).result
    assert result['state'] == 'failed'
    assert 'returncode' not in result and 'log_tail' not in result
    assert 'may have no returncode or log_tail' in result['source_evidence']['guidance']
    assert result['record_sha256'] and result['source_sha256']
