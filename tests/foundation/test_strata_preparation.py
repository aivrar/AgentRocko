"""Preparation must be repeatable, bounded, cancel-safe and source preserving."""
from argparse import Namespace
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Strata preparation uses Linux file locks')


@pytest.fixture
def launcher():
    path=Path(__file__).resolve().parents[2]/'packaging/linux/strata-launcher.py'
    spec=importlib.util.spec_from_file_location('ar_strata_launcher_test',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest.fixture
def preparation(tmp_path,launcher):
    source=tmp_path/'runtime/source'
    for name in ('tools/iq_pack.py','tools/mtp_rt.py','data/draft_vocab.bin'):
        p=source/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'implementation')
    native=tmp_path/'first';native.write_bytes(b'GGUF-one')
    companion=tmp_path/'second';companion.write_bytes(b'GGUF-two')
    draft=tmp_path/'draft';draft.write_bytes(b'GGUF-draft')
    arguments=(native,companion,draft,'model-00001-of-00002.gguf',tmp_path/'cache','1'*64,'2'*64,source)
    calls=[]
    def run(command,**kw):
        import fcntl
        assert kw['env']['CUDA_VISIBLE_DEVICES']=='' and kw['timeout'] in (600,120)
        # A separate opener cannot obtain the lock inherited by the child.
        lock=next(arguments[4].glob('*.lock'))
        with lock.open('a+b') as second:
            with pytest.raises(BlockingIOError):fcntl.flock(second,fcntl.LOCK_EX|fcntl.LOCK_NB)
        out=Path(command[command.index('--out')+1]);calls.append(command)
        required=('dense.bin','index.txt','native_experts.txt','tokenizer/vocab.json') if out.name=='pack' else ('dense.bin','experts.bin')
        for name in required:
            p=out/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'prepared')
    return arguments,run,calls


def test_preparation_publishes_once_and_reuses_only_verified_outputs(launcher,preparation):
    arguments,run,calls=preparation
    out=launcher.prepare(*arguments,run=run)
    assert len(calls)==2 and not list(arguments[4].glob('*.preparing'))
    assert launcher.prepare(*arguments,run=run)==out and len(calls)==2
    assert arguments[0].read_bytes()==b'GGUF-one' and arguments[1].read_bytes()==b'GGUF-two'
    assert (out/'inputs/model-00001-of-00002.gguf').resolve()==arguments[0]
    (out/'pack/dense.bin').write_bytes(b'changed')
    with pytest.raises(ValueError,match='verification'):launcher.prepare(*arguments,run=run)
    assert len(calls)==2


@pytest.mark.parametrize('failure',[InterruptedError,subprocess.TimeoutExpired])
def test_cancel_or_timeout_removes_only_owned_incomplete_stage(launcher,preparation,failure):
    arguments,_,_=preparation
    def fail(command,**kw):
        if failure is subprocess.TimeoutExpired:raise failure(command,kw['timeout'])
        raise failure('cancel')
    with pytest.raises(failure):launcher.prepare(*arguments,run=fail)
    assert not list(arguments[4].glob('*.preparing'))
    assert arguments[0].read_bytes()==b'GGUF-one'


def test_source_change_during_preparation_never_publishes(launcher,preparation):
    arguments,run,_=preparation
    def changing(*a,**kw):
        run(*a,**kw);arguments[0].write_bytes(b'GGUF-new-and-different-size')
    with pytest.raises(ValueError,match='changed'):launcher.prepare(*arguments,run=changing)
    assert not list(arguments[4].glob('*/prepared.json'))


def test_interrupted_owned_stage_is_recovered_but_foreign_stage_is_retained(launcher,preparation):
    arguments,run,_=preparation
    out=launcher.prepare(*arguments,run=run);key=out.name;stage=out.with_name(key+'.preparing')
    out.rename(stage)
    assert launcher.prepare(*arguments,run=run)==out
    out.rename(stage);(stage/'.owner.json').write_text(json.dumps({'key':'foreign'}))
    with pytest.raises(ValueError,match='ownership'):launcher.prepare(*arguments,run=run)
    assert stage.exists()


def test_cache_never_accepts_a_retargeted_source_link(launcher,preparation):
    arguments,run,_=preparation
    out=launcher.prepare(*arguments,run=run)
    link=out/'inputs/model-00001-of-00002.gguf';link.unlink();link.symlink_to(arguments[1])
    with pytest.raises(ValueError,match='link differs'):launcher.prepare(*arguments,run=run)


def test_gpu_and_host_budgets_reach_engine_without_claiming_whole_device(launcher,tmp_path):
    args=Namespace(gpu_reserve_mib=2048,vram_budget_mib=16*1024,ram_budget_mib=24*1024,
        native_name='model-00001-of-00002.gguf',prefill=0,speculation=4,context=16384,threads=4,draft='draft')
    argv=launcher.engine_arguments(args,tmp_path/'prepared',tmp_path/'source',total_vram_mib=24*1024)
    assert argv[argv.index('--vram-reserve-mib')+1]=='8192'
    assert argv[argv.index('--resident-budget-gib')+1]=='18'
    assert argv[argv.index('--pool-workers')+1]=='3'
    assert argv[argv.index('--prefill')+1]=='auto'
    assert argv[argv.index('--ple-io')+1]=='direct'
    args.ple_io='mmap'
    cached=launcher.engine_arguments(args,tmp_path/'prepared',tmp_path/'source',total_vram_mib=24*1024)
    assert cached[cached.index('--ple-io')+1]=='mmap'
    args.vram_budget_mib=1024
    with pytest.raises(ValueError,match='insufficient'):launcher.engine_arguments(args,tmp_path,tmp_path,total_vram_mib=24*1024)


def test_qwen4_trunk_uses_split_gguf_and_qwen4_strp_ranks_on_unified_strata(launcher,tmp_path):
    prepared=tmp_path/'prepared'
    (prepared/'inputs').mkdir(parents=True)
    (prepared/'trunk').mkdir(parents=True)
    (prepared/'inputs/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf').write_bytes(b'GGUF')
    (prepared/'inputs/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf').write_bytes(b'per_layer_token_embd.weight')
    trunk=prepared/'trunk/model-trunk40.gguf'
    trunk.write_bytes(b'GGUF-TRUNK')
    source=tmp_path/'source'
    (source/'data').mkdir(parents=True)
    ranks=source/'data/qwen4_strp_ranks.bin'
    ranks.write_bytes(b'STRP')
    args=Namespace(gpu_reserve_mib=2048,vram_budget_mib=22*1024,ram_budget_mib=10*1024,
        native_name='Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf',prefill=0,speculation=0,
        context=65536,threads=4,draft=None,ple_io='mmap')
    argv=launcher.engine_arguments(args,prepared,source,total_vram_mib=24*1024,q4_lite=False)
    assert argv[argv.index('--native')+1]==str(trunk)
    assert argv[argv.index('--native-dense-gguf')+1]==str(trunk)
    assert argv[argv.index('--expert-profile')+1]==str(ranks)
    assert argv[argv.index('--ple-gguf')+1].endswith('00002-of-00002.gguf')


def test_stage_cleanup_removes_children_before_owner_marker(launcher,preparation):
    arguments,_,_=preparation
    def interrupted_run(cmd,**_kwargs):
        raise KeyboardInterrupt('stop mid-prepare')
    with pytest.raises(KeyboardInterrupt):
        launcher.prepare(*arguments,run=interrupted_run)
    cache=arguments[4]
    assert list(cache.glob('*.preparing'))==[]
