# Sleep/resume resource ownership repair

The user resumed after several hours of system sleep. Read-only inspection found
pool397-buun generation2 advertised ready, healthy and four slots available while
its exact resource lease was already cleanup_required after expiration. No new
inference was sent to that route. This is A405-01 in the readiness scorecard.

Codex directly repaired three connected harness paths:

- Worker ownership reads require a current active, unexpired, process-bound lease.
  Failed lease reads deny admission. HTTP health is skipped when ownership is lost.
- Fleet publication, capacity, discovery and dispatch use this local ownership
  check. Hot discovery still performs no HTTP probes. The UI reports cleanup
  required and explains release/reload rather than advertising false readiness.
- The shared heartbeat resets its consecutive failure count only after renewal
  and lifecycle heartbeat both succeed. Repeated callback failures now degrade
  the worker. Recovery uses durable lifecycle intent, preserving valid adoption
  while refusing expired ownership.

No lease revival, automatic reload, additional fork, deadline inflation or global
OS change was introduced. Release still proves exact process cleanup first.

Verification: 46 fleet/worker/lifecycle tests passed in407, including real small
HTTP processes with elapsed leases, cleanup_required leases and unreadable lease
state. They check zero inference probes/effects on ownership loss, unpublished
capacity, normal adoption and clean release. Three heartbeat failure sources are
covered. A remaining status test had a stale five-preset count; the existing
catalog already has six. Its assertion now checks this test's actual contract:
the catalog remains visible without an installed optional runtime. Twelve status
and39 UI tests passed408. The earlier46 results were reused with exact source
hashes. No paid/model inference was needed to reproduce this defect.

Retained unsuccessful qualification receipts:405's old health-only test double,
406's recovery/display-state regression, and407's stale preset-count expectation.
All were corrected before installation; they are not discarded successes.

The expired live route was released once through native controls; every resource
and cleanup count returned to zero. Normal shutdown confirmed exact native/distro
exit. Source408 installed in33.864s, verifying1,190 source and35 native files. Native
acceptance passed with no page errors/resources0 (Ready94.050s, total115.887s).
Exact BUUN restoration passed in223.813s with the unchanged configuration:
generation3, four available16,384-token slots,65,536 shared tokens,18,351MiB3090
VRAM. Resident idle resource counts1/0/1/0 are expected; cleanup is clear.
Native loaded-model screenshot was inspected. Source404's accepted AR-authored
task disclosures remain unchanged. No repeated model smoke was needed.

The next bounded AR navigation task409 was dispatched through native Chat as
chat-1367528b-a788-4552-bb38-7296a7e862ed. Main is responsible for creating/running
the task list with existing Codex author, Grok checker and independent Codex
reviewer. No candidate is accepted or installed merely by dispatching this task.

Evidence: artifacts/qa/harness-readiness-20260907/pool397-state-resume405.json,
linux-preflight405/406/407/408 receipts,407-passing-ownership-modules.json,
pool397-release408-result.json, native404-stop-confirmed408.json and
install-preflight408.json and native408-pool-ready.json/png. This bounded repair does not establish full unattended
or full-context model reliability.
