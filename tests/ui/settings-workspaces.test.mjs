import assert from "node:assert/strict";
import test from "node:test";

import {
  createSettingsWorkspaceLifecycle,
  createSettingsWorkspaceRenderers,
  projectSettingsComponents,
  selectSettingsCapabilities,
  settingsDefinitionsForArea,
  summarizeComponentState
} from "../../src/agent_rocko/ui/settings-workspaces.js";

function capability(id, summary, availability = "available") {
  return {
    capability_id: id,
    summary,
    authorized: true,
    routes: [{ method: "GET", path: `/api/v1/${id.replaceAll(".", "/")}` }],
    required_scopes: [`${id.split(".")[0]}:read`],
    status: { availability }
  };
}

function firstRun() {
  return {
    base_install: "lean",
    explicit_selection_required: true,
    python: { version: "3.14.7", virtual_environment_policy: "none_by_default" },
    offers: [
      {
        id: "engine.vllm",
        display_name: "Local vLLM",
        kind: "inference_engine",
        description: "Optional local model inference engine.",
        installed_status: "absent",
        activation_policy: "on_demand",
        expensive: true,
        requires_build: false,
        target: { qualification_status: "qualified" },
        shared_dependency_groups: ["python.shared"],
        capabilities: ["models.invoke"]
      },
      {
        id: "creator.tts",
        display_name: "Speech engines",
        kind: "creative_engine",
        description: "Optional TTS capability pack.",
        installed_status: "installed",
        activation_policy: "on_demand",
        expensive: false,
        requires_build: false,
        target: { qualification_status: "qualified" },
        shared_dependency_groups: ["python.shared"],
        capabilities: ["tts.invoke"]
      }
    ]
  };
}

function componentState() {
  return {
    revision: 4,
    components: {
      "engine.vllm": { status: "installed" },
      "creator.tts": { status: "update_available" }
    }
  };
}

test("System exposes capacity warnings and isolates unavailable telemetry", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    for (const pressure of ["normal", "warning", "unavailable"]) {
      const root = new FakeNode("main");
      const clients = clientSet();
      const normal = clients.operationsClient.readTelemetryStorage;
      clients.operationsClient.readTelemetryStorage = async (options) => {
        if (pressure === "unavailable") throw new Error("fixture read failed");
        return { ...await normal(options), capacity_pressure: pressure };
      };
      const errors = [];
      const renderers = createSettingsWorkspaceRenderers({ panel: () => root,
        navigate: () => {}, reportError: (...args) => errors.push(args), ...clients });
      const mount = renderers.system();
      await new Promise((resolve) => setImmediate(resolve));
      assert.match(root.textContent, /Telemetry storage/);
      assert.match(root.textContent, /Harness storage/);
      assert.match(root.textContent, /Archived agents count toward capacity/);
      assert.match(root.textContent, /Qualified catalog version changed/);
      if (pressure === "unavailable") {
        assert.match(root.textContent, /Telemetry capacity is unavailable/);
        assert.equal(errors[0][0], "settings.telemetry-storage");
      } else {
        assert.match(root.textContent, pressure === "warning" ? /Near capacity/ : /Within budget/);
        assert.match(root.textContent, /Older records stay searchable/);
        assert.equal(errors.length, 0);
      }
      mount.dispose();
    }
  } finally {
    globalThis.document = previousDocument;
  }
});

test("System says why evidence writes stopped when the ledger check failed", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    for (const ledger of ["failed", "verified"]) {
      const root = new FakeNode("main");
      const clients = clientSet();
      clients.operationsClient.readHarnessStorage = async () => ({
        graph: { capsules: 2, max_capsules: 2048, events: 25, max_events: 1000000, pressure: "normal" },
        artifacts: { reserved_bytes: 512, max_bytes: 2147483648, reserved_files: 3,
          pressure: ledger === "failed" ? "exhausted" : "normal", ledger } });
      const renderers = createSettingsWorkspaceRenderers({ panel: () => root,
        navigate: () => {}, reportError: () => {}, ...clients });
      const mount = renderers.system();
      await new Promise((resolve) => setImmediate(resolve));
      if (ledger === "failed") {
        assert.match(root.textContent, /evidence ledger failed its check, so new evidence writes are stopped/);
        assert.match(root.textContent, /Storage review needed/);
      } else {
        assert.doesNotMatch(root.textContent, /evidence ledger failed/);
      }
      mount.dispose();
    }
  } finally {
    globalThis.document = previousDocument;
  }
});

