"""Verify reasoning selection reaches each actual native dispatch boundary."""

import hashlib
import json
import sys

import pytest

from agent_rocko.harness_bootstrap import _adapter
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.native_cli_provider import GrokCliModelAdapter


def request():
    return ModelRequest('reasoning-check', (ModelMessage('user', 'Check code'),))


@pytest.mark.parametrize('effort', [None, 'low', 'medium', 'high', 'xhigh'])
def test_effort_is_exact_and_survives_caller_binding(tmp_path, effort):
    adapter = GrokCliModelAdapter(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
        model='grok-4.6', reasoning_effort=effort,
    )
    for selected in (adapter, adapter.bind_caller('worker-1')):
        command = selected._command(request(), tmp_path/'prompt.json')
        assert command[command.index('--model') + 1] == 'grok-4.6'
        assert command[command.index('--sandbox') + 1] == 'read-only'
        # Source314a: with no level set the route sends medium, never the CLI's own default.
        assert command.count('--reasoning-effort') == 1
        assert command[command.index('--reasoning-effort') + 1] == (effort or 'medium')


@pytest.mark.parametrize('effort', ['', 'HIGH', 'max', ' xhigh ', True, 3, [], {}])
def test_invalid_effort_fails_before_executable_resolution(tmp_path, effort):
    with pytest.raises(ValueError, match='reasoning_effort'):
        GrokCliModelAdapter(
            executable=tmp_path/'does-not-exist', workspace_root=tmp_path,
            scratch_root=tmp_path, reasoning_effort=effort,
        )


_FAKE_GROK = '''#!/usr/bin/env python3
import hashlib, json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE_GROK_STATE"])
row = {"argv": sys.argv[1:]}
if "--prompt-file" in sys.argv:
    sent = json.loads(Path(sys.argv[sys.argv.index("--prompt-file") + 1]).read_bytes())
    row["prompt_sha256"] = hashlib.sha256(sent["content"][0]["text"].encode()).hexdigest()
import time, uuid
key = str(time.time_ns()) + "-" + uuid.uuid4().hex
pending = state / (key + ".pending")
pending.write_text(json.dumps(row))
pending.replace(state / (key + ".call"))
if sys.argv[1:3] == ["sessions", "delete"]:
    import time
    if (state / "delete-waits").exists():
        for _ in range(1000):
            if (state / "release").exists():
                break
            time.sleep(0.02)
    if (state / "delete-fails").exists():
        sys.exit(1)
    (state / ("session-" + sys.argv[3])).unlink(missing_ok=True)
    sys.exit(0)
if "--session-id" in sys.argv:
    marker = state / ("session-" + sys.argv[sys.argv.index("--session-id") + 1])
    if marker.exists():
        print("session id already in use", file=sys.stderr)
        sys.exit(2)
    marker.write_text("open")
print(json.dumps({"content": "ok", "stopReason": "stop", "model": "grok-test"}))
'''


def _fake_grok(tmp_path):
    state = tmp_path / 'grok-state'
    state.mkdir()
    script = tmp_path / 'grok'
    script.write_text(_FAKE_GROK)
    script.chmod(0o755)
    if sys.platform == "win32":
        launcher = tmp_path / "fake-grok.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
        script = launcher
    work, scratch = tmp_path / 'work', tmp_path / 'scratch'
    work.mkdir()
    scratch.mkdir()
    adapter = GrokCliModelAdapter(executable=script, workspace_root=work, scratch_root=scratch,
                                  environment={'FAKE_GROK_STATE': str(state)})

    def calls():
        return [json.loads(entry.read_text()) for entry in sorted(state.glob('*.call'))]
    return adapter, state, calls


def _session(argv):
    return argv[argv.index('--session-id') + 1] if '--session-id' in argv else None


