# Private ASR receipt connection cleanup: C668

The private receipt store now enters its close-finally before assigning row_factory or running connection PRAGMAs. A setup exception no longer leaves the SQLite handle open. FULL synchronous, DELETE journal mode, trusted_schema, five-second busy timeout, transaction/admission/terminal rules and all saved identities are unchanged.

32 targeted receipt/cleanup cases pass. Three new cases use real isolated SQLite connections with setup/body failure injection, then prove the connection cannot execute another statement. Saved exact old context-manager setup leaks both failed-PRAGMA connections; its body-error close control passes. Initial lint caught an unused test binding; removing it changed no test behavior, and only those three edited tests were rerun on final bytes. Ruff is now clean.29 unchanged existing cases and3 final new cases are32 distinct passes, not35. No live DB, app/model/GPU, build or installation.

This closes an early-error handle leak, not an assertion that database contention can never occur or a measured cause of previous live failures. C667's exact no-dispatch reservation controls remain unchanged. Positive terminal worker failure and old unknown-attempt capacity remain open. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-asr-receipt-connection-20261007/manifest.json.
