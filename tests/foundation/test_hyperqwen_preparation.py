"""Private derived-weight reuse, failure cleanup and source immutability."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='Owned inference preparation uses Linux flock')


@pytest.fixture
def preparation(tmp_path):
    bridge_path=Path(__file__).resolve().parents[2]/'packaging/linux/hyperqwen-launcher.py'
    spec=importlib.util.spec_from_file_location('hyper_bridge_test',bridge_path)
    bridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(bridge)
    source=tmp_path/'source';source.mkdir();(source/'config.json').write_text('{}')
    (source/'model.safetensors').write_bytes(b'original-weights')
    scripts=tmp_path/'scripts';scripts.mkdir()
    for name in ['atomic_publish.py','quant_lm_head.py','quant_embed.py','quant_mtp.py']:
        (scripts/name).write_text('# pinned helper\n')
    calls=[]
    def run(command,**kwargs):
        calls.append(command)
        stage=Path(command[-1])
        if command[-2].endswith('quant_lm_head.py'):
            (stage/'model.safetensors.bak').write_bytes((stage/'model.safetensors').read_bytes())
            replacement=stage/'derived.tmp';replacement.write_bytes(b'derived-weights')
            os.replace(replacement,stage/'model.safetensors')
    return bridge,source,tmp_path/'cache',scripts,run,calls


def test_preparation_preserves_source_and_reuses_verified_result(preparation):
    bridge,source,cache,scripts,run,calls=preparation
    output=bridge.prepare(source,cache,'1'*64,scripts,run=run)
    assert (source/'model.safetensors').read_bytes()==b'original-weights'
    assert (output/'model.safetensors').read_bytes()==b'derived-weights'
    assert not (output/'model.safetensors.bak').exists()
    assert len(calls)==3
    assert bridge.prepare(source,cache,'1'*64,scripts,run=run)==output
    assert len(calls)==3
    (output/'model.safetensors').write_bytes(b'changed-weights')
    with pytest.raises(ValueError,match='failed verification'):
        bridge.prepare(source,cache,'1'*64,scripts,run=run)
    assert len(calls)==3


def test_failed_preparation_publishes_nothing_and_cleans_only_owned_stage(preparation):
    bridge,source,cache,scripts,run,calls=preparation
    keep=cache/'unrelated';keep.mkdir(parents=True);(keep/'keep').write_text('keep')
    def fail(command,**kwargs):
        run(command,**kwargs)
        raise subprocess.TimeoutExpired(command,600)
    with pytest.raises(subprocess.TimeoutExpired):
        bridge.prepare(source,cache,'1'*64,scripts,run=fail)
    assert not list(cache.glob('*.preparing-*'))
    assert not list(cache.glob('*/prepared.json'))
    assert (keep/'keep').read_text()=='keep'
    assert (source/'model.safetensors').read_bytes()==b'original-weights'


def test_changed_source_is_not_reused_under_old_preparation(preparation):
    bridge,source,cache,scripts,run,calls=preparation
    previous=bridge.prepare(source,cache,'1'*64,scripts,run=run)
    (source/'config.json').write_text('{"changed":true}')
    current=bridge.prepare(source,cache,'2'*64,scripts,run=run)
    assert current!=previous and len(calls)==6
    assert (previous/'prepared.json').is_file()


@pytest.mark.parametrize('step', ['quant_lm_head.py','quant_embed.py','quant_mtp.py'])
def test_killed_preparation_is_reclaimed_without_touching_source(preparation,step):
    bridge,source,cache,scripts,run,calls=preparation
    # Abrupt exit bypasses finally and simulates power loss at each expensive step.
    code='''import importlib.util,os,sys
from pathlib import Path
s=importlib.util.spec_from_file_location('bridge',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def run(command,**kwargs):
    if command[-2].endswith(sys.argv[5]):
        (Path(command[-1])/'interrupted-weights').write_bytes(b'partial')
        os._exit(19)
m.prepare(Path(sys.argv[2]),Path(sys.argv[3]),'1'*64,Path(sys.argv[4]),run=run)
'''
    result=subprocess.run([sys.executable,'-B','-c',code,bridge.__file__,str(source),str(cache),str(scripts),step],timeout=10)
    assert result.returncode==19 and len(list(cache.glob('*.preparing-*')))==1
    if step=='quant_mtp.py':
        # Updated source creates a different key; an abandoned earlier stage
        # must still be reclaimed without touching completed views.
        (source/'config.json').write_text('{"updated":true}')
    output=bridge.prepare(source,cache,'1'*64,scripts,run=run)
    assert not list(cache.glob('*.preparing-*'))
    assert not (output/'interrupted-weights').exists()
    assert (source/'model.safetensors').read_bytes()==b'original-weights'


def test_surviving_child_keeps_preparation_lock(preparation):
    bridge,source,cache,scripts,run,calls=preparation
    # A native helper can outlive an abruptly killed parent; its inherited lock
    # must keep a retry from deleting files it is still writing.
    script=scripts/'quant_lm_head.py'
    script.write_text('import time\ntime.sleep(1.5)\n')
    code='''import importlib.util,os,subprocess,sys
from pathlib import Path
s=importlib.util.spec_from_file_location('bridge',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def run(command,**kwargs):
    subprocess.Popen(command,pass_fds=kwargs['pass_fds'])
    os._exit(20)
m.prepare(Path(sys.argv[2]),Path(sys.argv[3]),'1'*64,Path(sys.argv[4]),run=run)
'''
    result=subprocess.run([sys.executable,'-B','-c',code,bridge.__file__,str(source),str(cache),str(scripts)],timeout=10)
    assert result.returncode==20
    with pytest.raises(ValueError,match='another load'):
        bridge.prepare(source,cache,'1'*64,scripts,run=run)
    time.sleep(1.7)
    bridge.prepare(source,cache,'1'*64,scripts,run=run)
    assert not list(cache.glob('*.preparing-*'))


@pytest.mark.parametrize('linked', [False,True])
def test_cleanup_refuses_unowned_or_linked_stages(preparation,linked):
    bridge,source,cache,scripts,run,calls=preparation
    cache.mkdir();stage=cache/('a'*64+'.preparing-orphan')
    if linked:stage.symlink_to(source,target_is_directory=True)
    else:stage.mkdir();(stage/'keep').write_text('unowned')
    with pytest.raises(ValueError,match='ownership record'):
        bridge.prepare(source,cache,'1'*64,scripts,run=run)
    assert (source/'model.safetensors').read_bytes()==b'original-weights'
    assert stage.exists() and not calls
