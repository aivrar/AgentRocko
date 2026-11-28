"""Catalog protocol tests use a stand-in process; no credentials or models."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko import native_cli_model_catalog as catalog


def row(model="model-a"):
    return {"model": model, "display_name": "Model A", "reasoning_efforts": ["low", "future-effort"],
            "default_reasoning_effort": "low", "input_modalities": ["text", "image"]}


def test_normalized_rows_preserve_advertised_values_and_deduplicate_without_inventing_capabilities():
    value = row()
    result = catalog.validate_catalog_rows([value, dict(value)])
    assert result == [value]
    assert result[0] is not value and result[0]["reasoning_efforts"] is not value["reasoning_efforts"]
    assert set(result[0]) == {"model", "display_name", "reasoning_efforts", "default_reasoning_effort", "input_modalities"}


@pytest.mark.parametrize("field,value", [
    ("model", ""), ("model", " leading"), ("model", "bad\x00id"), ("model", "m" * 257),
    ("model", "\ud800"), ("display_name", 3), ("display_name", "x\nname"),
    ("reasoning_efforts", "low"), ("reasoning_efforts", ["low", "low"]),
    ("reasoning_efforts", ["a"] * 17), ("default_reasoning_effort", "unknown"),
    ("input_modalities", None), ("input_modalities", ["text"] * 17),
])
def test_cached_rows_and_provider_projection_use_bounded_field_checks(field, value):
    invalid = row()
    invalid[field] = value
    with pytest.raises(ValueError):
        catalog.validate_catalog_rows([invalid])


def test_catalog_rejects_conflicting_duplicates_missing_fields_and_excess_models():
    other = row()
    other["display_name"] = "Different"
    for value in ([row(), other], [{}], [row(str(i)) for i in range(129)], {"model": "x"}):
        with pytest.raises(ValueError):
            catalog.validate_catalog_rows(value)


STAND_IN = r'''
import json, os, pathlib, sys, time
mode, record = sys.argv[1:]
record = pathlib.Path(record)
def log(item):
    with record.open('a', encoding='utf-8') as out:
        out.write(json.dumps(item) + '\n')
def send(packet):
    raw = (json.dumps(packet) + '\n').encode()
    if mode == 'fragmented':
        sys.stdout.buffer.write(raw[:7]); sys.stdout.buffer.flush(); time.sleep(0.01)
        sys.stdout.buffer.write(raw[7:]); sys.stdout.buffer.flush()
    else:
        sys.stdout.buffer.write(raw); sys.stdout.buffer.flush()
def model(name):
    return {'id': 'provider-' + name, 'model': name, 'displayName': name.title(), 'hidden': False,
            'supportedReasoningEfforts': [{'reasoningEffort': 'low'}, {'reasoningEffort': 'future-effort'}],
            'defaultReasoningEffort': 'low', 'inputModalities': ['text'], 'newProviderField': {'ignored': True}}
log({'event': 'environment', 'auth_inherited': 'OPENAI_API_KEY' in os.environ,
     'codex_home': os.environ['CODEX_HOME'], 'cwd': os.getcwd(),
     'config': (pathlib.Path(os.environ['CODEX_HOME'])/'config.toml').read_text()})
if mode == 'startup_hang':
    time.sleep(30)
for line in sys.stdin:
    packet=json.loads(line); log({'event': 'request', 'packet':packet})
    if packet['method'] == 'initialize':
        if mode == 'server_request':
            send({'id': 77, 'method': 'account/login/start', 'params': {}}); continue
        if mode == 'bad_json':
            sys.stdout.buffer.write(b'not-json\n'); sys.stdout.buffer.flush(); continue
        if mode == 'bad_utf8':
            sys.stdout.buffer.write(b'\xff\n'); sys.stdout.buffer.flush(); continue
        if mode == 'duplicate_json':
            sys.stdout.buffer.write(b'{"id":1,"id":1,"result":{}}\n'); sys.stdout.buffer.flush(); continue
        if mode == 'stdout_overflow':
            sys.stdout.buffer.write(b'x' * 540000); sys.stdout.buffer.flush(); time.sleep(30)
        if mode == 'stderr_overflow':
            sys.stderr.buffer.write(b'x' * 540000); sys.stderr.buffer.flush(); time.sleep(30)
        if mode == 'frame_overflow':
            sys.stdout.buffer.write(b'x' * 140000 + b'\n'); sys.stdout.buffer.flush(); time.sleep(30)
        if mode == 'early_exit':
            sys.exit(3)
        send({'method':'future/notification','params':{'harmless':True}})
        send({'id': bool(1) if mode == 'boolean_id' else 99 if mode == 'wrong_id' else 1,
              'result': {'codexHome': '/wrong-home' if mode == 'wrong_home' else os.environ['CODEX_HOME']}})
    elif packet['method'] == 'model/list':
        page = packet['id'] - 2
        if mode == 'server_error':
            send({'id':packet['id'],'error':{'code':123,'message':'refused'}}); continue
        item=model('model-a' if page == 0 else 'model-b')
        if mode == 'invalid_row':
            item['defaultReasoningEffort']='not-advertised'
        if mode == 'hidden':
            item['hidden']=True
        if mode == 'bad_efforts':
            item['supportedReasoningEfforts']=[1]
        if mode == 'conflicting_id' and page:
            item['id']='provider-model-a'
        if mode == 'duplicate_exact' and page:
            item=model('model-a')
        if mode == 'duplicate_conflict' and page:
            item=model('model-a'); item['displayName']='Conflict'
        items=[item]
        cursor='next' if page == 0 else None
        if mode == 'repeat_cursor': cursor='next'
        if mode == 'empty_page': items=[]; cursor='next'
        if mode == 'long_cursor': cursor='x'*257
        if mode == 'too_many_models':
            items=[model('model-'+str(page*16+i)) for i in range(16)]; cursor=str(page)
        if mode == 'too_many_pages': cursor=str(page)
        if mode == 'large_page': items=[model(str(i)) for i in range(17)]
        send({'id':packet['id'],'result':{'data':items,'nextCursor':cursor,'futureResponseKey':True}})
if mode == 'exit_hang':
    time.sleep(30)
if mode == 'trailing_bad_json':
    sys.stdout.buffer.write(b'not-json\n'); sys.stdout.buffer.flush()
if mode == 'trailing_partial':
    sys.stdout.buffer.write(b'{'); sys.stdout.buffer.flush()
if mode == 'trailing_request':
    send({'id':77,'method':'account/login/start','params':{}})
if mode == 'exit_failed':
    sys.exit(4)
'''


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    record = tmp_path / "requests.jsonl"
    work = tmp_path / "work"
    work.mkdir()
    real_popen = subprocess.Popen
    processes = []
    modes = {"value": "valid"}
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-must-not-be-inherited")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "do-not-read"))
    monkeypatch.setattr(catalog, "_check_system_configuration", lambda: None)
    # Deterministic stand-in deadlines; valid calls normally finish under 0.1 s.
    monkeypatch.setattr(catalog, "CATALOG_TIMEOUT_SECONDS", 2)

    def popen(argv, **kwargs):
        assert argv[1:] == ["app-server", "--stdio", "--strict-config"]
        assert "start_new_session" not in kwargs
        assert kwargs["creationflags"] & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) == 0
        child = real_popen([sys.executable, "-I", "-B", str(script), modes["value"], str(record)], **kwargs)
        processes.append(child)
        return child

    monkeypatch.setattr(catalog.subprocess, "Popen", popen)
    yield modes, work, record, processes
    assert processes and all(process.poll() is not None for process in processes)
    assert not list(work.iterdir())


@pytest.mark.parametrize("mode", ["valid", "fragmented", "duplicate_exact"])
def test_real_pipe_exchange_is_paginated_isolated_normalized_and_reaped(stand_in, mode):
    modes, work, record, processes = stand_in
    modes["value"] = mode
    result = catalog.probe_codex_models(Path(sys.executable), work)
    assert [item["model"] for item in result] == (["model-a"] if mode == "duplicate_exact" else ["model-a", "model-b"])
    assert result[0]["reasoning_efforts"] == ["low", "future-effort"]
    assert "newProviderField" not in result[0]
    events = [json.loads(line) for line in record.read_text().splitlines()]
    environment = events[0]
    assert environment["auth_inherited"] is False
    assert Path(environment["codex_home"]).parent.parent.parent == work
    assert not Path(environment["codex_home"]).exists()
    assert 'cli_auth_credentials_store = "file"' in environment["config"]
    assert "project_root_markers = []" in environment["config"]
    requests = [event["packet"] for event in events[1:]]
    assert [item["method"] for item in requests] == ["initialize", "initialized", "model/list", "model/list"]
    assert requests[-1]["params"] == {"includeHidden": False, "limit": 16, "cursor": "next"}
    assert processes[0].returncode == 0


@pytest.mark.parametrize("mode", [
    "server_request", "bad_json", "bad_utf8", "duplicate_json", "boolean_id", "wrong_id", "wrong_home",
    "server_error", "invalid_row", "hidden", "bad_efforts", "conflicting_id", "duplicate_conflict",
    "repeat_cursor", "empty_page", "long_cursor", "too_many_models", "too_many_pages", "large_page",
    "stdout_overflow", "stderr_overflow", "frame_overflow", "early_exit", "exit_failed",
    "startup_hang", "exit_hang", "trailing_bad_json", "trailing_partial", "trailing_request",
])
def test_failed_exchange_never_returns_a_partial_catalog_and_cleans_process_and_home(stand_in, monkeypatch, mode):
    modes, work, record, processes = stand_in
    modes["value"] = mode
    if mode in {"startup_hang", "exit_hang"}:
        monkeypatch.setattr(catalog, "CATALOG_TIMEOUT_SECONDS", 0.3)
    with pytest.raises((ValueError, RuntimeError)):
        catalog.probe_codex_models(Path(sys.executable), work)
    events = [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
    methods = [event["packet"]["method"] for event in events if event["event"] == "request"]
    assert set(methods) <= {"initialize", "initialized", "model/list"}
    assert len(processes) == 1


def test_machine_configuration_refusal_precedes_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog.sys, "platform", "win32")
    monkeypatch.setenv("ProgramData", str(tmp_path))
    (tmp_path / "OpenAI/Codex").mkdir(parents=True)
    monkeypatch.setattr(catalog.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("must not launch"))
    with pytest.raises(ValueError, match="machine-wide"):
        catalog.probe_codex_models(Path(sys.executable), tmp_path)


def test_unqualified_platform_refuses_before_launch(monkeypatch):
    monkeypatch.setattr(catalog.sys, "platform", "darwin")
    with pytest.raises(ValueError, match="not qualified"):
        catalog._check_system_configuration()


def test_spawn_failure_removes_its_disposable_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "_check_system_configuration", lambda: None)
    def fail(*args, **kwargs):
        raise OSError("launch failed")
    monkeypatch.setattr(catalog.subprocess, "Popen", fail)
    with pytest.raises(OSError, match="launch failed"):
        catalog.probe_codex_models(Path(sys.executable), tmp_path)
    assert not list(tmp_path.iterdir())
