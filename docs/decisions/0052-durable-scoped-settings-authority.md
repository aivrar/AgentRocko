# ADR 0052: Durable scoped Settings authority

Date: 2026-08-29

Status: accepted and source-implemented; first-party browser cutover remains pending

## Context

The early Agent Rocko shell kept Welcome visibility, theme, density, and motion
in browser-local storage. That was suitable only for a shell prototype. The
unified product needs one durable, frontend-neutral Settings owner for the UI,
CLI, API, automation, and self-building system. It must not become a credential
vault, duplicate policy authorities, or silently accept donor-specific state.

Settings also has to remain safe for a portable Linux distro: one product
Python, one state root, no extra daemon or port, finite storage, deterministic
conflict behavior, and no raw secret material.

## Decision

1. `SettingsAuthority` is the only generic durable Settings owner. It stores
   one revisioned document per explicit scope in
   `<state-root>/settings/settings.sqlite3` and is composed into the existing
   application-service registry on port 10190.
2. The canonical capabilities are `settings.read` and `settings.manage`.
   Reads support effective values, ordered scope precedence, keyset paging,
   area/search filters, provenance, definition drift, and bounded event
   catch-up. Mutations use exact expected revisions and idempotency keys.
3. Scope precedence is fixed as `app`, `user`, `project`, `capsule`,
   `engine_profile`, then `session`. A read names its complete ordered scope
   chain. Duplicate or out-of-order kinds are rejected. The initial catalog
   deliberately permits only `app` and `user` for the four proven shell
   preferences; broader scopes are available to future code-owned definitions.
4. Definitions are code-owned and hashed. The initial catalog contains only:

   - `general.show_welcome`;
   - `appearance.theme`;
   - `appearance.density`; and
   - `appearance.motion`.

   Unknown keys, invalid values, unsupported scopes, and schema drift fail
   closed. A definition change is reported as drift rather than silently
   rewriting stored user intent.
5. One mutation atomically applies a bounded set/delete collection. A no-op
   does not advance the scope revision. Dry-run reports proposed effects and
   restart requirements without writing state. Exact retries return the
   durable receipt; reuse of an idempotency identity with different actor or
   immutable input is a conflict. A fresh connection reconciles the rare case
   where SQLite reports a COMMIT error after the receipt became durable.
6. Raw secrets never enter generic Settings. Secret definitions are rejected
   before default normalization or serialization, and raw secret writes fail.
   Future credentials must live in a dedicated secret authority; Settings may
   retain only a nonsecret reference under a separately reviewed definition.
7. The browser migration is explicit and one-shot at the command boundary. It
   accepts exactly the four known local-storage keys, validates each value,
   targets a user scope, and records `local_device_migration` provenance. It
   never enumerates arbitrary browser storage.
8. Event delivery is durable, bounded, and scope-private. Bounds are computed
   only for the caller-authorized scopes. Per-scope prune watermarks distinguish
   a genuinely missed history from a scope that never emitted an event. A
   caller behind retained history receives `resync_required` and no partial
   delta page; otherwise `next_after_sequence` always advances to the last
   returned event or preserves the input cursor when empty.
9. Command receipts, events, pages, values, changes, response sizes, search,
   scope chains, and the total number of scope documents have explicit bounds.
   Storage admission fails clearly at capacity instead of allowing indefinite
   growth.
10. Startup rejects symlinked/non-regular storage, unsupported schema versions,
    missing or reshaped columns/indexes, failed SQLite quick checks, and broken
    foreign keys. Linux state permissions are private. SQLite operations use
    short transactions and full durability; no cache, worker, listener, or
    background poller is introduced.
11. The first-party browser still has its earlier least-privilege scope set.
    Adding `settings:read`/`settings:manage`, migrating local values, and
    removing the local-storage compatibility path are one separately announced
    UI cutover. Remote clients can use the new routes now when explicitly
    issued those scopes.

## Consequences

Settings is now a real product authority rather than browser state or a merge
of four donor settings pages. Every frontend sees the same definitions,
revision conflicts, provenance, and restart effects. The authority stays lean
and cannot accidentally become a secret store.

The initial catalog is intentionally small. Donor settings move only after
their owning backend contract, type, scope, apply mode, and migration behavior
are proven. This prevents stale UI controls from becoming false product
configuration.

No visual UI, donor control, GPU dependency, model weight, Python environment,
or public port is added by this decision.
