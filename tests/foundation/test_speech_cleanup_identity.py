"""Stable child/group ownership and common gateway cleanup, without models."""

import ast
import asyncio
import logging
import threading
from pathlib import Path
from types import SimpleNamespace
import sys
import time

import pytest
import agent_rocko.process_identity as identity
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize("exited", [False, True])
def test_group_signal_retains_waitable_child_and_blocks_reaping(monkeypatch, exited):
    child = SimpleNamespace(pid=4321, returncode=None, _waitpid_lock=threading.Lock())
    calls = []
    fake = SimpleNamespace(
        name="posix", P_PID=1, WEXITED=2, WNOHANG=4, WNOWAIT=8, CLD_EXITED=1
    )

    def waitid(kind, pid, flags):
        assert child._waitpid_lock.locked() and flags & fake.WNOWAIT
        calls.append("wait")
        return SimpleNamespace(si_pid=4321, si_code=1, si_status=7) if exited else None

    fake.waitid = waitid
    fake.getpgid = lambda p: p
    fake.getsid = lambda p: p

    def killpg(pid, sig):
        assert child._waitpid_lock.locked() and child.returncode is None
        assert pid == child.pid
        calls.append(("signal", sig))

    fake.killpg = killpg
    monkeypatch.setattr(identity, "os", fake)
    monkeypatch.setattr(identity.signal, "SIGCHLD", 17, raising=False)
    monkeypatch.setattr(
        identity.signal, "getsignal", lambda sig: identity.signal.SIG_DFL
    )
    monkeypatch.setattr(
        identity,
        "observe_process_identity",
        lambda *a, **k: SimpleNamespace(state="running", process_start_token="birth"),
    )
    assert identity.observe_unreaped_child_exit(child) == (7 if exited else None)
    identity.signal_owned_child_group(child, "birth", 9)
    assert calls == ["wait", "wait", ("signal", 9)]
    assert not child._waitpid_lock.locked() and child.returncode is None


@pytest.mark.parametrize(
    "bad", ["reaped", "not_child", "wrong_birth", "not_session_leader", "busy"]
)
def test_uncertain_child_never_receives_numeric_signal(monkeypatch, bad):
    child = SimpleNamespace(
        pid=4321,
        returncode=0 if bad == "reaped" else None,
        _waitpid_lock=threading.Lock(),
    )
    if bad == "busy":
        child._waitpid_lock = SimpleNamespace(acquire=lambda **k: False)

    def waitid(*a):
        if bad == "not_child":
            raise ChildProcessError("reaped by someone else")
        return None

    fake = SimpleNamespace(
        name="posix",
        P_PID=1,
        WEXITED=2,
        WNOHANG=4,
        WNOWAIT=8,
        waitid=waitid,
        getpgid=lambda p: p,
        getsid=lambda p: p + 1 if bad == "not_session_leader" else p,
        killpg=lambda *a: pytest.fail("unsafe group signal"),
    )
    monkeypatch.setattr(identity, "os", fake)
    monkeypatch.setattr(identity.signal, "SIGCHLD", 17, raising=False)
    monkeypatch.setattr(
        identity.signal, "getsignal", lambda sig: identity.signal.SIG_DFL
    )
    monkeypatch.setattr(
        identity,
        "observe_process_identity",
        lambda *a, **k: SimpleNamespace(
            state="running",
            process_start_token="new" if bad == "wrong_birth" else "birth",
        ),
    )
    with pytest.raises((RuntimeError, ChildProcessError)):
        identity.signal_owned_child_group(child, "birth", 9)


def test_proven_session_leader_reuse_does_not_touch_replacement_group(
    manager_env, monkeypatch
):
    manager, _ = manager_env
    module = sys.modules["worker_manager"]

    async def run():
        worker = await manager._spawn_worker_unlocked("kokoro", "cpu")
        monkeypatch.setattr(
            module,
            "observe_process_identity",
            lambda *a, **k: SimpleNamespace(
                state="running", process_start_token="replacement"
            ),
        )
        monkeypatch.setattr(
            module.os, "killpg", lambda *a: pytest.fail("replacement group accessed")
        )
        await manager._cleanup_dead_worker(worker)
        assert manager.registry.get(worker.worker_id) is None

    asyncio.run(run())


def gateway_functions(manager):
    source = Path("engines/tts_server/server/tts_api_server.py")
    names = {"_kill_workers_sync", "_finalize_worker"}
    nodes = [
        n
        for n in ast.parse(source.read_text(encoding="utf-8")).body
        if isinstance(n, ast.FunctionDef) and n.name in names
    ]
    ns = dict(
        registry=manager.registry,
        worker_manager=manager,
        _workers_killed_once=threading.Event(),
        threading=threading,
        time=time,
        logger=logging.getLogger("cleanup-test"),
        signal=SimpleNamespace(SIGTERM=15),
    )
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), ns)
    return ns


@pytest.mark.parametrize("kind", ["timeout", "shutdown"])
def test_gateway_cleanup_retains_failure_then_releases_all_owners_once(
    manager_env, monkeypatch, kind
):
    manager, _ = manager_env
    worker = asyncio.run(manager._spawn_worker_unlocked("kokoro", "cpu"))
    ns = gateway_functions(manager)
    calls = []

    def stopped():
        calls.append("stopped")
        if len(calls) == 1:
            raise RuntimeError("broker unavailable")

    worker.resource_launch = SimpleNamespace(stopped=stopped)
    monkeypatch.setattr(identity, "signal_owned_child_group", lambda *a: None)
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **k: SimpleNamespace(close=lambda: None)
    )

    if kind == "timeout":
        manager.registry.mark_busy(worker.worker_id, "timed-request")
    worker_pid, worker_birth = worker.process.pid, worker.process_start_token

    def action():
        if kind == "timeout":
            ns["_finalize_worker"](worker, "timed-request", worker_pid, worker_birth, ambiguous=True)
        else:
            ns["_kill_workers_sync"](graceful_timeout=0, term_timeout=0)

    if kind == "shutdown":
        with pytest.raises(RuntimeError, match="verified cleanup"):
            action()
        assert not ns["_workers_killed_once"].is_set()
    else:
        action()
    assert manager.registry.get(worker.worker_id) is worker
    assert worker.port not in manager.registry._port_pool and worker.log_monitor.running
    action()
    assert manager.registry.get(worker.worker_id) is None
    assert worker.port in manager.registry._port_pool and worker.process is None
    assert calls == ["stopped", "stopped"]
