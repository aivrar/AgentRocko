# Unicode media-name search (C717)

The actual ProductArtifactStore reproduced CL31: Python lowercased the query while SQLite only lowercased ASCII names, missing accented Latin, Greek and Cyrillic. A private deterministic SQL function now applies the same Python lowercase rule to the existing searchable fields. SQLite's built-in lower and MIME filtering remain unchanged. No migration, dependency, hidden-metadata search, permission change or index rewrite.

Nine real-store regression cases fail on the original code and pass after the fix, covering filename/display_name/descriptor filename in three scripts, case variations, newest-first keyset paging and reopening. Final19 targeted name/search tests pass, including literal metacharacters, SQL-injection-like input, caller-scoped organization, cancellation/revision guards and existing paging behavior. Unchanged source bytes/endings are exact; Ruff passes. This promises consistent lowercase matching, not full linguistic casefold or cross-OS/installed qualification. No model, UI restart or app build was needed for this data-path repair.

Evidence: artifacts/maintenance/creative-media-unicode-search-20261007/manifest.json.
