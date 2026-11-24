# Reliable hosted connection onboarding

Goal: a user supplies an endpoint/key or selected key file; Rocko can discover, diagnose, verify and save a working hosted connection without requiring the user to know API request shapes. Manual Connect uses the same check. No broad provider qualification until this onboarding path works.

1. Add a bounded `endpoints.check` service: strict real completion validation with a unique requested answer, at most three small inference calls, cancellable aggregate deadline, safe failure classification, current advertised alternatives and official-documentation pointers. Do not accept HTTP OK as inference, repeat quota/auth failures, send keys to different origins, or change connections during checks.
2. Improve intake of explicit endpoint/key messages and full chat-completions URLs. Keep secrets in the local vault before model dispatch. Preserve existing credentials and primary settings.
3. Give only the new tool version a compact setup/recovery sequence and an exact request example. Preserve every old catalog. Use existing public browser research when API compatibility remains unknown; unsupported protocols remain explicit rather than guessed or coerced.
4. Add visible check progress and diagnoses to Connect. Check new hosted connections before saving/choosing primary; preserve resumable key/budget/route save behavior. A tiny probe verifies inference at a small context, not the full advertised window or worker competence.
5. Targeted tests, one visible chat-led setup with a supplied account, and one manual UI check. Fix integration failures, self-audit, clean temporary state, and seal a new receipt. No app/distro build, broad retesting or retries against exhausted accounts.

Resource requirement: checks must remain bounded and serialized, use the existing global resource/quota accounting where configured, and work before a newly supplied provider has a running worker pool. A setup check must not silently grant production concurrency or change the main route.

Evidence: `artifacts/maintenance/hosted-connection-onboarding-20261017/`.
