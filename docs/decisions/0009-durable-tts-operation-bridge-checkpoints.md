# Decision 0009: bounded durable TTS operation-bridge checkpoints

## Decision

The durable TTS operation bridge stores exactly one schema-versioned command or
result projection in a caller-selected regular file.  The checkpoint envelope
is compact, deterministic JSON with the fields `schema_version`, `record_kind`,
and `projection`; fields are sorted for stable bytes.  Binary values are
represented with a tagged base64 value so artifact bytes survive restart
exactly.

A positive caller-supplied `max_bytes` is enforced before writing and while
reading.  Reads request only `max_bytes + 1`, which distinguishes an oversized
file without allocating according to its advertised contents.  Objects and
collections also have fixed defensive size and nesting-depth bounds.  JSON duplicate keys, unknown
or missing fields, unsupported versions/kinds, invalid UTF-8, and type-invalid
projections are rejected.
Nested dataclass fields must decode from JSON objects; scalar values cannot
stand in for request or authority projections.  Primitive values, unions,
and mappings enforce their declared shapes.  Unconstrained `Any` payloads are
walked within the same collection bounds so nested tagged binary values are
restored rather than exposed as encoding markers.

Writes use a same-directory temporary file, flush and fsync it, then atomically
replace the checkpoint.  After replacement the store also fsyncs the parent
directory when the platform and filesystem support opening and syncing a
directory; unsupported directory-sync operations are explicitly tolerated.
Temporary files are removed on every failure and a failed replacement leaves
the previous checkpoint intact where the filesystem provides normal
atomic-replace semantics.

## Restart boundary

Loading is deliberately decode-only.  It constructs a
`TtsOperationBridgeCommand` or `TtsOperationBridgeResult`; it does not call the
bridge, restart dispatcher, submission, status, artifact, polling, routing, or
service-launch transports.  A caller must make any subsequent authority and
lifecycle decision explicitly.

## Rejected alternatives

This store does not replay work, retry I/O, poll remote jobs, or add transport
behavior.  It also does not accept arbitrary dictionaries: only the two bridge
projection dataclasses are writable and their exact declared fields are read
back.

## Operational contract

Use `TtsOperationBridgeCheckpointStore(path, max_bytes)` and `save`/`load` (or
the module-level aliases).  Missing files load as `None`; malformed or unsafe
files raise `TtsOperationBridgeCheckpointError`.
