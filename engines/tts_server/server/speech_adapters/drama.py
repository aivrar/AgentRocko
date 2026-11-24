"""Drama-3 through audio.cpp's managed C ABI and the shared CUDA runtime."""
from __future__ import annotations

import ctypes as c
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sysconfig
from typing import Any

import numpy as np
from agent_rocko.speech_effect_wait import SpeechGenerationLimitError

P = c.c_void_p
S = c.c_char_p
PP = c.POINTER(P)
CONTEXT_LENGTH = 1024


def request_limits(text):
    # AR owns outer chunks. Disable the native 128-character re-chunking so
    # it cannot append a previous subchunk as unbudgeted prompt history.
    tokens = 512
    if len(text.encode('utf-8')) + 128 + tokens > CONTEXT_LENGTH:
        raise ValueError('Drama speech chunk is too large for its prompt and audio budget')
    return {'max_tokens': tokens, 'text_chunk_size': 4096}


def check_generated_take(payload, max_tokens):
    # ABI0.2 exposes acoustic tokens, but not custom_schema_output.reached_limit.
    # With native re-chunking disabled, the take's frame count is the sampled
    # token count. Never publish apparently complete speech at the hard limit.
    codes = json.loads(payload).get('vq_codes')
    if (not isinstance(codes, list) or len(codes) != 10
            or any(not isinstance(book, list) for book in codes)
            or not codes[0] or any(len(book) != len(codes[0]) for book in codes)):
        raise RuntimeError('Drama returned invalid acoustic token metadata')
    if len(codes[0]) >= max_tokens:
        raise SpeechGenerationLimitError('Drama reached its audio generation limit; shorten the speech chunk')


class ModelConfig(c.Structure):
    _fields_ = [('family_hint', S), ('config_id', S), ('weight_id', S), ('model_spec_override', S)]


class Backend(c.Structure):
    _fields_ = [('backend', S), ('device', c.c_int), ('threads', c.c_int)]


