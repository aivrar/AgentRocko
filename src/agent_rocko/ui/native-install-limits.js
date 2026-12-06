// Keep source compilation separate from asset downloads and prepared installs.
export function nativeInstallTimeoutLimit(review) {
  const preparation = review?.schema_version === 3 ? review.upstream_review?.preparation : null;
  if (preparation?.recipe === "strata-release-components" && preparation.may_compile === true &&
      preparation.native_build?.recipe === "strata-hybrid-cgroup-native-v1") return 7200;
  if (["llama-cmake", "tqllm-cmake", "maya-cmake"].includes(preparation?.recipe) &&
      preparation.may_compile === true && preparation.asset === null) {
    return preparation.recipe === "llama-cmake" && preparation.release?.component_id === "inference.beellama" ? 10800 : 7200;
  }
  return ["isolated-python-wheels", "strata-release-components", "magnitude-linux-asset", "beellama-linux-cuda-asset", "tqllm-cmake", "maya-cmake", "llama-cmake"]
    .includes(preparation?.recipe) ? 1800 : 895;
}

export function nativeInstallDefaultTimeout(review) {
  const maximum = nativeInstallTimeoutLimit(review);
  return maximum === 895 ? (review?.upstream_review?.preparation?.recipe === "ninfer-linux-asset" ? 895 : 300) : maximum;
}