function clientSet(callLog = []) {
  return {
    operationsClient: {
      async readHarnessStorage() {
        return { graph: { capsules: 2, max_capsules: 2048, events: 25, max_events: 1000000, pressure: "normal" },
          artifacts: { reserved_bytes: 512, max_bytes: 2147483648, reserved_files: 3, pressure: "normal" } };
      },
      async readTelemetryStorage(options) {
        callLog.push(["telemetry-storage", options]);
        return { database_bytes: 1048576, max_database_bytes: 2147483648,
          segment_count: 2, max_segments: 8, max_segment_bytes: 134217728,
          max_events: 100000, capacity_pressure: "normal" };
      }
    },
    apiClient: {
      async discover(options) {
        callLog.push(["discover", options]);
        return {
          api_version: "v1",
          capabilities: [
            capability("models.manage", "Manage local model routes."),
            capability("orchestrators.read", "Read orchestrator authority."),
            capability("tts.invoke", "Create speech.", "degraded")
          ]
        };
      },
      async manifest(options) {
        callLog.push(["manifest", options]);
        return {
          package_version: "2026.09.01",
          openapi: { size_bytes: 1234, sha256: "a".repeat(64) },
          examples: { size_bytes: 456, sha256: "b".repeat(64) },
          schemas: [{ schema_id: "one.json" }]
        };
      }
    },
    componentsClient: {
      async capabilities(options) {
        callLog.push(["component-capabilities", options]);
        return {
          base_is_lean: true,
          one_python_default: true,
          automatic_expensive_work: false,
          native_execution_available: true,
          whole_product_replacement_installation_available: false
        };
      },
      async firstRun(options) {
        callLog.push(["first-run", options]);
        return firstRun();
      },
      async state(options) {
        callLog.push(["state", options]);
        return componentState();
      },
      async updates(options) {
        callLog.push(["updates", options]);
        return {
          automatic_execution: false,
          requirements: [{
            id: "creator.tts",
            action: "update",
            required_version: "2.0.0",
            required_ref: null,
            qualification_status: "qualified",
            reason: "Qualified catalog version changed."
          }]
        };
      }
    },
    settingsClient: {
      async readEffective(options) {
        callLog.push(["settings", options]);
        return {
          scope_revisions: { "app:agent-rocko": 0, "user:user": 0 },
          items: options.area === "advanced" ? [{
            definition: {
              key: "advanced.example",
              area: "advanced",
              title: "Example",
              description: "A real advanced setting.",
              allowed_scopes: ["user"]
            },
            effective_value: true,
            effective_provenance: { scope: { kind: "user", scope_id: "user" } }
          }] : []
        };
      }
    }
  };
}

test("CLI progress refreshes only while active and stops on completion or suspension", async () => {
  const original = { document: globalThis.document, setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout };
  const timers = new Map();
  let timerId = 0;
  globalThis.document = { createElement: (tag) => new FakeNode(tag) };
  globalThis.setTimeout = (callback) => { const id = ++timerId; timers.set(id, callback); return id; };
  globalThis.clearTimeout = (id) => timers.delete(id);
  try {
    const root = new FakeNode("main");
    const clients = clientSet();
    let phase = "downloading";
    let reads = 0;
    clients.componentsClient.updates = async () => {
      reads += 1;
      return { requirements: [], upstream_cli_updates: { schema_version: 2, automatic_installation: false, components: [{
        component_id: "cli.claude", installed_version: phase === "updated" ? "1.0.30" : "1.0.13",
        latest_version: "1.0.30", update_phase: phase, detail: "CLI update", source: "live", checked_at_ns: 123
      }] } };
    };
    const renderers = createSettingsWorkspaceRenderers({ ...clients, panel: () => root, navigate: () => {}, reportError: (c, e) => assert.fail(`${c}: ${e}`) });
    const mounted = renderers.system();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(timers.size, 1);
    assert.match(root.textContent, /Downloading/);
    assert.match(root.textContent, /Claude Code \(SDK\)/);
    phase = "updated";
    const [id, callback] = [...timers][0];
    timers.delete(id);
    callback();
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(root.textContent, /Installed 1\.0\.30/);
    assert.equal(timers.size, 0);
    assert.equal(reads, 2);
    mounted.dispose();
    phase = "downloading";
    const second = renderers.system();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(timers.size, 1);
    second.suspend();
    assert.equal(timers.size, 0);
    second.dispose();
  } finally {
    Object.assign(globalThis, original);
  }
});

