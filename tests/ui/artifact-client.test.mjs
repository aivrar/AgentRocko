import assert from "node:assert/strict";
import test from "node:test";

import {
  ArtifactClient,
  ArtifactClientError,
  artifactBareMediaType,
  artifactMediaFamily,
  describeSkippedMediaItems,
  nativeArtifactContentPath,
  validArtifactMediaType,
  validateArtifactPage
} from "../../src/agent_rocko/ui/artifact-client.js";

const DIGEST = "a".repeat(64);
const ARTIFACT_ID = `sha256:${DIGEST}`;

test("interrupted import cleanup requires a bound review and truthful bounded results", async () => {
  const calls = [];
  const preview = { schema_version: 1, review_sha256: DIGEST, candidate_count: 1,
    reclaimable_bytes: 6, active_imports: 2, unreviewed_entries: 1, mutates: false, automatic_deletion: false };
  let response = preview;
  const client = new ArtifactClient({ invoke: async (path, options) => { calls.push(options.body); return response; } });
  assert.equal((await client.stagingPreview()).active_imports, 2);
  response = { ...preview, candidate_count: 129 };
  await assert.rejects(client.stagingPreview(), ArtifactClientError);
  response = { ...preview, review_sha256: [DIGEST] };
  await assert.rejects(client.stagingPreview(), ArtifactClientError);
  const priorCalls = calls.length;
  await assert.rejects(client.stagingClear({ reviewSha256: "invalid" }), TypeError);
  assert.equal(calls.length, priorCalls);
  const result = { schema_version: 1, review_sha256: DIGEST, deleted_count: 1, freed_bytes: 6, owners_removed: 1, mutates: true };
  response = result;
  assert.equal((await client.stagingClear({ reviewSha256: DIGEST })).freed_bytes, 6);
  assert.deepEqual(calls.at(-1), { action: "staging_clear", review_sha256: DIGEST });
  for (const patch of [{ review_sha256: "b".repeat(64) }, { deleted_count: 2 }, { freed_bytes: -1 }, { mutates: false }]) {
    response = { ...result, ...patch };
    await assert.rejects(client.stagingClear({ reviewSha256: DIGEST }), ArtifactClientError);
  }
});

test("image checks keep content out of responses and validate exact identity", async () => {
  const calls = [];
  let response = { artifact_id: ARTIFACT_ID, sha256: DIGEST, media_type: "image/png", size_bytes: 67, validation: "signature_and_integrity" };
  const client = new ArtifactClient({ invoke: async (path, options) => { calls.push({ path, ...options }); return response; } });
  assert.equal((await client.validateImage(ARTIFACT_ID)).size_bytes, 67);
  assert.equal(calls[0].path, `/artifacts/${encodeURIComponent(ARTIFACT_ID)}?action=image_validate`);
  response = { ...response, sha256: "b".repeat(64) };
  await assert.rejects(client.validateImage(ARTIFACT_ID), ArtifactClientError);
  response = { ...response, sha256: DIGEST, content: "not allowed" };
  await assert.rejects(client.validateImage(ARTIFACT_ID), ArtifactClientError);
});

function summary(overrides = {}) {
  return {
    schema_version: 1,
    artifact_id: ARTIFACT_ID,
    sha256: DIGEST,
    size_bytes: 12,
    media_type: "text/plain",
    created_at_ns: 1_700_000_000_000_000_000,
    producer: "agent-rocko.test",
    operation_id: "operation-media-test",
    job_id: null,
    parent_artifact_ids: [],
    ...overrides
  };
}

test("media donor filters preserve exact source values and validate alternate ordering", async () => {
  const first = summary({created_at_ns: 10, size_bytes: 20});
  const second = summary({artifact_id: `sha256:${"b".repeat(64)}`, sha256:"b".repeat(64), created_at_ns:20, size_bytes:10});
  let rows = [first, second]; let path;
  const names = {[first.artifact_id]: "Alpha.png", [second.artifact_id]: "Beta.png"};
  const client = new ArtifactClient({invoke:async value => {path=value; return {schema_version:1,artifact_inventory_revision:7,curation_revision:0,artifacts:rows,names,has_more:false,next_after_artifact_id:null};}});
  for (const sort of ["oldest", "name", "size"]) {
    const result = await client.readMediaPage({sort,source:"Comfy",subdir:"art/sub",prefix:"A%_",promptId:"exact-prompt",since:123});
    assert.deepEqual(result.names, names);
    const query = new URL(path,"http://localhost").searchParams;
    assert.equal(query.get("sort"), sort); assert.equal(query.get("prefix"), "A%_");
    assert.equal(query.get("prompt_id"), "exact-prompt"); assert.equal(query.get("since"), "123");
    rows = [second, first];
    await assert.rejects(client.readMediaPage({sort}), /requested sort/);
    rows = [first, second];
  }
  await assert.rejects(client.readMediaPage({since:Infinity}), RangeError);
});

