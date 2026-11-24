# Omni engine source provenance

Created as an Agent Rocko-owned source-forward adaptation on 2026-08-27 after
reviewing the authoritative Linux donor under `/opt/omni_studio/server` in the
`linbox-Omni_Studio` distro.

This is not a copy of the Omni distro or gateway. AR first preserved the
reviewed dedicated MiniMax Music 3 lifecycle. On 2026-08-29 it also transferred
the donor's generic 12-engine worker, ACE-Step loaders, Audio Lab loaders,
MOSS-TTS loaders, configuration, and resource-limit helper from donor commit
`0d03820f443e74b34fae5b604a1924157ba80505`. Exact donor and adapted hashes
are recorded in `config/product/omni-source-transfer.json`.

The generic worker retains 50 bounded private routes and all 12 engine IDs.
AR replaced donor paths, public gateway topology, venv/override activation,
implicit downloads, default remote model code, and unauthenticated access.
It now uses the active direct AR Python, AR state/cache/run roots, loopback-only
listening, a required private token, offline model loading by default, and an
explicit opt-in for remote model code. An actual no-weight child-process probe
proved authenticated idle health and zero-survivor shutdown without touching a
GPU or loading a model.

The donor venvs, dependency override trees, model cache, output, secrets,
installers, Comfy tree, and public 9200/8200 listeners are not payloads. The
broader engine source is transferred but remains honestly `source_transferred`
until each optional dependency/model pack, H2-governed production supervisor,
typed public adapter, model execution, artifact import, and unload/cleanup path
is independently qualified. MiniMax Music 3 remains the only fully verified
weighted Omni engine today. Provenance, qualification gates, and rollback are
recorded in the donor capability transfer ledger, ADR 0011, and ADR 0045.