test("capability and component projections are bounded and preserve authority truth", () => {
  const catalog = {
    capabilities: [
      capability("models.manage", "Model authority"),
      capability("tts.invoke", "Speech authority"),
      capability("orchestrators.read", "Agent authority", "degraded")
    ]
  };
  const intelligence = selectSettingsCapabilities(catalog, ["model", "orchestrator"], 2);
  assert.deepEqual(intelligence.items.map((item) => item.capability_id), [
    "models.manage",
    "orchestrators.read"
  ]);
  assert.equal(intelligence.omitted, 0);
  assert.throws(() => selectSettingsCapabilities(catalog, [], 49), /limit/);

  const models = projectSettingsComponents(firstRun(), componentState(), ["model"]);
  assert.equal(models.total, 1);
  assert.deepEqual(models.items[0], {
    id: "engine.vllm",
    displayName: "Local vLLM",
    kind: "inference_engine",
    description: "Optional local model inference engine.",
    installedStatus: "installed",
    activationPolicy: "on_demand",
    expensive: true,
    requiresBuild: false,
    qualificationStatus: "qualified",
    sharedDependencyGroups: ["python.shared"]
  });
});

test("settings and component summaries do not invent missing data", () => {
  assert.deepEqual(settingsDefinitionsForArea({ items: [] }, "creation"), []);
  const definitions = settingsDefinitionsForArea({
    items: [{
      definition: {
        key: "creation.voice",
        area: "creation",
        title: "Voice",
        description: "Default voice",
        allowed_scopes: ["user", "project"]
      },
      effective_value: "voice-one",
      effective_provenance: { scope: { kind: "user", scope_id: "user" } }
    }]
  }, "creation");
  assert.equal(definitions[0].hasEffectiveValue, true);
  assert.deepEqual(definitions[0].allowedScopes, ["user", "project"]);
  assert.deepEqual(summarizeComponentState(componentState()), {
    total: 2,
    counts: { installed: 1, update_available: 1 }
  });
});

test("request lifecycle aborts superseded and hidden reads and suppresses stale completions", async () => {
  const reports = [];
  const completions = [];
  const signals = [];
  const lifecycle = createSettingsWorkspaceLifecycle((context, error) => reports.push([context, error]));
  let resolveFirst;
  let resolveSecond;
  const first = lifecycle.run("first", (signal) => {
    signals.push(signal);
    return new Promise((resolve) => { resolveFirst = resolve; });
  }, (value) => completions.push(value));
  await Promise.resolve();
  const second = lifecycle.run("second", (signal) => {
    signals.push(signal);
    return new Promise((resolve) => { resolveSecond = resolve; });
  }, (value) => completions.push(value));
  await Promise.resolve();
  assert.equal(signals[0].aborted, true);
  resolveFirst("stale");
  resolveSecond("current");
  await Promise.all([first, second]);
  assert.deepEqual(completions, ["current"]);

  let resolveHidden;
  const hidden = lifecycle.run("hidden", (signal) => {
    signals.push(signal);
    return new Promise((resolve) => { resolveHidden = resolve; });
  }, (value) => completions.push(value));
  await Promise.resolve();
  assert.equal(lifecycle.suspend(), true);
  assert.equal(signals.at(-1).aborted, true);
  resolveHidden("hidden");
  await hidden;
  assert.equal(lifecycle.resume(), true);
  assert.equal(lifecycle.dispose(), true);
  assert.equal(lifecycle.dispose(), false);
  assert.deepEqual(completions, ["current"]);
  assert.deepEqual(reports, []);
});

