"""Ordered immutable audio segments compiled to one bounded CPU FFmpeg graph."""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from types import MappingProxyType


def _number(value, name, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f'{name} must be finite within {minimum}..{maximum}')
    return float(value)


def _text(value, name, maximum):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f'{name} must be control-free text within {maximum} characters')
    return value


def normalize_composition(value, primary):
    if not isinstance(value, Mapping) or set(value) - {'segments', 'crossfade_seconds', 'title'}:
        raise ValueError('composition must contain segments, crossfade_seconds and optional title')
    segments = value.get('segments')
    if not isinstance(segments, (list, tuple)) or not 2 <= len(segments) <= 64:
        raise ValueError('composition requires 2..64 ordered segments')
    fade = _number(value.get('crossfade_seconds', 4), 'crossfade_seconds', 0, 30)
    normalized = []
    for raw in segments:
        if not isinstance(raw, Mapping) or set(raw) - {'artifact_id', 'start_seconds', 'end_seconds', 'gain_db', 'label'}:
            raise ValueError('composition segment contains unsupported fields')
        identity = raw.get('artifact_id')
        if not isinstance(identity, str) or not re.fullmatch(r'sha256:[a-f0-9]{64}', identity):
            raise ValueError('composition segment must use an artifact identity')
        start = _number(raw.get('start_seconds', 0), 'start_seconds', 0, 604800)
        end = None if raw.get('end_seconds') is None else _number(raw['end_seconds'], 'end_seconds', 0, 604800)
        if end is not None and end - start <= fade:
            raise ValueError('each segment must be longer than its crossfade')
        normalized.append(MappingProxyType({'artifact_id': identity, 'start_seconds': start, 'end_seconds': end,
            'gain_db': _number(raw.get('gain_db', 0), 'gain_db', -48, 24),
            'label': _text(raw.get('label', ''), 'label', 200)}))
    if normalized[0]['artifact_id'] != primary:
        raise ValueError('first composition segment must match input_artifact_id')
    return MappingProxyType({'segments': tuple(normalized), 'crossfade_seconds': fade,
        'title': _text(value.get('title', 'Audio composition'), 'title', 120)})


def composition_duration(composition, sources):
    total = 0.0
    for segment in composition['segments']:
        source = sources[segment['artifact_id']]
        streams = source.get('probe', {}).get('streams', ())
        audio_duration = next(
            (stream['duration_seconds'] for stream in streams if stream['codec_type'] == 'audio'), None
        )
        duration = _number(
            source['duration_seconds'] if audio_duration is None else audio_duration,
            'probed duration', 0.000001, 604800,
        )
        end = segment['end_seconds'] if segment['end_seconds'] is not None else duration
        if (segment['start_seconds'] >= duration or end > duration + 0.01
                or min(end, duration) - segment['start_seconds'] <= composition['crossfade_seconds']):
            raise ValueError('composition trim exceeds the source or is too short for the crossfade')
        total += min(end, duration) - segment['start_seconds']
    total -= composition['crossfade_seconds'] * (len(composition['segments']) - 1)
    if total > 604800:
        raise ValueError('composition output exceeds seven days')
    return total


def compile_audio_composition(plan, executable, output_path, sources):
    if not isinstance(sources, Mapping) or set(sources) != set(plan.parent_artifact_ids):
        raise ValueError('composition requires exact verified input sources')
    composition_duration(plan.composition, sources)
    threads = str(plan.execution['threads'])
    args = [executable, '-hide_banner', '-nostdin', '-y', '-loglevel', 'error', '-filter_complex_threads', threads]
    rate = plan.output['sample_rate_hz'] or 48000
    channels = plan.output['channels'] or 2
    filters = []
    for index, segment in enumerate(plan.composition['segments']):
        source = sources[segment['artifact_id']]
        path = source.get('path')
        if not isinstance(path, str) or not path or '\x00' in path:
            raise ValueError('composition source path is invalid')
        # Codec thread count is per input in FFmpeg, so set it before each -i.
        args.extend(('-threads', '1', '-i', path))
        trim = f"atrim=start={segment['start_seconds']:.6f}"
        if segment['end_seconds'] is not None:
            trim += f":end={segment['end_seconds']:.6f}"
        filters.append(f"[{index}:a:0]asetpts=PTS-STARTPTS,{trim},asetpts=PTS-STARTPTS,aresample={rate},"
            f"aformat=sample_fmts=fltp:channel_layouts={'mono' if channels == 1 else 'stereo'},volume={segment['gain_db']:.6f}dB[seg{index}]")
    current = 'seg0'
    fade = plan.composition['crossfade_seconds']
    for index in range(1, len(plan.composition['segments'])):
        output = f'mix{index}'
        operation = f'acrossfade=d={fade:.6f}:c1=tri:c2=tri' if fade else 'concat=n=2:v=0:a=1'
        filters.append(f'[{current}][seg{index}]{operation}[{output}]')
        current = output
    if 'target_lufs' in plan.audio:
        filters.append(f"[{current}]loudnorm=I={plan.audio['target_lufs']:.3f}:LRA={plan.audio['loudness_range_lu']:.3f}:TP={plan.audio['true_peak_db']:.3f}[master]")
        current = 'master'
    args.extend(('-filter_complex', ';'.join(filters), '-map', f'[{current}]', '-vn', '-c:a', plan.output['audio_codec'],
        '-ar', str(rate), '-ac', str(channels), '-threads', threads, '-map_metadata', '-1'))
    if plan.output['container'] in {'mp4', 'mov', 'm4a'}:
        args.extend(('-movflags', '+faststart'))
    args.append(output_path)
    return tuple(args)
