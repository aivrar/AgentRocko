# Agent Rocko harness routing and native-CLI report

Date: 2026-08-27

Status: source implementation and deterministic qualification complete; live
Codex passed; live Grok authentication-blocked; portable promotion pending

## Outcome

AR now owns one provider-neutral system, role, skill, authority, and model-route
policy for its canonical model harness. Ordinary chat, the read-only repository
worker, and the independent reviewer resolve their route before provider
dispatch and durably bind the exact policy, role, authority ceiling, selected
skill versions, prompt hash, provider/model route, and context receipt.

This closes the immediate routing gap identified after ADR 0016. It does not
claim complete TQ parity, a full tool router, global resource scheduling, or a
self-modifying repository transaction.

## Implemented source

- `src/agent_rocko/harness_routing.py` defines the immutable bounded routing
  policy, phase routes, roles, skills, progressive disclosure, validation,
  prompt construction, hashes, and route receipts.
- `src/agent_rocko/model_harness_runtime.py` binds the exact policy to each
  session and routing receipt to each chat, worker, and reviewer dispatch.
- `contracts/product/harness-routing-policy.schema.json` and
  `contracts/product/harness-routing-receipt.schema.json` publish strict JSON
  contracts.
- `src/agent_rocko/native_cli_provider.py` supplies bounded standard-library
  Codex and Grok CLI adapters with strict JSON parsing, cooperative
  cancellation, exact process-tree termination, minimized child environments,
  and secret-safe failure receipts.
- `src/agent_rocko/harness_bootstrap.py` selects `openai_compatible`,
  `codex_cli`, or `grok_cli` independently for workers and reviewers. CLI state
  remains under the common AR state root and no extra public listener is used.
- `packaging/linux/qualify_native_cli_harness.py` provides a reproducible live
  route probe and records readiness, canonical stream integrity, attribution,
  timing, usage, sizes, hashes, and debug roots.

## Enforced behavior

- The core system policy is stable while role instructions and authority
  ceilings are phase-specific.
- Initial context contains only bounded metadata for qualified skills; full
  instructions load only for explicitly selected skills.
- Missing, disabled, unqualified, incompatible, or authority-expanding skills
  fail before provider dispatch. Unknown phases do not fall back silently.
- The reviewer cannot inherit repository-worker instructions, skills, or
  authority.
- Restart refuses a changed routing policy, while completed replay retains the
  original route attribution.
- Concurrent chat and durable operations preserve their different roles and
  selected skills.
- Native CLIs are optional transports, not canonical transcript authorities,
  mandatory dependencies, additional Pythons, venvs, SDKs, inference engines,
  models, or ports.

## Verification

The expanded focused harness command reports:

```text
145 passed, 2 skipped in 24.04s
```

The complete repository suite reports:

```text
1192 passed, 5 skipped in 96.01s
```

Broad Ruff over `src`, `tests`, `agent_rocko`, and the live qualification
script is clean. These gates ran on Windows development CPython 3.13.11 with
pytest 9.1.1. They are not a portable-CPython or local-model benchmark.

Deterministic coverage includes strict policy construction, progressive skill
loading, rejected escalation and invalid skills, exact routing receipts,
policy mismatch on reconstruction, concurrent role isolation, worker/reviewer
separation, cancellation/steering/restart paths, CLI parsing and cleanup, child-
environment minimization, and a full Codex-worker/Grok-reviewer operation using
test executables without network or credentials.

## Live CLI evidence

Codex CLI 0.150.1 was already installed and authenticated. Two live route probes
returned exactly `AR_CLI_ROUTE_OK`; the second ran after child-environment
minimization and passed all routing, stream, and event hash-chain checks:

- wall latency: 6.6903 seconds;
- assistant-message observation: 5.3964 seconds;
- AR outer request: 1,900 bytes;
- native stdout: 358 bytes;
- native reported usage: 13,405 input and 9 output tokens.

The native token count includes Codex's own harness and is labeled cumulative
native-turn usage; it is not AR's outer prompt size or an observed peak context.
Codex did not expose its selected model, so the evidence records the honest
unverified label `configured-default`.

Grok CLI 1.0.5 was already installed and advertises grok-4.6 as its default,
but its readiness command reports that it is not authenticated. AR recorded a
bounded failed-attempt receipt and marks live Grok inference `blocked`, not
passed. No login or credential mutation was attempted.

Evidence:

- `docs/qualification/2026-08-27-codex-cli-routing.json`
- `docs/qualification/2026-08-27-codex-cli-routing-sanitized-environment.json`
- `docs/qualification/2026-08-27-grok-cli-routing.json`
- canonical state and detailed logs under
  `build/qualification/native-cli/`

No local model was loaded and no GPU inference or benchmark ran.

## Distribution boundary and next move

This is verified current source, not a new portable release. The promoted
`linux/rootfs.tar.gz` predates ADR 0016 and ADR 0017. It must be rebuilt and
relocated-qualified before the installed distro can claim this harness routing
or native-CLI support. No UI was changed.

The next harness dependency is H2 scheduling/resource admission: atomic,
observable CPU/RAM/process/I/O admission and leases with interactive reserve,
exact operation/process attribution, cancellation cleanup, and restart-safe
release. GPU identity and reservation stay dynamic and evidence-driven; the
currently occupied GPUs do not need to be exercised for that deterministic
slice. Credential-backed Grok chat and a real Codex-worker/Grok-reviewer run
remain deferred until the user deliberately authenticates Grok.

The governing decision is
`docs/decisions/0017-canonical-system-role-skill-and-native-cli-routing.md`.
