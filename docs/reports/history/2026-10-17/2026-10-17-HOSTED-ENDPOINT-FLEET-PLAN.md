# Hosted endpoint fleet — 2026-10-17

User goal: easy manual or chat-assisted connection to hosted providers, truthful model/context/quota discovery, and bounded free-tier fallback using the existing harness.

1. Inspect current connection, credentials, model inventory, context and recovery boundaries. Verify official provider documentation and the ten supplied accounts without exposing secrets.
2. Add the smallest complete setup/discovery improvements: provider presets, provider-specific advertised limits, explicit free/trial metadata, and a governed way to save a user-supplied key in chat. Preserve historical catalogs and saved requests.
3. Reuse existing workflow recovery rather than introducing a second scheduler. Verify that rate-limited backups refit context/tool budgets and preserve reviewer independence and completed work. Add only material missing behavior.
4. Exercise the source UI visibly, including a real direct-key chat setup and available free inference. Account refusal is distinct from a working model list. Do not try to evade provider restrictions or silently choose paid models.
5. Run targeted tests on final code, self-audit, record precise qualification limits, cleanup and a new ledger receipt. No distro/app build.

Secrets remain in the user-provided ignored file and encrypted application vault. Test reports contain provider names, metadata and redacted outcomes only. Model catalogs and public free-tier documentation do not establish a particular account's remaining credit. Unknown balances stay unknown. No new inference engine or native SDK is needed for compatible hosted APIs.

Evidence: `artifacts/maintenance/hosted-endpoint-fleet-20261017/`.
