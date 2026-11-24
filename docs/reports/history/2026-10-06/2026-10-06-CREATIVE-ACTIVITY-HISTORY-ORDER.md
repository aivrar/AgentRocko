# C648: latest activity follows request time

The refused expired-grant Send in C646 remained as a local activity row outside canonical saved turns. Appending those rows after every saved turn made that old refusal appear as the latest status even after a successful edit. The one-line fix sorts the combined new array by the existing request start time. It retains refusal history and cached row identity, leaves inputs unmodified, and keeps a genuinely newer refusal latest. No network polling, scheduler, permission or model behavior changes.

The old-refusal regression fails before; the newer-refusal control passes. Final actual-source UI verification:56passes across the new ordering cases and saved/conversation activity tests. Staged source was applied only after the video test's clean shutdown, preserving unchanged line bytes. Live repaired-strip qualification will use the next source startup; no claim that the preceding playback ran these new UI bytes. No build/install/activation or catalog change.

Evidence: artifacts/maintenance/creative-activity-history-order-20261006/manifest.json.
