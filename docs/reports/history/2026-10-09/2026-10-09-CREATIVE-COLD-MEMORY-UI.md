# Actual Omni worker status reaches the UI: C856

The first AnyGPT worker started successfully under C855, but the browser rejected its status as invalid and continued to show no worker. C851 had added memory_estimate to every generic supervisor DTO without updating the strict UI decoder. The field is now optional for older source/installed responses, accepts null for unaffected engines, and strictly validates the old and placement-aware estimate forms. Unknown fields, malformed sizes/identity/precision/method/flags remain rejected. No permission or worker action was added.

Two Python-to-Node contract cases feed the actual supervisor.status() output to the actual shipped OmniClient for status/list, both with and without cold estimates; they also check legacy absence, old estimate form and invalid additions. They do not start workers, models or GPU processes. Thirteen related Omni client/schema tests pass. Ruff and unchanged-line bytes pass. The live UI then reloaded the client and recognized the original omni.anygpt.anygpt-c855 worker as Ready. It was not started again to repair the display.

Earlier first admission was refused before effects because fresh host observation was unavailable. One subsequent retry started the worker; no check was bypassed. Snapshot801 records the real UI failure;803 records the corrected visible worker. An observed native sample showed PID162 confined to CPU2,655440KiB RSS and357584KiB anonymous memory, no model weights on3090. This is not a whole-system CPU cause/limit claim. Two earlier browser-selector mistakes caused24-second operator waits each and no model effects; they are retained in the AnyGPT packet.

The real load was then submitted once through the UI806. Its memory/time/output outcome is still pending and will have its own evidence. No package build or activation, and no source-process restart was needed for this JS fix. WholeR01-R26 remains OPEN.

Evidence: artifacts/maintenance/creative-cold-memory-ui-20261009/manifest.json.

