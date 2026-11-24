"""A real sparse/corrupt owner page must be accepted by the shipped UI client."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from .test_workflow_directory import _setup
from .test_orchestration_workflow_services import READ, _invoke, _ok, _plain


def test_real_sparse_owner_page_crosses_python_to_node(tmp_path, monkeypatch):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed for the actual UI-client integration")
    scenario, runtime, registry, create = _setup(tmp_path, monkeypatch)
    names = sorted((f"cross-{i}" for i in range(12)),
                   key=lambda name: scenario.controller._journal(name).stream_id)
    journals = [create(name, 2_010_000_000_000_000_000 + i,
                       "rocko" if i == 8 else "private-owner") for i, name in enumerate(names)]
    ref = runtime.store.read_stream_page(journals[9].stream_id, limit=1).events[0].payload["artifact"]
    read = scenario.fabric.artifact_store.read

    def corrupt(artifact):
        return b"{}" if artifact.artifact_id == ref["artifact_id"] else read(artifact)

    monkeypatch.setattr(scenario.fabric.artifact_store, "read", corrupt)
    page = _plain(_ok(_invoke(registry, READ, {
        "action": "workflows", "capsule_id": "rocko", "limit": 2})))
    assert 2 < page["scanned_count"] <= 8
    assert page["failed_count"] == 1 and page["incomplete"]
    assert names[8] in [r["workflow_id"] for r in page["workflows"]]
    client = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui/orchestrator-client.js"
    script = """
      import assert from 'node:assert/strict';
      import { readFileSync } from 'node:fs';
      const { OrchestratorClient } = await import(process.argv[1]);
      const page = JSON.parse(readFileSync(0, 'utf8'));
      const client = new OrchestratorClient({ invoke: async () => page });
      const result = await client.listWorkflows('rocko', { limit: 2 });
      assert.equal(result.scannedCount, page.scanned_count);
      assert.equal(result.failedCount, 1);
      assert.deepEqual(result.workflows, page.workflows);
      assert.equal(result.hasMore, page.has_more);
      assert.equal(result.nextCursor, page.next_cursor);
    """
    result = subprocess.run([node, "--input-type=module", "--eval", script, client.as_uri()],
                            input=json.dumps(page), text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
