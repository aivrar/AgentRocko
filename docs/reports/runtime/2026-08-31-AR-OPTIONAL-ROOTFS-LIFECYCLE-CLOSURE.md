# Agent Rocko optional immutable-rootfs lifecycle closure

Date: 2026-08-31

## Outcome

The bounded non-UI lifecycle composition for qualified optional Python
components is now implemented in source. It connects one approved component
request to one fixed portable-builder request and receipt, independent
candidate evidence, the existing installed-product replacement authority and
native guardian envelope, and post-startup component-state reconciliation.

This tranche did **not** build or install a real rootfs, run WSL, start a
service, open a port, download a package or model, use a GPU, promote a
generation, or execute a donor helper. A real optional-component generation
still needs the existing operator-controlled build and qualification run before
it can receive the distinct replacement approval.

## Exact lifecycle

1. `RootfsComponentReplacementAuthority` reviews and approval-binds the exact
   catalog fingerprint, component-state revision and token, current active
   build, resolved selection, qualified shared-Python graph, and exact lock
   hashes. A constraints-only request with no optional groups is valid for a
   qualified lean replacement.
2. `RootfsComponentLifecycleAuthority.prepare_builder_handoff` rechecks the
   state, active build, graph plan, and repository lock bytes, then durably
   writes one canonical request. The only returned builder arguments are the
   fixed request path and its exact file SHA-256. There is no command string.
3. `packaging/build-portable.ps1` accepts that fixed request/hash pair, refuses
   direct group overrides and stage-only use, checks the bounded request and
   lock files before heavyweight work, and derives the sorted groups only from
   the request. `setup.sh` may assemble them only in a disposable image build.
4. The installed image keeps the exact build request and graph receipt under
   `/usr/local/share/agent-rocko`. They are intentionally not stored under
   `/var/lib`, because the guardian preserves state across WSL generation
   replacement and old state is not immutable build evidence.
5. The builder receipt hashes the exact six-file portable envelope, rootfs,
   artifact manifest, staged request bytes, and graph-receipt bytes. The
   artifact manifest binds the resolved component projection, graph digest,
   exact locks, and both immutable file identities.
6. `qualify_rootfs_component_candidate.py` independently rehashes the
   candidate and requires the existing fresh-portable and relocated-runtime
   profiles, direct AR CPython 3.14.7, no venv, exact runtime graph
   observation, fixed `pip check`, immutable metadata equality, and owned
   cleanup. It does not install, promote, load a model, use a GPU, or open a
   listener.
7. The lifecycle authority persists the complete validated request, receipt,
   and qualification evidence before arming. It composes an exact
   `InstalledProductReplacementRequest`; the separately expiring replacement
   approval remains mandatory. A prepared guardian plan is re-read and bound
   back to the same qualified candidate before it can be armed.
8. The compiled native guardian remains the only owner of file switching,
   Linux-generation replacement, health evaluation, rollback, restart limits,
   and safe mode. Python reports `promotion_performed: false` throughout.
9. On startup, absence of the immutable lifecycle request preserves legacy and
   original lean behavior without changing component state. If the marker is
   present, the active native and Linux build IDs, durable qualified record,
   immutable request bytes, graph receipt bytes, current locks, direct Python,
   and exact package set must all agree before one atomic component-state CAS.
   Missing or stale evidence fails startup so normal guardian health rollback
   can act.

## Lean replacement and rollback truth

A zero-group request still runs the fixed image-only graph check and `pip
check`, but performs no optional `pip install`. After immutable runtime proof,
the full rootfs-managed projection marks omitted Python components and groups
absent while preserving unrelated native and content-pack state.

The same reconciliation path applies when the guardian returns to a previously
qualified generation. Its build-keyed durable record restores that
generation's exact component projection. State is never inferred merely from
packages visible in preserved `/var/lib` data.

## Verification

- 50 focused tests passed across rootfs lifecycle, reviewed selection,
  optional-component state, installed-product replacement, and portable
  contract coverage.
- The tests include full simulated vLLM activation, exact prepared-plan
  binding, immutable request byte drift refusal with no state mutation,
  qualified lean reversal, and return to a previous qualified build.
- Targeted Ruff checks passed.
- `packaging/build-portable.ps1` passed the PowerShell parser.
- `packaging/linux/setup.sh` passed Git Bash syntax checking.

No real heavyweight or runtime qualification is claimed by these results. The
current portable generation remains unchanged until an explicitly authorized
candidate is built, independently qualified, separately approved, and handled
by the native guardian.

## Primary implementation files

- `src/agent_rocko/rootfs_component_replacement.py`
- `src/agent_rocko/rootfs_component_lifecycle.py`
- `src/agent_rocko/optional_components.py`
- `src/agent_rocko/cli.py`
- `packaging/build-portable.ps1`
- `packaging/linux/setup.sh`
- `packaging/linux/assemble_shared_python_graph.py`
- `packaging/linux/create_rootfs_component_build_receipt.py`
- `packaging/linux/qualify_rootfs_component_candidate.py`
- `tests/foundation/test_rootfs_component_lifecycle.py`
- `tests/foundation/test_rootfs_component_replacement.py`
- `tests/foundation/test_optional_components.py`
- `tests/packaging/test_rootfs_component_selection.py`

