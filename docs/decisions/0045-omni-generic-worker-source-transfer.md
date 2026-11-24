# ADR 0045: Omni generic worker source transfer

## Status

Accepted on 2026-08-29 for source and no-weight control-plane qualification.

## Decision

Agent Rocko carries the tested Omni generic worker source from donor commit
`0d03820f443e74b34fae5b604a1924157ba80505`. The transfer preserves 12 engine
IDs and 50 private routes, including the standalone Omni families, MOSS TTS and
SFX, Audio Lab, ACE-Step, and MiniMax route contracts. Exact donor/adapted file
hashes and the control-plane evidence are recorded in
`config/product/omni-source-transfer.json` and validated by a public schema.

The AR adaptation requires the active direct Python, AR-owned roots, offline
model loading by default, explicit remote-code opt-in, a private token, and a
loopback listener. Donor venv activation, dependency override insertion,
implicit download, public gateway ports, and donor runtime state are excluded.

An actual child-process probe starts the worker idle, authenticates health,
proves unauthenticated rejection, loads no weights, uses no GPU, and confirms
process and listener closure. The portable qualifier repeats that probe inside
the installed CPython 3.14.7 image.

This establishes source and idle control-plane integrity only. Except for the
already verified MiniMax Music 3 path, engine records remain
`source_transferred` until their optional dependencies/content, H2-governed
production supervisor, typed public adapter, model execution, artifact import,
unload, and cleanup are each qualified. Route inventory is not model-quality
evidence.

