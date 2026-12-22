"""YuE2 through AR's selected audio.cpp C ABI; no extra Python ML stack.

Use in a dedicated spawned process. ABI0.2 has no inference cancellation
callback, so its owner cancels by stopping that exact child and confirming exit.
"""
from __future__ import annotations

import ctypes as c
import json
import math
import os
from pathlib import Path
import re
import wave

P, S, PP = c.c_void_p, c.c_char_p, c.POINTER(c.c_void_p)
# YuE2's 24,576-token model context permits at most 983 seconds before
# prompt/lyrics/score overhead. The engine enforces the remaining token budget.
MAX_AUDIO_SECONDS = 983
MAX_SCORE_BYTES = 96 * 1024
MAX_SEMANTIC_FRAMES = MAX_AUDIO_SECONDS * 25
VARIANTS = {'q8': 'yue2-3b-q8_0.gguf', 'q4': 'yue2-3b-q4_0.gguf', 'bf16': 'yue2-3b-bf16.gguf'}
ADAPTERS = {'ar_adapter': ('instrumental', 'omni.yue2-instrumental', 'ar_lora_inst_v3abc.bf16.safetensors'),
            'nar_adapter': ('real-audio-v9', 'omni.yue2-real-audio', 'nar_lora_joint_v9.bf16.safetensors')}


def validate_load_options(value):
    if not isinstance(value, dict) or set(value) - {'ar_adapter', 'nar_adapter', 'ar_scale', 'nar_scale', 'cache_stages'}:
        raise ValueError('YuE2 load options are invalid')
    output = {'ar_adapter': 'none', 'nar_adapter': 'none', 'ar_scale': 1.0, 'nar_scale': 1.0, 'cache_stages': True, **value}
    if type(output['cache_stages']) is not bool:
        raise ValueError('YuE2 stage caching must be enabled or disabled')
    for name, (choice, _component, _filename) in ADAPTERS.items():
        if output[name] not in {'none', choice}:
            raise ValueError('Choose an available YuE2 adapter')
    for name in ('ar_scale', 'nar_scale'):
        number = output[name]
        if type(number) not in (int, float) or not 0 <= number <= 2:
            raise ValueError('YuE2 adapter strength must be within 0 to 2')
    return output


def adapter_paths(state_root, options):
    from .bounded_json import read_bounded_json
    selected = {}
    for name, (choice, component, filename) in ADAPTERS.items():
        if options[name] != choice:
            continue
        view = Path(state_root) / 'component-pack-views' / 'components' / component
        manifest = read_bounded_json(view / 'pack-manifest.json', max_bytes=524288)
        path = view / 'adapters' / filename
        if (not isinstance(manifest, dict) or manifest.get('entry_id') != component
                or not path.is_file() or path.is_symlink()
                or not path.resolve().is_relative_to(view.resolve())):
            raise ValueError('Install the selected YuE2 adapter pack first')
        selected[name] = path
    return selected


def model_root(state_root, variant):
    if variant not in VARIANTS:
        raise ValueError('Unknown YuE2 model variant')
    component = 'omni.yue2' + ('' if variant == 'q8' else '-' + variant)
    view = Path(state_root) / 'component-pack-views' / 'components' / component
    from .bounded_json import read_bounded_json
    manifest = read_bounded_json(view / 'pack-manifest.json', max_bytes=524288)
    if not isinstance(manifest, dict) or manifest.get('entry_id') != component:
        raise ValueError('Install the managed YuE2 model pack first')
    return view / 'yue2'


class ModelConfig(c.Structure):
    _fields_ = [('family_hint', S), ('config_id', S), ('weight_id', S), ('model_spec_override', S)]


class Backend(c.Structure):
    _fields_ = [('backend', S), ('device', c.c_int), ('threads', c.c_int)]


