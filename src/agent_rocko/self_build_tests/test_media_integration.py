"""Cross-language contracts and real gallery callbacks, run by AR qualification."""
import json
from pathlib import Path
import subprocess
import tempfile
import unicodedata
import unittest

from agent_rocko.artifact_budget import budget_status, budget_update
from agent_rocko.artifact_curation import ArtifactCurationBatch, ArtifactCurationCommandItem, ArtifactCurationDesired
from agent_rocko.javascript_runtime import javascript_test_command
from agent_rocko.product_artifacts import ProductArtifactStore


class MediaIntegrationTests(unittest.TestCase):
    def test_gallery_lifecycle_and_backend_contracts(self):
        here = Path(__file__).resolve().parent
        fixtures = {'unicode_version': unicodedata.unidata_version,
            'casefold': [(chr(i), unicodedata.normalize('NFC', chr(i).casefold()))
                         for i in range(0x110000) if chr(i).casefold() != chr(i)],
            'whitespace': [chr(i) for i in range(0x110000) if chr(i).isspace()],
            'previews': [], 'curation_pages': []}
        with tempfile.TemporaryDirectory() as temporary:
            store = ProductArtifactStore(Path(temporary))
            # Qualification runs in a small disposable tmpfs. Keep the
            # production recovery reserve; customize this fixture only.
            budget = budget_status(store)
            budget_update(store, {**budget["policy"], "minimum_free_bytes": 0},
                          expected_policy_sha256=budget["policy_sha256"])
            manifest = store.put_bytes(b'fixture', media_type='text/plain', producer='media-regression')
            state = store.get_curation('fixture', manifest.artifact_id)
            for tags in [('Straße', 'STRASSE'), ('σ', 'ς'), ('Café', 'Cafe\u0301'), ('Warm, cinematic',)]:
                desired = ArtifactCurationDesired(tags=tags)
                batch = ArtifactCurationBatch((ArtifactCurationCommandItem(
                    artifact_id=manifest.artifact_id, expected_revision=state.revision,
                    expected_change_token=state.change_token, desired=desired),))
                fixtures['previews'].append({'input': tags, 'expected': desired.tags,
                    'preview': dict(store.preview_curation_batch('fixture', batch))})
            for index, (stored, query) in enumerate([
                ('Straße, scene', 'STRASSE, SCENE'), ('ς', 'Σ'), ('Café', 'CAFE\u0301'),
            ]):
                artifact = store.put_bytes(f'page-{index}'.encode(), media_type='text/plain',
                    producer='media-regression')
                current = store.get_curation('fixture', artifact.artifact_id)
                batch = ArtifactCurationBatch((ArtifactCurationCommandItem(
                    artifact_id=artifact.artifact_id, expected_revision=current.revision,
                    expected_change_token=current.change_token,
                    desired=ArtifactCurationDesired(tags=(stored,), collections=(stored,))),))
                store.apply_curation_batch('fixture', batch, idempotency_key=f'page-{index}')
                page = store.enumerate_curation_page('fixture', tag=query, collection=query)
                self.assertEqual(len(page.entries), 1)
                fixtures['curation_pages'].append({'query': query, 'page': page.as_dict()})
        script = 'import {runMediaRegressions} from ' + json.dumps((here/'media_integration.mjs').as_uri()) + ';\n'
        script += 'await runMediaRegressions(' + json.dumps((here.parent/'ui').as_uri() + '/') + ',' + json.dumps(fixtures) + ');'
        result = subprocess.run(javascript_test_command() + ['--input-type=module'], input=script,
            text=True, capture_output=True, timeout=25)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-10000:])