function section({ revision = 7, hasMore = false } = {}) {
  const artifact = summary();
  return {
    provider_id: "product-artifact-store",
    page: {
      after_artifact_id: null,
      next_artifact_id: ARTIFACT_ID,
      has_more: hasMore,
      requested_limit: 24
    },
    artifacts: [artifact],
    health: {
      provider_id: "product-artifact-store",
      state: "available",
      freshness: "current",
      completeness: hasMore ? "partial" : "complete",
      observed_at_ns: 1_700_000_000_000_000_001,
      safe_error_code: null
    },
    watermark: {
      provider_id: "product-artifact-store",
      page: { after: null, next: ARTIFACT_ID, has_more: hasMore },
      generation: null,
      revision,
      sequence: null,
      change_token: null,
      items: [{
        item_id: ARTIFACT_ID,
        generation: null,
        revision: null,
        sequence: null,
        change_token: DIGEST
      }]
    }
  };
}

function detail() {
  return {
    manifest: {
      ...summary(),
      relative_path: `blobs/sha256/aa/${DIGEST}`,
      provenance: { engine: "test" },
      metadata: { label: "sample" }
    },
    curation: {
      schema_version: 1,
      artifact_id: ARTIFACT_ID,
      revision: 0,
      change_token: "b".repeat(64),
      present: false,
      tags: [],
      collections: [],
      notes: "",
      pinned: false,
      updated_at_ns: null
    },
    transfer: {
      remote_content_path: `/api/v1/artifacts/${encodeURIComponent(ARTIFACT_ID)}/content`,
      in_process_ranges_available: true,
      remote_ranges_available: true,
      remote_binary_available: true,
      remote_binary_accept: "application/octet-stream",
      remote_binary_range_header: "bytes",
      maximum_binary_range_bytes: 64 * 1024 * 1024,
      maximum_range_bytes: 1024 * 1024,
      range_end_semantics: "exclusive",
      etag: `"${DIGEST}"`,
      size_bytes: 12
    }
  };
}

function curationState({
  revision = 0,
  changeToken = "b".repeat(64),
  desired = { tags: [], collections: [], notes: "", pinned: false },
  updatedAtNs = null
} = {}) {
  const present = desired.pinned || desired.notes.length > 0 || desired.tags.length > 0 || desired.collections.length > 0;
  return {
    schema_version: 1,
    artifact_id: ARTIFACT_ID,
    revision,
    change_token: changeToken,
    present,
    tags: [...desired.tags],
    collections: [...desired.collections],
    notes: desired.notes,
    pinned: desired.pinned,
    updated_at_ns: updatedAtNs
  };
}

function curationEffects({ applied = false, changed = 0, created = 0, removed = 0 } = {}) {
  return {
    curation_mutated: applied && changed > 0,
    curation_rows_changed: applied ? changed : 0,
    retention_references_created: applied ? created : 0,
    retention_references_removed: applied ? removed : 0,
    immutable_manifest_mutated: false,
    artifact_inventory_mutated: false,
    artifact_bytes_written: false,
    process_started: false,
    network_used: false
  };
}

function curationPreview(desired) {
  return {
    schema_version: 1,
    action: "curation_preview",
    applied: false,
    replayed: false,
    artifact_inventory_revision: 7,
    curation_revision: 0,
    items: [{
      artifact_id: ARTIFACT_ID,
      current: curationState(),
      desired,
      would_change: true,
      next_revision: 1,
      next_change_token: "c".repeat(64)
    }],
    effects: curationEffects()
  };
}

function curationReceipt(desired, idempotencyKey) {
  return {
    schema_version: 1,
    action: "curation_apply",
    applied: true,
    idempotency_key: idempotencyKey,
    replayed: false,
    artifact_inventory_revision: 7,
    curation_revision: 1,
    items: [{
      artifact_id: ARTIFACT_ID,
      prior_revision: 0,
      state: curationState({
        revision: 1,
        changeToken: "c".repeat(64),
        desired,
        updatedAtNs: 1_700_000_000_000_000_000
      }),
      changed: true,
      pin_reference_created: true,
      pin_reference_removed: false
    }],
    effects: curationEffects({ applied: true, changed: 1, created: 1 })
  };
}

class FakeApplicationClient {
  constructor(results) {
    this.results = [...results];
    this.calls = [];
  }

  async invoke(path, options) {
    this.calls.push({ path, options });
    const value = this.results.shift();
    if (value instanceof Error) throw value;
    return value;
  }
}

function mediaPage(overrides = {}) {
  return {
    schema_version: 1, artifact_inventory_revision: 7, curation_revision: 2,
    artifacts: [summary()], has_more: false, next_after_artifact_id: null,
    ...overrides
  };
}

test("searches the full media collection with bounded paging and caller filters", async () => {
  const application = new FakeApplicationClient([mediaPage()]);
  const client = new ArtifactClient(application);
  const controller = new AbortController();
  const page = await client.readMediaPage({
    query: " TEST ", family: "text", limit: 4,
    tag: "Favorite", collection: "Outputs", pinned: true,
    expectedArtifactInventoryRevision: 7, expectedCurationRevision: 2,
    signal: controller.signal
  });
  assert.equal(page.artifacts[0].artifact_id, ARTIFACT_ID);
  assert.equal(page.hasMore, false);
  assert.equal(page.curationRevision, 2);
  const url = new URL(application.calls[0].path, "http://ar.invalid");
  assert.equal(url.pathname, "/artifacts/curation");
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    action: "media_page", limit: "4", family: "text", query: "TEST",
    expected_artifact_inventory_revision: "7", expected_curation_revision: "2",
    tag: "Favorite", collection: "Outputs", pinned: "true"
  });
  assert.equal(application.calls.length, 1);
  assert.equal(application.calls[0].options.signal, controller.signal);
});

