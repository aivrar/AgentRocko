"""The managed installation must cover the runtime's voices and offline language data."""
import hashlib
import json
from pathlib import Path

from agent_rocko.component_packs import load_component_pack_locks
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.tts_dependency_locks import plan_tts_dependency_locks
from agent_rocko.tts_static_planning import validate_tts_voice_identifier


ROOT = Path(__file__).resolve().parents[2]


def test_managed_kokoro_pack_covers_voice_languages_and_complete_offline_english_data():
    lock = load_component_pack_locks()['tts.kokoro']
    catalog = load_optional_component_catalog()
    entry = next(row for row in catalog['components'] if row['id'] == 'tts.kokoro')
    assert entry['install_method'] == 'managed_content'
    assert entry['target']['qualification_status'] == 'qualified'
    assert (entry['target']['version'], entry['target']['ref']) == (lock['version'], lock['ref'])
    assert plan_tts_dependency_locks(['kokoro'])['engines'][0]['installable']
    files = {row['relative_path']: row for row in lock['files']}
    voices = {Path(name).stem for name in files if name.startswith('kokoro/voices/')}
    assert len(voices) == 54 and 'af_heart' in voices
    assert {voice[0] for voice in voices} == set('abefhijpz')
    for voice in voices:
        assert validate_tts_voice_identifier('kokoro', voice) == voice
    assert {'kokoro/config.json', 'kokoro/kokoro-v1_0.pth'} <= files.keys()
    assert {'kokoro-en/config.cfg', 'kokoro-en/meta.json', 'kokoro-en/tokenizer',
            'kokoro-en/tok2vec/model', 'kokoro-en/tagger/model', 'kokoro-en/LICENSE'} <= files.keys()
    remote_bytes = 0
    for name, row in files.items():
        uri = row['source_uri']
        if uri.startswith('ar-bundled://product/'):
            source = ROOT / uri.removeprefix('ar-bundled://product/')
            assert source.stat().st_size == row['size_bytes']
            assert hashlib.sha256(source.read_bytes()).hexdigest() == row['sha256']
        else:
            remote_bytes += row['size_bytes']
            assert uri == f"https://huggingface.co/hexgrad/Kokoro-82M/resolve/{lock['ref']}/{name.removeprefix('kokoro/')}"
    assert entry['estimate']['download_bytes'] == remote_bytes
    language = ROOT / 'config/product/component-pack-assets/tts.kokoro-en'
    meta = json.loads((language / 'meta.json').read_bytes())
    for component in meta['pipeline']:
        assert any(name.startswith(f'kokoro-en/{component}/') for name in files), component
    qualification = ROOT / 'docs/qualification/2026-09-21-kokoro-content.json'
    assert hashlib.sha256(qualification.read_bytes()).hexdigest() == lock['qualification_evidence_sha256']
