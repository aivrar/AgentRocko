# Agent Rocko bounded product browser-control report

Date: 2026-08-30

## Result

The non-UI browser-control foundation is implemented as one optional AR-owned
application capability on the existing product listener. It uses caller-owned
bounded sessions, one serialized worker and one exact H2 lease/activity per
session, exact navigation policy, generation-scoped semantic references,
deterministic actions, immutable artifact-backed screenshots, content-free
durable logging, and transactional distro shutdown. Playwright/Camoufox
remains lazy and absent from the lean base.

## Code and contract changes

- `src/agent_rocko/browser_control.py`: optional driver boundary, navigation
  policy, session registry/workers, semantic state/actions, artifact capture,
  status, application binding, and shutdown participant.
- `src/agent_rocko/cli.py`: production runtime composition, health truth,
  shutdown participant, and additive application-service binding.
- `config/product/application-services.json`: authenticated
  `browser.control` route and scope.
- `config/product/api-examples-v1.json`: caller-owned session-list example.
- `contracts/product/agent-rocko-openapi-v1.json` and
  `contracts/product/agent-rocko-api-manifest-v1.json`: regenerated from the
  combined catalog and examples.
- `pyproject.toml`: optional shared-Python `browser` dependency group.
- `config/product/optional-components.json`: truthful opt-in browser component
  and shared dependency group, both pending final AR package qualification.
- `src/agent_rocko/global_resource_contracts.py` and
  `contracts/product/global-resource-broker.schema.json`: one honest
  `browser_session` H2 activity kind; the same coordinated shared edit also
  adds the creative foundation's `comfy_workflow` kind without adding another
  broker or lease plane.
- `tests/foundation/test_browser_control.py`: bounded fake-driver and remote
  application-boundary coverage.
- `tests/browser/qualify_browser_control.py`: optional no-network/no-download
  real-Playwright adapter qualification.
- `tests/foundation/test_optional_components.py`,
  `tests/foundation/test_application_services.py`,
  `tests/foundation/test_api_contracts.py`,
  `tests/packaging/test_portable_contract.py`, and `tests/test_cli.py`: catalog,
  package, count, and serve-composition expectations updated.
- `docs/foundation/bounded-product-browser-control.md`: durable architecture,
  safety, bounds, qualification, and deferral record.

## Qualification boundary

The deterministic fake-driver/fake-broker suite validates runtime behavior,
H2 denial, pre-launch admission, cancellation and initialization cleanup,
process-first activity/lease release, and replay-safe shutdown without a
browser download. A separately controlled stock-Playwright check used an
already installed browser plus a temporary real H2 broker, stayed on
`about:blank`, performed no network navigation or download, committed one PNG
artifact, and shut down cleanly.

Final verification results:

- 133 focused browser/H2/catalog/API/CLI/portable-contract tests passed;
- Ruff passed on every affected Python file;
- the controlled local Playwright qualification passed with `clean: true`,
  `downloads_performed: false`, and `network_navigation_performed: false`.

The final portable Linux browser payload and exact shared dependency lock are
still component-qualification work; availability and component metadata say so.

## Remaining donor features

The tranche intentionally does not claim TQ's multi-tab/popup workflow,
uploads/downloads, persistent profiles/cookies, arbitrary selectors or script,
LLM extraction/act helpers, saved snapshot files, pixel grounding,
HAR/tracing/codegen, mobile emulation, route-block tooling, or any UI/Canvas
surface. It also does not yet provide a DNS-pinned browser transport; request
interception revalidates destinations but is not represented as complete
DNS-rebinding protection. These are explicit future adaptations, not missing
stubs hidden behind compatibility shims.

Playwright/Camoufox also provides no stable authoritative child PID at this
adapter boundary. The implementation deliberately relies on browser close plus
whole-distro Linux containment instead of guessing process identity; H2 tracks
the exact session activity and conservative multi-process reservation.