def test_grok_uses_and_deletes_a_fresh_id_even_for_a_shared_prompt_start(tmp_path, monkeypatch):
    # Source173: a real child process through the whole call. Each call is a new conversation with AR's whole
    # prompt, under one id per prompt start, and the CLI deletes it right after, so nothing is left or reused.
    from agent_rocko import native_cli_provider as native
    from agent_rocko.native_cli_provider import _prompt_payload
    monkeypatch.delenv('AR_HARNESS_CLI_CACHE_SESSIONS', raising=False)
    adapter, state, calls = _fake_grok(tmp_path)
    system = ModelMessage('system', 'You are a worker.')
    first = ModelRequest('stage-call-1', (system, ModelMessage('user', 'Fix the bug')), stream=False)
    second = ModelRequest('stage-call-2', (system, ModelMessage('user', 'Fix the bug'),
                                           ModelMessage('assistant', 'Reading the file.'),
                                           ModelMessage('user', 'Here is the file.')), stream=False)
    other = ModelRequest('other-stage', (system, ModelMessage('user', 'Write the docs')), stream=False)
    for request in (first, second, other):
        assert adapter.execute(request).content == 'ok'
    native._grok_delete_queue.join()  # Source187: the deletes run on the background deleter.
    rows = calls()
    runs = [row for row in rows if row['argv'][:2] != ['sessions', 'delete']]
    deletes = [row['argv'][2] for row in rows if row['argv'][:2] == ['sessions', 'delete']]
    ids = [_session(row['argv']) for row in runs]
    assert len(runs) == 3 and None not in ids
    assert len(set(ids)) == 3
    assert deletes == ids  # Each call's own conversation, deleted right after it.
    assert not list(state.glob('session-*'))
    # The model sees exactly AR's prompt: the whole of it, every call.
    assert runs[1]['prompt_sha256'] == hashlib.sha256(_prompt_payload(second)).hexdigest()


def test_grok_cache_reuse_off_gives_every_call_its_own_conversation_and_still_deletes_it(tmp_path, monkeypatch):
    # Off is today's behavior (a new conversation every call), except that the CLI no longer keeps them.
    monkeypatch.setenv('AR_HARNESS_CLI_CACHE_SESSIONS', '0')
    adapter, state, calls = _fake_grok(tmp_path)
    request = ModelRequest('fresh', (ModelMessage('user', 'Fix the bug'),), stream=False)
    adapter.execute(request)
    adapter.execute(request)
    from agent_rocko import native_cli_provider as native
    native._grok_delete_queue.join()
    runs = [_session(row['argv']) for row in calls() if row['argv'][:2] != ['sessions', 'delete']]
    deletes = [row['argv'][2] for row in calls() if row['argv'][:2] == ['sessions', 'delete']]
    assert None not in runs and runs[0] != runs[1] and deletes == runs
    assert not list(state.glob('session-*'))


def test_a_failed_grok_delete_never_turns_into_a_failed_call(tmp_path, monkeypatch):
    # Auditor 030700 (a): the id whose delete failed is never handed out again, so the next call can't meet
    # "already in use"; it runs under a new id instead.
    from agent_rocko import native_cli_provider as native
    monkeypatch.delenv('AR_HARNESS_CLI_CACHE_SESSIONS', raising=False)
    adapter, state, calls = _fake_grok(tmp_path)
    (state / 'delete-fails').write_text('yes')
    request = ModelRequest('left-behind', (ModelMessage('user', 'Fix the bug'),), stream=False)
    assert adapter.execute(request).content == 'ok'
    assert adapter.execute(request).content == 'ok'
    runs = [_session(row['argv']) for row in calls() if row['argv'][:2] != ['sessions', 'delete']]
    assert None not in runs and runs[0] != runs[1]


def test_a_grok_call_returns_before_its_conversation_delete_finishes(tmp_path, monkeypatch):
    # Source187 (auditor 103009): one background thread deletes the conversation, never the call's own path.
    import time
    from agent_rocko import native_cli_provider as native
    monkeypatch.delenv('AR_HARNESS_CLI_CACHE_SESSIONS', raising=False)
    adapter, state, calls = _fake_grok(tmp_path)
    (state / 'delete-waits').write_text('yes')
    request = ModelRequest('slow-delete', (ModelMessage('user', 'Fix the bug'),), stream=False)
    started = time.monotonic()
    assert adapter.execute(request).content == 'ok'
    assert time.monotonic() - started < native.GROK_SESSION_DELETE_SECONDS / 2
    session = _session(calls()[0]['argv'])
    record = tmp_path / 'scratch' / native.GROK_DELETE_RECORD
    assert (state / ('session-' + session)).exists() and json.loads(record.read_text()) == [session]
    (state / 'release').write_text('go')
    native._grok_delete_queue.join()
    assert not (state / ('session-' + session)).exists() and json.loads(record.read_text()) == []