test("media search rejects broken continuation, mismatched results and stale revisions", async () => {
  for (const [response, request] of [
    [mediaPage({ artifacts: [summary(), summary()] }), {}],
    [mediaPage(), { afterArtifactId: ARTIFACT_ID }],
    [mediaPage(), { query: "missing" }],
    [mediaPage(), { family: "audio" }],
    [mediaPage({ has_more: true, next_after_artifact_id: ARTIFACT_ID }), { limit: 2 }],
    [mediaPage({ next_after_artifact_id: ARTIFACT_ID }), {}],
    [mediaPage(), { expectedArtifactInventoryRevision: 8 }],
    [mediaPage(), { expectedCurationRevision: 3 }]
  ]) {
    await assert.rejects(new ArtifactClient(new FakeApplicationClient([response])).readMediaPage(request), ArtifactClientError);
  }
  const application = new FakeApplicationClient([]);
  const client = new ArtifactClient(application);
  for (const request of [{ query: "x".repeat(513) }, { query: "\u00e9".repeat(257) },
    { query: "line\n" }, { limit: 100 }, { family: "invalid" }, { pinned: "true" }]) {
    await assert.rejects(client.readMediaPage(request));
  }
  assert.equal(application.calls.length, 0);
  const good = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ has_more: true, next_after_artifact_id: ARTIFACT_ID })
  ])).readMediaPage({ limit: 1 });
  assert.equal(good.nextAfterArtifactId, ARTIFACT_ID);
});

test("media title search accepts validated display names but rejects unrelated results", async () => {
  const named = mediaPage({ names: { [ARTIFACT_ID]: "Starlight Homecoming" } });
  const application = new FakeApplicationClient([named]);
  const result = await new ArtifactClient(application).readMediaPage({ query: "starlight" });
  assert.equal(result.artifacts[0].artifact_id, ARTIFACT_ID);
  assert.equal(result.names[ARTIFACT_ID], "Starlight Homecoming");
  assert.equal(new URL(application.calls[0].path, "http://ar.invalid").searchParams.get("query"), "starlight");
  await assert.rejects(new ArtifactClient(new FakeApplicationClient([named])).readMediaPage({ query: "missing" }), ArtifactClientError);
  await assert.rejects(new ArtifactClient(new FakeApplicationClient([
    mediaPage({ names: { [ARTIFACT_ID]: ["starlight"] } })
  ])).readMediaPage({ query: "starlight" }), /media names do not match/);
});

test("media page accepts newest ordering with nanosecond rounding and rejects duplicates", async () => {
  const newer = summary({ created_at_ns: 1_700_000_000_000_001_024 });
  const tiedId = `sha256:${"b".repeat(64)}`;
  const tied = summary({ artifact_id: tiedId, sha256: "b".repeat(64),
    created_at_ns: 1_700_000_000_000_000_001 });
  const page = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [newer, tied], has_more: true,
      next_after_artifact_id: tiedId })
  ])).readMediaPage({ limit: 2 });
  assert.deepEqual(page.artifacts.map((item) => item.artifact_id), [ARTIFACT_ID, tiedId]);
  // These distinct nanosecond values round to one JS number. Identity order
  // must not override the server's exact timestamp order.
  const rounded = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [summary({ created_at_ns: 1_700_000_000_000_000_002 }),
      summary({ artifact_id: tiedId, sha256: "b".repeat(64),
        created_at_ns: 1_700_000_000_000_000_001 })] })
  ])).readMediaPage({ limit: 2 });
  assert.equal(rounded.artifacts.length, 2);
  await assert.rejects(new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [tied, newer] })
  ])).readMediaPage({ limit: 2 }), ArtifactClientError);
  await assert.rejects(new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [newer, newer] })
  ])).readMediaPage({ limit: 2 }), ArtifactClientError);
});

test("a media type with parameters is accepted and its family comes from type/subtype", () => {
  for (const [value, family] of [
    ["text/plain; charset=utf-8", "text"], ["Text/Plain ;charset=\"a b\"", "text"],
    ["text/plain;", "text"], ["image/png", "image"], ["audio/wav; codecs=1", "audio"],
    ["video/mp4; codecs=\"avc1.42E01E, mp4a.40.2\"", "video"],
    ["application/json; charset=utf-8", "data"], ["application/vnd.example+xml; a=b; c=d", "data"],
    ["application/x-subrip; charset=utf-8", "text"], ["font/woff2", "other"],
    [`text/${"a".repeat(250)}`, "text"]
  ]) assert.equal(artifactMediaFamily(value), family, value);
  for (const value of [
    undefined, null, 5, {}, ["text/plain"], "", "plain", "text plain", ";charset=utf-8/x",
    "text/plain\n", "text/plain; charset=utf-8\n", "text/plain;\0", "text/plain; a=\u007f", "text/plain; a=\t1",
    "text/pl ain", " text/plain", "text /plain", "text/plain charset=utf-8", "text/plain ; a=b",
    `text/${"a".repeat(251)}`, `text/plain; ${"a".repeat(255)}`,
    // The server stores printable ASCII only, so the page refuses everything else.
    "image/pnég", "text/plain; name=ü.txt", "text/plain; a= ", "tеxt/plain", "text/plain; a=😀"
  ]) assert.throws(() => artifactMediaFamily(value), ArtifactClientError, String(JSON.stringify(value)));
});

