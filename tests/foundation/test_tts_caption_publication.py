"""A regenerated caption pair must replace job pointers without reviving old audio."""
import importlib.util
from pathlib import Path

import pytest


@pytest.mark.parametrize('change', ['none', 'audio', 'running', 'text'])
def test_caption_pointer_commit_binds_to_unchanged_completed_audio(tmp_path, monkeypatch, change):
    server = Path('engines/tts_server/server').resolve()
    monkeypatch.syspath_prepend(str(server))
    spec = importlib.util.spec_from_file_location('caption_job_fixture', server / 'job_manager.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manager = module.JobManager(tmp_path)
    job = manager.create_job('kokoro', 'spoken text', ['spoken text'], {}, stem='clip')
    identity = job['job_id']
    directory = Path(job['job_dir'])
    audio = directory / 'clip_final.wav'
    audio.write_bytes(b'audio fixture')
    old = {'srt_path': str(directory / 'clip.srt'), 'timing_path': str(directory / 'clip_timing.json')}
    assert manager.complete_job(identity, audio.name, 2.0, old)
    expected = manager.get_job(identity)
    info = audio.stat()
    audio_identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    fresh = {'srt_path': str(directory / 'new.srt'), 'timing_path': str(directory / 'new_timing.json'),
             'alignment': {'mode': 'source_guided', 'similarity': 1.0}}
    if change == 'audio':
        audio.write_bytes(b'changed audio fixture')
    elif change in {'running', 'text'}:
        current = manager.get_job(identity)
        current['status' if change == 'running' else 'input_text'] = 'running' if change == 'running' else 'new text'
        manager._write_job(directory / 'job.json', current)
    assert manager.record_caption_result(identity, expected, audio_identity, fresh) is (change == 'none')
    current = manager.get_job(identity)
    assert current['srt'] == (fresh if change == 'none' else old)
    assert current['srt_timing_path'] == (fresh if change == 'none' else old)['timing_path']
    if change == 'running':
        assert current['status'] == 'running'