def validate_request(value):
    """Keep native options closed and validate before any model execution."""
    if not isinstance(value, dict):
        raise ValueError('YuE2 request must be an object')
    defaults = {'prompt': '', 'lyrics': '', 'planning': 'full', 'abc': '', 'seed': 0,
        'max_duration_s': 120, 'steps': 8, 'temperature': 1.0, 'top_p': .95,
        'top_k': 100, 'repetition_penalty': 1.2, 'cfg_scale': 1.0,
        'abc_temperature': .7, 'semantic_prefix': []}
    if set(value) - set(defaults):
        raise ValueError('YuE2 request contains an unsupported setting')
    request = {**defaults, **value}
    for name, limit in (('prompt', 8192), ('lyrics', 24000), ('abc', MAX_SCORE_BYTES)):
        text = request[name]
        if not isinstance(text, str) or '\0' in text or len(text.encode('utf-8')) > limit:
            raise ValueError(f'YuE2 {name} is invalid or too long')
        if re.search(r'<\|[^>]*\|>|</?(?:abc|music)>|<extra_\d+>|<(?:R|S|X|mask|sep)>', text):
            raise ValueError(f'YuE2 {name} contains reserved model control tokens; remove them')
    if not request['prompt'].strip():
        raise ValueError('Describe the music style before generating')
    if request['planning'] not in {'full', 'melody', 'off'}:
        raise ValueError('Choose melody and chords, melody only, or direct generation')
    if request['abc'].strip() and request['planning'] == 'off':
        raise ValueError('A supplied score requires melody or full planning')
    if request['abc'].strip() and not re.search(r'(?m)^K\s*:', request['abc']):
        raise ValueError('The ABC score needs a key header (K:)')
    bounds = {'seed': (0, 2**63-1), 'max_duration_s': (1, MAX_AUDIO_SECONDS),
        'steps': (1, 64), 'top_k': (1, 32768), 'temperature': (0, 5),
        'top_p': (.01, 1), 'repetition_penalty': (.01, 10), 'cfg_scale': (0, 10),
        'abc_temperature': (0, 5)}
    for name, (low, high) in bounds.items():
        number = request[name]
        if (type(number) not in (int, float) or not low <= number <= high or not math.isfinite(number)
                or (name in {'seed', 'steps', 'top_k'} and type(number) is not int)):
            raise ValueError(f'YuE2 {name} must be within {low} to {high}')
    prefix = request['semantic_prefix']
    if (not isinstance(prefix, list) or len(prefix) > MAX_SEMANTIC_FRAMES
            or any(type(token) is not int or not 0 <= token < 32768 for token in prefix)):
        raise ValueError('YuE2 continuation tokens are invalid')
    if prefix and request['planning'] != 'off' and not request['abc'].strip():
        raise ValueError('Score-planned continuation requires the matching saved score')
    if len(prefix) > round(request['max_duration_s'] * 25):
        raise ValueError('Continuation prefix exceeds the maximum length')
    return request


