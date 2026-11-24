"use strict";
// One bounded operation through the official public SDK. No inference, npm,
// private channels, automatic endpoint discovery, or other host-side effects.
const readline = require("node:readline");
const { LMStudioClient } = require("./vendor/lmstudio-sdk-2.1.0.cjs");
// Optional public SDK observation; failure must not discard model inventory.
async function hardwareSurvey(client) {
  let timer;
  try {
    const survey = await Promise.race([
      client.runtime.surveyHardware({ type: "selected" }),
      new Promise((_, reject) => { timer = setTimeout(() => reject(Error("survey timeout")), 5000); }),
    ]);
    if (survey.status !== "ok" || !Array.isArray(survey.engines) || survey.engines.length > 8)
      throw Error("survey unavailable");
    const text = value => {
      if (typeof value !== "string" || value.length > 256) throw Error("invalid survey text");
      return value;
    };
    const quantity = value => {
      if (!Number.isSafeInteger(value) || value < 0) throw Error("invalid survey number");
      return value;
    };
    const engines = survey.engines.map(engine => {
      const gpu = engine.hardwareSurvey?.gpuSurveyResult;
      if (!Array.isArray(gpu?.gpuInfo) || gpu.gpuInfo.length > 256) throw Error("invalid GPU survey");
      const seen = new Set();
      const devices = gpu.gpuInfo.map(device => {
        const id = quantity(device.deviceId);
        if (id > 65535 || seen.has(id)) throw Error("ambiguous GPU survey");
        seen.add(id);
        const identity = {};
        for (const [key, value] of Object.entries(device.otherInfo || {})) {
          if (/^(uuid|deviceuuid|pci_bus_id|pcibusid|busid|pci_address)$/i.test(key)) identity[key] = text(value);
        }
        return { sdk_device_id: id, name: text(device.name),
          total_memory_bytes: quantity(device.totalMemoryCapacityBytes),
          dedicated_memory_bytes: quantity(device.dedicatedMemoryCapacityBytes), identity };
      });
      const visible = engine.visibleDevicesConfig;
      if (visible && (!Array.isArray(visible.visibleDevices) || visible.visibleDevices.length > 256
          || visible.visibleDevices.some(id => !Number.isSafeInteger(id) || id < 0 || id > 65535)
          || typeof visible.changesOrder !== "boolean")) throw Error("invalid visible device mapping");
      return { name: text(engine.name), version: text(engine.version), engine: text(engine.engine),
        platform: text(engine.platform), compatibility: text(engine.compatibility.status),
        gpu_survey_status: text(gpu.result.code), devices,
        visible_device_ids: visible ? visible.visibleDevices : null,
        changes_device_order: visible ? visible.changesOrder : null };
    });
    return { state: "available", source: "public_sdk.runtime.surveyHardware", scope: "selected", engines };
  } catch (_) {
    return { state: "unavailable", source: "public_sdk.runtime.surveyHardware", scope: "selected",
      reason: "SDK hardware mapping unavailable; do not guess GPU selectors", engines: [] };
  } finally { clearTimeout(timer); }
}
const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
const abort = new AbortController();
let started = false, finished = false, loadDispatched = false;
const emit = value => process.stdout.write(JSON.stringify(value) + "\n");
input.on("close", () => {
  if (!finished) {
    abort.abort();
    setTimeout(() => process.exit(2), 1000).unref();
  }
});
input.on("line", async line => {
  if (started) return;
  started = true;
  let client;
  try {
    if (Buffer.byteLength(line) > 1024 * 1024) throw Error("SDK request is too large");
    const req = JSON.parse(line);
    const url = new URL(req.endpoint);
    if (url.protocol !== "http:" || url.username || url.password || url.search || url.hash || url.pathname !== "/")
      throw Error("SDK requires the explicit HTTP server root");
    url.protocol = "ws:";
    const silent = { debug() {}, info() {}, warn() {}, error() {} };
    client = new LMStudioClient({ baseUrl: url.href.replace(/\/$/, ""), logger: silent });
    const ns = req.model_type === "embedding" ? client.embedding : client.llm;
    const find = async () => (await ns.listLoaded()).find(m => m.identifier === req.instance_id);
    const inspect = async model => {
      const info = await model.getModelInfo();
      const config = await model.getLoadConfig();
      return { ...info, load_config: config, context_length: await model.getContextLength() };
    };
    let result;
    if (req.operation === "inventory") {
      const downloaded = await client.system.listDownloadedModels();
      const models = [...await client.llm.listLoaded(), ...await client.embedding.listLoaded()];
      if (downloaded.length > 4096 || models.length > 128) throw Error("SDK inventory exceeds its bound");
      result = { downloaded, loaded: await Promise.all(models.map(async m => {
        const info = await m.getModelInfo();
        return info.type === "llm" ? { ...info, load_config: await m.getLoadConfig(),
          context_length: await m.getContextLength() } : info;
      })), hardware_survey: await hardwareSurvey(client) };
    } else if (req.operation === "fit") {
      const {fitContext}=require("./lm_studio_fit.cjs");
      const downloaded=await client.system.listDownloadedModels();
      if(downloaded.length>4096)throw Error("SDK inventory exceeds its bound");
      const model=downloaded.find(model=>model.modelKey===req.model_key&&model.type==="llm");
      if(!model)throw Error("Choose an exact downloaded language model before fitting.");
      result=await fitContext({model,config:req.config,resources:req.resources,
        survey:req.config.gpu?.ratio==="off"?{}:await hardwareSurvey(client),
        estimate:config=>client.llm.estimateResourcesUsage(req.model_key,config)});
    } else if (req.operation === "loaded") {
      const models = [...await client.llm.listLoaded(), ...await client.embedding.listLoaded()];
      if (models.length > 128) throw Error("Loaded SDK inventory exceeds its bound");
      result = { loaded: await Promise.all(models.map(async m => {
        const info = await m.getModelInfo();
        return info.type === "llm" ? { ...info, load_config: await m.getLoadConfig(),
          context_length: await m.getContextLength() } : info;
      })) };
    } else if (req.operation === "inspect") {
      const model = await find();
      result = model ? await inspect(model) : { absent: true };
    } else if (req.operation === "load") {
      if (await find()) throw Error("The exact instance already exists");
      loadDispatched = true;
      emit({ event: "dispatched" });
      let last = 0;
      const model = await ns.load(req.model_key, {
        identifier: req.instance_id, config: req.config, deviceIdentifier: null,
        ttl: req.ttl_seconds === 0 ? undefined : req.ttl_seconds,
        signal: abort.signal, onProgress(progress) {
          if (Date.now() - last >= 250 || progress === 1) {
            emit({ event: "progress", value: progress }); last = Date.now();
          }
        },
      });
      if (model.identifier !== req.instance_id) throw Error("SDK returned a different instance");
      result = await inspect(model);
    } else if (req.operation === "unload") {
      const model = await find();
      if (model) {
        if ((await model.getModelInfo()).instanceReference !== req.expected_reference)
          throw Error("Owned instance was replaced; refusing to unload");
        await model.unload();
        if (await find()) throw Error("SDK did not confirm unload");
      }
      result = { instance_id: req.instance_id, state: model ? "unloaded" : "absent" };
    } else throw Error("Unsupported SDK operation");
    await client[Symbol.asyncDispose](); client = null;
    emit({ event: "result", sdk_version: "2.1.0", result });
  } catch (error) {
    emit({ event: "error", no_effect: !loadDispatched,
      message: String(error?.message || error).slice(0, 2048) });
  } finally {
    finished = true;
    if (client) await client[Symbol.asyncDispose]().catch(() => {});
    input.close(); process.stdin.destroy();
  }
});
