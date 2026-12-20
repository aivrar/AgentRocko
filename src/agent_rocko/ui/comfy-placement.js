"use strict";

export function normalizePlacement(raw) {
  if (raw === null) return null;
  const fields = ["mode", "eligible_devices", "primary_device", "reserve_mb", "device_reserve_mb", "overrides", "require_all", "allow_cpu"];
  if (!raw || typeof raw !== "object" || Array.isArray(raw) || Object.keys(raw).some(key => !fields.includes(key))) throw new TypeError("Invalid placement policy");
  const text = value => {
    if (typeof value !== "string" || !value.length || value.length > 256 || value !== value.trim() || /[\x00-\x1f]/u.test(value)) throw new TypeError("Invalid placement identity");
    return value;
  };
  const number = value => {
    if (!Number.isSafeInteger(value) || value < 0 || value > 262144) throw new TypeError("Headroom must be 0 to 262144 MiB");
    return value;
  };
  const pick = (key, fallback) => Object.hasOwn(raw, key) ? raw[key] : fallback;
  const mode = pick("mode", "auto");
  if (!["single", "auto", "manual"].includes(mode)) throw new TypeError("Invalid placement mode");
  const eligible = pick("eligible_devices", []);
  if (!Array.isArray(eligible) || eligible.length > 16 || new Set(eligible).size !== eligible.length) throw new TypeError("Choose up to 16 distinct GPUs");
  const result = {mode, eligible_devices: eligible.map(text), primary_device: raw.primary_device === undefined || raw.primary_device === null ? null : text(raw.primary_device), reserve_mb: number(pick("reserve_mb", 1024))};
  for (const [key, limit] of [["device_reserve_mb", 16], ["overrides", 512]]) {
    const value = pick(key, {});
    if (value === null || typeof value !== "object" || Array.isArray(value) || Object.keys(value).length > limit) throw new TypeError(`Invalid ${key}`);
    result[key] = Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => [text(k), key === "overrides" ? text(v) : number(v)]));
  }
  for (const key of ["require_all", "allow_cpu"]) {
    result[key] = pick(key, false);
    if (typeof result[key] !== "boolean") throw new TypeError(`Invalid ${key}`);
  }
  return result;
}

