import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";

test("renders inert staging and installs the exact reviewed GitHub plan", async () => {
  const bytes = readFileSync(new URL("../../src/agent_rocko/ui/role-packs-panel.js", import.meta.url));
  const {createRolePacksPanel} = await import("data:text/javascript;base64," + bytes.toString("base64"));
  class Element {
    constructor(tag, document) {
      this.tag = tag;
      this.ownerDocument = document;
      this.children = [];
      this.listeners = {};
      this.dataset = {};
      this.textContent = "";
    }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
    setAttribute() {}
    addEventListener(name, handle) { this.listeners[name] = handle; }
    querySelectorAll(selector) {
      return this.children.flatMap((child) => [
        ...(child.tag === selector ? [child] : []), ...child.querySelectorAll(selector),
      ]);
    }
    click() { assert.ok(!this.disabled); this.listeners.click(); }
  }
  const doc = {createElement(tag) { return new Element(tag, this); }};
  const root = new Element("div", doc);
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  const actions = [];
  const draft = {name: "read-receipt", description: "<script>Craft", allowed_tools: ["tool.schema"],
                 redactions_applied: 0, expected_sha256: "a".repeat(64), procedure: "Read the saved receipt."};
  const commit = "b".repeat(40);
  let completePreflight;
  const pendingPreflight = new Promise((resolve) => { completePreflight = resolve; });
  const preview = {
    manifest: {name: "A pack", version: "1.1.0", recommended_apps: []}, source: {commit_sha: commit},
    recommended_capabilities: [], plan_id: "exact-plan", secret_scan: "passed", lessons: [],
    redactions_applied: 0, skills: [], knowledge: [], install_kind: "upgrade", installed_version: "1.0.0",
  };
  const result = {
    role_packs_seasoning: {mined_pattern_count: 1, curated_lesson_count: 1, existing_skill_count: 0,
                           suggested_version: "1.0.0", last_published_version: null, milestone_threshold: 3},
    role_packs_list: {roles: [{id: "worker", name: "Worker"}], packs: [], github_publish_available: true},
    distill_skills_preview: {candidates: [draft]},
    distill_skills_stage: {status: "candidate_saved", warning_text: "Skill stays inert."},
    role_packs_preflight: pendingPreflight,
    role_packs_install: {pack_id: "some-pack", version: "1.1.0", changes: {preserved: ["one"]}},
  };
  const client = {async invoke(path, options) {
    const params = new URL(path, "https://app.example/").searchParams;
    const data = options.body || Object.fromEntries(params);
    actions.push(data);
    return result[data.action];
  }};
  const mount = createRolePacksPanel({panel: () => root, applicationClient: client,
    getRoles: () => [{id: "worker", name: "Worker"}], getSelectedRole: () => "worker", selectRole: () => {}})();
  const find = (label) => root.querySelectorAll("button").find((element) => element.textContent === label);
  await tick();
  find("Distill Skills from History").click();
  await tick();
  assert.ok(root.querySelectorAll("h3").some((element) => element.textContent === draft.description));
  find("Stage to Skill Inbox").click();
  await tick();
  assert.equal(actions.at(-1).expected_sha256, draft.expected_sha256);
  assert.equal(actions.at(-1).capsule_id, "worker");
  find("Discover & Import").click();
  assert.equal(find("Merge Update"), undefined);
  const sourceField = () => root.querySelectorAll("input").find((element) => element.type === "text" && element.placeholder);
  const source = sourceField();
  source.value = "https://github.com/owner/repo";
  source.listeners.input();
  find("Pre-Flight Preview").click();
  assert.equal(sourceField().disabled, true);
  assert.equal(find("Merge Update"), undefined);
  completePreflight(preview);
  await tick();
  assert.equal(sourceField().disabled, false);
  assert.ok(root.querySelectorAll("dd").some((element) => element.textContent === commit));
  find("Merge Update").click();
  await tick();
  assert.equal(actions.at(-1).plan_id, "exact-plan");
  assert.equal(actions.at(-1).capsule_id, "worker");
  mount.dispose();
});