test("the bare media type drops parameters and case so lookups by type still work", () => {
  for (const [value, bare] of [
    ["text/plain; charset=utf-8", "text/plain"], ["Application/JSON ;x=1", "application/json"],
    ["image/png", "image/png"], ["application/json;", "application/json"], ["audio/wav; codecs=1; a=\"b c\"", "audio/wav"]
  ]) assert.equal(artifactBareMediaType(value), bare, value);
  for (const value of [undefined, null, 5, {}]) assert.equal(artifactBareMediaType(value), "");
  // A caller can look up by the bare type after the value passed validation.
  const extensions = { "text/plain": "txt", "application/json": "json" };
  assert.equal(extensions[artifactBareMediaType("text/plain; charset=utf-8")], "txt");
  assert.equal(extensions[artifactBareMediaType("application/json; charset=utf-8")], "json");
});

test("the Library family filter follows the server rule while captions still read as text", async () => {
  // product_artifacts.py filters on the part before "/": application/* is "data", others unknown are "other".
  assert.equal(artifactMediaFamily("application/x-subrip"), "text");
  const subrip = summary({ media_type: "application/x-subrip" });
  const json = summary({ artifact_id: `sha256:${"b".repeat(64)}`, sha256: "b".repeat(64), created_at_ns: 5,
    media_type: "application/json; charset=utf-8" });
  const font = summary({ artifact_id: `sha256:${"c".repeat(64)}`, sha256: "c".repeat(64), created_at_ns: 4,
    media_type: "font/woff2" });
  const read = (artifacts, family, names) => new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts, ...(names ? { names } : {}) })
  ])).readMediaPage({ family, limit: 24 });
  // A correct server page for "data" holds the caption file next to other application/* files.
  assert.deepEqual((await read([subrip, json], "data")).artifacts.map((item) => item.media_type),
    ["application/x-subrip", "application/json; charset=utf-8"]);
  assert.deepEqual((await read([font], "other")).artifacts.length, 1);
  assert.equal((await read([summary()], "text")).artifacts.length, 1);
  assert.equal((await read([summary({ media_type: "text/plain; charset=utf-8" })], "text")).artifacts.length, 1);
  // The server never lists captions as text, so such a page is still refused.
  await assert.rejects(read([subrip], "text"), /family filter/);
  await assert.rejects(read([json], "text"), /family filter/);
  await assert.rejects(read([json], "other"), /family filter/);
  await assert.rejects(read([font], "data"), /family filter/);
});

test("a project text file with a charset parameter is listed, shown in detail and in the product state", async () => {
  const textType = "text/plain; charset=utf-8";
  const page = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [summary({ media_type: textType })] })
  ])).readMediaPage({ family: "text" });
  assert.equal(page.artifacts[0].media_type, textType);
  assert.deepEqual(page.skipped, []);
  const value = detail();
  value.manifest.media_type = textType;
  assert.equal((await new ArtifactClient(new FakeApplicationClient([value])).readDetail(ARTIFACT_ID)).manifest.media_type, textType);
  const state = section();
  state.artifacts[0].media_type = textType;
  assert.equal(validateArtifactPage(state, { afterArtifactId: null, limit: 24 }).artifacts[0].media_type, textType);
});

test("one bad media item is left out and reported while the others are still returned", async () => {
  const id = (letter) => `sha256:${letter.repeat(64)}`;
  const item = (letter, created, overrides = {}) => summary({
    artifact_id: id(letter), sha256: letter.repeat(64), created_at_ns: created, ...overrides
  });
  const good = item("a", 40, { media_type: "image/png" });
  const badType = item("b", 30, { media_type: "text plain" });
  const text = item("c", 20, { media_type: "text/plain; charset=utf-8" });
  const badProducer = item("d", 10, { producer: "bad producer" });
  const names = { [id("a")]: "A.png", [id("b")]: "B.txt", [id("c")]: "C.txt", [id("d")]: "D.txt" };
  const result = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [good, badType, text, badProducer], names })
  ])).readMediaPage({ limit: 24 });
  assert.deepEqual(result.artifacts.map((entry) => entry.artifact_id), [id("a"), id("c")]);
  assert.deepEqual(result.names, { [id("a")]: "A.png", [id("c")]: "C.txt" });
  assert.deepEqual(result.skipped.map((entry) => entry.index), [1, 3]);
  assert.equal(describeSkippedMediaItems(result.skipped),
    "2 items could not be shown: media_type is invalid; item.producer is invalid.");
  assert.equal(describeSkippedMediaItems(result.skipped.slice(0, 1)), "1 item could not be shown: media_type is invalid.");
  assert.equal(describeSkippedMediaItems([]), "");
  assert.equal(describeSkippedMediaItems(
    ["a", "b", "c", "d", "e"].map((reason, index) => ({ index, reason }))),
    "5 items could not be shown: a; b; c; and 2 more problems.");

  // A page where nothing can be shown still answers, with the reason.
  const none = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [badType, badProducer], names: { [id("b")]: "B", [id("d")]: "D" } })
  ])).readMediaPage({ limit: 24 });
  assert.equal(none.artifacts.length, 0);
  assert.equal(none.skipped.length, 2);

  // The cursor is the last item the server sent, even when that item is the one left out.
  const more = await new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [good, badType], has_more: true, next_after_artifact_id: id("b") })
  ])).readMediaPage({ limit: 2 });
  assert.equal(more.nextAfterArtifactId, id("b"));
  assert.deepEqual(more.artifacts.map((entry) => entry.artifact_id), [id("a")]);
  assert.equal(more.skipped.length, 1);

  // Faults in the response itself still fail the whole page.
  for (const [response, request] of [
    [mediaPage({ schema_version: 2, artifacts: [good, badType] }), {}],
    [mediaPage({ artifacts: [good, badType], extra: true }), {}],
    [mediaPage({ artifacts: [good, badType], has_more: true, next_after_artifact_id: id("a") }), { limit: 2 }],
    [mediaPage({ artifacts: [good, badType], has_more: true, next_after_artifact_id: null }), { limit: 2 }],
    [mediaPage({ artifacts: [good, good, badType] }), {}],
    [mediaPage({ artifacts: [text, good, badType] }), {}],
    [mediaPage({ artifacts: [good, badType], names: { [id("a")]: "A.png" } }), {}],
    [mediaPage({ artifacts: [good, badType, text], names: { [id("a")]: ["A"], [id("b")]: "B", [id("c")]: "C" } }), {}],
    [mediaPage({ artifacts: [good, badType] }), { family: "audio" }],
    [mediaPage({ artifacts: [good, badType] }), { expectedArtifactInventoryRevision: 8 }]
  ]) {
    await assert.rejects(new ArtifactClient(new FakeApplicationClient([response])).readMediaPage(request), ArtifactClientError);
  }
});

