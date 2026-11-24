# ADR 0012: AR-owned VME project persistence on the shared ingress

- Status: accepted and qualified for the persistence slice
- Date: 2026-08-27

## Context

Video Maker Editor is one of the four capability donors for the fresh Agent
Rocko Linux distro. Its separate Windows packaging/staging tree is explicitly
out of scope. The donor project source contains a mature `vme.project` version
1 model with current and named projects, optimistic concurrency, atomic writes,
backups, recovery, media ownership, timeline normalization, and FFmpeg render
behavior. Copying the donor bridge or its historical listener/runtime would
reintroduce a separate product instead of building one AR distro.

The project persistence envelope has no new Python dependency and is the first
dependency-ready VME seam. Full timeline semantic normalization, media import,
canvas UI, and FFmpeg export are larger gates and must not be implied merely
because the project JSON can now be stored safely.

## Decision

Agent Rocko owns VME project persistence in
`src/agent_rocko/vme_project_store.py` and exposes it through `/api/project/*`
on the one public ingress at `127.0.0.1:10190`.

The slice preserves:

- `vme.project` version 1 and `vme.render-contract/2` identities;
- one current scratch project plus bounded named projects;
- current-project SHA-256 change tokens and named-project revision CAS;
- bounded JSON payloads, atomic replacement, three backups, and recovery;
- managed-root path containment and exact, confirmation-gated deletion;
- restart persistence and responses that do not disclose private Linux paths.

The implementation is AR-owned standard-library Python installed directly into
the canonical CPython 3.14.7 runtime. It opens no VME listener, adds no port,
venv, interpreter, or dependency, and does not use the donor runtime at
execution time. The source and behavior reference is `E:\video-maker-editor`;
`E:\video-maker-editor-windows` is not inspected or transferred.

The public schema deliberately reports
`full_timeline_semantics_qualified: false`. Until separate qualification passes,
the following remain incomplete: field-level clip/track/effect normalization,
media registration and ownership, canvas/editor UI, render preflight, FFmpeg
jobs, cancellation, artifact delivery, and preview/export parity.

## Qualification

`packaging/linux/qualify_vme_project_ingress.py` passed in the AR qualification
distro with direct `/usr/local/bin/python3.14`. It exercised current save,
named revision save, a deliberate HTTP 409 conflict, private-path redaction,
ingress shutdown, restart persistence, guarded deletion, and final port closure
through public port 10190. Evidence is
`docs/qualification/2026-08-27-vme-project-public-ingress-cp314.json`.

## Consequences

The next VME work can build against a durable AR project identity rather than
the donor bridge. The next dependency-ready slice is timeline/render preflight
plus a private AR-managed FFmpeg worker, followed by artifact delivery and the
editor surface. The VME row is split in the transfer ledger so this verified
persistence work cannot be mistaken for a completed editor migration.
