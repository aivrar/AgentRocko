# New bounded Full auto owner-chat allowance

C570, 2026-10-06. Source verified; live creative result still pending. No package build, installation, activation, download or paid service.

C567 spent its seven working rounds on preparation; C568 reached the five-minute deadline. C569 separately exhausted context during recovery reads. These are distinct walls. This change addresses the turn/time allowance only; it does not claim to fix context use or model planning.

New execution-policy-19 grants select 12 model rounds, 900 seconds and the existing 64-tool-call ceiling for their exact ordinary owner-chat input. Selection requires the immutable Full auto grant followed by exactly one canonical `chat.user.message` with matching prompt hash. The model-routing policy remains 2.81.0. Notifications, recursive workers, request-less controls, guided messages, missing grants and historical grants keep their prior behavior. The new recipe text is byte-identical to version 18.

The owner-chat factory selects the profile before H2 admission and reserves schema input for the same 12 rounds. Its admitted lease must cover 900 seconds; a short lease is refused and released without calling a model. Existing global defaults remain eight rounds and 300 seconds. Saved run limits and deadlines remain authoritative; cancellation, parent deadlines, approval time, quotas, effect limits, revocation and expiry retain their existing checks. This profile grants no new actions and renews no permission.

Verification on final production source:

- 16 new profile tests pass, including actual 11-call chat execution, version-18 rejection at the old limit, exact reservations, persisted limits/deadline, notification exclusion, guarded effects, approval resume, explicit cancellation, replay after revocation, and short-lease cleanup.
- The related run passed 74 cases and exposed six integration fixtures that still supplied 60-second leases. Only the two fixture setups were changed to cover the new allowance. All nine cases in those two parameterized tests then passed. This is 96 distinct verified cases overall, not 99 or a repeated total.
- All 18 historical recipe contexts match their pre-change bytes at action limits 1, 32 and 128. Creative action and lifecycle sets are unchanged. Unchanged source lines retain exact endings. Ruff passes.
- One first attempt to update a mixed-ending fixture failed its byte assertion. An inadvertently launched test process was stopped by its exact test-command identity; no source/app process was stopped through that path. The originals and first failure log are retained. The corrected targeted run passed.

The old isolated source app and its governed visible browser shut down cleanly, with zero owned browser workers/resources left. One source restart now loads C569 and C570. This is not a distro build or activation. The next test is a fresh ordinary narrated-product request using suitable library assets; it does not retry the old failed request, extend its grant, or claim Lunar Mail complete. Test setup will disclose the selected Grok route and this larger finite allowance.

Evidence: `artifacts/maintenance/creative-full-auto-owner-budget-20261006/manifest.json`. Temporary test directories and growing runtime logs are explicitly outside sealed evidence. They are not production outputs or completion evidence.
