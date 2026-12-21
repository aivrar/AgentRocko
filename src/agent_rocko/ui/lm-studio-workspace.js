"use strict";
import { readSetupHardware } from "./setup-hardware.js";
import { createOnDemandSetup } from "./on-demand-setup.js";

const MIB = 1024 * 1024;
const LABELS = {
  contextLength: "Context length", maxParallelPredictions: "Concurrent predictions", useUnifiedKvCache: "Shared KV cache",
  physicalBatchSize: "Physical batch", autoFit: "Automatic resource fitting", contextCheckpoints: "Context checkpoints",
  speculativeDraftMtp: "Use built-in drafts (MTP)", speculativeDraftSimple: "Use a separate draft model", speculativeDraftModel: "Draft model",
  speculativeDraftMaxTokens: "Maximum draft tokens", speculativeDraftMinTokens: "Minimum draft tokens",
  speculativeDraftMinContinueProbability: "Draft continuation probability", numCpuExpertLayersRatio: "CPU expert offload",
  tryDirectIO: "Direct disk I/O", lazyMode: "On-demand weight loading", mlxDiskCache: "MLX disk cache",
  mlxKvCacheQuantization: "MLX KV quantization", promptTemplate: "Prompt template", jinjaPromptTemplate: "Jinja template settings",
  engineConfigFileContents: "Engine configuration file contents", engineCwd: "Engine working directory",
  llamaCppArgumentsOverride: "Engine argument overrides", reasoningBudgetMessage: "Reasoning budget message",
  ropeFrequencyBase: "RoPE base", ropeFrequencyScale: "RoPE scale",
  keepModelInMemory: "Keep in RAM", tryMmap: "Memory mapping", ratio: "GPU offload",
  mainGpu: "Main GPU (LM Studio ID)", splitStrategy: "GPU split", disabledGpus: "Disabled GPU IDs",
  gpuStrictVramCap: "Strict VRAM limit", offloadKVCacheToGpu: "KV cache on GPU",
  evalBatchSize: "Evaluation batch", flashAttention: "Flash Attention", seed: "Seed",
  useFp16ForKVCache: "FP16 KV cache", numExperts: "Active experts",
  llamaKCacheQuantizationType: "K cache precision", llamaVCacheQuantizationType: "V cache precision", type: "Template type"
};
const HELP = {
  contextLength: "Tokens for messages, tools, and the answer. Longer contexts use more memory.",
  maxParallelPredictions: "Simultaneous predictions on this model, from 1 to 64. Agent Rocko uses the confirmed capacity and still checks its resource limits.",
  useUnifiedKvCache: "Share a KV pool between predictions to save memory. Requests compete for that pool; separate caches use more memory.",
  physicalBatchSize: "Prompt tokens processed physically at once. Must not exceed the evaluation batch.",
  autoFit: "LM Studio's automatic setting conflicts with managed context and GPU settings. Use Fit context to memory instead; it checks Agent Rocko reservations before suggesting explicit settings.",
  numCpuExpertLayersRatio: "Fraction of expert layers forced into CPU memory, separately from ordinary GPU layer placement.",
  engineConfigFileContents: "Advanced engine file contents replace ordinary load settings. These loads remain manageable but are not published as agent routes.",
  engineCwd: "Absolute directory on the LM Studio host, used only with engine configuration files.",
  ratio: "Starts on CPU until you choose GPU offload. Set GPU memory in Resource reservations, then choose Automatic, Full GPU or a custom percentage. This is separate from Agent Rocko's reservation.",
  mainGpu: "GPU ID shown by LM Studio. Its numbering can differ from Windows or NVIDIA tools.",
  disabledGpus: "LM Studio GPU IDs to exclude, separated by commas. Blank excludes none in this request; LM Studio still decides placement.",
  splitStrategy: "Spread layers evenly or favor the main GPU when using several cards.",
  gpuStrictVramCap: "Keep loading within the GPU memory limit. Agent Rocko’s resource reservation is a separate estimate.",
  evalBatchSize: "Tokens processed together during prompt evaluation. Larger batches can use more memory.",
  ropeFrequencyBase: "Advanced context scaling. Use the model’s recommended value; leave blank for its default.",
  ropeFrequencyScale: "Advanced context scaling multiplier. Leave blank unless the model specifies a value.",
  seed: "Random seed. Leave blank for LM Studio’s default.",
  contextCheckpoints: "Prompt-state checkpoints per llama-server slot. Zero disables them.",
  speculativeDraftMtp: "Use draft heads bundled with a compatible model. Cannot combine with a separate draft model.",
  speculativeDraftSimple: "Use a separate downloaded draft model to propose tokens for verification.",
  speculativeDraftModel: "Downloaded model key used for separate drafting. Needs a compatible draft model.",
  speculativeDraftMaxTokens: "Maximum tokens proposed in each draft.",
  speculativeDraftMinTokens: "Minimum draft length to verify. Must not exceed the maximum.",
  speculativeDraftMinContinueProbability: "Continue drafting while token probability meets this cutoff.",
  lazyMode: "LM Studio calls this on-demand tensor loading. Leave blank to use its default.",
  tryDirectIO: "LM Studio provides no published description for this advanced disk option. Leave blank unless you need it.",
  mlxDiskCache: "MLX-only disk-cache setting. No published description is available; leave blank for LM Studio's default.",
  mlxKvCacheQuantization: "Experimental MLX cache compression settings. Leave blank for the default.",
  promptTemplate: "Custom chat template. Leave blank to use the model's template.",
  jinjaPromptTemplate: "Jinja template settings; replace the model's template only when you have a compatible one.",
  llamaCppArgumentsOverride: "Raw engine arguments may override load settings. These loads are not offered as agent routes.",
  offloadKVCacheToGpu: "Choose whether to request the attention cache on the GPU. Leave blank for LM Studio's default.",
  reasoningBudgetMessage: "An advanced SDK text setting with no published description. Leave blank to keep its default.",
  keepModelInMemory: "Keep weights resident in system RAM, including GPU-offloaded portions. Uses more RAM.",
  tryMmap: "Map weights from disk. Larger-than-RAM models may need frequent disk reads.",
  flashAttention: "Use an attention implementation that can save memory on supported hardware.",
  useFp16ForKVCache: "Store the attention cache in 16-bit precision where supported.",
  numExperts: "Active experts for MoE models. Changing this can affect speed and quality.",
  llamaKCacheQuantizationType: "Key cache precision. Lower precision can reduce memory use.",
  llamaVCacheQuantizationType: "Value cache precision. Quantized choices require Flash Attention to be enabled."
};
const readableName = name => name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replaceAll("_", " ").replace(/^./, text => text.toUpperCase());
// The public SDK reads a different configuration slice for each model format.
// Unknown formats retain the SDK controls so newer engines are not guessed at.
const FORMAT_FIELDS = {
  safetensors: new Set(["autoFit", "contextLength", "seed", "maxParallelPredictions", "mlxDiskCache", "mlxKvCacheQuantization"]),
  torch_safetensors: new Set(["autoFit", "contextLength", "engineConfigFileContents", "engineCwd", "gpu", "maxParallelPredictions", "promptTemplate", "seed",
    "speculativeDraftMtp", "speculativeDraftSimple", "speculativeDraftModel", "speculativeDraftMaxTokens", "speculativeDraftMinTokens", "speculativeDraftMinContinueProbability"]),
  yuzu: new Set(["autoFit", "contextLength", "maxParallelPredictions", "maxMemoryBytes"])
};
function applicableField(format, key, name) {
  if (format === "gguf") return !["mlxDiskCache", "mlxKvCacheQuantization", "engineConfigFileContents", "engineCwd", "maxMemoryBytes"].includes(key);
  if (!FORMAT_FIELDS[format]) return true;
  return FORMAT_FIELDS[format].has(key) && !(format === "torch_safetensors" && key === "gpu" && !["disabledGpus", "mainGpu", "splitStrategy"].includes(name));
}

