# Explicit donor verification — source211

Harness changes authored directly by Codex. Source211 is installed with verified file identities; native197 / guardian171
remain installed. Native acceptance passed.

The previous cold self-model request spent 14.285s verifying retained donor
sources. This is separate from live harness identity, capabilities, routes and
resource ownership. Routine self-model reads now return those current facts
without starting source verification. Donor evidence reports `not_checked` and
null summaries until the verifier finishes; that means unverified, not absent.

The explicit `implementation.read` action `verify_donor_sources` runs the same
full verifier and returns the report. Existing donor page actions also retain
verification. Integrity failures report `failed` with the existing error fields.
Verified source preservation still does not establish working feature parity.
The fast report does not wait for a concurrent source check or publish a mixture
of partial results. No cross-process evidence cache or background worker was added.

Operations → Govern has a **Verify donor sources** button with inline pending,
verified and incomplete/error feedback. Repeated clicks are suppressed while
pending. The default request deadline and all source hashes/integrity checks
are unchanged. Runtime details remain inspectable.

Qualification: 35 backend tests and 19 UI tests passed in 6.644s including runner
overhead, with no extra threads. Source210's backend checks passed; its new UI
fixture omitted required initial state, corrected in211. Failed evidence remains.

Native acceptance passed:

```json
{
  "accepted": true,
  "page_errors": [],
  "model_calls_issued_by_tester": 0,
  "source_batch": "211",
  "native_host": "197",
  "ready_seconds": 113.37,
  "policy_version": "2.14.0",
  "ordinary_self_model": {
    "seconds": 2.897100000023842,
    "donor_status": "not_checked",
    "capability_count": 58
  },
  "explicit_donor_verification": {
    "seconds": 2.0236799999838695,
    "status": "verified",
    "native_button_clicked": true,
    "progress_visible": true,
    "automatic_retry": false
  },
  "resources": {
    "active_count": 0,
    "active_activity_count": 0,
    "active_process_count": 0,
    "cleanup_required_count": 0
  },
  "seconds": 161.909
}
```

Screenshots of unchecked, checking and verified UI were captured. The verified
view was visually inspected; all resource counts were zero and Chat was restored.
The report/source-check coupling is closed. General cold startup/storage
performance remains open; these are individual operational timings, not controlled
benchmarks. The subsequent staged coding trial64 passed on an isolated unpromoted fixture;
source212 adds native-verified collapsed governance catalogs. See
docs/reports/harness/2026-09-13-STAGED-CODING-QUALIFICATION-AND-GOVERNANCE.md for current evidence
and remaining limits, including live repair-cycle proof.
