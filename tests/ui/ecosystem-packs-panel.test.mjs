import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

test("ecosystem-packs-panel renders 5 native packs and executes install, test, and remove", async () => {
  const sourcePath = new URL("../../src/agent_rocko/ui/ecosystem-packs-panel.js", import.meta.url);
  const source = readFileSync(sourcePath, "utf8");
  for (const forbidden of ["innerHTML", "eval(", "new Function", ".onclick"]) {
    assert.ok(!source.includes(forbidden), `Forbidden pattern found: ${forbidden}`);
  }
  const { createEcosystemPacksPanel } = await import(
    "data:text/javascript;base64," + Buffer.from(source, "utf8").toString("base64")
  );

  class Element {
    constructor(tag, document) {
      this.tag = tag;
      this.ownerDocument = document;
      this.children = [];
      this.listeners = {};
      this.attributes = {};
      this.dataset = {};
      this.textContent = "";
      this.className = "";
      this.disabled = false;
      this.checked = false;
      this.type = "";
      this.href = "";
    }
    append(...nodes) {
      this.children.push(...nodes);
    }
    replaceChildren(...nodes) {
      this.children = [...nodes];
    }
    setAttribute(name, value) {
      this.attributes[name] = value;
    }
    addEventListener(name, handler) {
      this.listeners[name] = handler;
    }
    querySelectorAll(tag) {
      return this.children.flatMap((child) => [
        ...(child.tag === tag ? [child] : []),
        ...child.querySelectorAll(tag)
      ]);
    }
    click() {
      assert.equal(this.disabled, false, `Attempted to click disabled button ${this.textContent}`);
      this.listeners.click?.();
    }
  }

  const doc = {
    createElement(tag) {
      return new Element(tag, this);
    }
  };
  const root = new Element("div", doc);
  const tick = () => new Promise((resolve) => setImmediate(resolve));

  const makePack = (pack_id, name, repository, license, installed = false) => ({
    schema_version: 1,
    pack_id,
    name,
    repository,
    description: `${name} description.`,
    license,
    opt_in: true,
    license_verified: installed,
    installed,
    version: installed ? "v1.0.0" : null,
    entrypoint: installed ? "bin/tool" : null,
    preflight: { ready: installed, status: installed ? "ready" : "not_installed" }
  });

  let currentPacks = [
    makePack("audio.overtone", "Overtone", "fakerybakery/overtone", "Apache-2.0"),
    makePack("research.agent_reach", "Agent-Reach", "Panniantong/Agent-Reach", "MIT"),
    makePack("research.magic_scraper", "Magic Scraper", "Abomination81/magic-scraper", "MIT"),
    makePack("browser.blood_browser", "Blood Browser", "context-dot-dev/blood-browser", "MIT"),
    makePack("computer_use.noca", "NVIDIA NOCA", "NVIDIA/NOCA", "Apache-2.0")
  ];

  const requests = [];
  const client = {
    async invoke(path, options = {}) {
      requests.push({ path, method: options.method || "GET", body: options.body || null, timeoutMs: options.timeoutMs });
      if (path === "/orchestrators?action=ecosystem_packs_list") {
        return { schema_version: 1, packs: structuredClone(currentPacks) };
      }
      if (path === "/orchestrators/actions" && options.method === "POST") {
        const { action, pack_id, accept_license } = options.body;
        if (action === "ecosystem_pack_install") {
          assert.equal(accept_license, true);
          currentPacks = currentPacks.map((p) =>
            p.pack_id === pack_id ? makePack(p.pack_id, p.name, p.repository, p.license, true) : p
          );
          return {
            schema_version: 1,
            action,
            pack: currentPacks.find((p) => p.pack_id === pack_id),
            packs: structuredClone(currentPacks)
          };
        }
        if (action === "ecosystem_pack_test") {
          return {
            schema_version: 1,
            action,
            ok: true,
            pack_id,
            returncode: 0,
            output: "blood-browser v1.0.0 ok"
          };
        }
        if (action === "ecosystem_pack_remove") {
          currentPacks = currentPacks.map((p) =>
            p.pack_id === pack_id ? makePack(p.pack_id, p.name, p.repository, p.license, false) : p
          );
          return {
            schema_version: 1,
            action,
            pack_id,
            removed: true,
            packs: structuredClone(currentPacks)
          };
        }
      }
      throw new Error(`Unexpected request: ${path}`);
    }
  };

  const mounted = createEcosystemPacksPanel({ panel: () => root, applicationClient: client })();
  await tick();

  // Renders all 5 packs with links, licenses, and Not Installed badges.
  const cards = root.querySelectorAll("article");
  assert.equal(cards.length, 5);
  assert.deepEqual(
    cards.map((c) => c.dataset.packId),
    ["audio.overtone", "research.agent_reach", "research.magic_scraper", "browser.blood_browser", "computer_use.noca"]
  );
  const links = root.querySelectorAll("a");
  assert.equal(links.length, 5);
  assert.equal(links[3].href, "https://github.com/context-dot-dev/blood-browser");
  assert.equal(links[4].href, "https://github.com/NVIDIA/NOCA");

  const cardFor = (id) => root.querySelectorAll("article").find((c) => c.dataset.packId === id);
  const buttonIn = (card, label) => card.querySelectorAll("button").find((b) => b.textContent === label);

  // Install button is disabled until license checkbox is accepted.
  let blood = cardFor("browser.blood_browser");
  assert.equal(buttonIn(blood, "Install").disabled, true);
  assert.equal(buttonIn(blood, "Test").disabled, true);
  assert.equal(buttonIn(blood, "Remove").disabled, true);

  const checkbox = blood.querySelectorAll("input")[0];
  checkbox.checked = true;
  checkbox.listeners.change();
  blood = cardFor("browser.blood_browser");
  assert.equal(buttonIn(blood, "Install").disabled, false);

  // Clicking Install calls ecosystem_pack_install and updates badge to Ready.
  buttonIn(blood, "Install").click();
  await tick();
  assert.deepEqual(requests.at(-1).body, {
    action: "ecosystem_pack_install",
    pack_id: "browser.blood_browser",
    accept_license: true
  });
  blood = cardFor("browser.blood_browser");
  assert.ok(blood.querySelectorAll("span").some((s) => s.textContent === "Ready"));
  assert.equal(buttonIn(blood, "Test").disabled, false);
  assert.equal(buttonIn(blood, "Remove").disabled, false);

  // Clicking Test calls ecosystem_pack_test and renders output.
  buttonIn(blood, "Test").click();
  await tick();
  assert.deepEqual(requests.at(-1).body, {
    action: "ecosystem_pack_test",
    pack_id: "browser.blood_browser"
  });
  blood = cardFor("browser.blood_browser");
  assert.ok(blood.querySelectorAll("pre").some((p) => p.textContent.includes("blood-browser v1.0.0 ok")));

  // Clicking Remove calls ecosystem_pack_remove and restores Not Installed state.
  buttonIn(blood, "Remove").click();
  await tick();
  assert.deepEqual(requests.at(-1).body, {
    action: "ecosystem_pack_remove",
    pack_id: "browser.blood_browser"
  });
  blood = cardFor("browser.blood_browser");
  assert.ok(blood.querySelectorAll("span").some((s) => s.textContent === "Not Installed"));
  assert.equal(buttonIn(blood, "Test").disabled, true);
  assert.equal(buttonIn(blood, "Remove").disabled, true);

  mounted.dispose();
});
