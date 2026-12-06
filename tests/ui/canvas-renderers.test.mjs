import assert from "node:assert/strict";
import test from "node:test";

import {
  autoLayoutCanvasNodes,
  classifyArtifact,
  classifyUrl,
  formatBytes,
  isTextReadableArtifact,
  parseDelimited
} from "../../src/agent_rocko/ui/canvas-renderers.js";

test("classifyArtifact identifies every rich display kind accurately", () => {
  assert.equal(classifyArtifact("application/vnd.agent-rocko.web-preview+json", "game"), "managed_preview");
  assert.equal(classifyArtifact("image/png", "photo.png"), "image");
  assert.equal(classifyArtifact("image/svg+xml", "diagram.svg"), "svg");
  assert.equal(classifyArtifact("video/mp4", "clip.mp4"), "video");
  assert.equal(classifyArtifact("audio/mpeg", "track.mp3"), "audio");
  assert.equal(classifyArtifact("application/pdf", "spec.pdf"), "pdf");
  assert.equal(classifyArtifact("text/html", "dashboard.html"), "html");
  assert.equal(classifyArtifact("application/json", "metrics.json"), "json");
  assert.equal(classifyArtifact("text/csv", "results.csv"), "table");
  assert.equal(classifyArtifact("text/markdown", "README.md"), "markdown");
  assert.equal(classifyArtifact("text/plain", "script.py"), "code");
  assert.equal(classifyArtifact("text/plain", "page.txt", "<!doctype html><html><body>hi</body></html>"), "html");
  assert.equal(classifyArtifact("text/plain", "vec.txt", "<svg><circle r='5'/></svg>"), "svg");
  assert.equal(classifyArtifact("text/plain", "data.txt", '{"ok":true}'), "json");
  assert.equal(classifyArtifact("application/octet-stream", "blob.bin"), "binary");
});

test("isTextReadableArtifact enables rich text loading for JSON, SVG, HTML, CSV, Markdown and code", () => {
  for (const [mime, name] of [
    ["application/json", "a.json"],
    ["image/svg+xml", "a.svg"],
    ["text/html", "a.html"],
    ["text/csv", "a.csv"],
    ["text/markdown", "a.md"],
    ["application/javascript", "a.js"]
  ]) {
    assert.equal(isTextReadableArtifact(mime, name), true, `${mime} ${name}`);
  }
  assert.equal(isTextReadableArtifact("image/png", "a.png"), false);
  assert.equal(isTextReadableArtifact("video/mp4", "a.mp4"), false);
  assert.equal(isTextReadableArtifact("application/pdf", "a.pdf"), false);
});

test("classifyUrl detects direct photo, video, audio, PDF and local media endpoints safely", () => {
  assert.equal(classifyUrl("http://127.0.0.1:5000/api/v1/images/abc123/file").kind, "image");
  assert.equal(classifyUrl("http://127.0.0.1:5000/files/manta.jpg").kind, "image");
  assert.equal(classifyUrl("http://127.0.0.1:5000/files/ocean.mp4").kind, "video");
  assert.equal(classifyUrl("https://example.com/sound.mp3").kind, "audio");
  assert.equal(classifyUrl("https://example.com/report.pdf").kind, "pdf");
  assert.equal(classifyUrl("https://example.com/article").kind, "webpage");
  assert.equal(classifyUrl("javascript:alert(1)").kind, "invalid");
});

test("parseDelimited handles quoted commas and escaped quotes", () => {
  const rows = parseDelimited('name,notes,score\n"Alpha, Inc.","Said ""hi""",98\nBeta,Plain,87\n');
  assert.deepEqual(rows, [
    ["name", "notes", "score"],
    ["Alpha, Inc.", 'Said "hi"', "98"],
    ["Beta", "Plain", "87"]
  ]);
});

test("autoLayoutCanvasNodes arranges overlapping cards into a clean non-overlapping masonry grid", () => {
  const messy = [
    { node_id: "n1", x: 10, y: 10, width: 320, height: 200 },
    { node_id: "n2", x: 12, y: 14, width: 320, height: 240 },
    { node_id: "n3", x: 15, y: 18, width: 320, height: 180 },
    { node_id: "n4", x: 20, y: 20, width: 320, height: 220 }
  ];
  const arranged = autoLayoutCanvasNodes(messy, { columns: 3 });
  assert.equal(arranged.length, 4);
  // Check pairwise non-overlap
  for (let i = 0; i < arranged.length; i++) {
    for (let j = i + 1; j < arranged.length; j++) {
      const a = arranged[i], b = arranged[j];
      const overlaps = a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
      assert.equal(overlaps, false, `${a.node_id} overlaps ${b.node_id}`);
    }
  }
});

test("formatBytes formats byte sizes readably", () => {
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(2048), "2.0 KiB");
  assert.equal(formatBytes(3 * 1024 * 1024), "3.00 MiB");
});
