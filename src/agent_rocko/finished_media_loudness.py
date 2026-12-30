"""Bounded native loudness calibration of already compiled, trusted arguments.

No filter text or calibration values are accepted by the product API. Two null
passes calibrate one encode; encoded output is measured independently afterward.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re

_FILTER = re.compile(r"loudnorm=[^,;\[\]]+")
_LIMIT = 1024 * 1024


def read_normalization_statistics(path: str | Path) -> dict[str, float] | None:
    with Path(path).open('rb') as stream:
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError('Loudness calibration exceeded its bounded report size')
    matches = re.findall(r'\{\s*"input_i".*?\}', raw.decode('utf-8', errors='replace'), re.S)
    if len(matches) != 1:
        raise ValueError('Loudness calibration did not return exactly one report')
    report = json.loads(matches[0])
    # Native loudness readings can be positive after a gain transform even
    # though loudnorm's measured_I and measured_thresh options stop at zero.
    ranges = {'input_i': (-99, 99), 'input_tp': (-99, 99), 'input_lra': (0, 99),
              'input_thresh': (-99, 99)}
    result = {}
    for field, (low, high) in ranges.items():
        value = report.get(field)
        if not isinstance(value, str):
            raise ValueError('Loudness calibration returned an invalid ' + field)
        number = float(value)
        if field in {'input_i', 'input_tp'} and number == -math.inf:
            # Silence/too-short audio has no measurable integrated target. It is
            # still encoded, and its final measurement explicitly says unknown.
            result[field] = number
        elif not math.isfinite(number) or not low <= number <= high:
            raise ValueError('Loudness calibration returned an out-of-range ' + field)
        else:
            result[field] = number
    if any(not math.isfinite(result[field]) for field in ('input_i', 'input_tp')):
        return None
    offset = report.get('target_offset')
    if not isinstance(offset, str) or not math.isfinite(float(offset)) or not -99 <= float(offset) <= 99:
        raise ValueError('Loudness calibration returned an invalid target_offset')
    if result['input_i'] > 0 or result['input_thresh'] > 0:
        # These readings require dynamic normalization. The runtime still
        # measures the encoded output against the requested targets.
        return None
    result['target_offset'] = float(offset)
    return result


def normalization_arguments(arguments, statistics=None, *, offset=0.0, null_output=False, encoder_headroom_db=0.0, audio_stream_index=None):
    """Adapt only the one numeric loudnorm node emitted by AR's own compiler."""
    args = list(arguments)
    filter_indexes = [args.index(flag) + 1 for flag in ('-af', '-filter_complex') if flag in args]
    indexes = [index for index in filter_indexes if _FILTER.search(args[index])]
    if len(indexes) != 1 or len(_FILTER.findall(args[indexes[0]])) != 1:
        raise ValueError('Calibration requires exactly one compiled loudness filter')
    suffix = ':print_format=json'
    if statistics is not None:
        # Only parsed, finite native measurements can become filter values.
        checked = {}
        for field, low, high in [('input_i', -99, 0), ('input_tp', -99, 99),
                                 ('input_lra', 0, 99), ('input_thresh', -99, 0)]:
            number = statistics.get(field)
            if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number) or not low <= number <= high:
                raise ValueError('Invalid native loudness measurement: ' + field)
            checked[field] = number
        if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset) or not -99 <= offset <= 99:
            raise ValueError('Invalid native loudness offset')
        suffix = (':measured_I={input_i:.6f}:measured_TP={input_tp:.6f}:'
                  'measured_LRA={input_lra:.6f}:measured_thresh={input_thresh:.6f}'
                  ':offset=' + f'{offset:.6f}' + ':linear=true' + suffix).format(**checked)
    index = indexes[0]
    if isinstance(encoder_headroom_db, bool) or not isinstance(encoder_headroom_db, (int, float)) or not math.isfinite(encoder_headroom_db) or not 0 <= encoder_headroom_db <= 1:
        raise ValueError('Invalid native encoder headroom')
    if encoder_headroom_db:
        # Lossy encoding can increase the decoded true peak. This finite guard
        # only lowers the filter ceiling; final decoded measurement still rules.
        args[index] = re.sub(r'TP=(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)',
            lambda match: f'TP={max(-9, float(match[1]) - encoder_headroom_db):.6f}', args[index], count=1)
    args[index] = _FILTER.sub(lambda match: match.group() + suffix, args[index])
    args[args.index('-loglevel') + 1] = 'info'
    args.insert(1, '-nostats')
    threads = args[len(args) - 1 - args[::-1].index('-threads') + 1]
    if '-filter_threads' not in args:
        args[1:1] = ['-filter_threads', threads]
    if not null_output:
        return tuple(args)
    # Keep the exact inputs, trims and audio graph. A null pass neither encodes
    # pictures nor creates an intermediate media file.
    result = []
    skip = {'-vf', '-c:v', '-c:a', '-pix_fmt', '-movflags', '-max_muxing_queue_size'}
    index = 0
    while index < len(args) - 1:
        flag = args[index]
        if flag in skip or (flag == '-map' and ':v' in args[index + 1]):
            index += 2
            continue
        result.append(flag)
        index += 1
    if audio_stream_index is not None:
        if type(audio_stream_index) is not int or not 0 <= audio_stream_index < 256:
            raise ValueError('Invalid native audio stream index')
        mappings = [i + 1 for i, flag in enumerate(result[:-1]) if flag == '-map' and result[i + 1] == '0:a?']
        if len(mappings) != 1:
            raise ValueError('Per-track calibration requires the compiled all-audio mapping')
        # Each native log belongs to one exact selected stream, so parallel
        # filter log order can never swap measurements between tracks.
        result[mappings[0]] = f'0:a:{audio_stream_index}'
    result.extend(('-vn', '-sn', '-dn', '-f', 'null', '-'))
    return tuple(result)


def multitrack_normalization_arguments(arguments, profiles, *, encoder_headroom_db=0.0):
    if not 2 <= len(profiles) <= 256 or '-af' not in arguments:
        raise ValueError('Per-track normalization requires a bounded compiled audio filter')
    args = list(normalization_arguments(arguments, encoder_headroom_db=encoder_headroom_db))
    filters = []
    for index, profile in enumerate(profiles):
        calibrated = normalization_arguments(arguments, profile['statistics'], offset=profile['offset'],
            encoder_headroom_db=encoder_headroom_db)
        filters.extend((f'-filter:a:{index}', calibrated[calibrated.index('-af') + 1]))
    position = args.index('-af')
    args[position:position + 2] = filters
    return tuple(args)


def normalization_validation(audio, measurement, passes):
    integrated = measurement['integrated_lufs']
    peak = measurement['true_peak_dbtp']
    loudness_ok = integrated is not None and abs(integrated - audio['target_lufs']) <= 1
    peak_ok = peak is not None and peak <= audio['true_peak_db']
    return dict(requested_target_lufs=audio['target_lufs'], requested_true_peak_db=audio['true_peak_db'],
                integrated_tolerance_lu=1, integrated_target_met=loudness_ok, true_peak_target_met=peak_ok,
                all_targets_met=loudness_ok and peak_ok, calibration_passes=passes,
                encoded_output_measurement=dict(measurement), perceptual_review='not_run')
