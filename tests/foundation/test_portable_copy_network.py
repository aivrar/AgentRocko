"""Independent copies route clients and reserve ingress without fixed workers."""
from dataclasses import replace
import socket

import pytest

from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.private_worker_lifecycle import tts_gateway_worker_definition
from agent_rocko.reference_client import AgentRockoClient
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor


def test_client_default_follows_this_copy_but_explicit_origin_wins(monkeypatch):
    monkeypatch.setenv('AR_PORT','10191')
    monkeypatch.setenv('AGENT_ROCKO_PUBLIC_INGRESS','127.0.0.1:10190')
    assert AgentRockoClient('token').base_url=='http://127.0.0.1:10191'
    assert AgentRockoClient('token',base_url='http://127.0.0.1:12345').base_url=='http://127.0.0.1:12345'


def test_workers_cannot_occupy_the_copy_ingress(monkeypatch):
    monkeypatch.setenv('AR_PORT','10191')
    with pytest.raises(ValueError,match='private'):
        ComfyPrivateInstance('instance','worker','127.0.0.1',10191,1)
    definition=tts_gateway_worker_definition(port=18190)
    with pytest.raises(ValueError,match='ingress'):replace(definition,port=10191)
    assert ComfyPrivateInstance('instance','worker','127.0.0.1',10190,1).port==10190


def test_copy_private_defaults_avoid_existing_listeners(tmp_path,monkeypatch):
    for name in ('AR_TTS_INTERNAL_PORT','AR_MINIMAX_INTERNAL_PORT'):
        monkeypatch.delenv(name,raising=False)
    for name,folder in [('AR_INSTALLED_SOURCE','source'),('AR_STATE_ROOT','state'),('AR_CACHE_ROOT','cache'),
                        ('AR_RUN_ROOT','run'),('AR_LOG_ROOT','logs')]:
        monkeypatch.setenv(name,str(tmp_path/folder))
    with socket.socket() as occupied:
        occupied.bind(('127.0.0.1',0));occupied.listen()
        public=occupied.getsockname()[1];monkeypatch.setenv('AR_PORT',str(public))
        copy=AgentRockoRuntimeSupervisor.from_environment()
        assert len({copy.tts_port,copy.minimax_port,public})==3
        assert copy.public_port==public
