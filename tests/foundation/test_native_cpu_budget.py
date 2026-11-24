"""Native children respect their lease CPU envelope before workload startup."""
import os
from types import SimpleNamespace
import subprocess
import sys

import pytest

from agent_rocko import runtime_limits as limits


def linux_host(monkeypatch, cpus):
    monkeypatch.setattr(limits, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(limits, "os", SimpleNamespace(sched_getaffinity=lambda _: set(cpus)))
    monkeypatch.setattr(limits.shutil, "which", lambda name: "/usr/bin/" + name)


def test_worker_cannot_inherit_unbounded_thread_pools(monkeypatch):
    linux_host(monkeypatch, range(12))
    old={"OMP_NUM_THREADS":"32", "MKL_NUM_THREADS":"0", "OPENBLAS_NUM_THREADS":"64", "OTHER":"unchanged"}
    command, env=limits.bounded_native_cpu_launch(("/app/worker", "arg"), old, cpu_millicores=1000, operation_id="worker-a")
    assert command[:5]==("/usr/bin/nice","-n","10","/usr/bin/taskset","--cpu-list")
    assert len(command[5].split(","))==1 and int(command[5])<9
    assert command[6:]==("/app/worker","arg")
    assert env["OMP_NUM_THREADS"]==env["OMP_THREAD_LIMIT"]==env["MKL_NUM_THREADS"]==env["OPENBLAS_NUM_THREADS"]=="1"
    assert env["OTHER"]=="unchanged" and old["OMP_NUM_THREADS"]=="32"


@pytest.mark.parametrize("cpus,budget,maximum", [(range(12),32000,9),([3],500,1),([2,5,8,11],2000,2)])
def test_cpu_envelope_keeps_host_headroom_and_never_escapes_affinity(monkeypatch,cpus,budget,maximum):
    linux_host(monkeypatch,cpus)
    command, env=limits.bounded_native_cpu_launch(("/worker",),{},cpu_millicores=budget,operation_id="bounded")
    selected={int(x) for x in command[5].split(",")}
    assert len(selected)==maximum and selected<=set(cpus)
    assert env["OMP_THREAD_LIMIT"]==str(maximum)


def test_a_quota_bounded_run_may_use_every_usable_cpu_and_keeps_its_thread_size(monkeypatch):
    linux_host(monkeypatch,range(12))
    command, env=limits.bounded_native_cpu_launch(("/worker",),{},cpu_millicores=2000,operation_id="run",whole_set=True)
    assert command[5]=="0,1,2,3,4,5,6,7,8"
    assert env["OMP_THREAD_LIMIT"]=="2"


def test_missing_affinity_tool_refuses_instead_of_running_unbounded(monkeypatch):
    linux_host(monkeypatch,range(8))
    monkeypatch.setattr(limits.shutil,"which",lambda _:None)
    with pytest.raises(RuntimeError,match="taskset and nice"):
        limits.bounded_native_cpu_launch(("/worker",),{},cpu_millicores=1000,operation_id="bounded")


def test_non_linux_keeps_argv_and_lower_user_pool_limit(monkeypatch):
    monkeypatch.setattr(limits,"sys",SimpleNamespace(platform="win32"))
    monkeypatch.setattr(limits,"os",SimpleNamespace(cpu_count=lambda:12))
    command, env=limits.bounded_native_cpu_launch(("worker.exe","literal argument"),{"OMP_NUM_THREADS":"1"},cpu_millicores=4000,operation_id="a")
    assert command==("worker.exe","literal argument")
    assert env["OMP_NUM_THREADS"]=="1" and env["OMP_THREAD_LIMIT"]=="4"


@pytest.mark.skipif(not sys.platform.startswith("linux"),reason="Linux affinity exec boundary")
def test_actual_child_starts_inside_the_cpu_envelope(tmp_path):
    import json
    command,env=limits.bounded_native_cpu_launch((sys.executable,"-I","-B","-c",
        "import os,json; print(json.dumps({'cpus':sorted(os.sched_getaffinity(0)), 'nice':os.getpriority(os.PRIO_PROCESS,0),'pool':os.environ['OMP_THREAD_LIMIT']}))"),
        dict(os.environ),cpu_millicores=1000,operation_id="tiny-affinity-check")
    result=subprocess.run(command,env=env,cwd=tmp_path,capture_output=True,text=True,timeout=10,check=True)
    data=json.loads(result.stdout)
    assert len(data["cpus"])==1 and data["nice"]>=10 and data["pool"]=="1"