test("a left-out media item cannot hide a repeated identity or a cursor that does not advance", async () => {
  const id = (letter) => `sha256:${letter.repeat(64)}`;
  const item = (letter, created, overrides = {}) => summary({
    artifact_id: id(letter), sha256: letter.repeat(64), created_at_ns: created, ...overrides
  });
  const a = item("a", 40);
  const aLeftOut = item("a", 30, { media_type: "text plain" });
  const b = item("b", 20);
  const bLeftOut = item("b", 10, { producer: "bad producer" });
  const read = (artifacts, request = {}, overrides = {}) => new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts, ...overrides })
  ])).readMediaPage({ limit: 24, ...request });
  // The same id twice is a fault of the page whichever copy is shown, whatever the order.
  await assert.rejects(read([a, aLeftOut]), /repeats an artifact identity/);
  await assert.rejects(read([aLeftOut, a]), /repeats an artifact identity/);
  await assert.rejects(read([aLeftOut, item("a", 20, { producer: "bad producer" })]), /repeats an artifact identity/);
  await assert.rejects(read([a, b, bLeftOut]), /repeats an artifact identity/);
  // The page's own cursor may not come back, even as a left-out last item, so Next cannot loop.
  await assert.rejects(read([a, bLeftOut], { afterArtifactId: id("b"), limit: 2 },
    { has_more: true, next_after_artifact_id: id("b") }), /repeats an artifact identity/);
  await assert.rejects(read([aLeftOut], { afterArtifactId: id("a") }), /repeats an artifact identity/);
  await assert.rejects(read([a], { afterArtifactId: id("a") }), /repeats an artifact identity/);
  // A left-out item with its own distinct id is still reported and the cursor still advances.
  const page = await read([a, bLeftOut], { afterArtifactId: id("c"), limit: 2 },
    { has_more: true, next_after_artifact_id: id("b") });
  assert.equal(page.nextAfterArtifactId, id("b"));
  assert.equal(page.skipped.length, 1);
  // Left-out items with no usable id cannot repeat anything, and cannot be mistaken for each other.
  const noId = await read([a, { ...b, artifact_id: "not-an-id" }, null, { ...b, artifact_id: "not-an-id" }]);
  assert.deepEqual(noId.artifacts.map((entry) => entry.artifact_id), [id("a")]);
  assert.equal(noId.skipped.length, 3);
});

test("media names must cover every item the server sent, shown or left out", async () => {
  const id = (letter) => `sha256:${letter.repeat(64)}`;
  const good = summary({ artifact_id: id("a"), sha256: "a".repeat(64), created_at_ns: 40 });
  const leftOut = summary({ artifact_id: id("b"), sha256: "b".repeat(64), created_at_ns: 30, media_type: "text plain" });
  const read = (names) => new ArtifactClient(new FakeApplicationClient([
    mediaPage({ artifacts: [good, leftOut], names })
  ])).readMediaPage({ limit: 24 });
  const accepted = await read({ [id("a")]: "A", [id("b")]: "B" });
  assert.deepEqual(accepted.names, { [id("a")]: "A" });
  assert.equal(accepted.skipped.length, 1);
  // The count matches, but the left-out item has no name and an unrelated key stands in for it.
  await assert.rejects(read({ [id("a")]: "A", unrelated: "X" }), /media names do not match/);
  await assert.rejects(read({ [id("a")]: "A", [id("c")]: "C" }), /media names do not match/);
  await assert.rejects(read({ [id("a")]: "A", [id("b")]: ["B"] }), /media names do not match/);
  await assert.rejects(read({ [id("a")]: "A", [id("b")]: 7 }), /media names do not match/);
  await assert.rejects(read({ [id("a")]: "A", [id("b")]: "x".repeat(2049) }), /media names do not match/);
  assert.equal((await read({ [id("a")]: "A", [id("b")]: "x".repeat(2048) })).skipped.length, 1);
  await assert.rejects(read({ [id("a")]: "A" }), /media names do not match/);
});

