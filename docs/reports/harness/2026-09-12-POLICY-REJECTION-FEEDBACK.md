# Policy rejection feedback — September 12, 2026

Direct Codex harness work. AR is not authoring or repairing its harness.

POLICY-REJECTION-FEEDBACK: a persisted routing policy mismatch was translated into
a generic 409 conflict. Chat treated it as an uncertain submission and displayed
“Result unconfirmed” even when the model had not run. Generic conflicts must still
remain uncertain because they can refer to an earlier attempt.

Source200 introduces typed system/routing mismatches. Under the existing session
execution lease, a chat policy rejection gets a definite error code only after an
exact canonical correlation read establishes that this request ID has no prior
turn evidence. A prior request or failed evidence read cannot take that path.
The application service translates the typed rejection and provides actionable
stream activity. The UI shows “Update model routing” or “Session policy blocked,”
preserves the draft, and disables Send until a manual refresh. It does not resend.
Grant/mailbox administration can already have occurred in the outer fabric; the
claim is no model execution for the new request, not no administrative writes.

SSE-ERROR-STATUS-200: the stream's terminal envelope contained the real application
failure status, but ApplicationClientError retained the initial HTTP 200 used to
open the stream. The client now preserves the terminal status. Ordinary JSON
response behavior is unchanged. This also permits precise classification without
matching text or assuming every 409 means no execution.

Focused qualification: 15 backend checks and 35 UI/client checks passed, with no
surviving test threads, in 32.735s including runner overhead. Coverage includes new
versus reused request IDs, system and routing mismatches, unavailable canonical
evidence, unchanged stored history, released execution ownership, explicit policy
rebind/replay, workflow preflight, streamed failure status, draft/send state, and
continued uncertainty reconciliation for generic conflicts and transport failures.

Installed source200 in 29.223s, installed-runtime verification exit 0. Manifest:
6a74a6bad256318616fd2c18fca19dcdf4cda600d8d4d9fbaf45d86247eba103.
Native host197, guardian171 and routing2.14.0 remain the current counterparts.
Source200 native acceptance passed: Ready 173.960s, full acceptance 215.489s,
no page errors and all four tracked resource counts 0. This is a passing launch,
not closure of intermittent or slow startup.
The UI fixture intercepts exactly one QA prompt before it reaches the server;
it qualifies visible native behavior, not another live model or backend rejection.

POLICY-BLOCK-REFRESH-201: the real native UI fixture exposed a further defect.
The rejection arrived in 73ms and displayed Request failed, but background activity
reconciliation hydrated the old transcript and reset the conversation to Ready.
It left the policy error visible while clearing the local Send block. The initial
fixture assertion also encountered Checking activity within its short 5s deadline;
subsequent inspection established the actual erroneous Ready state, not just a
slow observation. The failed native200 evidence is retained.

Source201 fixes the background refresh: it preserves a typed policy error when
the transcript has no higher-priority canonical pause or unresolved turn. Explicit
refresh still clears the local error, and ordinary remote activity continues to
be checked. No additional state machine or retry loop was introduced. Its new
regression test exercises the active watcher, repeated history reconciliation,
disabled sending and successful explicit refresh without replay. All 60 affected
client/activity/UI checks passed in 6.639s including runner overhead; no surviving
threads. Backend source200 qualification is reused because this follow-up changes
only the conversation client.

Source201 is INSTALLED AND NATIVELY ACCEPTED. Installation took 30.280s, runtime
verification exit 0, manifest
8612ee178f9036c6a31ac2405a5039ee6e18df4265ce9fed7b0901996b293ba6.
Automatic native startup reached Ready in 173.490s; full acceptance 220.452s,
no page errors and all four tracked resource counts 0. Slow startup remains open.

The repeated, labeled native rejection fixture PASSED against installed source201:
one intercepted POST, application 409 within an HTTP 200 stream, visible Update
model routing and Request failed, preserved draft, disabled Send, no replay and
no model/server chat dispatch. The background poll no longer clears the block.
After removing the fixture interception and its exact QA draft, the native app
was restored to Ready with an empty composer and all four tracked resources at 0.
Evidence: native201-policy-feedback.json, native201-policy-rejected.png,
native201-restored-chat.png, native201-final-state.json. Both screenshots were
visually inspected. No additional model trials or candidate builds were run.

Review qualification immediately before this change: trial63 used Grok4.6 xhigh
for evidence and Codex for independent review of the existing saved candidate.
The review-only workflow succeeded in 286.767s with delivered findings, an actual
independent candidate rejection, and all tracked resources at zero. Trial62's Grok
independent review still timed out after its evidence reads fell from 10 to 4.
This remains role-specific evidence, not automatic fallback qualification or a
completed unattended author/validate/review/repair cycle.

Open priorities: durable audit persistence causing startup deadlines; broader
reviewer role reliability; full staged repair completion without operator rescue;
remaining interruption/provider evidence; delivery prose that becomes stale after
saving; exact assignment-history access; the original unexplained interpreter
crash. No change weakens audit durability, raises deadlines, adds automatic model
retries, or claims 10/10 readiness.
