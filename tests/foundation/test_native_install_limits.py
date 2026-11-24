from types import MappingProxyType

import pytest

from agent_rocko.native_install_limits import native_install_timeout_limit, native_preparation_timeout_limit


def test_only_explicit_strata_native_rebuild_gets_compilation_budget():
    prep={'recipe':'strata-release-components','may_compile':True,
        'asset':{'sha256':'publisher'},'native_build':{'recipe':'strata-hybrid-cgroup-native-v1'}}
    review={'schema_version':3,'upstream_review':{'preparation':prep}}
    assert native_install_timeout_limit(review)==7200
    assert native_install_timeout_limit(review,prepared_review_sha256='a'*64)==1800
    for changed in ({**prep,'may_compile':False},{**prep,'native_build':None},
                    {**prep,'native_build':{'recipe':'unknown'}}):
        assert native_preparation_timeout_limit(changed)==1800


@pytest.mark.parametrize("recipe", ["llama-cmake", "tqllm-cmake"])
def test_long_budget_requires_an_exact_unprepared_compilation_review(recipe):
    prep = {"recipe": recipe, "may_compile": True, "asset": None}
    review = {"schema_version": 3, "upstream_review": {"preparation": prep}}
    assert native_preparation_timeout_limit(prep) == 7200
    assert native_install_timeout_limit(review) == 7200
    frozen = MappingProxyType({"schema_version": 3, "upstream_review": MappingProxyType({"preparation": MappingProxyType(prep)})})
    assert native_install_timeout_limit(frozen) == 7200
    assert native_install_timeout_limit(review, prepared_review_sha256="a" * 64) == 1800
    for changed in ({**prep, "may_compile": 1}, {**prep, "asset": {}}, {"recipe": recipe, "may_compile": True}):
        assert native_preparation_timeout_limit(changed) == 1800


@pytest.mark.parametrize("recipe", ["llama-linux-cuda-asset", "llama-linux-cpu-asset", "isolated-python-wheels", "strata-release-components", "ninfer-linux-asset", "magnitude-linux-asset", "unknown"])
def test_assets_python_and_unknown_recipes_keep_the_existing_limit(recipe):
    assert native_install_timeout_limit({"schema_version": 3, "upstream_review": {"preparation": {"recipe": recipe, "may_compile": True, "asset": None}}}) == 1800
    assert native_install_timeout_limit({"schema_version": 2}) == 1800


def test_only_bee_source_compilation_gets_three_hours_not_assets_or_prepared_installs():
    prep = {"recipe": "llama-cmake", "may_compile": True, "asset": None,
        "release": {"component_id": "inference.beellama"}}
    review = {"schema_version": 3, "upstream_review": {"preparation": prep}}
    assert native_preparation_timeout_limit(prep) == 10800
    assert native_install_timeout_limit(review) == 10800
    assert native_install_timeout_limit(review, prepared_review_sha256="a" * 64) == 1800
    for changed in ({**prep, "may_compile": False}, {**prep, "asset": {}},
                    {**prep, "recipe": "beellama-linux-cuda-asset"}):
        assert native_preparation_timeout_limit(changed) == 1800
    for changed in ({**prep, "release": None}, {**prep, "release": {}},
                    {**prep, "release": {"component_id": "inference.llama-cpp.buun"}},
                    {**prep, "recipe": "tqllm-cmake"}):
        assert native_preparation_timeout_limit(changed) == 7200