test("a valid media type gives its bare type and anything else gives null", () => {
  for (const [value, bare] of [
    ["audio/wav; codecs=pcm", "audio/wav"], ["Audio/WAV ;x=1", "audio/wav"], ["text/plain", "text/plain"]
  ]) assert.equal(validArtifactMediaType(value), bare, value);
  for (const value of [undefined, null, 5, "", "audio", "audio wav", " audio/wav", "audio/wav\n", "audio/wav; x=é", `a/${"b".repeat(254)}`]) {
    assert.equal(validArtifactMediaType(value), null, String(JSON.stringify(value)));
  }
});

test("reads one exact bounded artifact page without accumulating another catalog", async () => {
  const application = new FakeApplicationClient([{ schema_version: 1, artifacts: section() }]);
  const client = new ArtifactClient(application);
  const controller = new AbortController();

  const page = await client.readPage({ limit: 24, signal: controller.signal });

  assert.equal(page.artifacts[0].artifact_id, ARTIFACT_ID);
  assert.equal(page.watermark.revision, 7);
  assert.equal(application.calls.length, 1);
  assert.equal(
    application.calls[0].path,
    "/product/state?operations_limit=1&artifacts_limit=24&supplemental_provider=orchestrator-graph&supplemental_limit=1"
  );
  assert.equal(application.calls[0].options.signal, controller.signal);
});

test("rejects a continuation when the artifact inventory revision changed", async () => {
  assert.throws(
    () => validateArtifactPage(section({ revision: 8 }), {
      afterArtifactId: null,
      limit: 24,
      expectedRevision: 7
    }),
    (error) => error instanceof ArtifactClientError && error.code === "artifacts.client_inventory_changed"
  );
});

test("binds exact artifact detail and native same-origin content path", async () => {
  const application = new FakeApplicationClient([detail()]);
  const client = new ArtifactClient(application);

  const value = await client.readDetail(ARTIFACT_ID);

  assert.equal(value.manifest.producer, "agent-rocko.test");
  assert.equal(application.calls[0].path, `/artifacts/${encodeURIComponent(ARTIFACT_ID)}`);
  assert.equal(
    client.nativeContentPath(ARTIFACT_ID),
    `/api/ui/v1/artifacts/${encodeURIComponent(ARTIFACT_ID)}/content`
  );
  assert.equal(nativeArtifactContentPath(ARTIFACT_ID), client.nativeContentPath(ARTIFACT_ID));
});

test("reads only the bounded text prefix and propagates caller abort ownership", async () => {
  const content = Buffer.from("hello world!", "utf8");
  const application = new FakeApplicationClient([{
    schema_version: 1,
    artifact_id: ARTIFACT_ID,
    sha256: DIGEST,
    media_type: "text/plain",
    start: 0,
    end_exclusive: 12,
    size_bytes: 12,
    complete: true,
    content_encoding: "base64",
    content: content.toString("base64")
  }]);
  const client = new ArtifactClient(application);
  const controller = new AbortController();

  const preview = await client.readTextPreview(ARTIFACT_ID, {
    sizeBytes: 12,
    signal: controller.signal
  });

  assert.deepEqual(preview, { text: "hello world!", truncated: false });
  assert.equal(
    application.calls[0].path,
    `/artifacts/${encodeURIComponent(ARTIFACT_ID)}/content?start=0&end_exclusive=12`
  );
  assert.equal(application.calls[0].options.signal, controller.signal);
  assert.equal(artifactMediaFamily("image/png"), "image");
  assert.throws(() => artifactMediaFamily("image/svg+xml\n"), ArtifactClientError);
});

test("previews then applies one exact full desired curation state", async () => {
  const desired = {
    tags: ["Favorite"],
    collections: ["First Outputs"],
    notes: "Review\nthis output",
    pinned: true
  };
  const idempotencyKey = "media-curation-one";
  const application = new FakeApplicationClient([
    curationPreview(desired),
    curationReceipt(desired, idempotencyKey)
  ]);
  const client = new ArtifactClient(application);
  const controller = new AbortController();

  const preview = await client.previewCuration({
    items: [{
      artifactId: ARTIFACT_ID,
      expectedRevision: 0,
      expectedChangeToken: "b".repeat(64),
      desired: {
        tags: [" Favorite ", "favorite"],
        collections: ["First Outputs"],
        notes: "Review\r\nthis output",
        pinned: true
      }
    }],
    signal: controller.signal
  });
  const receipt = await client.applyCuration({
    preview,
    idempotencyKey,
    signal: controller.signal
  });

  assert.equal(receipt.items[0].state.revision, 1);
  assert.equal(receipt.effects.retention_references_created, 1);
  assert.deepEqual(application.calls.map((call) => call.path), [
    "/artifacts/actions",
    "/artifacts/actions"
  ]);
  assert.deepEqual(application.calls[0].options.body, {
    action: "curation_preview",
    items: [{
      artifact_id: ARTIFACT_ID,
      expected_revision: 0,
      expected_change_token: "b".repeat(64),
      desired
    }]
  });
  assert.deepEqual(application.calls[1].options.body, {
    action: "curation_apply",
    items: application.calls[0].options.body.items,
    idempotency_key: idempotencyKey
  });
  assert.equal(application.calls[0].options.method, "POST");
  assert.equal(application.calls[1].options.method, "POST");
  assert.equal(application.calls[0].options.signal, controller.signal);
  assert.equal(application.calls[1].options.signal, controller.signal);
});