def minimum_generation_tokens(max_tokens, preferred):
    """Leave EOS room even when a user asks for a very short excerpt."""
    return min(preferred, max_tokens // 2)


class NativeApi:
    def __init__(self, path):
        self.library = c.CDLL(str(path), mode=c.RTLD_LOCAL)
        signatures = {
            'abi_version': (c.c_uint32, []), 'last_error': (S, []),
            'registry_create': (c.c_int, [S, PP]), 'registry_free': (None, [P]),
            'model_load': (c.c_int, [P, S, c.POINTER(ModelConfig), P, PP]),
            'model_family': (S, [P]), 'model_free': (None, [P]),
            'model_option_count': (c.c_size_t, [P, c.c_int]),
            'model_option': (c.c_int, [P, c.c_int, c.c_size_t, c.POINTER(S),
                c.POINTER(S), c.POINTER(S), c.POINTER(S), c.POINTER(S), c.POINTER(S), c.POINTER(c.c_int)]),
            'options_create': (P, []), 'options_set': (c.c_int, [P, S, S]), 'options_free': (None, [P]),
            'session_create': (c.c_int, [P, S, S, c.POINTER(Backend), P, PP]),
            'session_free': (None, [P]), 'session_run': (c.c_int, [P, P, PP]),
            'request_create': (P, []), 'request_free': (None, [P]),
            'request_set_text': (c.c_int, [P, S, S]), 'request_set_option': (c.c_int, [P, S, S]),
            'result_free': (None, [P]), 'result_artifact_count': (c.c_size_t, [P]),
            'result_artifact': (c.c_int, [P, c.c_size_t, c.POINTER(c.c_int), c.POINTER(S), PP, c.POINTER(c.c_size_t)]),
            'result_artifact_meta_count': (c.c_size_t, [P, c.c_size_t]),
            'result_artifact_meta': (c.c_int, [P, c.c_size_t, c.c_size_t, c.POINTER(S), c.POINTER(S)]),
            'result_audio': (c.c_int, [P, c.POINTER(c.POINTER(c.c_float)), c.POINTER(c.c_size_t),
                c.POINTER(c.c_int), c.POINTER(c.c_int)]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.library, 'audiocpp_' + name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name, function)
        if self.abi_version() != 512:
            raise RuntimeError('YuE2 requires the qualified audio.cpp ABI0.2')

    def check(self, status):
        if status:
            detail = self.last_error() or b'No native diagnostic'
            raise RuntimeError(f'YuE2 native status {status}: {detail.decode("utf-8", "replace")[:2048]}')

    def option_names(self, model, scope):
        names = {}
        for index in range(self.model_option_count(model, scope)):
            name = S()
            self.check(self.model_option(model, scope, index, c.byref(name), None, None, None, None, None, None))
            text = name.value.decode()
            leaf = text.rsplit('.', 1)[-1].replace('-', '_')
            if leaf in names:
                raise RuntimeError('YuE2 native option names are ambiguous')
            names[leaf] = name.value
        return names


class Yue2Session:
    def __init__(self, root, variant, device, threads=4, load_options=None):
        from .speech_native_runtime import audio_cpp_library
        self.registry, self.model, self.session = P(), P(), P()
        root = Path(root).resolve(strict=True)
        if variant not in VARIANTS or not re.fullmatch(r'cuda:\d{1,2}|cpu', device):
            raise ValueError('YuE2 model variant or device is invalid')
        for name in (VARIANTS[variant], 'yue2-vae-f16.gguf', 'sidecars/yue2-model-config.json',
                     'sidecars/yue2-generation-config.json', 'sidecars/yue2-qwen.tiktoken', 'sidecars/yue2-vae-config.json'):
            path = root / name
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError('Install the selected YuE2 model and its sidecars first')
        from .yue2_budget import Yue2Budget
        self.budget = Yue2Budget(root)
        load_options = validate_load_options({} if load_options is None else load_options)
        selected_adapters = adapter_paths(Path(os.environ['AR_STATE_ROOT']), load_options)
        self.api = api = NativeApi(audio_cpp_library())
        options = None
        try:
            api.check(api.registry_create(None, c.byref(self.registry)))
            config = ModelConfig(b'yue2', None, None, None)
            api.check(api.model_load(self.registry, bytes(root), c.byref(config), None, c.byref(self.model)))
            if api.model_family(self.model) != b'yue2':
                raise RuntimeError('Selected native model is not YuE2')
            self.request_names = api.option_names(self.model, 0)
            names = api.option_names(self.model, 1)
            options = api.options_create()
            if not options:
                raise RuntimeError('YuE2 could not create model options')
            session_settings = {'model_gguf': VARIANTS[variant], 'vae_gguf': 'yue2-vae-f16.gguf',
                'mem_saver': 'false' if load_options['cache_stages'] else 'true',
                'model_weight_context_mb': '1024', 'ar_prefill_graph_arena_mb': '1024',
                'ar_decode_graph_arena_mb': '512', 'nar_graph_arena_mb': '2048',
                'vae_graph_arena_mb': '512', 'vae_weight_context_mb': '512'}
            for name, path in selected_adapters.items():
                branch = name[:2] if name.startswith('ar_') else 'nar'
                session_settings[branch + '_lora'] = str(path)
                session_settings[branch + '_lora_scale'] = str(load_options[branch + '_scale'])
            for name, value in session_settings.items():
                if name not in names:
                    raise RuntimeError(f'Installed YuE2 lacks required session setting {name}')
                api.check(api.options_set(options, names[name], value.encode()))
            backend = Backend(b'cpu' if device == 'cpu' else b'cuda', 0 if device == 'cpu' else int(device[5:]),
                              max(1, min(32, int(threads))))
            api.check(api.session_create(self.model, b'gen', b'offline', c.byref(backend), options, c.byref(self.session)))
        except BaseException:
            self.close()
            raise
        finally:
            if options:
                api.options_free(options)

    def close(self):
        for name in ('session', 'model', 'registry'):
            handle = getattr(self, name, None)
            if handle:
                getattr(self.api, name + '_free')(handle)
                setattr(self, name, P())

    def run(self, value, *, plan_only=False, output_path=None):
        request = validate_request(value)
        if plan_only and (request['abc'].strip() or request['planning'] == 'off'):
            raise ValueError('Plan first requires melody/full planning without a supplied score')
        # Count the actual generated score before choosing the music window.
        # Both stages run in the same contained child and remain cancellable.
        plan = None
        if not plan_only and not request['abc'].strip() and request['planning'] != 'off':
            plan = self._run_native(request, plan_only=True)
            request['abc'] = plan['score']
        output = self._run_native(request, plan_only=plan_only, output_path=output_path)
        if plan:
            # The second native call uses the generated score as conditioning;
            # it does not export that already-supplied score again.
            output.setdefault('score', plan['score'])
        if plan and plan.get('truncated'):
            output['truncated'] = True
            output.setdefault('warnings', []).append('The generated score reached its token limit and may be unfinished')
        return output

    def _run_native(self, request, *, plan_only=False, output_path=None):
        budget = self.budget(request)
        api, native, result = self.api, P(), P()
        try:
            native = api.request_create()
            if not native:
                raise RuntimeError('YuE2 could not create request')
            api.check(api.request_set_text(native, request['lyrics'].encode(), None))
            values = {'style': request['prompt'], 'cot': request['planning'], 'abc': request['abc'],
                'seed': request['seed'], 'num_inference_steps': request['steps'],
                'semantic_max_tokens': budget['semantic_max_tokens'],
                'semantic_min_tokens': minimum_generation_tokens(budget['semantic_max_tokens'], 200),
                'abc_max_tokens': budget['abc_max_tokens'],
                'abc_min_tokens': minimum_generation_tokens(budget['abc_max_tokens'], 32),
                'semantic_temperature': request['temperature'], 'semantic_top_p': request['top_p'],
                'semantic_top_k': request['top_k'], 'semantic_repetition_penalty': request['repetition_penalty'],
                'abc_temperature': request['abc_temperature'], 'guidance_scale': request['cfg_scale'],
                'stop_after': 'abc' if plan_only else 'audio', 'export_semantic': 'true'}
            if request['semantic_prefix']:
                values['semantic_prefix'] = json.dumps(request['semantic_prefix'], separators=(',', ':'))
            for name, value in values.items():
                if name not in self.request_names:
                    raise RuntimeError(f'Installed YuE2 lacks request setting {name}')
                api.check(api.request_set_option(native, self.request_names[name], str(value).encode()))
            api.check(api.session_run(self.session, native, c.byref(result)))
            output = {'model': 'yue2', 'planning': request['planning'], 'truncated': False,
                      'seed': request['seed'], 'duration_budget': budget}
            for index in range(api.result_artifact_count(result)):
                kind, name, payload, size = c.c_int(), S(), P(), c.c_size_t()
                api.check(api.result_artifact(result, index, c.byref(kind), c.byref(name), c.byref(payload), c.byref(size)))
                identity = name.value.decode() if name.value else ''
                if identity not in {'score', 'semantic'}:
                    continue
                if not payload or size.value > (MAX_SCORE_BYTES if identity == 'score' else 256 * 1024):
                    raise RuntimeError('YuE2 score/token result exceeds its limit')
                text = c.string_at(payload, size.value).decode('utf-8')
                if identity == 'score':
                    output['score'] = text
                else:
                    tokens = json.loads(text)
                    if (not isinstance(tokens, list) or len(tokens) > MAX_SEMANTIC_FRAMES
                            or any(type(token) is not int or not 0 <= token < 32768 for token in tokens)):
                        raise RuntimeError('YuE2 returned invalid music tokens')
                    output['semantic_tokens'] = tokens
                    output['truncated'] = len(tokens) >= budget['semantic_max_tokens']
                for meta_index in range(api.result_artifact_meta_count(result, index)):
                    key, meta_value = S(), S()
                    api.check(api.result_artifact_meta(result, index, meta_index, c.byref(key), c.byref(meta_value)))
                    if key.value == b'truncated':
                        output['truncated'] = output['truncated'] or meta_value.value == b'true'
            if plan_only:
                if not output.get('score'):
                    raise RuntimeError('YuE2 returned no composition')
                output['truncated'] = output['truncated'] or len(self.budget.encoder.encode(output['score'])) >= budget['abc_max_tokens']
                return output
            if 'semantic_tokens' not in output:
                raise RuntimeError('YuE2 did not return completion metadata')
            import numpy as np
            samples, frames, rate, channels = c.POINTER(c.c_float)(), c.c_size_t(), c.c_int(), c.c_int()
            api.check(api.result_audio(result, c.byref(samples), c.byref(frames), c.byref(rate), c.byref(channels)))
            if (not samples or rate.value != 48000 or channels.value != 2
                    or not 0 < frames.value <= (MAX_AUDIO_SECONDS + 1) * rate.value):
                raise RuntimeError('YuE2 returned invalid or oversized audio')
            audio = np.ctypeslib.as_array(samples, shape=(frames.value * channels.value,))
            if not np.isfinite(audio).all():
                raise RuntimeError('YuE2 returned non-finite audio samples')
            from .yue2_result_files import open_partial, receipt
            if output_path is None:
                raise ValueError('YuE2 generation needs its owned output handoff')
            output_path = Path(output_path)
            with open_partial(output_path) as stream:
                with wave.open(stream, 'wb') as wav:
                    wav.setnchannels(2)
                    wav.setsampwidth(2)
                    wav.setframerate(48000)
                    # Convert bounded blocks instead of making another full float
                    # and base64 copy of a long song in the parent process.
                    for start in range(0, len(audio), 131072):
                        wav.writeframes((np.clip(audio[start:start + 131072], -1, 1) * 32767).astype('<i2').tobytes())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(output_path.with_suffix('.partial'), output_path)
            from .yue2_result_files import sync_directory
            sync_directory(output_path.parent)
            output.update(audio_file_receipt=receipt(output_path), sample_rate=48000,
                          duration_s=frames.value / rate.value, warnings=(['Maximum length reached; this song may be unfinished']
                            if output['truncated'] else []))
            if budget['duration_adjusted']:
                output['warnings'].append('Lyrics and score reduced the available song length to '
                                          f"{budget['effective_max_duration_s']:.2f} seconds")
            return output
        finally:
            if result:
                api.result_free(result)
            if native:
                api.request_free(native)