export function renderComfyPlacement({policy, devices = [], deviceNames = [], plan = null, stale = false, busy = false, onChange}) {
  const el = (tag, text = "") => { const node = document.createElement(tag); node.textContent = text; return node; };
  const panel = el("details"); panel.className = "creator-advanced";
  panel.open = policy !== null;
  panel.append(el("summary", "Workflow GPU placement"));
  const help = el("p", "Place model components across the worker's GPUs. This does not split one model across GPUs. Save with the workflow or change it for this run; memory is checked again before submission.");
  help.className = "creator-field-help"; panel.append(help);
  const grid = el("div"); grid.className = "creator-form-grid two"; panel.append(grid);
  const input = (label, node) => { const field = el("label", label); field.className = "creator-field"; field.style.overflowWrap = "anywhere"; node.className = "creator-input"; node.disabled = busy; node.setAttribute("aria-label", label); field.append(node); grid.append(field); return node; };
  const select = (label, options, selected, update) => {
    const node = el("select");
    options.forEach(([value, title]) => { const option = el("option", title); option.value = value; node.append(option); });
    node.value = selected; node.addEventListener("change", () => update(node.value)); return input(label, node);
  };
  const change = patch => onChange(normalizePlacement({...policy, ...patch}));
  select("Placement", [["off", "Use the workflow's own GPU choices"], ["single", "Single GPU"], ["auto", "Automatic"], ["manual", "Manual"]], policy?.mode ?? "off", mode => onChange(mode === "off" ? null : normalizePlacement({...policy, mode})));
  if (policy === null) return panel;
  const known = [...new Set([...devices, ...(plan?.devices ?? []).map(row => row.stable_id).filter(id => id && id !== "cpu"), ...policy.eligible_devices, ...Object.keys(policy.device_reserve_mb), ...(policy.primary_device ? [policy.primary_device] : [])])];
  const names=new Map(deviceNames.map(row=>[row.id,row.name]));
  for(const row of plan?.devices??[])if(!names.has(row.stable_id)&&row.name)names.set(row.stable_id,row.name);
  const display=id=>names.get(id) ? `${names.get(id)}${known.filter(other=>names.get(other)===names.get(id)).length>1?` · ${id.slice(-8)}`:""}` : id;
  const targets = known.map(id => [id, display(id)]);
  select("Primary GPU", [["", "Worker primary"], ...targets], policy.primary_device ?? "", value => change({primary_device: value || null}));
  const reserve = input("Headroom per GPU (MiB)", el("input")); reserve.type = "number"; reserve.min = "0"; reserve.max = "262144"; reserve.value = String(policy.reserve_mb);
  reserve.addEventListener("change", () => { if (reserve.value !== "" && reserve.checkValidity()) change({reserve_mb: Number(reserve.value)}); else reserve.reportValidity(); });
  const flag = (label, value, update) => { const field = el("label", label), box = el("input"); box.type = "checkbox"; box.checked = value; box.disabled = busy; box.setAttribute("aria-label", label); box.addEventListener("change", () => update(box.checked)); field.prepend(box); panel.append(field); };
  flag("Use every eligible GPU", policy.require_all, require_all => change({require_all}));
  flag("Allow running parts on the CPU", policy.allow_cpu, allow_cpu => {
    if (allow_cpu) return change({allow_cpu});
    const overrides = Object.fromEntries(Object.entries(policy.overrides).filter(([, target]) => target !== "cpu"));
    change({allow_cpu, overrides});
  });
  panel.append(el("p", "Eligible GPUs: leave all unchecked to use the worker's full pool."));
  for (const id of known) {
    flag(display(id), policy.eligible_devices.includes(id), checked => change({eligible_devices: checked ? [...policy.eligible_devices, id] : policy.eligible_devices.filter(value => value !== id)}));
    const control = input(`Headroom override ${display(id)} (MiB)`, el("input")); control.title=`GPU ID: ${id}`;control.type = "number"; control.min = "0"; control.max = "262144"; control.placeholder = "Use default"; control.value = policy.device_reserve_mb[id] === undefined ? "" : String(policy.device_reserve_mb[id]);
    control.addEventListener("change", () => {
      if (!control.checkValidity()) return control.reportValidity();
      const next = {...policy.device_reserve_mb}; if (control.value === "") delete next[id]; else next[id] = Number(control.value);
      change({device_reserve_mb: next});
    });
  }
  if (!known.length) panel.append(el("p", "Start or select a worker, then refresh its status to choose GPUs."));
  const ids = [...new Set([...(plan?.components ?? []).map(row => row.component_id), ...(plan?.unassigned_component_ids ?? []), ...Object.keys(policy.overrides)])];
  for (const id of ids) select(`Target ${id}`, [["", "Automatic"], ...targets, ...(policy.allow_cpu ? [["cpu", "CPU"]] : []), ...(!known.includes(policy.overrides[id]) && policy.overrides[id] && policy.overrides[id] !== "cpu" ? [[policy.overrides[id], policy.overrides[id]]] : [])], policy.overrides[id] ?? "", value => {
    const next = {...policy.overrides}; if (value) next[id] = value; else delete next[id]; change({overrides: next});
  });
  panel.append(el("p", "Analyze graph to list component targets and memory estimates. Manual placement requires a target for every component."));
  if (plan) {
    const status = el("p", stale ? "Settings changed. Analyze again to refresh the plan." : plan.valid ? "Placement fits the observed budgets. Rechecked at submission." : "Placement blocked. Adjust targets, headroom, or the worker budget."); status.setAttribute("role", "status"); panel.append(status);
    for (const message of [...plan.blockers, ...plan.warnings]) panel.append(el("p", message));
    for (const row of plan.devices) panel.append(el("p", `${row.name}: estimated ${row.estimated_total_peak_mb} MiB / ${row.usable_mb} MiB available after headroom.`));
  }
  return panel;
}