test("rejects curation response drift and cannot apply without a valid preview proof", async () => {
  const desired = { tags: ["Favorite"], collections: [], notes: "", pinned: false };
  const drifted = curationPreview(desired);
  drifted.items[0].current.revision = 1;
  const application = new FakeApplicationClient([drifted]);
  const client = new ArtifactClient(application);

  await assert.rejects(
    client.previewCuration({
      items: [{
        artifactId: ARTIFACT_ID,
        expectedRevision: 0,
        expectedChangeToken: "b".repeat(64),
        desired
      }]
    }),
    ArtifactClientError
  );
  await assert.rejects(
    client.applyCuration({ preview: {}, idempotencyKey: "must-not-run" }),
    ArtifactClientError
  );
  assert.equal(application.calls.length, 1);
});

test("rejects duplicate identities and oversized curation text before transport", async () => {
  const application = new FakeApplicationClient([]);
  const client = new ArtifactClient(application);
  const base = {
    artifactId: ARTIFACT_ID,
    expectedRevision: 0,
    expectedChangeToken: "b".repeat(64),
    desired: { tags: [], collections: [], notes: "", pinned: false }
  };

  await assert.rejects(
    client.previewCuration({ items: [base, structuredClone(base)] }),
    /duplicate artifact identities/
  );
  await assert.rejects(
    client.previewCuration({
      items: [{ ...base, desired: { ...base.desired, notes: "x".repeat(4097) } }]
    }),
    /exceeds its bound/
  );
  assert.equal(application.calls.length, 0);
});

test("verifies integrity and deletes only with the exact artifact confirmation", async () => {
  const manifest = detail().manifest;
  const application = new FakeApplicationClient([
    { verified: true, manifest },
    { deleted: true, artifact_id: ARTIFACT_ID }
  ]);
  const client = new ArtifactClient(application);

  const verified = await client.verify(ARTIFACT_ID);
  assert.equal(verified.verified, true);
  assert.equal(verified.manifest.artifact_id, ARTIFACT_ID);
  await assert.rejects(
    client.deleteArtifact(ARTIFACT_ID, { confirmation: "yes" }),
    /confirmation must equal/
  );
  const deleted = await client.deleteArtifact(ARTIFACT_ID, {
    confirmation: `delete:${ARTIFACT_ID}`
  });

  assert.deepEqual(deleted, { deleted: true, artifactId: ARTIFACT_ID });
  assert.deepEqual(application.calls.map((call) => call.options.body), [
    { action: "verify", artifact_id: ARTIFACT_ID },
    { action: "delete", artifact_id: ARTIFACT_ID, confirmation: `delete:${ARTIFACT_ID}` }
  ]);
});

test("reads a server-filtered curation page with its two-part revision proof", async () => {
  const curated = curationState({
    revision: 2,
    changeToken: "9".repeat(64),
    desired: {
      tags: ["Favorite"],
      collections: ["First Outputs"],
      notes: "reviewed",
      pinned: true
    },
    updatedAtNs: 20
  });
  const application = new FakeApplicationClient([{
    schema_version: 1,
    artifact_inventory_revision: 7,
    curation_revision: 3,
    entries: [{ manifest: detail().manifest, curation: curated }],
    next_after_artifact_id: null,
    has_more: false
  }]);
  const client = new ArtifactClient(application);

  const page = await client.readCurationPage({
    limit: 24,
    tag: "Favorite",
    collection: "First Outputs",
    pinned: true
  });

  assert.equal(page.artifactInventoryRevision, 7);
  assert.equal(page.curationRevision, 3);
  assert.equal(page.entries[0].manifest.artifact_id, ARTIFACT_ID);
  const url = new URL(application.calls[0].path, "http://local");
  assert.equal(url.pathname, "/artifacts/curation");
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    action: "curation_page",
    limit: "24",
    tag: "Favorite",
    collection: "First Outputs",
    pinned: "true"
  });
});

