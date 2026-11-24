import assert from "node:assert/strict";
import test from "node:test";
import { browserFileRequest, browserToolsDraft } from "../../src/agent_rocko/ui/canvas-browser-tools.js";

test("file actions require exact current-page targets and bounded artifact inputs", () => {
  const draft = browserToolsDraft();
  assert.throws(() => browserFileRequest("upload", draft), /page element/);
  draft.ref = "b1-2";
  draft.artifacts = `sha256:${"a".repeat(64)}, sha256:${"b".repeat(64)}`;
  const upload = browserFileRequest("upload", draft);
  assert.equal(upload.artifact_ids.length, 2);
  assert.equal(upload.confirm, true);
  draft.artifacts = `${upload.artifact_ids[0]} ${upload.artifact_ids[0]}`;
  assert.throws(() => browserFileRequest("upload", draft), /distinct artifact/);
  draft.artifacts = "C:\\private.txt";
  assert.throws(() => browserFileRequest("upload", draft), /artifact/);
  assert.equal(browserFileRequest("download", draft).max_bytes, 8 * 1024 * 1024);
  for (const size of ["0", "33", "2.5", "NaN"]) {
    draft.maxMiB = size;
    assert.throws(() => browserFileRequest("download", draft), /1–32 MiB/);
  }
});
