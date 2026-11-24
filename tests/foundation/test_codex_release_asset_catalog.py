"""A growing official asset catalog must not weaken exact executable checks."""
import json

import pytest
from agent_rocko.native_cli_upgrade_worker import release_asset


def document(count=318):
    name = 'codex-package-x86_64-unknown-linux-musl.tar.gz'
    asset = {'name': name, 'size': 159424486, 'digest': 'sha256:'+'a'*64,
             'browser_download_url': 'https://github.com/openai/codex/releases/download/rust-v0.163.0/'+name}
    return {'tag_name': 'rust-v0.163.0', 'draft': False, 'prerelease': False,
            'assets': [{'name': 'other-'+str(i)} for i in range(count-1)]+[asset]}


def test_current_size_official_catalog_keeps_unique_digest_bound_linux_selection():
    value = document()
    version, url, size, digest = release_asset('cli.codex', json.dumps(value).encode())
    assert version == '0.163.0' and url == value['assets'][-1]['browser_download_url']
    assert size == 159424486 and digest == 'a'*64


@pytest.mark.parametrize('change', ['duplicate', 'wrong_url', 'no_digest', 'too_large', 'unbounded_catalog'])
def test_large_catalog_does_not_relax_existing_supply_checks(change):
    value = document()
    if change == 'duplicate':
        value['assets'].append(value['assets'][-1].copy())
    elif change == 'wrong_url':
        value['assets'][-1]['browser_download_url'] = 'https://example.invalid/replacement'
    elif change == 'no_digest':
        value['assets'][-1].pop('digest')
    elif change == 'too_large':
        value['assets'][-1]['size'] = 1024**3
    else:
        value = document(1025)
    with pytest.raises(ValueError):
        release_asset('cli.codex', json.dumps(value).encode())
