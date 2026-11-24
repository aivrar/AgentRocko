# Principal-scoped artifact curation

Agent Rocko keeps output organization separate from immutable artifact truth.
The artifact manifest, content hash, provenance, lineage, bytes, and global
artifact-inventory revision never change when a caller edits curation.

`artifacts.read` and `artifacts.manage` on the existing authenticated port
10190 expose the overlay. The authenticated principal is always derived from
the application-service context; no request accepts or returns a principal ID.
One full desired state contains at most 64 tags, 32 collections, 4,096 note
characters, and one boolean pin. A batch contains at most 64 unique artifact
identities and is limited to 1 MiB of canonical JSON.

## Concurrency and durability

Every artifact/caller state has an exact monotonically increasing revision and
canonical SHA-256 change token. Preview and apply require both expected values.
Apply validates every artifact and transition before writing, then commits the
whole batch in one `BEGIN IMMEDIATE` SQLite transaction. Empty desired state is
an explicit clearing transition; its revision is retained rather than reset.

Artifact-store schema v4 adds the overlay, normalized tag/collection indexes,
caller collection revision, and idempotency records. Exact v1, v2, and v3
stores migrate atomically. Partial, future, corrupt, or legacy stores colliding
with the reserved `curation-pin:` / `curation-owner:` namespaces fail closed.

The most recent 256 commands per caller retain full replay receipts. Older
receipts are replaced with a small canonical tombstone while the domain-
separated command-key hash and exact request hash remain durable. An exact
replay whose receipt expired fails before mutation; reusing the key for a
different request conflicts. Command keys, pin reference IDs, and pin owner IDs
are hashes in separate domains and never embed the caller identity.

## Pins and reads

A pin is a real indefinite `ProductArtifactReference` with honest owner kind
`curation`. It is created or removed in the same transaction as its overlay.
Generic reference mutation reserves the curation owner and identity namespaces,
so only the curation authority can change those references. Opaque pin records
remain visible through the existing artifact-reference read surface without a
stable cross-artifact caller identifier.

Caller-only curation pages support bounded keyset continuation plus exact tag,
collection, and pin filters. Collection counts are likewise bounded and
indexed. Both return the artifact-inventory revision and caller-curation
revision from one SQLite snapshot; clients may bind continuation to both and
receive a conflict if either changed. Reads and writes cooperatively honor
cancellation and deadlines.

The contract is `contracts/product/artifact-curation.schema.json`. Curation
content is deliberately absent from `product.state`, operational logs, and
global projections. No curation operation starts a process, accesses a network,
writes artifact bytes, or introduces another job store, Python, environment,
listener, or port.
