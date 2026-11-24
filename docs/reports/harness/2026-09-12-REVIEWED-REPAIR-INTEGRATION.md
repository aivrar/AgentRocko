Agent Rocko: reviewed media repair integration, 2026-09-12

Source154 is installed. It contains the exact two-file repair authored by AR's
Codex worker and independently approved by its Grok reviewer in main41. Native
acceptance passed after installation. The earlier workflow was not repeated.

The repair rejects boolean media-plan schema versions with a field-specific error.
Numeric versions 1 and 1.0 retain their previous serialization, hashes and compilation
behavior. AR's seven regression tests cover both construction paths and preservation
of numeric bounds and immutability. No other product files changed in this slice.

Before integration, the native app's read API confirmed the same qualified candidate,
independent approval and completed baseline evidence. Both complete candidate files
were retrieved through the existing Playwright connection to AR's native WebView,
checked against their saved hashes and lengths, and copied only after verifying the
working source preimage. The replaced source was backed up. All four tracked work
resource counts were zero.

| Verification | Result |
|---|---|
| Prior main41 evidence reused | Accepted main-created team; AR baseline reproduced the bug; 6 harness/72 packaged tests passed; Grok approved; completion delivered. |
| Current integration checks | 9 passed, pytest 7.38s / wrapper 8.934s; no remaining test threads. |
| Native shutdown | HTTP 200; empty draft; four resource counts zero; exact native processes exited and AR distro stopped. |
| Installation | 35.063s; installer and installed-runtime verification both exit code 0; exact installed source hashes verified. |
| Native acceptance | Ready 139.393s / complete 162.160s from observer start; routing2.13.0; no page errors; four resource counts zero; empty draft; screenshot inspected. |
| New model calls | 0; no local-model or OpenRouter trial. |

Installed source manifest SHA:
`7f0b611ed34b970852cb3a5b99790934229d252e4cb96f2119171c308632e5bd`.
Native141, guardian112 and routing2.13/discovery7 are unchanged.
Launcher10976 started at `2026-09-12T08:23:01.4136031Z`.

Candidate: `candidate-plan-c70089b1822617838286203ccec738f4`.
Reviewed candidate tree:
`94d7e13732f8ee97054fb78df0387c7f7207e2cf3f3cb7062ae2c043660bc558`.
The reviewed candidate tree and installed bundle manifest describe different objects;
their hashes are not interchangeable.

This closes the media schema-version repair in installed code.
Integration and installation were performed by Codex using the qualified bundle;
this is not evidence of autonomous candidate promotion or deployment by AR.
Crash recovery, startup/status latency, large graph views, UI feedback and broader
unattended workflow gaps remain in the [readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).
The next harness priority is explicit recovery of interrupted work, starting with
focused deterministic evidence and preserving existing ownership/cleanup guards.

Time scope: started at 08:13:58 UTC; native acceptance and screenshot inspection
complete by 08:26:25 UTC (about 12.5 minutes, before final documentation). One
integration, one install, no model run and no broad test rerun. Startup timings
are observer-relative and do not establish a startup improvement.
Existing read/integration helpers now accept `batch154.json`
so future integrations can reuse them. The optional Windows Computer Use connector
reported an unavailable native pipe; AR's existing Playwright native connection worked.

Evidence:

- [Exact source integration](../../../artifacts/qa/harness-readiness-20260907/main41-integration.json)
- [Current candidate and approval](../../../artifacts/qa/harness-readiness-20260907/main41-integration-candidate.json)
- [Frozen integration checks](../../../artifacts/qa/harness-readiness-20260907/linux-preflight154.json)
- [Installed source verification](../../../artifacts/qa/harness-readiness-20260907/install-preflight154.json)
- [Native acceptance](../../../artifacts/qa/harness-readiness-20260907/native154-acceptance.json)
- [Native app screenshot](../../../artifacts/qa/harness-readiness-20260907/native154-chat.png)
- [Prior orchestration results](2026-09-10-BASELINE-AND-REVIEW-HARNESS.md)

The source-integration receipt records `installed: false` at the earlier copy step;
the subsequent installation and acceptance receipts establish the current installed
state. Likewise, the saved main41 chat describes its original isolated result.
Historical evidence and the candidate promotion journal were not rewritten to claim
that AR performed this installation.