export function parseLoadField(raw, schema) {
  if (raw === "") return undefined;
  if (schema.type === "string") {
    if (raw.length > (schema.maxLength ?? 65536) || raw.includes("\0")) throw new Error("Text is too long or contains a null character.");
    return raw;
  }
  if (schema.type === "object" || (schema.type === "array" && schema.items?.type !== "integer") ||
      schema.anyOf?.some(choice => choice.type === "object")) return JSON.parse(raw);
  if (schema.type === "array") {
    const parts = raw.split(",").map((part) => part.trim());
    if (parts.some((part) => !/^\d+$/u.test(part))) throw new Error("GPU IDs must be comma-separated whole numbers.");
    return parts.map(Number);
  }
  if (schema.enum || schema.type === "boolean") return JSON.parse(raw);
  if (schema.anyOf) {
    if (raw === "false" && schema.anyOf.some(choice => choice.enum?.includes(false))) return false;
    if (["max", "off"].includes(raw)) return raw;
    const value = Number(raw);
    const ratio = schema.anyOf.some(choice => choice.enum?.includes("max"));
    if (!Number.isFinite(value) || (ratio && (value < 0 || value > 1))) throw new Error("Enter a supported number or option.");
    return value;
  }
  const value = Number(raw);
  if (!Number.isFinite(value) || (schema.type === "integer" && !Number.isSafeInteger(value))) {
    throw new Error("Enter a valid number.");
  }
  if ((schema.minimum !== undefined && value < schema.minimum) ||
      (schema.maximum !== undefined && value > schema.maximum) ||
      (schema.exclusiveMinimum !== undefined && value <= schema.exclusiveMinimum)) {
    throw new Error("The number is outside the supported range.");
  }
  return value;
}

