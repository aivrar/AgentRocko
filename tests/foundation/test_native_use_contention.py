from contextlib import contextmanager
from dataclasses import replace
import subprocess
import sys
import threading

import pytest

from agent_rocko import native_component_usage as usage
from agent_rocko.component_transaction import ComponentExecutionLockBusy
from .test_native_component_runtime_use import _use, _claim_path, _native_fleet
from .test_inference_model_fleet import _ready_record


def _observe_busy(monkeypatch):
    original = usage.component_execution_lock
    busy = threading.Event()
    count = []

    @contextmanager
    def observed(*args, **kwargs):
        try:
            with original(*args, **kwargs):
                yield
        except ComponentExecutionLockBusy:
            count.append(1)
            busy.set()
            raise

    monkeypatch.setattr(usage, "component_execution_lock", observed)
    return busy, count


def _thread(action):
    finished = threading.Event()
    errors = []

    def run():
        try:
            action()
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, finished, errors


def test_exact_existing_claim_skips_duplicate_tree_hash_but_checks_owner_and_writer(tmp_path):
    use = _use(tmp_path)
    calls = []
    usage.claim_native_runtime_use(use, lambda: calls.append(1) or "2" * 64)
    usage.claim_native_runtime_use(use, lambda: calls.append(2) or "2" * 64)
    assert calls == [1]
    with pytest.raises(usage.NativeComponentInUse, match="saved owner"):
        usage.claim_native_runtime_use({**use, "runtime_identity_sha256": "3" * 64},
                                       lambda: pytest.fail("mismatched owner reached verifier"))
    pending = tmp_path / ".component-transactions/tx-interrupted/components" / use["component_id"]
    pending.mkdir(parents=True)
    with pytest.raises(usage.NativeComponentInUse, match="maintenance is incomplete"):
        usage.claim_native_runtime_use(use, lambda: pytest.fail("pending writer was ignored"))


def test_fallback_waits_for_sibling_transition_then_clears_only_its_claim(tmp_path, monkeypatch):
    config, runtime, manager, _composition = _native_fleet(tmp_path)
    record = _ready_record(config)
    manager._save_record(record)
    with manager._lock, manager._process_lock():
        manager._claim_native_runtime_use(record, config, runtime)
    use = record["native_runtime_use"]
    sibling = {**use, "claim_id": "use-" + "7" * 32}
    usage.claim_native_runtime_use(sibling, lambda: runtime.runtime_identity_sha256)
    busy, _count = _observe_busy(monkeypatch)
    with usage.native_runtime_use_guard(sibling):
        thread, finished, errors = _thread(lambda: manager._fallback_stop(config))
        assert busy.wait(2)
        waiting = not finished.wait(.05)
    thread.join(3)
    assert waiting and not thread.is_alive() and not errors
    assert not _claim_path(use).exists() and _claim_path(sibling).exists()


def test_cleanup_wait_has_bound_and_retains_owner_for_exact_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_CLEANUP_WAIT_SECONDS", .05, raising=False)
    use = _use(tmp_path)
    usage.claim_native_runtime_use(use, lambda: "2" * 64)
    with usage.native_runtime_use_guard(use):
        with pytest.raises(ComponentExecutionLockBusy):
            usage.release_native_runtime_use(use)
        assert _claim_path(use).exists()
    usage.release_native_runtime_use(use)
    assert not _claim_path(use).exists()


@pytest.mark.parametrize("phase", ["stop", "readiness_failure", "pre_spawn", "exhausted_stop"])
def test_real_worker_cleanup_survives_sibling_contention(tmp_path, monkeypatch, phase):
    from .test_inference_model_worker import _owners, _runtime_and_model, _helper_script, _port
    from .test_inference_model_contracts import _llama_config
    from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor

    config = replace(_llama_config(), port=_port())
    runtime, model = _runtime_and_model(tmp_path, config)
    root = tmp_path / "native"
    executable = root / "components" / config.required_component_id / "bin/llama-server"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"runtime fixture")
    runtime = replace(runtime, executable=executable, working_directory=executable.parent,
                      native_component_root=root)
    use = usage.new_native_runtime_use(runtime, config)
    usage.claim_native_runtime_use(use, lambda: runtime.runtime_identity_sha256)
    identity, containment, lifecycle, broker = _owners(tmp_path)
    helper = _helper_script(tmp_path)
    original_popen = subprocess.Popen
    children = []

    def launch(argv, **kwargs):
        if "--model" not in argv:
            return original_popen(argv, **kwargs)
        child = original_popen([sys.executable, str(helper), str(config.port), config.served_model_id], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", launch)
    owner = InferenceModelWorkerSupervisor(
        config, runtime=runtime, model=model, cache_root=tmp_path / "cache", run_root=tmp_path / "run",
        log_root=tmp_path / "logs", containment=containment, worker_lifecycle=lifecycle,
        resource_broker=broker, resource_owner_instance_id=identity,
        startup_timeout_seconds=10, require_linux=False, native_runtime_use=use)
    busy, _count = _observe_busy(monkeypatch)
    health = threading.Event()
    fail_health = threading.Event()
    thread = None
    try:
        if phase in {"stop", "exhausted_stop"}:
            assert owner.start()["state"] == "loaded"
        if phase == "readiness_failure":
            def rejected_health():
                health.set()
                assert fail_health.wait(3)
                raise RuntimeError("forced readiness failure")
            monkeypatch.setattr(owner._client, "models", rejected_health)
            thread, finished, errors = _thread(owner.start)
            assert health.wait(5)
        with usage.native_runtime_use_guard(use):
            if phase == "readiness_failure":
                fail_health.set()
            else:
                if phase == "exhausted_stop":
                    monkeypatch.setattr(usage, "_CLEANUP_WAIT_SECONDS", .05, raising=False)
                thread, finished, errors = _thread(owner.start if phase == "pre_spawn" else owner.stop)
            assert busy.wait(3)
            if phase == "exhausted_stop":
                assert finished.wait(2)
                assert errors and isinstance(errors[0], ComponentExecutionLockBusy)
                assert _claim_path(use).exists() and broker.active_leases() and containment.active()
            else:
                waiting = not finished.wait(.05)
        thread.join(4)
        assert not thread.is_alive()
        if phase != "exhausted_stop":
            assert waiting
            assert bool(errors) == (phase in {"readiness_failure", "pre_spawn"})
            assert not containment.active() and not broker.active_leases()
            assert not broker.activity_bindings(active_only=True) and not _claim_path(use).exists()
        if phase == "pre_spawn":
            assert not children
    finally:
        fail_health.set()
        if thread is not None:
            thread.join(4)
        owner.stop()
    assert all(child.returncode is not None for child in children)
    assert not containment.active() and not broker.active_leases() and not _claim_path(use).exists()
