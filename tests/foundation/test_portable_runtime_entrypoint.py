"""Relocatable console scripts must also be safe multiprocessing entrypoints."""
import importlib.metadata
import runpy
from types import SimpleNamespace
import pytest
from agent_rocko.isolated_python_runtime_worker import portable_entrypoints


def test_console_entrypoint_runs_once_and_spawn_import_does_not_start_again(tmp_path,monkeypatch):
    calls=[]
    def call():calls.append('run');return 0
    def distribution(package):
        calls.append(('resolve',package))
        return SimpleNamespace(entry_points=[SimpleNamespace(group='console_scripts',name='fixture',load=lambda:call)])
    monkeypatch.setattr(importlib.metadata,'distribution',distribution)
    python=tmp_path/'bin/python3.12';python.parent.mkdir()
    portable_entrypoints(python,[{'package':'fixture-package','group':'console_scripts','name':'fixture'}])
    script=python.parent/'fixture'
    # multiprocessing.spawn executes the entry file under this name.
    runpy.run_path(str(script),run_name='__mp_main__')
    assert calls==[]
    with pytest.raises(SystemExit) as done:
        runpy.run_path(str(script),run_name='__main__')
    assert done.value.code==0
    assert calls==[('resolve','fixture-package'),'run']
