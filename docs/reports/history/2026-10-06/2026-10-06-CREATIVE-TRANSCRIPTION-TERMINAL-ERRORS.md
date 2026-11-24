# C642: repeated known rejection and post-dispatch error truth

Recorded and archived the shadow auditor one-time relay. CL-04 is fixed: the same owner/request/private attempt can converge on an already rejected original only when the requested terminal state and nonempty reason match. A second fresh recovery command succeeds and exact replay performs no new calls; conflicting outcomes stay conflicts. CL-05 is fixed at the private gateway boundary: validation/JSON errors after dispatch, or without a proven persisted no-dispatch outcome, become asr.outcome_unknown HTTP502. The host retains its semantic fence alongside the private unknown worker/input. Known pre-dispatch refusals retain their existing codes. No inference retry, process kill, approval or scope change.

Four regression cases fail on prior code; malformed JSON's actual HTTP adapter boundary is also tested. The initial new-test run lacked its imported receipt fixture and is retained; corrected fixtures reproduce failures.46 related cases passed, then the final six-case new file passed after adding the HTTP boundary and explicit fixture exports:47 distinct cases across those runs, not52. Ruff and unchanged line bytes are clean. An initial CRLF assumption refused before editing; both files were then patched using their actual ending.

The relay's proof-based never-admitted abandonment, identity-bound terminal worker-failure settlement and long-lived bounded capacity design remain open. A generation change/orphan signal is not exit proof; original uncorrelated ASR1 remains unresolved. C640's artifact ACK guard is sealed, despite the auditor snapshot calling it draft. Live source recovery remains pending. No build, activation or model calls; CR01-CR10 remain in progress.

Reference: shadow_auditor/2026-10-07_Claude_oneway_ASR_triage/CLAUDE_AUDIT_TRIAGE.md. Evidence: artifacts/maintenance/creative-transcription-terminal-errors-20261006/manifest.json.

