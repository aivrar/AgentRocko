import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { ArtifactClient, artifactBareMediaType } from "../../src/agent_rocko/ui/artifact-client.js";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function classifier(name, nextName) {
  const start = source.indexOf(`function ${name}(`);
  const end = source.indexOf(`function ${nextName}(`, start);
  assert.ok(start >= 0 && end > start);
  return new Function("MEDIA_NATIVE_TYPES", "ARTIFACT_CLIENT_LIMITS", "artifactBareMediaType",
    `${source.slice(start, end)}; return ${name};`)(new Set(["image/png"]), { maximumNativePreviewBytes: 1024 }, artifactBareMediaType);
}
const libraryKind = classifier("mediaPreviewKind", "mediaArtifactTitle");
const playerKind = classifier("mediaPlayerKind", "renderMediaPlayer");

test("native loudness and processing reports can be read in Library and Player", () => {
  for (const media_type of ["application/vnd.agent-rocko.loudness+json", "application/vnd.agent-rocko.media-processing+json"]) {
    const manifest = { media_type, size_bytes: 496 };
    assert.equal(libraryKind(manifest), "text");
    assert.equal(playerKind(manifest), "text");
  }
});

test("report support preserves binary refusal, native media and Library size cap", () => {
  for (const media_type of ["application/zip", "application/octet-stream", "application/javascript", "application/jsonp"]) {
    assert.equal(libraryKind({ media_type, size_bytes: 496 }), "unsupported");
    assert.equal(playerKind({ media_type, size_bytes: 496 }), "unsupported");
  }
  for (const [media_type, expected] of [["image/png", "image"], ["audio/wav", "audio"], ["video/mp4", "video"], ["application/json", "text"]]) {
    assert.equal(libraryKind({ media_type, size_bytes: 496 }), expected);
    assert.equal(playerKind({ media_type, size_bytes: 496 }), expected);
  }
  assert.equal(libraryKind({ media_type: "application/vnd.agent-rocko.loudness+json", size_bytes: 1025 }), "oversize");
});

test("a media type with parameters is classified by its bare type in Library and Player", () => {
  for (const [media_type, expected] of [
    ["text/plain; charset=utf-8", "text"], ["application/json; charset=utf-8", "text"],
    ["application/vnd.agent-rocko.loudness+json; v=1", "text"], ["application/x-subrip; charset=utf-8", "text"],
    ["image/png; q=1", "image"], ["audio/wav; codecs=1", "audio"], ["video/mp4; codecs=\"avc1\"", "video"],
    ["Text/Plain; charset=utf-8", "text"], ["application/zip; charset=utf-8", "unsupported"],
    ["application/jsonp; charset=utf-8", "unsupported"]
  ]) {
    assert.equal(libraryKind({ media_type, size_bytes: 496 }), expected, media_type);
    assert.equal(playerKind({ media_type }), expected, media_type);
  }
});

test("structured report content stays literal and bounded to 64 KiB", async () => {
  const artifactId = `sha256:${"a".repeat(64)}`;
  const body = Buffer.from(JSON.stringify({ note: "<script>throw new Error('never execute')</script>", padding: "x".repeat(70_000) }));
  const calls = [];
  const client = new ArtifactClient({ invoke: async (path, options) => {
    calls.push({ path, options });
    return { artifact_id: artifactId, start: 0, end_exclusive: 65_536,
      size_bytes: body.byteLength, content_encoding: "base64", content: body.subarray(0, 65_536).toString("base64") };
  } });
  const preview = await client.readTextPreview(artifactId, { sizeBytes: body.byteLength });
  assert.equal(preview.text, body.subarray(0, 65_536).toString("utf8"));
  assert.equal(preview.truncated, true);
  assert.equal(calls.length, 1);
  assert.ok(calls[0].path.endsWith("/content?start=0&end_exclusive=65536"));
});
