# C842: Keep private MiniMax health responsive during native work

The C840 visible load reached native `POST /load` 200, but the single-threaded HTTP server had blocked its health requests throughout loading. Heartbeat correctly degraded the unresponsive worker; the subsequent loaded transition failed (`degraded->loaded`) and the parent cleaned up the exact child. It was not a successful AR load or generation. The live log and UI remain in the unsealed full-closure packet.

Fix: the private server permits at most four request threads, with a five-second idle socket timeout. Health and authentication stay responsive while one model effect runs. A separate nonblocking lock serializes load/generate/unload/shutdown; conflicting requests return409 rather than queueing or concurrently mutating a model. Handler slots release on completion and failed thread creation. Disconnected responses no longer attempt a second error response or misclassify completed model work.

Nineteen distinct targeted tests pass across the real HTTP concurrency tests, parent supervisor and private resource lifecycle. The two real loopback load/generate tests failed on the old worker with health timeouts. Final three new tests also pass after test formatting cleanup; do not add these again to19. Ruff passes on final files. No real weights or network provider used by the tests.

Self-review: runtime model calls remain serialized despite threaded HTTP. The parent still owns exact-process cancellation and bounded hard cleanup; a busy shutdown request may return409 and trigger that existing cleanup. No lifecycle transition, degraded-state bypass, token check, resource budget, external listener or model permission was weakened. Threads are bounded, not one unbounded thread per incoming connection. The private worker source is loaded at its next launch, so an application package build or full source-app restart is unnecessary.

Setup notes: the first edit script refused a CRLF assumption before writing source. It was corrected using actual byte matches, and unchanged line endings were preserved before tests. Initial new-test lint errors were formatting only and corrected; final logs retained.

Next: one changed-worker visible load, short music output/playback and exact cancellation if the engine completes. Full creative operation remains OPEN; no weighted pass claimed by this receipt.

