"""Zero temperature selects supported greedy modes rather than dividing by zero."""
import importlib
from pathlib import Path

import pytest

pytest.importorskip('numpy')


@pytest.mark.parametrize('engine,default', [('breeze',0.9),('tada',0.6)])
def test_zero_temperature_uses_each_publishers_greedy_control(monkeypatch,engine,default):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/'engines/tts_server/server'))
    options=importlib.import_module('speech_adapters.'+engine).generation_options({'temperature':0})
    if engine=='breeze':
        assert options['do_sample'] is False and options['depth_decoder_do_sample'] is False
        assert options['temperature']>0 and options['depth_decoder_temperature']>0
    else:
        assert options['text_do_sample'] is False and options['text_temperature']>0


@pytest.mark.parametrize('engine,default', [('breeze',0.9),('tada',0.6)])
def test_positive_and_unset_temperatures_keep_publisher_sampling(monkeypatch,engine,default):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/'engines/tts_server/server'))
    make=importlib.import_module('speech_adapters.'+engine).generation_options
    for params,expected in [({},default),({'temperature':None},default),({'temperature':0.4},0.4)]:
        options=make(params)
        if engine=='breeze':
            assert options['do_sample'] is True and options['depth_decoder_do_sample'] is True
            assert options['temperature']==expected and options['depth_decoder_temperature']==expected
        else:
            assert options['text_do_sample'] is True and options['text_temperature']==expected