class DramaApi:
    """Only the exercised speech subset of ABI0.2; no server or remote loader."""
    def __init__(self, library):
        self.library = c.CDLL(str(library), mode=c.RTLD_LOCAL)
        signatures = {
            'abi_version': (c.c_uint32, []), 'last_error': (S, []),
            'registry_create': (c.c_int, [S, PP]), 'registry_free': (None, [P]),
            'model_load': (c.c_int, [P, S, c.POINTER(ModelConfig), P, PP]),
            'model_family': (S, [P]), 'model_free': (None, [P]),
            'model_option_count': (c.c_size_t, [P, c.c_int]),
            'model_option': (c.c_int, [P, c.c_int, c.c_size_t, c.POINTER(S),
                                      c.POINTER(S), c.POINTER(S), c.POINTER(S),
                                      c.POINTER(S), c.POINTER(S), c.POINTER(c.c_int)]),
            'options_create': (P, []), 'options_set': (c.c_int, [P, S, S]), 'options_free': (None, [P]),
            'session_create': (c.c_int, [P, S, S, c.POINTER(Backend), P, PP]),
            'session_free': (None, [P]), 'session_run': (c.c_int, [P, P, PP]),
            'request_create': (P, []), 'request_free': (None, [P]),
            'request_set_text': (c.c_int, [P, S, S]), 'request_set_option': (c.c_int, [P, S, S]),
            'result_free': (None, [P]),
            'result_artifact_count': (c.c_size_t, [P]),
            'result_artifact': (c.c_int, [P, c.c_size_t, c.POINTER(c.c_int),
                                         c.POINTER(S), PP, c.POINTER(c.c_size_t)]),
            'result_audio': (c.c_int, [P, c.POINTER(c.POINTER(c.c_float)),
                                      c.POINTER(c.c_size_t), c.POINTER(c.c_int), c.POINTER(c.c_int)]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.library, 'audiocpp_' + name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name, function)
        if self.abi_version() != 512:
            raise RuntimeError('The installed audio.cpp speech ABI is incompatible')

    def check(self, status):
        # Read TLS error immediately on the same caller thread.
        if status:
            message = self.last_error() or b'no native diagnostic'
            raise RuntimeError(f'Drama native status {status}: {message.decode("utf-8", "replace")}')

    def option_names(self, model, scope):
        result = {}
        for index in range(self.model_option_count(model, scope)):
            name = S()
            self.check(self.model_option(model, scope, index, c.byref(name), None, None, None, None, None, None))
            raw = name.value.decode('utf-8')
            result[raw.rsplit('.', 1)[-1].replace('-', '_')] = raw.encode()
        return result


@dataclass
class DramaState:
    api: Any
    registry: Any
    model: Any
    session: Any
    request_names: dict

    def close(self):
        # Null each released handle so repeated teardown cannot double-free.
        for name in ('session', 'model', 'registry'):
            handle = getattr(self, name)
            if handle:
                getattr(self.api, name + '_free')(handle)
                setattr(self, name, P())


class DramaAdapter:
    parts = ('model',)

    def load(self, ctx):
        from agent_rocko.speech_native_runtime import audio_cpp_library
        device = ctx.device_for('model')
        if not device.startswith('cuda:') or not device[5:].isdigit():
            raise ValueError('Drama requires a selected CUDA GPU; its experts use CPU memory automatically')
        expected_cuda = Path(sysconfig.get_path('purelib')) / 'nvidia/cu13/lib/libcudart.so.13'
        if not expected_cuda.is_file():
            raise RuntimeError('Drama requires the shared CUDA13 libraries in AR Python3.14; repair the accelerated-inference group')
        api = DramaApi(audio_cpp_library())
        cuda_paths = {Path(line.split()[-1]).resolve() for line in Path('/proc/self/maps').read_text().splitlines()
                      if 'libcudart.so' in line}
        if cuda_paths != {expected_cuda.resolve()}:
            raise RuntimeError('Drama must share the installed Torch CUDA runtime; restart before changing its runtime')
        state = DramaState(api, P(), P(), P(), {})
        options = None
        try:
            api.check(api.registry_create(None, c.byref(state.registry)))
            config = ModelConfig(b'fish_drama3', None, None, None)
            weight = ctx.models_dir / 'drama3/drama-3-backbone-8bit-experts-Q2_K.gguf'
            api.check(api.model_load(state.registry, os.fsencode(weight), c.byref(config), None, c.byref(state.model)))
            if api.model_family(state.model) != b'fish_drama3':
                raise RuntimeError('The installed Drama checkpoint belongs to a different native family')
            names = api.option_names(state.model, 1)
            state.request_names = api.option_names(state.model, 0)
            options = api.options_create()
            if not options:
                raise RuntimeError('Drama could not allocate session options')
            for name, value in {'context_length': CONTEXT_LENGTH, 'cpu_expert_layers': 36}.items():
                api.check(api.options_set(options, names[name], str(value).encode()))
            backend = Backend(b'cuda', int(device[5:]), max(1, min(64, int(ctx.cpu_threads))))
            api.check(api.session_create(state.model, b'tts', b'offline', c.byref(backend), options,
                                         c.byref(state.session)))
            return state
        except BaseException:
            state.close()
            raise
        finally:
            if options:
                api.options_free(options)

    def infer(self, ctx, state, text, params):
        if not state.session:
            raise RuntimeError('Drama has been unloaded')
        if '<|speaker:' not in text:
            text = '<|speaker:0|>' + text
        request, result = None, P()
        api = state.api
        try:
            request = api.request_create()
            if not request:
                raise RuntimeError('Drama could not allocate a speech request')
            api.check(api.request_set_text(request, text.encode('utf-8'), None))
            values = {**request_limits(text),
                      'seed': int(params.get('seed') or 0),
                      'temperature': float(params.get('temperature') if params.get('temperature') is not None else .8),
                      'top_p': float(params.get('top_p') if params.get('top_p') is not None else .9),
                      'top_k': int(params.get('top_k') if params.get('top_k') is not None else 4097)}
            for name, value in values.items():
                key = b'text_chunk_size' if name == 'text_chunk_size' else state.request_names[name]
                api.check(api.request_set_option(request, key, str(value).encode()))
            api.check(api.session_run(state.session, request, c.byref(result)))
            count = api.result_artifact_count(result)
            if not 1 <= count <= 16:
                raise RuntimeError('Drama returned invalid speech result metadata')
            take_seen = False
            for index in range(count):
                identity, payload, size = S(), P(), c.c_size_t()
                api.check(api.result_artifact(result, index, None, c.byref(identity),
                                             c.byref(payload), c.byref(size)))
                if identity.value == b'drama3_take':
                    if take_seen or not payload or not 0 < size.value <= 1024 * 1024:
                        raise RuntimeError('Drama returned invalid acoustic token metadata')
                    check_generated_take(c.string_at(payload, size.value), values['max_tokens'])
                    take_seen = True
            if not take_seen:
                raise RuntimeError('Drama did not return its speech completion metadata')
            samples = c.POINTER(c.c_float)()
            frames, rate, channels = c.c_size_t(), c.c_int(), c.c_int()
            api.check(api.result_audio(result, c.byref(samples), c.byref(frames), c.byref(rate), c.byref(channels)))
            if not samples or rate.value != 44100 or not 0 < frames.value <= 44100 * 120 or channels.value not in (1, 2):
                raise RuntimeError('Drama returned invalid or excessive audio')
            audio = np.ctypeslib.as_array(samples, shape=(frames.value * channels.value,))
            audio = audio.copy().reshape(-1, channels.value).mean(axis=1)
            if not np.isfinite(audio).all():
                raise RuntimeError('Drama returned non-finite speech samples')
            return audio, rate.value
        finally:
            api.result_free(result)
            if request:
                api.request_free(request)

    def teardown(self, ctx, state):
        state.close()


ADAPTER = DramaAdapter()