export function createLMStudioRenderer({ panel, applicationClient, makeIdentity, documentRef = globalThis.document }) {
  return function renderLMStudio() {
    let active = true;
    let busy = false;
    let timer = null;
    let options = null;
    let models = [];
    let sdkGpuDevices = [];
    let unknown = false;
    let pendingCommandKey = null;
    let statusVersion = 0;
    const controllers = new Set();
    const fields = [];
    const gpuReservations = [];
    const instanceActions = [];
    const el = (tag, className = "", text = "") => {
      const node = documentRef.createElement(tag);
      node.className = className;
      node.textContent = text;
      return node;
    };
    const root = el("section", "models-runtime-stack lmstudio-workspace");
    const header = el("div", "panel");
    const feedback = el("p", "inline-notice", "Reading LM Studio configuration…");
    feedback.setAttribute("role", "status");
    feedback.setAttribute("aria-live", "polite");
    const hardware = el("details", "lmstudio-details");
    hardware.hidden = true;
    header.append(el("h2", "", "LM Studio"), feedback, hardware);
    const controls = el("div", "panel lmstudio-load-form");
    const instances = el("div", "panel");
    instances.hidden = true;
    const history = el("details", "panel lmstudio-details");
    history.hidden = true;
    root.append(header, instances, controls, history);
    panel().replaceChildren(root);

    async function request(action, body = {}, effect = false) {
      const controller = new AbortController();
      controllers.add(controller);
      try {
        return await applicationClient.invoke("/models/fleet", {
          method: "POST", body: { action: `lmstudio.${action}`, ...body },
          timeoutMs: action === "fit" ? 45_000 : effect ? 15 * 60 * 1000 : 10_000, signal: controller.signal,
          readOnly: !effect
        });
      } finally { controllers.delete(controller); }
    }
    function say(text) { if (active) feedback.textContent = text; }
    function button(label, callback) {
      const node = el("button", "button", label);
      node.type = "button";
      node.addEventListener("click", callback);
      return node;
    }
    function field(parent, label, node) {
      const wrapper = el(node.tagName === "FIELDSET" ? "div" : "label", "creator-field");
      const caption = el("span", "creator-field-label", label);
      caption.id = makeIdentity("lmstudio-label");
      node.setAttribute("aria-labelledby", caption.id);
      wrapper.append(caption, node);
      parent.append(wrapper);
      return node;
    }
    function help(node, text) {
      const description = el("span", "creator-field-help", text);
      description.id = makeIdentity("lmstudio-help");
      node.setAttribute("aria-describedby", description.id);
      node.parentNode.append(description);
    }
    function numeric(parent, label, value, minimum, maximum) {
      const node = el("input", "creator-input");
      node.type = "number"; node.value = String(value); node.min = String(minimum); node.max = String(maximum);
      return field(parent, label, node);
    }
    const modelSelect = el("select", "creator-input");
    const initialModel = el("option", "", "Choose Find models first");
    initialModel.value = ""; modelSelect.append(initialModel);
    const configuration = el("div", "creator-form-grid");
    const resources = el("details", "lmstudio-details");
    resources.append(el("summary", "", "Resource reservations"));
    const ram = numeric(resources, "RAM reservation (MiB)", 16384, 1, 1048576);
    resources.append(el("p", "", "Reservations are estimates for Agent Rocko’s scheduler. LM Studio’s load settings control actual memory use. GPU IDs in load settings belong to LM Studio; reservations use stable GPU UUIDs."));
    const ttlMode = el("select", "creator-input");
    for (const [value, label] of [["idle", "After idle"], ["manual", "No automatic unload"]]) {
      const option = el("option", "", label); option.value = value; ttlMode.append(option);
    }
    ttlMode.value = "idle";
    field(configuration, "Automatic unload", ttlMode);
    help(ttlMode, "No automatic unload keeps the model resident while Agent Rocko runs. Manual unload and Agent Rocko shutdown still release it.");
    const ttl = numeric(configuration, "Unload after idle (seconds)", 600, 1, 604800);
    const confirm = el("input", "creator-checkbox"); confirm.type = "checkbox";
    const gpuPlanNote = el("p", "operations-inline-warning", "GPU memory is reserved, but GPU offload is still CPU only. Choose Automatic, Full GPU or a custom percentage to use the cards."); gpuPlanNote.hidden = true;
    const loadButton = button("Load model", () => loadModel());
    const fitButton = button("Fit context to memory", () => fitContext());
    const refresh = button("Refresh", () => refreshStatus().catch(showError));
    const discover = button("Find models", () => discoverModels());
    const actions = el("div", "creator-actions"); actions.append(discover, refresh);
    header.append(actions);

    function showError(error) { say(error?.message || "LM Studio could not complete the request."); }
    function enable() {
      loadButton.disabled = busy || unknown || !options?.available || !modelSelect.value || !confirm.checked;
      fitButton.disabled = busy || unknown || !options?.context_fit_available || !modelSelect.value;
      discover.disabled = busy || !options?.available;
      modelSelect.disabled = busy || models.length === 0;
      confirm.disabled = busy;
      for (const {node, allowed, completed} of instanceActions) node.disabled = busy || completed || !allowed();
      for (const node of [ttlMode, ttl, ram, ...gpuReservations.map((item) => item.input),
        ...fields.flatMap((item) => [item.node, ...(item.inputs || []), ...(item.custom ? [item.custom] : [])])]) node.disabled = busy;
      const autoFit = fields.find(item => item.key === "autoFit");
      if (autoFit) autoFit.node.disabled = true;
      gpuPlanNote.hidden = !(gpuReservations.some(item=>Number(item.input.value)>0) && fields.find(item=>item.key==="ratio")?.node.value==="off");
      const mtp=fields.find(item=>item.key==="speculativeDraftMtp"), simple=fields.find(item=>item.key==="speculativeDraftSimple");
      if (mtp && simple) {
        if (mtp.node.value === "true") simple.node.disabled = true;
        if (simple.node.value === "true") mtp.node.disabled = true;
      }
      for (const item of fields) {
        const separate = simple?.node.value === "true", drafting = separate || mtp?.node.value === "true";
        if ((item.key === "speculativeDraftModel" && simple && !separate) ||
          (["speculativeDraftMaxTokens","speculativeDraftMinTokens","speculativeDraftMinContinueProbability"].includes(item.key) && (mtp || simple) && !drafting)) item.node.disabled = true;
        if (item.key === "mlxKvCacheQuantization" && item.inputs) for (const input of item.inputs) input.disabled = busy || item.node.value !== "custom";
      }
    }
    ttlMode.addEventListener("change", () => {
      ttl.parentNode.hidden = ttlMode.value === "manual";
      confirm.checked = false; enable();
    });
    confirm.addEventListener("change", enable);
    root.addEventListener("input", (event) => {
      if (event.target !== confirm) { confirm.checked = false; enable(); }
    });

    function drawFields() {
      configuration.replaceChildren();
      configuration.append(ttlMode.parentNode);
      configuration.append(ttl.parentNode || field(configuration, "Unload after idle (seconds)", ttl).parentNode);
      fields.length = 0;
      const advanced = el("details", "lmstudio-details"); advanced.append(el("summary", "", "Advanced load settings"));
      const advancedGrid = el("div", "creator-form-grid"); advanced.append(advancedGrid);
      const expert = el("details", "lmstudio-details");
      expert.append(el("summary", "", "Expert: raw engine overrides"), el("p", "creator-help", "These can override ordinary settings. Loads using engine overrides remain manageable here but are not shared with agents."));
      const expertGrid = el("div", "creator-form-grid"); expert.append(expertGrid);
      const selected = models.find(model => model.modelKey === modelSelect.value);
      const format = selected?.format;
      if (modelSelect.value && !["gguf", ...Object.keys(FORMAT_FIELDS)].includes(format)) {
        configuration.append(el("p", "creator-help", "LM Studio has not identified a supported model format. Advanced settings are shown without assuming which engine will use them."));
      }
      for (const [key, schema] of Object.entries(options.config_schema.properties)) {
        const nested = schema.type === "object" ? Object.entries(schema.properties).map(([name, value]) => [name, value, key]) : [[key, schema, null]];
        for (const [name, definition, group] of nested) {
          if (!applicableField(format, key, name)) continue;
          let node;
          let custom = null;
          let inputs = null;
          let readValue = null;
          const mlxSchema = name === "mlxKvCacheQuantization" && definition.anyOf?.find(choice => choice.type === "object");
          if (["ratio", "numCpuExpertLayersRatio"].includes(name)) {
            node = el("select", "creator-input");
            const choices = name === "ratio" ? [["off", "CPU only"], ["max", "Full GPU"], ["", "Automatic"], ["custom", "Custom"]]
              : [["off", "No forced CPU experts"], ["max", "All expert layers on CPU"], ["", "Default"], ["custom", "Custom"]];
            for (const [value, label] of choices) {
              const option = el("option", "", label); option.value = value; node.append(option);
            }
          } else if (name === "disabledGpus" && sdkGpuDevices.length) {
            node = el("fieldset", "lmstudio-gpu-choices");
            inputs = [];
            for (const device of sdkGpuDevices) {
              const choice = el("label", "lmstudio-gpu-choice");
              const input = el("input", "creator-checkbox"); input.type = "checkbox"; input.checked = true;
              input.value = String(device.sdk_device_id);
              const duplicate = sdkGpuDevices.filter(item => item.name === device.name).length > 1;
              choice.append(input, el("span", "", `${device.name}${duplicate ? ` · GPU ${device.sdk_device_id}` : ""} · ${(device.dedicated_memory_bytes / 1024 ** 3).toFixed(1)} GiB`));
              choice.title = `LM Studio GPU ID: ${device.sdk_device_id}`;
              node.append(choice); inputs.push(input);
            }
            node.value = "";
            for (const input of inputs) input.addEventListener("change", () => {
              node.value = inputs.filter(item => !item.checked).map(item => item.value).join(",");
              confirm.checked = false; enable();
            });
          } else if (mlxSchema?.properties) {
            node = el("select", "creator-input");
            for (const [value, label] of [["", "LM Studio default"], ["false", "Disabled"], ["custom", "Customize cache compression"]]) {
              const option = el("option", "", label); option.value = value; node.append(option);
            }
          } else if (name === "mainGpu" && sdkGpuDevices.length) {
            node = el("select", "creator-input");
            const empty = el("option", "", "LM Studio chooses"); empty.value = ""; node.append(empty);
            for (const device of sdkGpuDevices) { const option = el("option", "", `${device.name} · LM Studio GPU ${device.sdk_device_id}`); option.value = String(device.sdk_device_id); node.append(option); }
          } else if (definition.enum || definition.type === "boolean") {
            node = el("select", "creator-input");
            const defaultOption = el("option", "", "Default"); defaultOption.value = ""; node.append(defaultOption);
            const values = definition.enum || [true, false];
            for (const value of values) {
              const label = value === true ? "Enabled" : value === false ? "Disabled"
                : value === "evenly" ? "Even distribution" : value === "favorMainGpu" ? "Favor main GPU"
                  : ({f16:"F16 (16-bit)",q8_0:"Q8 (8-bit)",q4_0:"Q4 (4-bit)",q4_1:"Q4_1 (4-bit)",q5_0:"Q5 (5-bit)",q5_1:"Q5_1 (5-bit)",iq4_nl:"IQ4 nonlinear (4-bit)"})[value] || String(value);
              const option = el("option", "", label);
              option.value = JSON.stringify(value); node.append(option);
            }
          } else if (name === "jinjaPromptTemplate" && group === "promptTemplate" && definition.properties?.template?.type === "string") {
            node = el("textarea", "creator-input"); node.rows = 4;
            node.placeholder = "Paste your Jinja chat template; no JSON wrapper is needed.";
            node.maxLength = definition.properties.template.maxLength || 65536;
          } else {
            const compound = definition.type === "object" || (definition.type === "array" && definition.items?.type !== "integer") || definition.anyOf?.some(choice => choice.type === "object");
            node = el(compound || (definition.type === "string" && definition.maxLength > 8192) ? "textarea" : "input", "creator-input");
            if (node.tagName === "TEXTAREA") node.rows = 4;
            else node.type = ["number", "integer"].includes(definition.type) ? "number" : "text";
            if (definition.maxLength) node.maxLength = definition.maxLength;
            if (node.type === "number") node.step = definition.type === "integer" ? "1" : "any";
            node.placeholder = compound ? "JSON value; blank uses the default" : definition.anyOf ? "Number or false; blank uses the default" : definition.type === "array" ? "e.g. 1, 2" : "Default";
            if (name === "contextLength") {
              const positiveInteger = value => Number.isSafeInteger(value) && value > 0;
              const minimum = positiveInteger(definition.minimum) ? definition.minimum : 0;
              const schemaMax = positiveInteger(definition.maximum) ? definition.maximum : Infinity;
              const modelMax = positiveInteger(selected?.maxContextLength) ? selected.maxContextLength : Infinity;
              const effectiveMax = Math.min(schemaMax, modelMax);
              if (minimum) node.min = String(minimum);
              if (Number.isFinite(effectiveMax)) node.max = String(effectiveMax);
              node.value = String(Math.min(effectiveMax, Math.max(16384, minimum)));
            } else {
              if (definition.minimum !== undefined) node.min = String(definition.minimum);
              if (definition.maximum !== undefined) node.max = String(definition.maximum);
            }
          }
          if (name === "maxParallelPredictions") node.value = "1";
          if (name === "ratio") node.value = "off";
          if (name === "autoFit") node.value = "false";
          if (name === "type" && group === "promptTemplate" && definition.enum?.length === 1) node.value = JSON.stringify(definition.enum[0]);
          if (name === "maxParallelPredictions" && format === "yuzu") node.max = "4";
          field(["contextLength", "ratio", "disabledGpus"].includes(name) ? configuration : ["engineConfigFileContents","engineCwd","llamaCppArgumentsOverride"].includes(name) ? expertGrid : advancedGrid,
            name === "disabledGpus" && inputs ? "GPUs allowed for this load" : LABELS[name] || `${readableName(name)} (new LM Studio setting)`, node);
          if (name === "type" && group === "promptTemplate" && definition.enum?.length === 1) node.parentNode.hidden = true;
          if (name === "disabledGpus" && inputs) help(node, "Allow all cards or untick those to exclude. LM Studio decides placement among the allowed cards; GPU offload must also be enabled to use them. Agent Rocko's memory reservations are separate.");
          else if (HELP[name]) help(node, HELP[name]);
          else if (["number", "integer"].includes(definition.type)) {
            help(node, definition.maximum !== undefined
              ? `Range: ${definition.minimum ?? 0}–${definition.maximum}. Leave blank for the default.`
              : "Use a positive value, or leave blank for the default.");
          }
          else help(node, definition.description || `${LABELS[name] || readableName(name)} is passed to LM Studio. Leave blank to keep its default; support depends on the selected engine.`);
          if (mlxSchema?.properties) {
            const group = el("fieldset", "lmstudio-gpu-choices");
            group.append(el("legend", "creator-field-label", "MLX cache compression settings"));
            const entries = [];
            for (const [key, schema] of Object.entries(mlxSchema.properties)) {
              const input = el(schema.enum || schema.type === "boolean" ? "select" : "input", "creator-input");
              if (input.tagName === "SELECT") {
                for (const value of schema.enum || [true, false]) {
                  const option = el("option", "", typeof value === "boolean" ? value ? "Enabled" : "Disabled" : String(value));
                  option.value = JSON.stringify(value); input.append(option);
                }
              } else { input.type = "number"; input.step = "1"; input.min = String(schema.minimum ?? 0); input.max = String(schema.maximum ?? 2097152); input.value = "0"; }
              field(group, ({enabled:"Compression",bits:"Cache precision (bits)",groupSize:"Quantization group size",quantizedStart:"Start compressing after (tokens)"})[key] || readableName(key), input);
              input.addEventListener("change", () => { confirm.checked = false; enable(); });
              entries.push({key, input, schema});
            }
            inputs = entries.map(entry => entry.input);
            readValue = () => node.value === "" ? undefined : node.value === "false" ? false : Object.fromEntries(entries.map(({key,input,schema}) => {
              const value = parseLoadField(input.value, schema);
              if (value === undefined) throw new Error("Complete the MLX cache compression settings.");
              return [key,value];
            }));
            advancedGrid.append(group);
            node.addEventListener("change", () => { group.hidden = node.value !== "custom"; confirm.checked = false; enable(); });
            group.hidden = true;
          }
          if (["ratio", "numCpuExpertLayersRatio"].includes(name)) {
            custom = numeric(name === "ratio" ? configuration : advancedGrid, name === "ratio" ? "GPU layers (%)" : "CPU expert layers (%)", 50, 0, 100);
            custom.step = "any";
            help(custom, name === "ratio" ? "0% keeps all layers on the CPU; 100% requests all layers on the GPU. This is not a VRAM limit." : "Expert layers forced into CPU memory: 0% uses ordinary offload; 100% keeps all expert layers on CPU.");
            custom.parentNode.hidden = true;
            node.addEventListener("change", () => { custom.parentNode.hidden = node.value !== "custom"; confirm.checked = false; enable(); });
          }
          node.addEventListener("change", () => { confirm.checked = false; enable(); });
          fields.push({ key: name, group, schema: definition, node, custom, inputs, readValue });
        }
      }
      configuration.append(advanced);
      if (expertGrid.children.length) advanced.append(expert);
      const unsupported = Object.keys(options.unsupported_options || {});
      if (unsupported.length) advanced.append(el("p", "models-runtime-readonly-note",
        `SDK ${options.sdk_version} does not expose parallel sessions, unified KV cache, or physical batch size.`));
    }

    function completeInstanceAction(instanceId) {
      for (const action of instanceActions) if (action.instanceId === instanceId) action.completed = true;
    }

    async function initialize() {
      busy = true; enable(); say("Checking LM Studio's connection and load settings…");
      try {
        const hardwareController = new AbortController(); controllers.add(hardwareController);
        const [optionResult, hardwareResult] = await Promise.allSettled([
          request("options"),
          applicationClient.invoke("/resources?action=hardware", {method:"GET", readOnly:true, timeoutMs:5000, signal:hardwareController.signal})
        ]);
        controllers.delete(hardwareController);
        if (optionResult.status === "rejected") throw optionResult.reason;
        const result = optionResult.value;
        if (!active) return;
        options = result;
        if (!options.available) { say(options.unavailable_reason || "LM Studio management is not configured in this build."); enable(); return; }
        controls.append(el("h3", "", "Load a model"));
        field(controls, "Downloaded model", modelSelect);
        controls.append(configuration, resources, fitButton,
          el("p", "models-runtime-readonly-note", "Fit checks your RAM and GPU budgets up to the context entered above. It supports CPU-only or one verified GPU; use manual context for multiple GPUs. It does not load a model."));
        field(controls, "Use these settings and resource reservations", confirm).parentNode.className = "creator-field lmstudio-confirm";
        controls.append(gpuPlanNote, loadButton);
        controls.append(createOnDemandSetup({invoke: (path, options) => applicationClient.invoke(path, options), makeIdentity, documentRef,
          getRecipe: () => {
            if (busy || unknown) throw new Error("Finish the current model action before saving a setup.");
            const selected = models.find(model => model.modelKey === modelSelect.value);
            if (selected?.type !== "llm") throw new Error("Choose a language model for agent chat.");
            const body = loadBody(selected);
            return {backend: "lmstudio", model_key: body.model_key, config: body.config, resources: body.resources};
          }}));
        let cards = [];
        if (hardwareResult.status === "fulfilled") {
          try { cards = readSetupHardware(hardwareResult.value).gpu.devices || []; } catch { /* Names are optional; UUIDs still identify reservations. */ }
        }
        for (const [index, [uuid, bytes]] of Object.entries(options.resource_budget.total.vram_bytes_by_device).entries()) {
          const card = cards.find(card=>card.id===uuid);
          const name = card?.name || `GPU ${index + 1}`;
          const unique = cards.filter(item=>item.name===name).length > 1 ? `${name} · ${uuid.slice(-6)}` : name;
          const input = numeric(resources, `${unique} memory budget (MiB)`, 0, 0, Math.floor(bytes / MIB));
          input.title = `Agent Rocko resource ID: ${uuid}`;
          gpuReservations.push({ uuid, input });
        }
        drawFields();
        say("Find models available in LM Studio, then choose one to load.");
        await refreshStatus();
      } catch (error) { showError(error); }
      finally { busy = false; enable(); }
    }
    async function discoverModels() {
      if (busy) return;
      busy = true; enable(); say("Finding downloaded models…");
      try {
        const result = await request("inventory", {}, true);
        if (!active) return;
        if (!Array.isArray(result.downloaded) || result.downloaded.length > 4096) throw new Error("Model inventory exceeded its supported size.");
        models = result.downloaded;
        hardware.replaceChildren();
        const survey = result.hardware_survey;
        sdkGpuDevices = [];
        hardware.hidden = !survey;
        if (survey) {
          hardware.append(el("summary", "", "LM Studio GPU selectors"));
          if (survey.state !== "available" || !Array.isArray(survey.engines)) {
            hardware.append(el("p", "", "GPU mapping is unavailable. Do not guess a GPU index."));
          } else {
            const byId = new Map(); let ambiguous = survey.engines.length > 8;
            for (const engine of survey.engines.slice(0, 8)) {
              if (engine.devices?.length > 256) ambiguous = true;
              hardware.append(el("p", "", `${engine.name} ${engine.version} (${engine.platform})`));
              for (const device of (engine.devices || []).slice(0, 256)) {
                hardware.append(el("p", "", `SDK GPU ${device.sdk_device_id}: ${device.name} (${(device.dedicated_memory_bytes / 1024 ** 3).toFixed(1)} GiB)`));
                if (Number.isSafeInteger(device.sdk_device_id) && device.sdk_device_id>=0 && typeof device.name==="string") {
                  if (byId.has(device.sdk_device_id) && byId.get(device.sdk_device_id).name!==device.name) ambiguous=true;
                  byId.set(device.sdk_device_id,device);
                }
              }
              if (engine.changes_device_order) hardware.append(el("p", "", `Runtime reorders visible devices: ${(engine.visible_device_ids || []).join(", ")}. Confirm this mapping before loading.`));
            }
            if (!ambiguous) sdkGpuDevices=[...byId.values()];
            else hardware.append(el("p", "", "The GPU map is incomplete or differs between engines. Use your engine's GPU IDs; Agent Rocko has not guessed a common numbering."));
          }
        }
        modelSelect.replaceChildren();
        const empty = el("option", "", "Choose a model"); empty.value = ""; modelSelect.append(empty);
        for (const model of models) {
          const variant = model.modelKey.includes("@") ? ` · ${model.modelKey.split("@").at(-1)}` : "";
          const option = el("option", "", `${model.displayName || model.modelKey}${variant} · ${model.type === "embedding" ? "Embedding" : "Chat"}`);
          option.value = model.modelKey; modelSelect.append(option);
        }
        say(models.length ? `Found ${models.length} downloaded models. Choose a model and review its settings.`
          : "No downloaded models found. Download a model in LM Studio, then try Find models.");
      } catch (error) { showError(error); }
      finally { busy = false; enable(); }
    }
    modelSelect.addEventListener("change", async () => {
      const selected = models.find((model) => model.modelKey === modelSelect.value);
      confirm.checked = false;
      if (selected) {
        busy = true; enable(); say("Reading load settings for the selected model…");
        try {
          const result = await request("options", { model_type: selected.type });
          if (!active || modelSelect.value !== selected.modelKey) return;
          options = result; drawFields();
          say("Review this model's load settings and resource reservations, then confirm to load.");
        } catch (error) { showError(error); }
        finally { busy = false; enable(); }
      } else enable();
    });

    async function refreshStatus() {
      const version = ++statusVersion;
      const result = await request("status");
      if (!active || version !== statusVersion) return;
      instanceActions.length = 0;
      instances.replaceChildren(el("h3", "", "Active models"));
      if (!Array.isArray(result.instances) || result.instances.length > 116) throw new Error("Invalid instance status.");
      const past = result.instances.filter((record) => ["released", "rejected"].includes(record.state));
      instances.hidden = result.instances.length === past.length;
      history.hidden = past.length === 0;
      history.replaceChildren(el("summary", "", `Recent instances (${past.length})`));
      const pending = result.instances.find((record) => record.command_key === pendingCommandKey);
      if (pending && ["ready", "released", "rejected"].includes(pending.state)) {
        unknown = false; enable();
      }
      for (const record of result.instances) {
        const row = el("div", "panel");
        row.setAttribute("data-lmstudio-instance", record.instance_id);
        row.append(el("strong", "", record.request.model_key), el("p", "",
          `${record.state} · ${record.snapshot?.context_length || record.request.config.contextLength} ${record.snapshot ? "context" : "requested context"} · ${record.active_requests} active`));
        if (record.state === "loading") {
          const progress = el("progress"); progress.max = 1; progress.value = record.progress;
          progress.setAttribute("aria-label", "Model load progress"); row.append(progress);
        }
        if (record.routing_qualified === false) row.append(el("p", "", record.routing_note || "Engine overrides are for manual use; this model is not published as an agent route."));
        if (record.inference_capacity) row.append(el("p", "", `Concurrent predictions: ${record.inference_capacity}.`));
        if (record.error) row.append(el("p", "", `Needs attention: ${record.error_message || record.error}`));
        const initial = record.initial_failure;
        if (initial && (initial.error !== record.error || initial.error_message !== record.error_message)) {
          const failure = el("details");
          failure.append(el("summary", "", "Original failure"), el("p", "", initial.error_message || initial.error));
          row.append(failure);
        }
        if (record.state === "uncertain") {
          row.append(el("p", "", "Agent Rocko keeps the memory reservation until it confirms the model stopped. Check recovery to find the existing instance; this does not load another copy."));
          const inspect = button("Check recovery", () => inspectRecovery(record.instance_id, row));
          instanceActions.push({node:inspect,instanceId:record.instance_id,allowed:()=>true});
          inspect.disabled = busy; row.append(inspect);
          if (!record.snapshot) {
            const cleanup = el("details"); cleanup.append(el("summary", "", "Release after remote stop"));
            cleanup.append(el("p", "", "Use only after stopping this load in LM Studio or fully quitting and restarting LM Studio. Stopping its HTTP server alone is insufficient. Agent Rocko will also check that this instance is absent."));
            const note = el("input", "creator-input"); note.type = "text"; note.maxLength = 512;
            field(cleanup, "How was the load stopped?", note);
            const stopped = el("input", "creator-checkbox"); stopped.type = "checkbox";
            field(cleanup, "I confirmed that this remote load stopped", stopped);
            const release = button("Release reservation", async () => {
              if (busy || !stopped.checked || !note.value.trim()) return;
              busy = true; enable(); release.disabled = true; say("Checking the instance and recording your confirmation…");
              try {
                await request("release_interrupted", {instance_id:record.instance_id,
                  expected_command_key:record.command_key, confirmed_remote_stop:true, reason:note.value.trim()}, true);
                completeInstanceAction(record.instance_id);
                say("Reservation released. Your remote-stop confirmation was saved.");
              } catch (error) { showError(error); }
              finally { busy = false; enable(); if (active) refreshStatus().catch(showError); }
            });
            const enableRelease = () => enable();
            instanceActions.push({node:release,instanceId:record.instance_id,allowed:()=>stopped.checked && !!note.value.trim()});
            stopped.addEventListener("change", enableRelease); note.addEventListener("input", enableRelease);
            enableRelease(); cleanup.append(release); row.append(cleanup);
          }
        }
        const readback = record.configuration_readback;
        if (readback?.not_reported?.length) row.append(el("p", "", `LM Studio did not report: ${readback.not_reported.map((name) => LABELS[name.split(".").at(-1)] || name).join(", ")}.`));
        if (readback?.different?.length) row.append(el("p", "", "Some applied settings differ. Review Applied settings below."));
        if (!["released", "rejected"].includes(record.state)) {
          const unload = button("Unload", () => unloadModel(record.instance_id));
          instanceActions.push({node:unload,instanceId:record.instance_id,allowed:()=>!record.active_requests && record.state !== "loading" && !!record.snapshot});
          unload.disabled = busy || record.active_requests > 0 || record.state === "loading" || !record.snapshot;
          if (!record.snapshot) unload.title = "Recover a confirmed instance before unloading it.";
          row.append(unload);
        }
        const details = el("details"); details.append(el("summary", "", record.snapshot ? "Applied settings" : "Requested settings"),
          el("pre", "", JSON.stringify(record.snapshot?.load_config || record.request.config, null, 2)));
        row.append(details);
        (["released", "rejected"].includes(record.state) ? history : instances).append(row);
      }
      if (result.maintenance_error) say(`Ownership check needs attention: ${result.maintenance_error}`);
    }
    function poll() {
      if (!active || !busy) return;
      timer = setTimeout(async () => {
        try { await refreshStatus(); } catch { /* The effect request retains its own outcome. */ }
        poll();
      }, 1000);
    }
    function loadBody(selected) {
        const config = {};
        const selectedValue = key => fields.find(item => item.key === key)?.node.value;
        const simpleAvailable = fields.some(item => item.key === "speculativeDraftSimple");
        const simple = selectedValue("speculativeDraftSimple") === "true", mtp = selectedValue("speculativeDraftMtp") === "true";
        if (simple && mtp) throw new Error("Choose built-in MTP or a separate draft model; they cannot be combined.");
        if (simple && !selectedValue("speculativeDraftModel")?.trim()) throw new Error("Choose a downloaded draft model for separate drafting.");
        const low=selectedValue("speculativeDraftMinTokens"), high=selectedValue("speculativeDraftMaxTokens");
        if ((simple || mtp) && low && high && Number(low)>Number(high)) throw new Error("Minimum draft tokens must not exceed maximum draft tokens.");
        const allowed = fields.find(item => item.key === "disabledGpus" && item.inputs);
        const mainGpu = selectedValue("mainGpu");
        if (allowed && !allowed.inputs.some(input => input.checked) && selectedValue("ratio") !== "off") throw new Error("Allow at least one GPU, or choose CPU only.");
        if (allowed && mainGpu && allowed.inputs.some(input => input.value === mainGpu && !input.checked)) throw new Error("The main GPU is excluded. Allow that card or choose a different main GPU.");
        for (const item of fields) {
          if (item.group === "promptTemplate" && item.key === "type" && !selectedValue("jinjaPromptTemplate")) continue;
          if (item.key === "speculativeDraftModel" && simpleAvailable && !simple) continue;
          if (["speculativeDraftMaxTokens","speculativeDraftMinTokens","speculativeDraftMinContinueProbability"].includes(item.key) && simpleAvailable && !simple && !mtp) continue;
          if (item.custom && item.node.value === "custom" && item.custom.value === "") throw new Error("Enter a GPU layer percentage from 0 to 100.");
          const value = item.readValue ? item.readValue() : item.key === "jinjaPromptTemplate" && item.group === "promptTemplate" && item.schema.properties?.template?.type === "string"
            ? item.node.value ? {template:item.node.value} : undefined
            : item.custom && item.node.value === "custom"
            ? Number(item.custom.value) === 0 ? "off" : parseLoadField(item.custom.value, { type: "number", minimum: 0, maximum: 100 }) / 100
            : parseLoadField(item.node.value, item.schema);
          if (value === undefined) continue;
          if (item.group) (config[item.group] ||= {})[item.key] = value;
          else config[item.key] = value;
        }
        const vram = {};
        for (const item of gpuReservations) {
          const amount = parseLoadField(item.input.value, { type: "integer", minimum: 0 });
          if (amount) vram[item.uuid] = amount * MIB;
        }
        const ttlSeconds = ttlMode.value === "manual" ? 0
          : parseLoadField(ttl.value, { type: "integer", minimum: 1, maximum: 604800 });
        if (ttlSeconds === undefined) throw new Error("Enter idle seconds or choose No automatic unload.");
        const ramMiB = parseLoadField(ram.value, { type: "integer", minimum: 1 });
        if (ramMiB === undefined) throw new Error("Enter a RAM reservation in MiB.");
        return { command_key: makeIdentity("lmstudio-load"), model_key: selected.modelKey, model_type: selected.type,
          config, ttl_seconds: ttlSeconds, confirmed: true,
          resources: { cpu_millicores: 0, ram_bytes: ramMiB * MIB,
            process_slots: 0, io_read_bytes_per_second: 0, io_write_bytes_per_second: 0,
            network_receive_bytes_per_second: 0, network_send_bytes_per_second: 0,
            vram_bytes_by_device: vram, provider_slots_by_provider: {} } };
    }
    async function fitContext() {
      if (fitButton.disabled) return;
      let body;
      try { body = loadBody(models.find(model=>model.modelKey===modelSelect.value)); }
      catch(error) { showError(error); return; }
      busy=true;confirm.checked=false;enable();say("Estimating context within available memory… No model is being loaded.");
      try {
        const result=await request("fit",{model_key:body.model_key,config:body.config,resources:body.resources},true);
        if(!active)return;
        for(const item of fields) {
          const value=item.group?result.config[item.group]?.[item.key]:result.config[item.key];
          if(value===undefined)continue;
          if(item.key==="contextLength"||item.key==="mainGpu")item.node.value=String(value);
          if(["offloadKVCacheToGpu","keepModelInMemory","tryMmap"].includes(item.key))item.node.value=JSON.stringify(value);
          if(item.key==="disabledGpus") {
            item.node.value=value.join(",");
            for(const input of item.inputs||[])input.checked=!value.includes(Number(input.value));
          }
        }
        ram.value=String(Math.floor(result.resources.ram_bytes/MIB));
        for(const item of gpuReservations)item.input.value=String(Math.floor((result.resources.vram_bytes_by_device[item.uuid]||0)/MIB));
        say(`Suggested context: ${result.config.contextLength.toLocaleString()} tokens. Reservations use the estimate plus ${Math.round((result.safety_margin-1)*100)}% and host overhead (${result.estimate.memory.confidence} confidence). Review before Load model. Other work can change available memory.`);
      } catch(error) { showError(error); }
      finally {busy=false;enable();}
    }
    async function loadModel() {
      if (loadButton.disabled) return;
      let body;
      try { body = loadBody(models.find(model=>model.modelKey===modelSelect.value)); }
      catch(error) { showError(error); return; }
      busy = true; enable(); say("Loading model… Progress and applied settings appear below."); poll();
      header.scrollIntoView?.({ block: "nearest", behavior: globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
      pendingCommandKey = body.command_key;
      try {
        const result = await request("load", body, true);
        say(`Model ${result.instance.state}.`);
      } catch (error) {
        unknown = !["models.lmstudio.invalid_request", "models.lmstudio.busy", "models.lmstudio.cancelled"].includes(error?.code);
        showError(error);
        if (unknown) say("Load outcome needs checking. Refresh the instance status before starting another load.");
      } finally {
        busy = false; clearTimeout(timer); confirm.checked = false; enable();
        if (active) refreshStatus().catch(showError);
      }
    }
    async function unloadModel(instanceId) {
      if (busy) return;
      busy = true; enable(); say("Unloading the selected Agent Rocko instance…");
      try { await request("unload", { instance_id: instanceId, confirmed: true }, true); completeInstanceAction(instanceId); say("Model unloaded."); }
      catch (error) { showError(error); }
      finally { busy = false; enable(); if (active) refreshStatus().catch(showError); }
    }
    async function inspectRecovery(instanceId, row) {
      if (busy) return;
      busy = true; enable(); say("Checking the interrupted instance…");
      try {
        const result = await request("inspect", { instance_id: instanceId }, true);
        if (!active) return;
        const observed = result.observed;
        row.append(el("p", "", `Found ${observed.modelKey} with ${observed.load_config?.contextLength} context. Recovery will use this existing instance.`));
        const recover = button("Recover this instance", async () => {
          if (busy) return;
          busy = true; enable(); recover.disabled = true; say("Recovering the observed instance…");
          try {
            await request("recover", { instance_id: instanceId, expected_reference: observed.instanceReference, confirmed: true }, true);
            completeInstanceAction(instanceId);
            say("Instance recovered. No model was reloaded.");
          } catch (error) { showError(error); }
          finally { busy = false; enable(); if (active) refreshStatus().catch(showError); }
        });
        instanceActions.push({node:recover,instanceId,allowed:()=>true});
        row.append(recover);
        say("Review the observed model, then choose Recover this instance.");
      } catch (error) { showError(error); }
      finally { busy = false; enable(); }
    }
    initialize();
    return {
      suspend() { active = false; clearTimeout(timer); for (const controller of controllers) controller.abort(); },
      resume() { active = true; refreshStatus().catch(showError); },
      dispose() { active = false; clearTimeout(timer); for (const controller of controllers) controller.abort(); }
    };
  };
}