def test_new_grok_call_does_not_wait_for_the_previous_delete(tmp_path):
    from agent_rocko import native_cli_provider as native
    adapter, state, calls = _fake_grok(tmp_path)
    (state / 'delete-waits').write_text('yes')
    request = ModelRequest('same-start', (ModelMessage('user', 'Fix the bug'),), stream=False)
    try:
        adapter.execute(request)
        adapter.execute(request)
        runs = [_session(row['argv']) for row in calls() if row['argv'][:2] != ['sessions', 'delete']]
        assert len(set(runs)) == 2 and None not in runs
    finally:
        (state / 'release').write_text('go')
        native._grok_delete_queue.join()


def test_a_conversation_left_by_a_stopped_process_is_deleted_by_the_next_start(tmp_path, monkeypatch):
    from agent_rocko import native_cli_provider as native
    monkeypatch.delenv('AR_HARNESS_CLI_CACHE_SESSIONS', raising=False)
    adapter, state, calls = _fake_grok(tmp_path)
    (state / 'delete-fails').write_text('yes')
    adapter.execute(ModelRequest('left', (ModelMessage('user', 'Fix the bug'),), stream=False))
    native._grok_delete_queue.join()
    session = _session(calls()[0]['argv'])
    record = tmp_path / 'scratch' / native.GROK_DELETE_RECORD
    assert json.loads(record.read_text()) == [session] and (state / ('session-' + session)).exists()
    root = str(tmp_path / 'scratch')  # A restart: the process's memory is gone; the record isn't.
    native._grok_delete_state['left'].pop(root, None)
    native._grok_delete_state['swept'].discard(root)
    (state / 'delete-fails').unlink()
    adapter.execute(ModelRequest('next', (ModelMessage('user', 'Other work'),), stream=False))
    native._grok_delete_queue.join()
    assert json.loads(record.read_text()) == [] and not list(state.glob('session-*'))
    assert [row['argv'][2] for row in calls() if row['argv'][:2] == ['sessions', 'delete']].count(session) == 2


@pytest.mark.parametrize('role', ['WORKER', 'REVIEWER'])
@pytest.mark.parametrize('configured,expected', [(' xhigh ', 'xhigh'), ('', 'medium')])  # Source314a: unset is medium.
def test_bootstrap_reads_only_the_selected_role(monkeypatch, tmp_path, role, configured, expected):
    prefix = 'AR_HARNESS_' + role
    other = 'REVIEWER' if role == 'WORKER' else 'WORKER'
    monkeypatch.setenv(prefix + '_TRANSPORT', 'grok_cli')
    monkeypatch.setenv(prefix + '_EXECUTABLE', sys.executable)
    monkeypatch.setenv(prefix + '_MODEL', 'grok-4.6')
    monkeypatch.setenv(prefix + '_REASONING_EFFORT', configured)
    monkeypatch.setenv('AR_HARNESS_' + other + '_REASONING_EFFORT', 'invalid-other-role')
    adapter = _adapter(prefix, timeout_seconds=300, state_root=tmp_path)
    command = adapter.bind_caller('assigned-worker')._command(request(), tmp_path/'prompt.json')
    if expected is None:
        assert '--reasoning-effort' not in command
    else:
        assert command[command.index('--reasoning-effort') + 1] == expected
    assert adapter.timeout_seconds == 300

def test_a_later_call_retries_a_failed_delete_without_reusing_the_id(tmp_path, monkeypatch):
    from agent_rocko import native_cli_provider as native
    adapter, state, calls = _fake_grok(tmp_path)
    monkeypatch.setattr(native, "GROK_DELETE_RETRY_SECONDS", 0)
    failing = state / "delete-fails"
    failing.touch()
    request = ModelRequest("cleanup", (ModelMessage("user", "Reply briefly"),), stream=False)
    assert adapter.execute(request).content == "ok"
    native._grok_delete_queue.join()
    earlier = _session(calls()[0]["argv"])
    assert (state / ("session-" + earlier)).exists()
    failing.unlink()
    assert adapter.execute(request).content == "ok"
    native._grok_delete_queue.join()
    ids = [_session(row["argv"]) for row in calls() if "--session-id" in row["argv"]]
    assert len(set(ids)) == 2
    assert not (state / ("session-" + earlier)).exists()
