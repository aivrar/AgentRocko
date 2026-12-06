"""Preparation budgets for exact reviewed optional engine installations."""
from collections.abc import Mapping

MAX_NATIVE_SOURCE_BUILD_SECONDS = 10800


def native_preparation_timeout_limit(preparation):
    """Only source compilation may need the longer whole-job budget."""
    if (isinstance(preparation, Mapping) and preparation.get('recipe') == 'strata-release-components'
            and preparation.get('may_compile') is True
            and isinstance(preparation.get('native_build'), Mapping)
            and preparation['native_build'].get('recipe') == 'strata-hybrid-cgroup-native-v1'):
        return 7200
    if (isinstance(preparation, Mapping)
            and preparation.get("recipe") in ("llama-cmake", "tqllm-cmake", "maya-cmake")
            and preparation.get("may_compile") is True
            and preparation.get("asset", ...) is None):
        release = preparation.get("release")
        if (preparation["recipe"] == "llama-cmake" and isinstance(release, Mapping)
                and release.get("component_id") == "inference.beellama"):
            return MAX_NATIVE_SOURCE_BUILD_SECONDS
        return 7200
    return 1800


def native_install_timeout_limit(review, *, prepared_review_sha256=None):
    if isinstance(review, Mapping) and review.get("schema_version") == 3 and prepared_review_sha256 is None:
        upstream = review.get("upstream_review")
        if isinstance(upstream, Mapping):
            return native_preparation_timeout_limit(upstream.get("preparation"))
    return 1800
