"""Real process boundary caps and no unowned gateway model fallback."""
import asyncio
import importlib

from tests.foundation.test_tts_worker_log_retention import manager_env  # noqa: F401
from tests.foundation.test_comfy_private_supervisor import _supervisor


def test_comfy_child_cannot_inherit_an_all_core_pool(tmp_path,monkeypatch):
    monkeypatch.setenv("OMP_THREAD_LIMIT","96")
    monkeypatch.setenv("OPENBLAS_NUM_THREADS","96")
    supervisor,containment,_=_supervisor(tmp_path)
    script=supervisor.source_root/"main.py"
    script.write_text("import os\nprint('CPU_BOUND',os.environ['OMP_THREAD_LIMIT'],os.environ['OPENBLAS_NUM_THREADS'],flush=True)\n"+script.read_text(),encoding="utf-8")
    try:
        supervisor.start()
        assert "CPU_BOUND 1 1" in supervisor.log_path.read_text()
    finally:
        supervisor.stop()
    assert not containment.active()


def test_speech_worker_pools_are_bounded_before_loading(manager_env,monkeypatch):  # noqa: F811
    manager,_=manager_env
    module=importlib.import_module("worker_manager")
    original=module.subprocess.Popen
    observed=[]
    def launch(*args,**kwargs):
        observed.append(dict(kwargs["env"]))
        return original(*args,**kwargs)
    monkeypatch.setattr(module.subprocess,"Popen",launch)
    monkeypatch.setenv("OMP_THREAD_LIMIT","96")
    monkeypatch.setenv("OPENBLAS_NUM_THREADS","96")
    async def run():
        worker=await manager._spawn_worker_unlocked("kokoro","cpu")
        try:
            # CPU-resident speech gets an adaptive, still bounded, pool.
            budget=module.worker_cpu_millicores({"model":"cpu"},cpu_count=module.os.cpu_count())//1000
            assert 1<=int(observed[0]["OMP_THREAD_LIMIT"])<=budget<96
            assert observed[0]["OPENBLAS_NUM_THREADS"]==observed[0]["OMP_THREAD_LIMIT"]
        finally:
            await manager._force_kill(worker)
    asyncio.run(run())
