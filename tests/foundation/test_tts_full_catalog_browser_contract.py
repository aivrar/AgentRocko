"""Exercise the real Python public catalog with the actual browser parser."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.foundation.test_tts_application_services import _context, _registry


def test_complete_public_speech_catalog_is_readable_by_browser(tmp_path):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is required for the cross-language browser contract')
    services, _, _ = _registry(tmp_path, None)
    result = services.invoke('tts.manage', _context(), {'action': 'catalog'})
    assert result.ok
    script = '''
import { TTSClient } from './src/agent_rocko/ui/tts-client.js';
import { speechFieldState, speechFieldCopy } from './src/agent_rocko/ui/creator-field-copy.js';
let data = ''; for await (const chunk of process.stdin) data += chunk;
const value = JSON.parse(data);
const client = new TTSClient({ invoke: async () => value,
    stream: async () => { throw Error('No runtime or stream expected'); } });
const catalog = await client.readCatalog();
if (Object.keys(catalog.precision_options).length !== Object.keys(catalog.upstream.models).length + 1)
    throw Error('All speech models and Whisper need runtime options');
if (catalog.upstream.models.audex.field_overrides.cfg_scale.maximum !== 3)
    throw Error('Audex guidance bounds must survive the public parser');
if (catalog.placement_options.whisper.parts.model.vram_gb !== 1)
    throw Error('Whisper worker metadata must use its base-size estimate');
for (const [model, contract] of Object.entries(catalog.upstream.models)) {
    for (const field of [...contract.required_fields, ...Object.keys(contract.field_overrides || {})]) {
        if (!speechFieldState(field, model, {verify_whisper:false}, contract).visible)
            throw Error('Declared speech input hidden: ' + model + '.' + field);
    }
    if (!Array.isArray(contract.field_overrides?.language?.values)) continue;
    if (!speechFieldState('language', model, {verify_whisper:false}, contract).visible)
        throw Error('Native language hidden without verification: ' + model);
    if (!/Speech language|Text language/.test(speechFieldCopy('language', model, {}, contract).label))
        throw Error('Native language mislabeled: ' + model);
}
if (catalog.upstream.models.tada3b.field_overrides.language.value_labels.zh !== 'Chinese')
    throw Error('Native language names must survive the public contract');
if (!catalog.upstream.models.qwen3tts_base_small.field_overrides.reference_text)
    throw Error('Optional Qwen reference transcript must be available');
'''
    checked = subprocess.run([node, '--input-type=module', '-e', script],
        input=json.dumps(result.result, default=dict), capture_output=True, text=True,
        cwd=Path(__file__).resolve().parents[2], timeout=30, check=False)
    assert checked.returncode == 0, checked.stderr