test("rapid specialist transitions admit one read per mounted lifecycle and abort exactly", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const root = new FakeNode("main");
    const started = [];
    const reports = [];
    let active = 0;
    let maximumActive = 0;

    function pendingRead(name, options) {
      started.push(name);
      active += 1;
      maximumActive = Math.max(maximumActive, active);
      return new Promise((resolve, reject) => {
        options.signal.addEventListener("abort", () => {
          active -= 1;
          reject(options.signal.reason);
        }, { once: true });
      });
    }

    const renderers = createSettingsWorkspaceRenderers({
      panel: () => root,
      navigate: () => {},
      reportError: (context, error) => reports.push([context, error]),
      apiClient: {
        discover: (options) => pendingRead("discover", options),
        manifest: (options) => pendingRead("manifest", options)
      },
      componentsClient: {
        capabilities: (options) => pendingRead("component-capabilities", options),
        firstRun: (options) => pendingRead("first-run", options),
        state: (options) => pendingRead("state", options),
        updates: (options) => pendingRead("updates", options)
      },
      settingsClient: {
        readEffective: (options) => pendingRead("settings", options)
      },
      operationsClient: {
        readTelemetryStorage: (options) => pendingRead("telemetry-storage", options),
        readHarnessStorage: (options) => pendingRead("harness-storage", options)
      }
    });

    for (const kind of ["system", "advanced", "intelligence", "creation"]) {
      const mount = renderers[kind]();
      await Promise.resolve();
      assert.equal(mount.dispose(), true);
      await Promise.resolve();
    }
    await new Promise((resolve) => setImmediate(resolve));

    assert.deepEqual(started,["settings","discover","first-run","state","component-capabilities","updates","telemetry-storage","harness-storage",
      "settings","discover","manifest","component-capabilities","settings","discover","first-run","state","settings","discover","first-run","state"]);
    assert.equal(maximumActive, 8,"independent reads run together and share the mount's cancellation");
    assert.equal(active, 0);
    assert.deepEqual(reports, []);
  } finally {
    globalThis.document = previousDocument;
  }
});

test("factory requires exact read clients and exposes exactly four Settings renderers", () => {
  const clients = clientSet();
  const dependencies = {
    panel: () => ({}),
    navigate: () => {},
    reportError: () => {},
    ...clients
  };
  const renderers = createSettingsWorkspaceRenderers(dependencies);
  assert.deepEqual(Object.keys(renderers), ["intelligence", "creation", "system", "advanced"]);
  Object.values(renderers).forEach((renderer) => assert.equal(typeof renderer, "function"));
  assert.throws(
    () => createSettingsWorkspaceRenderers({ ...dependencies, componentsClient: { firstRun() {} } }),
    /componentsClient must expose capabilities/
  );
  assert.throws(
    () => createSettingsWorkspaceRenderers({ ...dependencies, settingsScopes: [] }),
    /settingsScopes/
  );
});

class FakeNode {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.className = "";
    this.dataset = {};
    this.attributes = new Map();
    this.children = [];
    this.listeners = new Map();
    this.disabled = false;
    this.type = "";
    this._text = "";
  }

  set textContent(value) {
    this._text = String(value ?? "");
    this.children = [];
  }

  get textContent() {
    return this._text + this.children.map((child) => child?.textContent ?? String(child)).join("");
  }

  append(...children) {
    this.children.push(...children);
  }

  replaceChildren(...children) {
    this._text = "";
    this.children = [...children];
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  addEventListener(name, listener) {
    this.listeners.set(name, listener);
  }

  querySelectorAll(selector) {
    const tags = selector.split(",").map(tag => tag.toUpperCase());
    const matches = node => tags.includes(node.tagName) || (selector === 'input[type="password"]' && node.tagName === "INPUT" && node.type === "password");
    return this.children.flatMap(node => [...(matches(node) ? [node] : []), ...(node.querySelectorAll?.(selector) ?? [])]);
  }
}

function findByText(root, tagName, text) {
  if (root.tagName === tagName.toUpperCase() && root.textContent === text) return root;
  for (const child of root.children ?? []) {
    const match = findByText(child, tagName, text);
    if (match) return match;
  }
  return null;
}

