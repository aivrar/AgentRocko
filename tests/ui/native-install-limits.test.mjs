import assert from "node:assert/strict";
import test from "node:test";
import {nativeInstallTimeoutLimit, nativeInstallDefaultTimeout} from "../../src/agent_rocko/ui/native-install-limits.js";

test("only the reviewed Strata native rebuild gets a compilation budget", () => {
  const prep = {recipe: "strata-release-components", may_compile: true,
    asset: {sha256: "publisher"}, native_build: {recipe: "strata-hybrid-cgroup-native-v1"}};
  const wrap = preparation => ({schema_version: 3, upstream_review: {preparation}});
  assert.equal(nativeInstallTimeoutLimit(wrap(prep)), 7200);
  assert.equal(nativeInstallDefaultTimeout(wrap(prep)), 7200);
  for (const changed of [{...prep, may_compile: false}, {...prep, native_build: null},
    {...prep, native_build: {recipe: "unknown"}}]) assert.equal(nativeInstallTimeoutLimit(wrap(changed)), 1800);
});

test("only exact source compilation offers a two-hour default and maximum", () => {
  for (const recipe of ["llama-cmake", "tqllm-cmake"]) {
    const prep = {recipe, may_compile: true, asset: null};
    const review = {schema_version: 3, upstream_review: {preparation: prep}};
    assert.equal(nativeInstallTimeoutLimit(review), 7200);
    assert.equal(nativeInstallDefaultTimeout(review), 7200);
    for (const changed of [{...prep, may_compile: 1}, {...prep, asset: {}}, {recipe, may_compile: true}])
      assert.equal(nativeInstallTimeoutLimit({...review, upstream_review: {preparation: changed}}), 1800);
  }
  for (const recipe of ["isolated-python-wheels", "strata-release-components", "magnitude-linux-asset", "beellama-linux-cuda-asset"])
    assert.equal(nativeInstallDefaultTimeout({schema_version: 3, upstream_review: {preparation: {recipe, may_compile: false, asset: null}}}), 1800);
  assert.equal(nativeInstallTimeoutLimit({schema_version: 2}), 895);
  assert.equal(nativeInstallDefaultTimeout(null), 300);
});

test("Bee source has a three-hour budget while its binary download keeps thirty minutes", () => {
  const wrap = preparation => ({schema_version: 3, upstream_review: {preparation}});
  const prep = {recipe: "llama-cmake", may_compile: true, asset: null,
    release: {component_id: "inference.beellama"}};
  assert.equal(nativeInstallTimeoutLimit(wrap(prep)), 10800);
  assert.equal(nativeInstallDefaultTimeout(wrap(prep)), 10800);
  assert.equal(nativeInstallTimeoutLimit(wrap({...prep, recipe: "beellama-linux-cuda-asset", may_compile: false})), 1800);
  assert.equal(nativeInstallTimeoutLimit(wrap({...prep, asset: {}})), 1800);
  assert.equal(nativeInstallTimeoutLimit(wrap({...prep, release: {component_id: "inference.llama-cpp.buun"}})), 7200);
  assert.equal(nativeInstallTimeoutLimit(wrap({...prep, recipe: "tqllm-cmake"})), 7200);
});
