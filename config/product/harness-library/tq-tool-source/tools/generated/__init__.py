"""Runtime-created tools authored by ``agent_toolmaker.create_tool``.

This namespace exists (codex_tools_audit Medium #6, 2026-04-29) so
generated tools are visually + operationally separable from the
trusted built-in surface in ``tools/``. Importing this package has
no side effects; ``tools.load_all()`` does the discovery and import
for both namespaces.

The companion ``MANIFEST.json`` in this directory tracks provenance
for every generated tool: who created it, when, from which session,
and the sha256 of its source. Use ``manifest.read_manifest()`` and
``manifest.upsert_manifest_entry()`` to query and update it.
"""