test('System keeps runtime update dependencies through normalization and closes its observer', async () => {
  const previous=globalThis.document;
  globalThis.document={createElement:tag=>new FakeNode(tag)};
  let unsubscribed=0;
  const inventory={check_active:false,jobs:{jobs:[]},entries:[],notice:'Upstream metadata only'};
  const monitor={subscribe(fn){fn(inventory);return()=>{unsubscribed++;};},refresh:async()=>inventory};
  try {
    const root=new FakeNode('main');
    const renderers=createSettingsWorkspaceRenderers({panel:()=>root,navigate:()=>{},reportError:(_c,e)=>assert.fail(String(e)),
      ...clientSet(),runtimeUpdateClient:{request:async()=>{}},runtimeUpdateMonitor:monitor});
    const mount=renderers.system();
    await new Promise(resolve=>setImmediate(resolve));
    assert.ok(findByText(root,'button','Check upstream updates'));
    assert.ok(findByText(root,'button','Install or update selected CLIs'));
    mount.dispose();assert.equal(unsubscribed,1);
  } finally {globalThis.document=previous;}
});

test('independent account and update controls survive an unrelated catalog failure',async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new FakeNode(tag)};
  try{
    for(const kind of ['intelligence','system']){
      const root=new FakeNode('main'),errors=[],calls=[];const clients=clientSet(calls);
      clients.apiClient.discover=async()=>{throw new Error('catalog temporarily unavailable');};
      const inventory={check_active:false,jobs:{jobs:[]},entries:[]};
      const renderers=createSettingsWorkspaceRenderers({...clients,panel:()=>root,navigate:()=>{},reportError:(...args)=>errors.push(args),
        applicationClient:{invoke:async()=>({providers:[],connections:[],registrations:{},flows:[]})},
        runtimeUpdateClient:{request:async()=>{}},runtimeUpdateMonitor:{subscribe(fn){fn(inventory);return()=>{};},refresh:async()=>inventory}});
      const mount=renderers[kind]();await new Promise(resolve=>setImmediate(resolve));
      assert.match(root.textContent,/catalog temporarily unavailable/);
      assert.ok(findByText(root,'button',kind==='intelligence'?'Refresh accounts':'Check upstream updates'));
      assert.equal(calls.filter(([name])=>name==='first-run').length,1,'unrelated reads started concurrently');
      mount.dispose();
    }
  }finally{globalThis.document=previous;}
});

test('failed optional update status leaves installed information readable',async()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new FakeNode(tag)};
  try{
    const root=new FakeNode('main'),errors=[],clients=clientSet();clients.componentsClient.updates=async()=>{throw new Error('update status unavailable');};
    const mount=createSettingsWorkspaceRenderers({...clients,panel:()=>root,navigate:()=>{},reportError:(...args)=>errors.push(args)}).system();
    await new Promise(resolve=>setImmediate(resolve));assert.match(root.textContent,/3\.14\.7/);assert.match(root.textContent,/Update status unavailable/);
    assert.equal(errors[0][0],'settings.updates');mount.dispose();
  }finally{globalThis.document=previous;}
});

test('CLI status polling visibly stops after a failed read or its finite watch limit',async()=>{
  const previous={document:globalThis.document,setTimeout:globalThis.setTimeout,clearTimeout:globalThis.clearTimeout};
  const timers=new Map();let next=0;globalThis.document={createElement:tag=>new FakeNode(tag)};
  globalThis.setTimeout=callback=>{timers.set(++next,callback);return next;};globalThis.clearTimeout=id=>timers.delete(id);
  try{
    for(const failure of [true,false]){
      let reads=0;const errors=[],root=new FakeNode('main'),clients=clientSet();
      clients.componentsClient.updates=async()=>{if(failure&&++reads>1)throw new Error('temporary read failure');
        return {requirements:[],upstream_cli_updates:{schema_version:2,components:[{component_id:'cli.grok',update_phase:'downloading'}]}};};
      const mount=createSettingsWorkspaceRenderers({...clients,panel:()=>root,navigate:()=>{},reportError:(...args)=>errors.push(args)}).system();
      await new Promise(resolve=>setImmediate(resolve));
      for(let count=0;count<(failure?1:150);count++){
        assert.equal(timers.size,1);const [id,callback]=[...timers][0];timers.delete(id);callback();await new Promise(resolve=>setImmediate(resolve));
      }
      assert.equal(timers.size,0);assert.match(root.textContent,/Status is not refreshing/);assert.match(root.textContent,/Downloading/);mount.dispose();
    }
  }finally{Object.assign(globalThis,previous);}
});

