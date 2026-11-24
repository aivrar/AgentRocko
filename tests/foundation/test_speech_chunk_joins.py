"""Optional crossfades retain samples, bounded overlap and mixed-rate support."""
import importlib.util

import pytest

np = pytest.importorskip('numpy')
sf = pytest.importorskip('soundfile')
spec = importlib.util.spec_from_file_location('speech_join_assembler', 'engines/tts_server/server/audio_assembler.py')
assembler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assembler)


def test_crossfade_keeps_pauses_and_uses_only_the_shorter_quiet_edge(tmp_path):
    inputs = []
    for index, count in enumerate([1000, 100, 1000]):
        path = tmp_path / f'{index}.wav'
        data = np.full(count, .25, dtype=np.float32)
        data[:50] = data[-50:] = 0
        sf.write(path, data, 1000)
        inputs.append(path)
    output = tmp_path / 'joined.wav'
    assembler.assemble_chunks(inputs, output, 1000, inter_pause=.5,
                              front_pad=.1, end_pad=.2, crossfade_sec=.2)
    audio, rate = sf.read(output)
    assert rate == 1000
    assert len(audio) == 100 + 2100 - 50 - 50 + 200 + 2 * 500
    assert np.isfinite(audio).all() and np.max(np.abs(audio)) <= .251
    assert np.count_nonzero(audio[:100]) == np.count_nonzero(audio[-200:]) == 0


def test_crossfade_never_overlaps_a_spoken_edge(tmp_path):
    source = tmp_path / 'spoken.wav'
    sf.write(source, np.full(1000, .25, dtype=np.float32), 1000)
    output = tmp_path / 'joined.wav'
    assembler.assemble_chunks([source, source], output, 1000, inter_pause=.1,
                              front_pad=0, end_pad=0, crossfade_sec=.25)
    # Standard click-protection fades are quiet for less than one sample here;
    # the blend must not consume the voiced content beside those fades.
    assert sf.info(output).frames >= 2098


def test_single_sample_chunks_cannot_create_negative_overlap(tmp_path):
    source = tmp_path / 'one.wav'
    sf.write(source, np.array([.25], dtype=np.float32), 1000)
    output = tmp_path / 'joined.wav'
    assembler.assemble_chunks([source, source], output, 1000, inter_pause=0,
                              front_pad=0, end_pad=0, crossfade_sec=.25)
    assert sf.info(output).frames == 2


def test_default_silence_joins_stay_unchanged_and_bad_crossfade_rejects(tmp_path):
    source = tmp_path / 'chunk.wav'
    sf.write(source, np.full(500, .1, dtype=np.float32), 1000)
    output = tmp_path / 'joined.wav'
    assembler.assemble_chunks([source, source], output, 1000, .25, 0, 0)
    assert sf.info(output).frames == 1250
    for invalid in [-1, .251, float('inf'), float('nan')]:
        with pytest.raises(ValueError, match='Crossfade'):
            assembler.assemble_chunks([source], output, 1000, crossfade_sec=invalid)


def test_crossfade_resamples_a_different_chunk_rate(tmp_path):
    pytest.importorskip('librosa')
    paths = []
    for rate in [8000, 16000]:
        path = tmp_path / f'{rate}.wav'
        sf.write(path, np.zeros(rate, dtype=np.float32), rate)
        paths.append(path)
    output = tmp_path / 'joined.wav'
    assembler.assemble_chunks(paths, output, 8000, front_pad=0, end_pad=0, crossfade_sec=.1)
    assert sf.info(output).frames == 15200 + 2000  # Retain the default .25 s pause.
