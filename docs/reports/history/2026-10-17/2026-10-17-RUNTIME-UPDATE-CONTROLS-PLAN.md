# Runtime update controls plan

Scope: close the 2026-10-17 runtime-update readiness audit using existing component installation, resource admission, CLI staging, durable jobs and UI patterns. No app/distro rebuild or arbitrary unqualified upstream execution.

1. Shared cached update inventory covering AI SDKs and all 19 local-engine catalog entries: installed/offered/upstream identities, check age/errors, install-vs-qualification/restart requirements, duration/disk warnings. Explicit bounded background metadata refresh; deduplicate sources and keep offline last-known truth. Upstream change never authorizes installation.
2. Mid-session confirmed/idempotent CLI update request and cancellation/status through existing components service, reuse the existing owned update worker and nonblocking activation. Keep working calls/releases and distinguish busy/deferred from failure.
3. UI system update inventory/check/update controls, phase/elapsed/long-operation information. Other work may continue; existing resource guards and engine-use refusal stay in place. No made-up progress percentages.
4. Extend current durable setup route for supported native installations rather than leaving long installs request-bound. Bind exact review and cancellation/resource/recovery semantics; never overwrite active engines.
5. Completion feedback: durable, bounded user-visible status across navigation and notification of background outcomes to the initiating conversation using host evidence, without replaying effects or invoking a model just to poll.
6. Focused regression tests and one visible source UI exercise using isolated update state/stand-ins; real read-only upstream metadata check where practical. Self-audit final bytes, EOL/catalog/API compatibility and cleanup; receipt/source snapshots. No unnecessary weighted model tests.

Arbitrary new upstream builds still require an explicit, qualified recipe/artifact. This operation must expose that requirement clearly; it must not turn a changing repository HEAD into executable installation authority. Existing shared-Python dependency delivery remains guarded.
