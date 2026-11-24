from pathlib import Path
import sys

import pytest

from agent_rocko.hyperqwen_release_preparation import KVARN, apply_patches, patch_inputs


def source_fixture(root):
    source=root/'hyperqwen'
    (source/'patches').mkdir(parents=True)
    (source/'kvarn/files/vllm/extra').mkdir(parents=True)
    (source/'patches/series').write_text('first.patch\n')
    for index,path in enumerate([source/'patches/first.patch',*[source/'kvarn'/name for name in KVARN]]):
        path.write_text(f'--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-step={index}\n+step={index+1}\n')
    (source/'kvarn/files/vllm/extra/added.py').write_text('from_source=True\n')
    package=root/'python/lib/python3.12/site-packages/vllm'
    package.mkdir(parents=True)
    (package/'example.py').write_text('step=0\n')
    return source,package


@pytest.mark.skipif(sys.platform!='linux', reason='Exercises the actual Linux patch executable')
def test_source_series_and_kvarn_are_applied_in_order_with_exact_context(tmp_path):
    _,package=source_fixture(tmp_path)
    proof=apply_patches(tmp_path,timeout_seconds=15)
    assert (package/'example.py').read_text()=='step=5\n'
    assert (package/'extra/added.py').read_text()=='from_source=True\n'
    assert [row['name'] for row in proof]==['first.patch',*KVARN]
    assert (tmp_path/'hyperqwen-installed-patches.json').is_file()


@pytest.mark.parametrize('defect',['path','duplicate','unlisted'])
def test_source_recipe_refuses_unsafe_or_incomplete_patch_lists_before_mutation(tmp_path,defect):
    source,package=source_fixture(tmp_path)
    if defect=='path':
        (source/'patches/first.patch').write_text('--- a/../../outside.py\n+++ b/../../outside.py\n')
    elif defect=='duplicate':
        (source/'patches/series').write_text('first.patch\nfirst.patch\n')
    else:
        (source/'patches/forgotten.patch').write_text('not in the list')
    with pytest.raises(ValueError):patch_inputs(source)
    assert (package/'example.py').read_text()=='step=0\n'
    assert not (package/'extra').exists()


def test_patch_hook_cannot_be_attached_to_an_unrelated_runtime():
    import json
    from agent_rocko.component_packs import ComponentPackError,validate_component_pack_lock
    root=Path(__file__).resolve().parents[2]
    lock=json.loads((root/'config/product/component-packs/inference.hyperqwen-linux-x86_64.json').read_bytes())
    lock['isolated_runtime']['post_install']='hyperqwen-vllm-patches-v1'
    assert validate_component_pack_lock(lock)['isolated_runtime']['post_install']=='hyperqwen-vllm-patches-v1'
    lock['entry_id']='inference.vllm-isolated'
    with pytest.raises(ComponentPackError,match='only to the HyperQwen'):validate_component_pack_lock(lock)