test("Intelligence renderer reads one bounded snapshot and routes effects to canonical workspaces", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const root = new FakeNode("main");
    const calls = [];
    const navigation = [];
    const renderers = createSettingsWorkspaceRenderers({
      panel: () => root,
      navigate: (...route) => navigation.push(route),
      reportError: (context, error) => assert.fail(`${context}: ${error}`),
      ...clientSet(calls)
    });
    const mount = renderers.intelligence();
    await new Promise((resolve) => setImmediate(resolve));
    assert.doesNotMatch(root.textContent, /No durable definitions are declared for this area/);
    assert.match(root.textContent, /models\.manage/);
    assert.match(root.textContent, /Local vLLM/);
    assert.doesNotMatch(root.textContent, /Speech engines/);
    assert.equal(calls.filter(([name]) => name === "settings").length, 1);
    assert.equal(calls.find(([name]) => name === "settings")[1].area, "intelligence");
    assert.equal(calls.every(([, options]) => options.signal instanceof AbortSignal), true);
    const openLibrary = findByText(root, "button", "Model Library");
    assert.ok(openLibrary);
    openLibrary.listeners.get("click")();
    assert.deepEqual(navigation, [["models", "library"]]);
    assert.equal(mount.suspend(), true);
    mount.resume();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(calls.filter(([name]) => name === "settings").length, 2);
    assert.equal(mount.dispose(), true);
  } finally {
    globalThis.document = previousDocument;
  }
});

test("System and Advanced render exact update and contract truth without writable controls", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  try {
    const root = new FakeNode("main");
    const dependencies = {
      panel: () => root,
      navigate: () => {},
      reportError: (context, error) => assert.fail(`${context}: ${error}`),
      ...clientSet()
    };
    const renderers = createSettingsWorkspaceRenderers(dependencies);
    const system = renderers.system();
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(root.textContent, /3\.14\.7/);
    assert.match(root.textContent, /Qualified catalog version changed/);
    assert.match(root.textContent, /CLI updates shown below/);
    system.dispose();

    const advanced = renderers.advanced();
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(root.textContent, /2026\.09\.01/);
    assert.match(root.textContent, /A real advanced setting/);
    assert.match(root.textContent, /no raw shell/i);
    advanced.dispose();
  } finally {
    globalThis.document = previousDocument;
  }
});


test("CLI update failure never looks like an ongoing version check", async () => {
  const original = globalThis.document;
  globalThis.document = { createElement: (tag) => new FakeNode(tag) };
  try {
    for (const phase of ["checking", "failed", "cancelled", "deferred"]) {
      const root = new FakeNode("main");
      const clients = clientSet();
      clients.componentsClient.updates = async () => ({ requirements: [], upstream_cli_updates: {
        schema_version: 2, automatic_installation: false, components: [
          { component_id: "cli.grok", installed_version: null, latest_version: null,
            update_phase: phase, source: "unavailable", checked_at_ns: 0 },
          { component_id: "cli.codex", installed_version: "1.0.0", latest_version: "1.1.0",
            update_phase: phase, source: "cache", checked_at_ns: 123 }
        ]
      } });
      const renderers = createSettingsWorkspaceRenderers({ ...clients, panel: () => root,
        navigate: () => {}, reportError: (c, e) => assert.fail(`${c}: ${e}`) });
      const mounted = renderers.system();
      try {
        await new Promise(resolve => setImmediate(resolve));
        assert.match(root.textContent, /Installed not yet available/);
        assert.ok(root.textContent.includes(`latest ${phase === "checking" ? "checking" : "not confirmed"}`));
        if (phase !== "checking") assert.doesNotMatch(root.textContent, /latest checking/);
        assert.match(root.textContent, /Installed 1\.0\.0.*latest 1\.1\.0/);
      } finally { mounted.dispose(); }
    }
  } finally { globalThis.document = original; }
});
