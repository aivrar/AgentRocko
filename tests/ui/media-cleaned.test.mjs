import assert from "node:assert/strict";
import test from "node:test";

import { MEDIA_CLEANED_WORDS, nativeArtifactContentPath, nativeArtifactIdOf, watchCleanedMedia } from "../../src/agent_rocko/ui/artifact-client.js";

// storage-keep: a picture, player or video of finished work whose file the keep settings cleaned reads
// "Media cleaned" instead of a broken element; any other failure is left alone.

const GONE = "sha256:" + "a".repeat(64);
const BROKEN = "sha256:" + "b".repeat(64);

function fakeDocument() {
  const listeners = [];
  const parent = { children: [] };
  const element = (tag, src) => {
    const node = { tagName: tag, src, parentNode: parent, dataset: {}, attributes: {},
      getAttribute(name) { return name === "src" ? node.src : null; },
      setAttribute(name, value) { this.attributes[name] = value; },
      replaceWith(other) { parent.children[parent.children.indexOf(node)] = other; other.parentNode = parent; node.parentNode = null; } };
    parent.children.push(node);
    return node;
  };
  return {
    baseURI: "http://127.0.0.1:8080/ui/",
    parent, element,
    createElement: (tag) => ({ tagName: tag.toUpperCase(), dataset: {}, attributes: {}, setAttribute(name, value) { this.attributes[name] = value; } }),
    addEventListener: (name, f, capture) => listeners.push({ name, f, capture }),
    removeEventListener: (name, f) => listeners.splice(listeners.findIndex((l) => l.f === f), 1),
    fire(target) { for (const l of listeners) if (l.name === "error") l.f({ target }); },
    listeners
  };
}

const settle = async () => { for (let i = 0; i < 4; i += 1) await new Promise((r) => setImmediate(r)); };

test("the artifact of a native content path is read back exactly; other paths are not", () => {
  assert.equal(nativeArtifactIdOf(nativeArtifactContentPath(GONE)), GONE);
  assert.equal(nativeArtifactIdOf("http://127.0.0.1:8080" + nativeArtifactContentPath(GONE)), GONE);
  assert.equal(nativeArtifactIdOf("/ui/logo.png"), null);
  assert.equal(nativeArtifactIdOf("/api/ui/v1/artifacts/not-an-id/content"), null);
  assert.equal(nativeArtifactIdOf(""), null);
});

test("a cleaned item's picture becomes a plain note; a failure for another reason stays as it is", async () => {
  const documentRef = fakeDocument();
  const asked = [];
  const client = { async readDetail(id) {
    asked.push(id);
    if (id === GONE) throw Object.assign(new Error("Media cleaned: ..."), { code: "artifacts.cleaned" });
    throw Object.assign(new Error("Artifact was not found"), { code: "artifacts.not_found" });
  } };
  const stop = watchCleanedMedia(client, documentRef);
  assert.equal(documentRef.listeners[0].capture, true, "media errors do not bubble: listen in the capture phase");
  const image = documentRef.element("IMG", nativeArtifactContentPath(GONE));
  const again = documentRef.element("VIDEO", nativeArtifactContentPath(GONE));
  const other = documentRef.element("IMG", nativeArtifactContentPath(BROKEN));
  const logo = documentRef.element("IMG", "/ui/logo.png");
  for (const target of [image, again, other, logo]) documentRef.fire(target);
  await settle();
  const [first, second, third, fourth] = documentRef.parent.children;
  assert.equal(first.textContent, MEDIA_CLEANED_WORDS);
  assert.equal(first.attributes.role, "note");
  assert.equal(second.textContent, MEDIA_CLEANED_WORDS);
  assert.equal(third, other);
  assert.equal(fourth, logo);
  assert.deepEqual(asked, [GONE, BROKEN], "each item is asked about once");
  stop();
  assert.equal(documentRef.listeners.length, 0);
});

test("a player that moved on to another source keeps it; a 'not cleaned' answer is asked again later", async () => {
  const documentRef = fakeDocument();
  let release, gone = false;
  const asked = [];
  const client = { readDetail(id) {
    asked.push(id);
    if (id === GONE && !release) return new Promise((_ok, fail) => { release = () => fail(Object.assign(new Error("x"), { code: "artifacts.cleaned" })); });
    if (id === BROKEN && gone) return Promise.reject(Object.assign(new Error("x"), { code: "artifacts.cleaned" }));
    return Promise.resolve({});
  } };
  watchCleanedMedia(client, documentRef);
  const player = documentRef.element("VIDEO", nativeArtifactContentPath(GONE));
  documentRef.fire(player);
  player.src = nativeArtifactContentPath(BROKEN);  // moved on before the server answered
  release();
  await settle();
  assert.equal(documentRef.parent.children[0], player, "the new source is not replaced by the old one's note");
  const later = documentRef.element("IMG", nativeArtifactContentPath(BROKEN));
  documentRef.fire(later);
  await settle();
  assert.equal(documentRef.parent.children[1], later, "still there: no note");
  gone = true;  // cleaned since
  documentRef.fire(later);
  await settle();
  assert.equal(documentRef.parent.children[1].textContent, MEDIA_CLEANED_WORDS);
  assert.deepEqual(asked, [GONE, BROKEN, BROKEN]);
});
