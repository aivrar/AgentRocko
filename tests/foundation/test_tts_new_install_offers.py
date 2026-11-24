"""Exercised speech candidates must be installable without bypassing the planner."""
import json
from pathlib import Path

from agent_rocko.optional_components import load_optional_component_catalog


def test_new_candidate_offers_are_enabled_and_unchecked_vits_is_still_pending():
    catalog = load_optional_component_catalog()
    rows = {row['id']: row for row in catalog['components']}
    receipt = json.loads(Path('docs/qualification/2026-10-27-tts-candidate-install-eligibility.json').read_bytes())
    assert len(receipt['entries']) == 19
    for entry in receipt['entries']:
        row = rows[entry['component_id']]
        assert row['target']['qualification_status'] == 'qualified'
        assert Path(row['target']['source']).is_file()
        assert entry['installed_native_ui_qualification'] == 'still_required'
    assert rows['tts.vits']['target']['qualification_status'] == 'pending_ar_qualification'
