# Agent Rocko source/API/package preflight closure

Date: 2026-08-31  
Scope: final bounded source/API/package preflight before the next independent
portable gate. This was not a wheel, rootfs, WSL, or portable-product build.

## Result

The source API contract and bounded package preflight is complete. Generated
contracts are deterministic and current, the live catalog and OpenAPI expose
the same capability identities, product/config/contract JSON is valid, all
declared console targets are importable, and the portable contract retains the
direct-CPython/no-venv architecture.

Two small installed-package defects were found and repaired:

1. The isolated-wheel qualifier still called
   `agent_rocko.resolve_qualified_native_component_lock` after the package root
   became a deliberately minimal facade. It now calls the canonical retained
   symbol through `agent_rocko.legacy_api`.
2. Installed MCP and ACP source/repository defaults could follow the caller's
   current working directory. Both now use one explicit resolver with this
   precedence:
   - `AR_HARNESS_REPOSITORY_ROOT` remains the harness-specific override;
   - `AR_SOURCE_ROOT` is the general explicit override;
   - `AR_INSTALLED_SOURCE` is the explicit installed-tree override;
   - `/usr/local/share/agent-rocko/source` is the installed-product default;
   - the verified source checkout is the development fallback.

The resolver requires a real canonical directory containing the AR product
manifest and package source markers. It does not silently fall back to an
unrelated caller working directory.

## Generated contract evidence

Canonical command:

```text
python -m agent_rocko.api_contracts --output-root contracts/product
```

The command completed successfully. Both generated files were byte-identical
before and after regeneration:

- `contracts/product/agent-rocko-openapi-v1.json` file SHA-256:
  `5561CD7CDA06AA2C76F5A28FBFFD44226B1F7DFF2DF2E6EBBDD62601B43EB961`
- `contracts/product/agent-rocko-api-manifest-v1.json` file SHA-256:
  `A0932964D97A996EAAD646BAF6C613961691006F8E324D501DD1DCB8A448B17B`

The manifest records the logical canonical OpenAPI document as 140,794 bytes
with SHA-256
`44c5be41adbd68dea8f99a19ca721bb011c453789a9cb9e3e733ba27283a9d7c`.
The generated file hash differs by design because the stored text file has one
terminal LF outside the logical document digest.

Capability identity comparison:

- live application-service catalog: 50 unique capability IDs;
- generated OpenAPI: 50 unique capability IDs across 51 paths;
- catalog IDs missing from OpenAPI: 0;
- OpenAPI IDs absent from the catalog: 0.

## JSON and product validation

- The canonical product validation command accepted
  `config/product/agent-rocko.json`.
- Strict bounded duplicate-key-aware decoding accepted 195 JSON files across
  `config/product/**`, `contracts/product/*`, `packaging/linbox/app.json`, and
  `packaging/linux/distro-build.json`.
- The API tests independently validated the generated manifest, examples,
  schema hashes, OpenAPI determinism, route/example agreement, and contract
  read service.

## Package and Python invariants

The exact declared console entrypoints exist and resolve to callable symbols:

- `agent-rocko` -> `agent_rocko.cli:main`
- `agent-rocko-client` -> `agent_rocko.reference_client:main`
- `agent-rocko-api-contracts` -> `agent_rocko.api_contracts:main`
- `agent-rocko-mcp` -> `agent_rocko.protocol_stdio:mcp_stdio_main`
- `agent-rocko-acp` -> `agent_rocko.protocol_stdio:acp_stdio_main`

Setuptools continues to discover packages under `src`. All required package
and data-file globs have inputs. Exact source counts observed during preflight
were:

- 19 top-level product config JSON files;
- 1 qualified component lock;
- 7 Linux requirement locks;
- 5 foundation contracts, 117 product contracts, and 37 spine contracts;
- 1 HTML, 1 CSS, and 12 JavaScript UI package-data files;
- 1 Audiogen data file and 1 VME core contract file.

`config/product/component-packs/*.json` currently matches zero files. This is
intentional, not packaging drift: AR currently has zero qualified component-
pack locks, and existing source/tests require the pending VME SoundFont and
other donor packs to remain absent and non-installable. The glob is retained
so a future reviewed lock is packaged without changing package topology.

Direct-Python evidence remains aligned:

- product manifest canonical Python: 3.14.7;
- manifest installation mode: `direct`;
- manifest virtual-environment policy: `none_by_default`;
- distro build Python target: 3.14.7;
- distro build installation: `direct-ar-owned-cpython`;
- distro build `venv_default`: false;
- setup and start use `/usr/local/bin/python3.14`;
- start executes `"$AR_PYTHON" -m agent_rocko.cli serve`;
- the static portable-contract gate found no default venv path.

## Verification

Initial focused preflight gate:

```text
python -m pytest -q tests/foundation/test_api_contracts.py \
  tests/packaging/test_portable_contract.py \
  tests/foundation/test_product_registry.py \
  tests/foundation/test_protocol_stdio.py::test_installed_protocol_console_scripts_are_declared
```

Result: 37 passed in 3.17 seconds. This comprised 8 API-contract tests, 18
portable-contract tests, 10 product-registry tests, and 1 installed-protocol
entrypoint test.

Post-repair focused gate:

```text
python -m pytest -q tests/foundation/test_protocol_stdio.py \
  tests/foundation/test_harness_bootstrap.py::test_environment_bootstrap_defaults_to_installed_source_outside_caller_cwd \
  tests/packaging/test_portable_contract.py::test_isolated_wheel_qualifier_uses_the_minimal_package_facade
```

Result: 7 passed in 3.77 seconds. Ruff also passed on every changed source,
qualifier, and regression-test path. These gates overlap and are not a unique
44-test total.

## Changed paths

- `src/agent_rocko/product_source.py`
- `src/agent_rocko/harness_bootstrap.py`
- `src/agent_rocko/protocol_stdio.py`
- `packaging/linux/qualify_wheel_target.py`
- `tests/foundation/test_harness_bootstrap.py`
- `tests/foundation/test_protocol_stdio.py`
- `tests/packaging/test_portable_contract.py`

The generated OpenAPI and manifest were mechanically rewritten by the
canonical generator but remained byte-for-byte unchanged.

## Honest non-actions

- No wheel, sdist, rootfs, WSL distro, or portable package was built.
- No package was installed into an isolated target or the running Python.
- No service, listener, UI, browser, provider, model, GPU, native process, or
  external network operation was started.
- No venv was created and no dependency was installed or updated.
- No broad project test suite, live inference qualification, rootfs qualifier,
  or portable lifecycle qualifier was run.
- No capability, API route, public port, generic skill executor, or effect
  authority was added.

