# Media title search: C585

Searching Starlight in the visible Media Library returned a valid server result, then the browser rejected it as `media page violates its search filter`. The client already validates the returned display-name map but omitted those names when checking search matches. Include that validated field in the existing match check. Identity, family, sorting, revision and paging checks remain intact.

The new regression fails on the old source with the exact observed error. On the final source all18 artifact-client tests pass, including title-only success, an unrelated query refusal and a malformed name-map refusal. No broader suites were rerun. Unchanged source/test line bytes and endings are preserved.

The isolated source app shut down cleanly (exit0) and restarted once; no build, install or activation occurred. Through the visible governed Playwright browser, searching Starlight now shows one item, Starlight Homecoming, with no filter error. The screenshot was inspected and is frozen. No video was regenerated or technical media checks repeated. Library selection remains outside the new filtered page until the user selects the result; this is existing shared-selection behaviour.

Evidence: `artifacts/maintenance/creative-media-title-search-20261006/manifest.json`. The full creative operation remains partial. Next is an independent, scope-honest review of the saved product, followed by remaining creative engine/resource/learning coverage.