test("export bundles validate exact membership and ZIP identity", async () => {
  const calls = [];
  const other = `sha256:${"c".repeat(64)}`;
  const bundleDigest = "d".repeat(64);
  const member = (id) => ({ name: `0001-${id.slice(7, 23)}.png`, artifact_id: id, sha256: id.slice(7), media_type: "image/png", size_bytes: 12 });
  const base = {
    artifact: { ...detail().manifest, artifact_id: `sha256:${bundleDigest}`, sha256: bundleDigest, media_type: "application/zip",
      relative_path: `blobs/sha256/dd/${bundleDigest}` },
    file_name: "agent-rocko-export-1.zip", member_count: 2, member_bytes: 24, members: [member(ARTIFACT_ID), member(other)]
  };
  let response = base;
  const client = new ArtifactClient({ invoke: async (path, options) => { calls.push({ path, ...options }); return response; } });
  const result = await client.exportBundle({ artifactIds: [ARTIFACT_ID, other] });
  assert.equal(result.bundle.media_type, "application/zip");
  assert.equal(result.fileName, "agent-rocko-export-1.zip");
  assert.deepEqual(calls[0].body, { action: "export_bundle", artifact_ids: [ARTIFACT_ID, other] });
  assert.equal(calls[0].path, "/artifacts/actions");
  await client.exportBundle({ artifactIds: [ARTIFACT_ID, other], maxTotalBytes: 1024 ** 3 });
  assert.equal(calls.at(-1).body.max_total_bytes, 1024 ** 3);
  await assert.rejects(client.exportBundle({ artifactIds: [ARTIFACT_ID], maxTotalBytes: 11 * 1024 ** 3 }), TypeError);
  assert.ok(calls[0].timeoutMs >= 600000, "exports get a long timeout");
  for (const patch of [{ member_count: 1 }, { members: [member(other), member(ARTIFACT_ID)] }, { file_name: "../x.zip" },
    { artifact: { ...base.artifact, media_type: "text/plain" } }, { member_bytes: 25 }, { extra: true }]) {
    response = { ...base, ...patch };
    await assert.rejects(client.exportBundle({ artifactIds: [ARTIFACT_ID, other] }), ArtifactClientError);
  }
  const count = calls.length;
  await assert.rejects(client.exportBundle({ artifactIds: [] }), TypeError);
  await assert.rejects(client.exportBundle({ artifactIds: [ARTIFACT_ID, ARTIFACT_ID] }), TypeError);
  assert.equal(calls.length, count);
});

test("storage cleanup previews never claim effects and apply reports exact outcomes", async () => {
  const calls = [];
  const candidate = { artifact_id: ARTIFACT_ID, size_bytes: 12, created_at_ns: 1_700_000_000_000_000_000, media_type: "image/png", reason: "older_than" };
  const plan = { schema_version: 1, artifact_inventory_revision: 4, criteria: { older_than_days: 30, max_total_gb: null },
    media_count: 3, media_total_bytes: 40, candidates: [candidate], candidate_bytes: 12, total_after_bytes: 28,
    kept: { referenced: 1, lineage_parent: 1 }, truncated: false, within_budget_after: true, mutates: false };
  let response = plan;
  const client = new ArtifactClient({ invoke: async (path, options) => { calls.push({ path, ...options }); return response; } });
  assert.equal((await client.retentionPreview({ olderThanDays: 30 })).candidates.length, 1);
  assert.deepEqual(calls[0].body, { action: "retention_preview", older_than_days: 30 });
  response={...plan,candidates:[{...candidate,display_name:"Lighthouse storyboard"}]};
  assert.equal((await client.retentionPreview({olderThanDays:30})).candidates[0].display_name,"Lighthouse storyboard");
  response = { ...plan, criteria: { ...plan.criteria, category: "browser" } };
  await client.retentionPreview({ olderThanDays: 30, category: "browser" });
  assert.equal(calls.at(-1).body.category, "browser");
  await assert.rejects(client.retentionPreview({ olderThanDays: 30, category: "image" }), ArtifactClientError);
  for (const patch of [{ mutates: true }, { candidate_bytes: 13 }, { candidates: [{ ...candidate, reason: "pinned" }] },
    { candidates: [candidate, candidate], candidate_bytes: 24, total_after_bytes: 16 },
    { total_after_bytes: 40 }, { within_budget_after: "yes" },
    { criteria: { older_than_days: 0, max_total_gb: null } }]) {
    response = { ...plan, ...patch };
    await assert.rejects(client.retentionPreview({ olderThanDays: 30 }), ArtifactClientError);
  }
  await assert.rejects(client.retentionPreview({}), TypeError);
  await assert.rejects(client.retentionPreview({ olderThanDays: -1 }), TypeError);
  const applied = { schema_version: 1, deleted_count: 1, freed_bytes: 12,
    results: [{ artifact_id: ARTIFACT_ID, deleted: true, reason: "deleted", size_bytes: 12 }] };
  response = applied;
  assert.equal((await client.retentionApply({ artifactIds: [ARTIFACT_ID] })).deleted_count, 1);
  assert.deepEqual(calls.at(-1).body, { action: "retention_apply", artifact_ids: [ARTIFACT_ID] });
  for (const patch of [{ deleted_count: 0 }, { results: [{ artifact_id: ARTIFACT_ID, deleted: true, reason: "retained" }] },
    { results: [] }, { freed_bytes: 24 }, { schema_version: 2 }, { give_back: null }, { give_back: { words: 7 } }, { other: 1 }]) {
    response = { ...applied, ...patch };
    await assert.rejects(client.retentionApply({ artifactIds: [ARTIFACT_ID] }), ArtifactClientError);
  }
  // The server's offer to give the freed space back to Windows comes only when it is worth it.
  response = { ...applied, give_back: { disk: "app", can_come_back_bytes: 6 * 1024 ** 3, minutes: 3, words: "About 6.0 GB can now be given back." } };
  assert.equal((await client.retentionApply({ artifactIds: [ARTIFACT_ID] })).give_back.minutes, 3);
});
