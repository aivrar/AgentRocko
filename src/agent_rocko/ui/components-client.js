import { createRuntimeUpdateClient } from "./runtime-update-client.js";
import { nativeInstallTimeoutLimit, nativeInstallDefaultTimeout } from "./native-install-limits.js";

"use strict";

const COMPONENTS_PATH = "/components";
const COMPONENTS_ACTIONS_PATH = "/components/actions";
const DEFAULT_TIMEOUT_MS = 5000;
const ACTION_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_UI_EFFECT_TIMEOUT_SECONDS = 895;
// Keep five seconds of the standard 30-minute resource lease for cleanup.
const MAX_PACK_TIMEOUT_SECONDS = 1795;
const MAX_COMPONENTS = 512;
const MAX_SHARED_GROUPS = 128;
const MAX_BLOCKERS_PER_COMPONENT = 512;
const MAX_PLAN_BLOCKERS = 4096;
const MAX_UPDATE_REQUIREMENTS = 640;
const MAX_QUERY_BYTES = 64 * 1024;
const IDENTIFIER = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;
const SHA256 = /^[0-9a-f]{64}$/;
const PLAN_DIGEST = /^sha256:[0-9a-f]{64}$/;
const CHANGE_TOKEN = /^components:sha256:[0-9a-f]{24}$/;
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const TRANSACTION_ID = /^tx-[0-9a-f]{32}$/;
const PACK_ACQUISITION_ID = /^pack-acquire-[0-9a-f]{48}$/;
const NATIVE_ACQUISITION_ID = /^acquire-[0-9a-f]{48}$/;
const NATIVE_INSTALLATION_ID = /^install-[0-9a-f]{48}$/;
const NATIVE_RELEASE_ID = /^release-[0-9a-f]{32}$/;

const INSTALL_STATUSES = new Set([
  "absent", "installing", "installed", "disabled", "update_available",
  "updating", "failed", "removing"
]);
const QUALIFICATION_STATUSES = new Set([
  "qualified", "pending_ar_qualification", "unsupported"
]);
const UPDATE_POLICIES = new Set(["pinned", "explicit_check"]);
const INSTALL_METHODS = new Set([
  "python_package", "python_bundle", "isolated_python", "managed_content", "git_checkout", "source_build", "node_package",
  "native_archive", "donor_transfer", "built_in"
]);
const ENVIRONMENTS = new Set([
  "shared_python", "isolated_python", "shared_node_runtime", "native_executable", "managed_content"
]);
const LIFECYCLES = new Set([
  "native_archive", "component_pack", "candidate_rootfs", "built_in", "unavailable"
]);
const PLAN_ACTIONS = new Set([
  "install", "update", "enable", "unchanged", "blocked_unqualified"
]);

class ComponentsProjectionError extends Error {
  constructor(message) {
    super(message);
    this.name = "ComponentsProjectionError";
  }
}

export class ComponentsClientError extends Error {
  constructor(message, { code = "components.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "ComponentsClientError";
    this.code = code;
  }
}

function invalid(message) {
  throw new ComponentsProjectionError(message);
}

function record(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    invalid(`${name} must be an object`);
  }
  return value;
}

function exactRecord(value, name, keys) {
  const selected = record(value, name);
  const actual = Object.keys(selected).sort();
  const expected = [...keys].sort();
  if (actual.length !== expected.length || actual.some((key, index) => key !== expected[index])) {
    invalid(`${name} fields are invalid`);
  }
  return selected;
}

function boundedText(value, name, maximum = 2048) {
  if (typeof value !== "string" || value.length < 1 || value.length > maximum) {
    invalid(`${name} must be bounded text`);
  }
  return value;
}

function nullableText(value, name, maximum = 2048) {
  if (value === null) return null;
  return boundedText(value, name, maximum);
}

function identifier(value, name) {
  if (typeof value !== "string" || value.length > 256 || !IDENTIFIER.test(value)) {
    invalid(`${name} must be an identifier`);
  }
  return value;
}

function booleanValue(value, name) {
  if (typeof value !== "boolean") invalid(`${name} must be boolean`);
  return value;
}

function safeInteger(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    invalid(maximum === Number.MAX_SAFE_INTEGER
      ? `${name} must be a safe integer at least ${minimum}`
      : `${name} must be a safe integer within [${minimum}, ${maximum}]`);
  }
  return value;
}

function nullableInteger(value, name) {
  if (value === null) return null;
  return safeInteger(value, name);
}

function enumValue(value, name, allowed) {
  if (!allowed.has(value)) invalid(`${name} is invalid`);
  return value;
}

function uniqueStrings(value, name, maximum, validate = boundedText) {
  if (!Array.isArray(value) || value.length > maximum) {
    invalid(`${name} must contain at most ${maximum} entries`);
  }
  const selected = value.map((item, index) => validate(item, `${name}[${index}]`));
  if (new Set(selected).size !== selected.length) invalid(`${name} must be unique`);
  return selected;
}

function timestamp(value, name) {
  boundedText(value, name, 128);
  if (Number.isNaN(Date.parse(value))) invalid(`${name} must be a timestamp`);
  return value;
}

function patternedText(value, name, pattern, maximum = 256) {
  if (typeof value !== "string" || value.length > maximum || !pattern.test(value)) {
    invalid(`${name} is invalid`);
  }
  return value;
}

function nullablePatternedText(value, name, pattern, maximum = 256) {
  if (value === null) return null;
  return patternedText(value, name, pattern, maximum);
}

function nullableBoolean(value, name) {
  if (value === null) return null;
  return booleanValue(value, name);
}

function nullableSafeInteger(value, name, minimum = 0) {
  if (value === null) return null;
  return safeInteger(value, name, minimum);
}

function finiteInteger(value, name, minimum = 0) {
  if (typeof value !== "number" || !Number.isFinite(value) || !Number.isInteger(value) || value < minimum) {
    invalid(`${name} must be an integer at least ${minimum}`);
  }
  return value;
}

function validateDigestMap(value, name, { maximum = 128 } = {}) {
  const selected = record(value, name);
  const keys = Object.keys(selected);
  if (keys.length > maximum) invalid(`${name} exceeds its bound`);
  for (const key of keys) {
    identifier(key, `${name} key`);
    patternedText(selected[key], `${name}.${key}`, SHA256, 64);
  }
  return selected;
}

function sameStringMap(left, right) {
  const leftKeys = Object.keys(left).sort();
  const rightKeys = Object.keys(right).sort();
  return leftKeys.length === rightKeys.length &&
    leftKeys.every((key, index) => key === rightKeys[index] && left[key] === right[key]);
}

function validateTarget(value, name) {
  const target = exactRecord(value, name, [
    "version", "ref", "source", "qualification_status", "update_policy"
  ]);
  nullableText(target.version, `${name}.version`);
  nullableText(target.ref, `${name}.ref`);
  boundedText(target.source, `${name}.source`);
  enumValue(target.qualification_status, `${name}.qualification_status`, QUALIFICATION_STATUSES);
  enumValue(target.update_policy, `${name}.update_policy`, UPDATE_POLICIES);
  return target;
}

function validateEstimate(value, name) {
  const estimate = exactRecord(value, name, [
    "download_bytes", "install_seconds", "build_seconds"
  ]);
  nullableInteger(estimate.download_bytes, `${name}.download_bytes`);
  nullableInteger(estimate.install_seconds, `${name}.install_seconds`);
  nullableInteger(estimate.build_seconds, `${name}.build_seconds`);
  return estimate;
}

function validateCompatibility(value, name) {
  const compatibility = exactRecord(value, name, ["python", "environment", "notes"]);
  const isolated = compatibility.environment === "isolated_python";
  if (typeof compatibility.python !== "string" || (isolated
    ? !/^3\.(?:12|13|14)\.\d{1,2}$/.test(compatibility.python)
    : compatibility.python !== "3.14.7")) invalid(`${name}.python is invalid`);
  enumValue(compatibility.environment, `${name}.environment`, ENVIRONMENTS);
  boundedText(compatibility.notes, `${name}.notes`);
  return compatibility;
}

function validateBlockers(value, name, maximum = MAX_BLOCKERS_PER_COMPONENT) {
  if (!Array.isArray(value) || value.length > maximum) {
    invalid(`${name} must contain at most ${maximum} entries`);
  }
  const identities = [];
  for (const [index, raw] of value.entries()) {
    const blocker = exactRecord(raw, `${name}[${index}]`, ["code", "subject_id"]);
    identifier(blocker.code, `${name}[${index}].code`);
    identifier(blocker.subject_id, `${name}[${index}].subject_id`);
    identities.push(`${blocker.code}\u0000${blocker.subject_id}`);
  }
  if (new Set(identities).size !== identities.length) invalid(`${name} must be unique`);
  return value;
}

function validateInstallability(value, name, { includeId = false } = {}) {
  const keys = [
    "status", "lifecycle", "action_required", "qualified_lock_available",
    "driver_available", "shared_groups_ready", "blockers",
    "omitted_blocker_count", "automatic_execution"
  ];
  if (includeId) keys.unshift("id");
  const result = exactRecord(value, name, keys);
  if (includeId) identifier(result.id, `${name}.id`);
  enumValue(result.status, `${name}.status`, new Set(["ready", "blocked"]));
  enumValue(result.lifecycle, `${name}.lifecycle`, LIFECYCLES);
  booleanValue(result.action_required, `${name}.action_required`);
  booleanValue(result.qualified_lock_available, `${name}.qualified_lock_available`);
  booleanValue(result.driver_available, `${name}.driver_available`);
  booleanValue(result.shared_groups_ready, `${name}.shared_groups_ready`);
  validateBlockers(result.blockers, `${name}.blockers`);
  safeInteger(result.omitted_blocker_count, `${name}.omitted_blocker_count`);
  if (result.automatic_execution !== false) invalid(`${name}.automatic_execution must be false`);
  if (result.status === "ready" && (result.blockers.length || result.omitted_blocker_count)) {
    invalid(`${name} cannot be ready with blockers`);
  }
  if (result.status === "blocked" && !result.blockers.length && !result.omitted_blocker_count) {
    invalid(`${name} must explain a blocked status`);
  }
  return result;
}

function validateSharedGroup(value, name) {
  const group = exactRecord(value, name, [
    "id", "display_name", "kind", "install_scope", "target", "estimate"
  ]);
  identifier(group.id, `${name}.id`);
  boundedText(group.display_name, `${name}.display_name`);
  enumValue(group.kind, `${name}.kind`, new Set(["python", "system", "node", "native"]));
  if (group.install_scope !== "shared_once") invalid(`${name}.install_scope is invalid`);
  validateTarget(group.target, `${name}.target`);
  validateEstimate(group.estimate, `${name}.estimate`);
  return group;
}

function validateOffer(value, name) {
  const offer = exactRecord(value, name, [
    "id", "display_name", "kind", "description", "installed_status",
    "selected_by_default", "starts_automatically", "activation_policy",
    "expensive", "requires_build", "install_method", "target", "estimate",
    "compatibility", "depends_on", "shared_dependency_groups", "capabilities",
    "installability", "license", "hardware", "cost"
  ]);
  identifier(offer.id, `${name}.id`);
  boundedText(offer.display_name, `${name}.display_name`);
  identifier(offer.kind, `${name}.kind`);
  boundedText(offer.description, `${name}.description`);
  enumValue(offer.installed_status, `${name}.installed_status`, INSTALL_STATUSES);
  if (offer.selected_by_default !== false) invalid(`${name}.selected_by_default must be false`);
  if (offer.starts_automatically !== false) invalid(`${name}.starts_automatically must be false`);
  if (offer.activation_policy !== "on_demand") invalid(`${name}.activation_policy is invalid`);
  booleanValue(offer.expensive, `${name}.expensive`);
  booleanValue(offer.requires_build, `${name}.requires_build`);
  enumValue(offer.install_method, `${name}.install_method`, INSTALL_METHODS);
  validateTarget(offer.target, `${name}.target`);
  validateEstimate(offer.estimate, `${name}.estimate`);
  validateCompatibility(offer.compatibility, `${name}.compatibility`);
  uniqueStrings(offer.depends_on, `${name}.depends_on`, MAX_COMPONENTS, identifier);
  uniqueStrings(
    offer.shared_dependency_groups,
    `${name}.shared_dependency_groups`,
    MAX_SHARED_GROUPS,
    identifier
  );
  uniqueStrings(offer.capabilities, `${name}.capabilities`, MAX_COMPONENTS, boundedText);
  validateInstallability(offer.installability, `${name}.installability`);

  const license = exactRecord(offer.license, `${name}.license`, [
    "status", "identifier", "acceptance_required"
  ]);
  enumValue(license.status, `${name}.license.status`, new Set(["known", "unknown"]));
  if (license.identifier !== null) boundedText(license.identifier, `${name}.license.identifier`, 512);
  if (license.acceptance_required !== null) {
    booleanValue(license.acceptance_required, `${name}.license.acceptance_required`);
  }

  const hardware = exactRecord(offer.hardware, `${name}.hardware`, ["status", "requirements"]);
  enumValue(hardware.status, `${name}.hardware.status`, new Set(["known", "unknown"]));
  uniqueStrings(hardware.requirements, `${name}.hardware.requirements`, 64, boundedText);

  const cost = exactRecord(offer.cost, `${name}.cost`, ["status", "estimated_microunits"]);
  enumValue(cost.status, `${name}.cost.status`, new Set([
    "known", "estimated", "included", "local_hardware", "unknown"
  ]));
  nullableInteger(cost.estimated_microunits, `${name}.cost.estimated_microunits`);
  return offer;
}

function validateFirstRunProjection(value) {
  const keys = [
    "schema_version", "product_id", "base_install", "python",
    "unselected_downloads_or_starts", "explicit_selection_required", "offers",
    "shared_dependency_groups", "state_revision", "catalog_changed"
  ];
  // Baby step 8: a server that knows about Python environments says whether AR needs a restart to use a new one.
  if (value && typeof value === "object" && Object.hasOwn(value, "restart_needed")) keys.push("restart_needed");
  const result = exactRecord(value, "first-run projection", keys);
  if (Object.hasOwn(result, "restart_needed")) booleanValue(result.restart_needed, "first-run restart_needed");
  if (result.schema_version !== 1 || result.product_id !== "agent-rocko" ||
      result.base_install !== "lean") invalid("first-run identity is invalid");
  const python = exactRecord(result.python, "first-run python", [
    "version", "installation_mode", "virtual_environment_policy"
  ]);
  if (python.version !== "3.14.7" || python.installation_mode !== "direct" ||
      python.virtual_environment_policy !== "none_by_default") {
    invalid("first-run Python contract is invalid");
  }
  if (result.unselected_downloads_or_starts !== false ||
      result.explicit_selection_required !== true) {
    invalid("first-run opt-in contract is invalid");
  }
  if (!Array.isArray(result.offers) || result.offers.length > MAX_COMPONENTS) {
    invalid("first-run offers exceed their bound");
  }
  if (!Array.isArray(result.shared_dependency_groups) ||
      result.shared_dependency_groups.length > MAX_SHARED_GROUPS) {
    invalid("first-run shared dependency groups exceed their bound");
  }
  result.offers.forEach((offer, index) => validateOffer(offer, `offers[${index}]`));
  result.shared_dependency_groups.forEach((group, index) => (
    validateSharedGroup(group, `shared_dependency_groups[${index}]`)
  ));
  const offerIds = result.offers.map((offer) => offer.id);
  const groupIds = result.shared_dependency_groups.map((group) => group.id);
  if (new Set(offerIds).size !== offerIds.length) invalid("offer IDs must be unique");
  if (new Set(groupIds).size !== groupIds.length) invalid("shared dependency group IDs must be unique");
  const knownGroups = new Set(groupIds);
  for (const offer of result.offers) {
    // The first-run offer list omits built-in components. Dependencies are
    // validated against the full catalog by the server, not this optional subset.
    if (offer.shared_dependency_groups.some((item) => !knownGroups.has(item))) {
      invalid(`offer ${offer.id} has an unknown shared dependency group`);
    }
  }
  safeInteger(result.state_revision, "first-run state_revision");
  booleanValue(result.catalog_changed, "first-run catalog_changed");
  return result;
}

function validateCapabilitiesProjection(value) {
  const result = exactRecord(value, "component capabilities", [
    "schema_version", "read_actions", "manage_actions", "base_is_lean",
    "one_python_default", "automatic_expensive_work", "native_execution_available",
    "qualified_native_component_ids", "general_pack_lifecycle_available",
    "general_pack_acquisition_available",
    "general_python_source_and_model_drivers_qualified", "qualified_general_pack_ids",
    "qualified_shared_python_build_groups", "installation_ready_component_ids",
    "whole_product_replacement_installation_available",
    ...(Object.hasOwn(value ?? {}, "current_native_component_ids") ? ["current_native_component_ids"] : []),
    ...(Object.hasOwn(value ?? {}, "current_python_component_ids") ? ["current_python_component_ids"] : []),
    ...(Object.hasOwn(value ?? {}, "unavailable_bundled_pack_ids") ? ["unavailable_bundled_pack_ids"] : []),
    ...(Object.hasOwn(value ?? {}, "payload_states") ? ["payload_states"] : [])
  ]);
  if (result.schema_version !== 1 || result.base_is_lean !== true ||
      result.one_python_default !== true || result.automatic_expensive_work !== false) {
    invalid("component capability invariants are invalid");
  }
  const readActions = uniqueStrings(result.read_actions, "read_actions", 32, identifier);
  uniqueStrings(result.manage_actions, "manage_actions", 32, identifier);
  for (const required of ["capabilities", "first_run", "state", "plan", "updates"]) {
    if (!readActions.includes(required)) invalid(`read action ${required} is unavailable`);
  }
  for (const name of [
    "native_execution_available", "general_pack_lifecycle_available",
    "general_pack_acquisition_available",
    "general_python_source_and_model_drivers_qualified",
    "whole_product_replacement_installation_available"
  ]) booleanValue(result[name], name);
  uniqueStrings(result.qualified_native_component_ids, "qualified_native_component_ids", MAX_COMPONENTS, identifier);
  if (result.current_native_component_ids !== undefined) uniqueStrings(result.current_native_component_ids, "current_native_component_ids", MAX_COMPONENTS, identifier);
  if (result.current_python_component_ids !== undefined) uniqueStrings(result.current_python_component_ids, "current_python_component_ids", MAX_COMPONENTS, identifier);
  if (result.unavailable_bundled_pack_ids !== undefined) uniqueStrings(result.unavailable_bundled_pack_ids, "unavailable_bundled_pack_ids", MAX_COMPONENTS, identifier);
  if (result.payload_states !== undefined) {  // Baby step 8 (W2a C5): files the AR payload home would provide.
    if (result.payload_states === null || typeof result.payload_states !== "object" || Array.isArray(result.payload_states) ||
        Object.keys(result.payload_states).length > MAX_COMPONENTS) invalid("payload_states is invalid");
    for (const [id, raw] of Object.entries(result.payload_states)) {
      identifier(id, "payload_states key");
      const item = exactRecord(raw, `payload_states.${id}`, ["state", "words"]);
      enumValue(item.state, `payload_states.${id}.state`, new Set(["in_store", "folder_unhashed", "address_only", "missing"]));
      boundedText(item.words, `payload_states.${id}.words`, 512);
    }
  }
  uniqueStrings(result.qualified_general_pack_ids, "qualified_general_pack_ids", MAX_COMPONENTS, identifier);
  uniqueStrings(result.qualified_shared_python_build_groups, "qualified_shared_python_build_groups", MAX_SHARED_GROUPS, identifier);
  uniqueStrings(result.installation_ready_component_ids, "installation_ready_component_ids", MAX_COMPONENTS, identifier);
  return result;
}

function validateStateEntry(value, name) {
  const entry = exactRecord(value, name, [
    "status", "installed_version", "installed_ref", "shared_dependency_groups",
    "last_operation_id", "failure_summary", "updated_at",
    ...(Object.hasOwn(value ?? {}, "installed_native_authority_sha256") ? ["installed_native_authority_sha256"] : [])
  ]);
  if (Object.hasOwn(entry, "installed_native_authority_sha256")) {
    patternedText(entry.installed_native_authority_sha256, `${name}.installed_native_authority_sha256`, SHA256, 64);
  }
  enumValue(entry.status, `${name}.status`, INSTALL_STATUSES);
  nullableText(entry.installed_version, `${name}.installed_version`);
  nullableText(entry.installed_ref, `${name}.installed_ref`);
  uniqueStrings(entry.shared_dependency_groups, `${name}.shared_dependency_groups`, MAX_SHARED_GROUPS, identifier);
  nullableText(entry.last_operation_id, `${name}.last_operation_id`);
  nullableText(entry.failure_summary, `${name}.failure_summary`);
  timestamp(entry.updated_at, `${name}.updated_at`);
  return entry;
}

function validateStateProjection(value) {
  const result = exactRecord(value, "component state", [
    "schema_version", "product_id", "revision", "updated_at", "catalog_fingerprint",
    "components", "shared_dependency_groups", "catalog_changed", "change_token"
  ]);
  if (result.schema_version !== "1.0.0" || result.product_id !== "agent-rocko") {
    invalid("component state identity is invalid");
  }
  safeInteger(result.revision, "component state revision");
  timestamp(result.updated_at, "component state updated_at");
  if (typeof result.catalog_fingerprint !== "string" || !SHA256.test(result.catalog_fingerprint)) {
    invalid("component state catalog_fingerprint is invalid");
  }
  booleanValue(result.catalog_changed, "component state catalog_changed");
  if (typeof result.change_token !== "string" || !CHANGE_TOKEN.test(result.change_token)) {
    invalid("component state change_token is invalid");
  }
  for (const [field, maximum] of [["components", MAX_COMPONENTS], ["shared_dependency_groups", MAX_SHARED_GROUPS]]) {
    const entries = record(result[field], `component state ${field}`);
    const keys = Object.keys(entries);
    if (keys.length > maximum) invalid(`component state ${field} exceeds its bound`);
    for (const key of keys) {
      identifier(key, `component state ${field} key`);
      if (field === "shared_dependency_groups" && Object.hasOwn(entries[key], "installed_native_authority_sha256")) {
        invalid("native authority belongs to components, not dependency groups");
      }
      validateStateEntry(entries[key], `component state ${field}.${key}`);
    }
  }
  return result;
}

function validatePlanTargetRow(value, name, { component = false } = {}) {
  const keys = component
    ? ["id", "display_name", "kind", "install_method", "action", "target", "estimate",
      "expensive", "requires_build", "requires_confirmation", "shared_dependency_groups",
      "blocked_reasons"]
    : ["id", "display_name", "kind", "action", "target", "estimate", "blocked_reasons"];
  const row = exactRecord(value, name, keys);
  identifier(row.id, `${name}.id`);
  boundedText(row.display_name, `${name}.display_name`);
  identifier(row.kind, `${name}.kind`);
  enumValue(row.action, `${name}.action`, PLAN_ACTIONS);
  validateTarget(row.target, `${name}.target`);
  validateEstimate(row.estimate, `${name}.estimate`);
  if (!Array.isArray(row.blocked_reasons) || row.blocked_reasons.length > 128) {
    invalid(`${name}.blocked_reasons exceeds its bound`);
  }
  row.blocked_reasons.forEach((item, index) => boundedText(item, `${name}.blocked_reasons[${index}]`));
  if (component) {
    enumValue(row.install_method, `${name}.install_method`, INSTALL_METHODS);
    booleanValue(row.expensive, `${name}.expensive`);
    booleanValue(row.requires_build, `${name}.requires_build`);
    booleanValue(row.requires_confirmation, `${name}.requires_confirmation`);
    uniqueStrings(row.shared_dependency_groups, `${name}.shared_dependency_groups`, MAX_SHARED_GROUPS, identifier);
  } else {
    enumValue(row.kind, `${name}.kind`, new Set(["python", "system", "node", "native"]));
  }
  return row;
}

function validateCostTotals(value, name) {
  const result = exactRecord(value, name, ["download_bytes", "install_seconds", "build_seconds"]);
  safeInteger(result.download_bytes, `${name}.download_bytes`);
  safeInteger(result.install_seconds, `${name}.install_seconds`);
  safeInteger(result.build_seconds, `${name}.build_seconds`);
  return result;
}

function validateUpdateRequirement(value, name) {
  const requirement = exactRecord(value, name, [
    "id", "action", "required_version", "required_ref", "qualification_status", "reason"
  ]);
  identifier(requirement.id, `${name}.id`);
  enumValue(requirement.action, `${name}.action`, new Set(["update", "blocked_unqualified"]));
  nullableText(requirement.required_version, `${name}.required_version`);
  nullableText(requirement.required_ref, `${name}.required_ref`);
  enumValue(requirement.qualification_status, `${name}.qualification_status`, QUALIFICATION_STATUSES);
  boundedText(requirement.reason, `${name}.reason`);
  return requirement;
}

function validateNativeGenerations(result) {
  if (result.native_generations === undefined) return;
  const bindings = result.native_generations;
  if (!bindings || typeof bindings !== "object" || Array.isArray(bindings) || Object.keys(bindings).length > MAX_COMPONENTS) {
    invalid("native_generations is invalid");
  }
  for (const [id, raw] of Object.entries(bindings)) {
    identifier(id, "native generation component");
    if (!result.resolved_components.includes(id)) invalid("native generation component is not resolved");
    const row = exactRecord(raw, "native generation", [
      "installed_native_authority_sha256", "installed_lock_sha256", "offered_lock_sha256"
    ]);
    patternedText(row.offered_lock_sha256, "offered_lock_sha256", SHA256, 64);
    for (const field of ["installed_native_authority_sha256", "installed_lock_sha256"]) {
      if (row[field] !== null) patternedText(row[field], field, SHA256, 64);
    }
    if ((row.installed_lock_sha256 === null) !== (row.installed_native_authority_sha256 === null)) {
      invalid("installed native generation is incomplete");
    }
  }
}

function validatePlanProjection(value) {
  const result = exactRecord(value, "component plan", [
    "schema_version", "catalog_fingerprint", "state_revision", "selected_components",
    "resolved_components", "shared_dependency_groups", "components", "estimated_cost",
    "confirmation", "build_update_requirements", "blocked", "selection_ready",
    "execution_ready", "installation", "executes_commands", "repair_components",
    "plan_digest"
    , ...(Object.prototype.hasOwnProperty.call(value ?? {}, "native_generations") ? ["native_generations"] : [])
  ]);
  if (result.schema_version !== "1.0.0") invalid("component plan schema_version is invalid");
  if (typeof result.catalog_fingerprint !== "string" || !SHA256.test(result.catalog_fingerprint)) {
    invalid("component plan catalog_fingerprint is invalid");
  }
  safeInteger(result.state_revision, "component plan state_revision");
  uniqueStrings(result.selected_components, "selected_components", MAX_COMPONENTS, identifier);
  uniqueStrings(result.resolved_components, "resolved_components", MAX_COMPONENTS, identifier);
  uniqueStrings(result.repair_components, "repair_components", MAX_COMPONENTS, identifier);
  validateNativeGenerations(result);
  if (!Array.isArray(result.shared_dependency_groups) || result.shared_dependency_groups.length > MAX_SHARED_GROUPS) {
    invalid("component plan shared_dependency_groups exceeds its bound");
  }
  if (!Array.isArray(result.components) || result.components.length > MAX_COMPONENTS) {
    invalid("component plan components exceeds its bound");
  }
  result.shared_dependency_groups.forEach((item, index) => validatePlanTargetRow(item, `shared_dependency_groups[${index}]`));
  result.components.forEach((item, index) => validatePlanTargetRow(item, `components[${index}]`, { component: true }));
  if (new Set(result.shared_dependency_groups.map((item) => item.id)).size !== result.shared_dependency_groups.length ||
      new Set(result.components.map((item) => item.id)).size !== result.components.length) {
    invalid("component plan rows must have unique IDs");
  }
  const estimated = exactRecord(result.estimated_cost, "estimated_cost", ["known_totals", "unknown_counts"]);
  validateCostTotals(estimated.known_totals, "estimated_cost.known_totals");
  validateCostTotals(estimated.unknown_counts, "estimated_cost.unknown_counts");
  const confirmation = exactRecord(result.confirmation, "confirmation", ["required", "expensive_components", "confirmed"]);
  booleanValue(confirmation.required, "confirmation.required");
  uniqueStrings(confirmation.expensive_components, "confirmation.expensive_components", MAX_COMPONENTS, identifier);
  booleanValue(confirmation.confirmed, "confirmation.confirmed");
  if (!Array.isArray(result.build_update_requirements) || result.build_update_requirements.length > MAX_UPDATE_REQUIREMENTS) {
    invalid("build_update_requirements exceeds its bound");
  }
  result.build_update_requirements.forEach((item, index) => validateUpdateRequirement(item, `build_update_requirements[${index}]`));
  for (const name of ["blocked", "selection_ready", "execution_ready"]) booleanValue(result[name], name);
  if (result.executes_commands !== false) invalid("component plan must not execute commands");
  if (typeof result.plan_digest !== "string" || !PLAN_DIGEST.test(result.plan_digest)) {
    invalid("component plan digest is invalid");
  }
  const installation = exactRecord(result.installation, "installation", [
    "ready", "automatic_execution", "components", "blockers", "omitted_blocker_count"
  ]);
  booleanValue(installation.ready, "installation.ready");
  if (installation.automatic_execution !== false) invalid("installation.automatic_execution must be false");
  if (!Array.isArray(installation.components) || installation.components.length > MAX_COMPONENTS) {
    invalid("installation.components exceeds its bound");
  }
  installation.components.forEach((item, index) => validateInstallability(item, `installation.components[${index}]`, { includeId: true }));
  if (new Set(installation.components.map((item) => item.id)).size !== installation.components.length) {
    invalid("installation component IDs must be unique");
  }
  if (!Array.isArray(installation.blockers) || installation.blockers.length > MAX_PLAN_BLOCKERS) {
    invalid("installation.blockers exceeds its bound");
  }
  installation.blockers.forEach((raw, index) => {
    const blocker = exactRecord(raw, `installation.blockers[${index}]`, ["component_id", "code", "subject_id"]);
    identifier(blocker.component_id, `installation.blockers[${index}].component_id`);
    identifier(blocker.code, `installation.blockers[${index}].code`);
    identifier(blocker.subject_id, `installation.blockers[${index}].subject_id`);
  });
  safeInteger(installation.omitted_blocker_count, "installation.omitted_blocker_count");
  if (result.execution_ready !== installation.ready) invalid("component plan execution readiness is inconsistent");
  return result;
}

function validateUpdatesProjection(value) {
  const result = exactRecord(value, "component updates", [
    "schema_version", "checked_components", "catalog_changed", "state_revision",
    "requirements", "plan_digest", "automatic_execution", "upstream_cli_updates"
  ]);
  if (result.schema_version !== 1) invalid("component updates schema_version is invalid");
  uniqueStrings(result.checked_components, "checked_components", MAX_COMPONENTS, identifier);
  booleanValue(result.catalog_changed, "catalog_changed");
  safeInteger(result.state_revision, "state_revision");
  if (!Array.isArray(result.requirements) || result.requirements.length > MAX_UPDATE_REQUIREMENTS) {
    invalid("component update requirements exceed their bound");
  }
  result.requirements.forEach((item, index) => validateUpdateRequirement(item, `requirements[${index}]`));
  if (typeof result.plan_digest !== "string" || !PLAN_DIGEST.test(result.plan_digest)) {
    invalid("component updates plan_digest is invalid");
  }
  if (result.automatic_execution !== false) invalid("component updates automatic_execution must be false");
  if (result.upstream_cli_updates !== null) {
    const upstream = exactRecord(result.upstream_cli_updates, "upstream_cli_updates", [
      "schema_version", "automatic_check_on_startup", "automatic_installation",
      "checked_at_ns", "components"
    ]);
    if (![1, 2].includes(upstream.schema_version)) invalid("upstream_cli_updates schema_version is invalid");
    if (upstream.automatic_check_on_startup !== (upstream.schema_version === 1)) invalid("upstream CLI startup check differs from its schema");
    if (upstream.automatic_installation !== false) invalid("upstream CLI installation must not be automatic");
    if (!Number.isInteger(upstream.checked_at_ns) || upstream.checked_at_ns < 1) {
      invalid("upstream_cli_updates.checked_at_ns must be a positive integer");
    }
    if (!Array.isArray(upstream.components) || upstream.components.length > 8) invalid("upstream CLI components exceed their bound");
    const ids = new Set();
    for (const [index, raw] of upstream.components.entries()) {
      const item = exactRecord(raw, `upstream_cli_updates.components[${index}]`, [
        "component_id", "catalog_version", "latest_version", "status", "source",
        "source_url", "checked_at_ns",
        ...(upstream.schema_version === 2 ? ["installed_version", "update_phase", "detail"] : [])
      ]);
      identifier(item.component_id, `upstream CLI component ${index}`);
      if (ids.has(item.component_id)) invalid("upstream CLI component IDs must be unique");
      ids.add(item.component_id);
      boundedText(item.source_url, "upstream CLI source_url");
      if (!(upstream.schema_version === 2 && item.catalog_version === null)) {
        boundedText(item.catalog_version, "upstream CLI catalog_version");
      }
      if (item.latest_version !== null) boundedText(item.latest_version, "upstream CLI latest_version");
      if (upstream.schema_version === 2) {
        if (item.installed_version !== null) boundedText(item.installed_version, "upstream CLI installed_version");
        boundedText(item.detail, "upstream CLI detail", 1024);
        enumValue(item.update_phase, "upstream CLI update_phase", new Set([
          "not_checked", "checking", "downloading", "verifying", "activating", "current", "updated", "deferred", "failed", "cancelled"
        ]));
      }
      enumValue(item.status, "upstream CLI status", new Set(["current", "update_available", "catalog_ahead", "unavailable"]));
      enumValue(item.source, "upstream CLI source", new Set(["live", "cache", "unavailable"]));
      if (!Number.isInteger(item.checked_at_ns) || item.checked_at_ns < 0) {
        invalid("upstream CLI checked_at_ns must be a non-negative integer");
      }
    }
  }
  return result;
}

function validateReviewedComponentPlan(value, name = "reviewed component plan") {
  const result = exactRecord(value, name, [
    "schema_version", "catalog_fingerprint", "state_revision", "selected_components",
    "resolved_components", "shared_dependency_groups", "components", "estimated_cost",
    "confirmation", "build_update_requirements", "blocked", "execution_ready",
    "executes_commands", "repair_components", "plan_digest"
    , ...(Object.prototype.hasOwnProperty.call(value ?? {}, "native_generations") ? ["native_generations"] : [])
  ]);
  if (result.schema_version !== "1.0.0") invalid(`${name}.schema_version is invalid`);
  patternedText(result.catalog_fingerprint, `${name}.catalog_fingerprint`, SHA256, 64);
  safeInteger(result.state_revision, `${name}.state_revision`);
  uniqueStrings(result.selected_components, `${name}.selected_components`, MAX_COMPONENTS, identifier);
  uniqueStrings(result.resolved_components, `${name}.resolved_components`, MAX_COMPONENTS, identifier);
  uniqueStrings(result.repair_components, `${name}.repair_components`, MAX_COMPONENTS, identifier);
  validateNativeGenerations(result);
  if (!Array.isArray(result.shared_dependency_groups) || result.shared_dependency_groups.length > MAX_SHARED_GROUPS) {
    invalid(`${name}.shared_dependency_groups exceeds its bound`);
  }
  if (!Array.isArray(result.components) || result.components.length > MAX_COMPONENTS) {
    invalid(`${name}.components exceeds its bound`);
  }
  result.shared_dependency_groups.forEach((item, index) => (
    validatePlanTargetRow(item, `${name}.shared_dependency_groups[${index}]`)
  ));
  result.components.forEach((item, index) => (
    validatePlanTargetRow(item, `${name}.components[${index}]`, { component: true })
  ));
  if (new Set(result.shared_dependency_groups.map((item) => item.id)).size !== result.shared_dependency_groups.length ||
      new Set(result.components.map((item) => item.id)).size !== result.components.length) {
    invalid(`${name} rows must have unique IDs`);
  }
  const estimated = exactRecord(result.estimated_cost, `${name}.estimated_cost`, ["known_totals", "unknown_counts"]);
  validateCostTotals(estimated.known_totals, `${name}.estimated_cost.known_totals`);
  validateCostTotals(estimated.unknown_counts, `${name}.estimated_cost.unknown_counts`);
  const confirmation = exactRecord(result.confirmation, `${name}.confirmation`, ["required", "expensive_components", "confirmed"]);
  booleanValue(confirmation.required, `${name}.confirmation.required`);
  uniqueStrings(confirmation.expensive_components, `${name}.confirmation.expensive_components`, MAX_COMPONENTS, identifier);
  booleanValue(confirmation.confirmed, `${name}.confirmation.confirmed`);
  if (!Array.isArray(result.build_update_requirements) || result.build_update_requirements.length > MAX_UPDATE_REQUIREMENTS) {
    invalid(`${name}.build_update_requirements exceeds its bound`);
  }
  result.build_update_requirements.forEach((item, index) => (
    validateUpdateRequirement(item, `${name}.build_update_requirements[${index}]`)
  ));
  booleanValue(result.blocked, `${name}.blocked`);
  booleanValue(result.execution_ready, `${name}.execution_ready`);
  if (result.executes_commands !== false) invalid(`${name} must not execute commands`);
  patternedText(result.plan_digest, `${name}.plan_digest`, PLAN_DIGEST, 71);
  return result;
}

function validateHttpsOrigin(value, name) {
  boundedText(value, name, 2048);
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    invalid(`${name} must be an HTTPS origin`);
  }
  if (parsed.protocol !== "https:" || parsed.username || parsed.password ||
      parsed.pathname !== "/" || parsed.search || parsed.hash) {
    invalid(`${name} must be an HTTPS origin`);
  }
  return value;
}

function validatePackReviewFile(value, name) {
  const file = exactRecord(value, name, [
    "file_index", "relative_path", "role", "sha256", "size_bytes", "media_type",
    "license_id", "executable", "source_origin", "source_uri_sha256"
  ]);
  safeInteger(file.file_index, `${name}.file_index`);
  boundedText(file.relative_path, `${name}.relative_path`, 4096);
  boundedText(file.role, `${name}.role`, 128);
  patternedText(file.sha256, `${name}.sha256`, SHA256, 64);
  safeInteger(file.size_bytes, `${name}.size_bytes`, 1);
  boundedText(file.media_type, `${name}.media_type`, 256);
  identifier(file.license_id, `${name}.license_id`);
  booleanValue(file.executable, `${name}.executable`);
  if (file.source_origin !== null && file.source_origin !== "ar-bundled://product") {
    validateHttpsOrigin(file.source_origin, `${name}.source_origin`);
  }
  patternedText(file.source_uri_sha256, `${name}.source_uri_sha256`, SHA256, 64);
  return file;
}

function validatePackReviewProjection(value) {
  const result = exactRecord(value, "component pack review", [
    "schema_version", "component_plan", "packs", "required_license_acceptances",
    "blockers", "acquisition_blockers", "execution_ready", "acquisition_required",
    "acquisition_ready", "automatic_execution", "live_python_mutation",
    "gpu_execution_performed", "storage_preflight", "review_sha256",
    "https_file_count", "bundled_file_count"
  ]);
  if (result.schema_version !== 1) invalid("component pack review schema_version is invalid");
  const plan = validateReviewedComponentPlan(result.component_plan);
  if (!Array.isArray(result.packs) || result.packs.length > MAX_COMPONENTS + MAX_SHARED_GROUPS) {
    invalid("component pack review packs exceed their bound");
  }
  for (const [index, raw] of result.packs.entries()) {
    const name = `component pack review.packs[${index}]`;
    const pack = exactRecord(raw, name, [
      "entry_id", "lock_sha256", "activation", "file_count", "total_bytes", "sbom",
      "gpu_execution_required", "files"
    ]);
    identifier(pack.entry_id, `${name}.entry_id`);
    patternedText(pack.lock_sha256, `${name}.lock_sha256`, SHA256, 64);
    enumValue(pack.activation, `${name}.activation`, new Set(["managed_content_view", "immutable_rootfs_replacement", "isolated_python_runtime", "native_inference_runtime"]));
    safeInteger(pack.file_count, `${name}.file_count`, 1);
    safeInteger(pack.total_bytes, `${name}.total_bytes`, 1);
    booleanValue(pack.gpu_execution_required, `${name}.gpu_execution_required`);
    const sbom = exactRecord(pack.sbom, `${name}.sbom`, ["format", "file", "sha256"]);
    enumValue(sbom.format, `${name}.sbom.format`, new Set(["cyclonedx-json", "spdx-json"]));
    boundedText(sbom.file, `${name}.sbom.file`, 4096);
    patternedText(sbom.sha256, `${name}.sbom.sha256`, SHA256, 64);
    if (!Array.isArray(pack.files) || pack.files.length !== pack.file_count || pack.files.length > 4096) {
      invalid(`${name}.files disagree with file_count`);
    }
    pack.files.forEach((file, fileIndex) => validatePackReviewFile(file, `${name}.files[${fileIndex}]`));
    if (pack.files.reduce((total, file) => total + file.size_bytes, 0) !== pack.total_bytes) {
      invalid(`${name}.total_bytes disagrees with files`);
    }
  }
  if (new Set(result.packs.map((pack) => pack.entry_id)).size !== result.packs.length) {
    invalid("component pack review repeats an entry_id");
  }
  validateDigestMap(result.required_license_acceptances, "component pack review.required_license_acceptances");
  for (const [field, keys] of [
    ["blockers", ["entry_id", "code"]],
    ["acquisition_blockers", ["entry_id", "relative_path", "code"]]
  ]) {
    if (!Array.isArray(result[field]) || result[field].length > MAX_PLAN_BLOCKERS) {
      invalid(`component pack review.${field} exceeds its bound`);
    }
    result[field].forEach((raw, index) => {
      const item = exactRecord(raw, `component pack review.${field}[${index}]`, keys);
      identifier(item.entry_id, `component pack review.${field}[${index}].entry_id`);
      identifier(item.code, `component pack review.${field}[${index}].code`);
      if (field === "acquisition_blockers") boundedText(item.relative_path, `component pack review.${field}[${index}].relative_path`, 4096);
    });
  }
  for (const field of ["execution_ready", "acquisition_required", "acquisition_ready"]) {
    booleanValue(result[field], `component pack review.${field}`);
  }
  safeInteger(result.https_file_count, "component pack review.https_file_count");
  safeInteger(result.bundled_file_count, "component pack review.bundled_file_count");
  const files = result.packs.flatMap((pack) => pack.files);
  const httpsFiles = files.filter((file) => file.source_origin?.startsWith("https:")).length;
  const bundledFiles = files.filter((file) => file.source_origin === "ar-bundled://product").length;
  if (result.https_file_count !== httpsFiles || result.bundled_file_count > bundledFiles ||
      (result.blockers.length === 0 && result.bundled_file_count !== bundledFiles)) {
    invalid("component pack review source counts disagree with files");
  }
  if (result.automatic_execution !== false || result.live_python_mutation !== false ||
      result.gpu_execution_performed !== false) {
    invalid("component pack review effect truth is invalid");
  }
  if (result.execution_ready !== (plan.execution_ready && result.blockers.length === 0) ||
      result.acquisition_required !== (result.https_file_count > 0) ||
      result.acquisition_ready !== (result.https_file_count > 0 && plan.execution_ready &&
        result.blockers.length === 0 && result.acquisition_blockers.length === 0)) {
    invalid("component pack review readiness is inconsistent");
  }
  const storage = exactRecord(result.storage_preflight, "component pack review.storage_preflight", [
    "shared_blob_store", "projection_strategy", "file_instances", "logical_view_bytes",
    "unique_cas_blob_bytes", "unique_canonical_projection_bytes",
    "installed_manifest_bytes_upper_bound", "best_case_new_disk_bytes",
    "worst_case_new_disk_bytes", "isolated_copy_fallback_bytes_upper_bound",
    ...(Object.hasOwn(result.storage_preflight, "isolated_runtime_expansion_bytes_upper_bound")
      ? ["isolated_runtime_expansion_bytes_upper_bound", "isolated_runtime_assembly_bytes_upper_bound"] : [])
  ]);
  if (storage.shared_blob_store !== true ||
      storage.projection_strategy !== "canonical-mode-hardlink-with-isolated-copy-fallback") {
    invalid("component pack review storage strategy is invalid");
  }
  for (const field of Object.keys(storage).filter((field) => !["shared_blob_store", "projection_strategy"].includes(field))) {
    safeInteger(storage[field], `component pack review.storage_preflight.${field}`);
  }
  if (storage.worst_case_new_disk_bytes < storage.best_case_new_disk_bytes) {
    invalid("component pack review disk bounds are reversed");
  }
  patternedText(result.review_sha256, "component pack review.review_sha256", SHA256, 64);
  return result;
}

function validatePackAcquisitionProgress(value, reviewSha256, operationId) {
  const result = record(value, "component pack progress");
  if (result.state === "inactive") {
    return exactRecord(result, "component pack progress", ["state"]);
  }
  if (["completed", "cancelled", "failed"].includes(result.state)) {
    exactRecord(result, "component pack terminal progress", ["review_sha256", "operation_id", "state", "cleanup_complete"]);
    if (result.review_sha256 !== reviewSha256 || result.operation_id !== operationId) invalid("component pack progress identity differs");
    if (typeof result.cleanup_complete !== "boolean") invalid("component pack cleanup state is invalid");
    return result;
  }
  exactRecord(result, "component pack progress", [
    "review_sha256", "operation_id", "state", "unique_blob_count",
    "download_blob_count", "completed_blob_count", "download_bytes",
    "verified_bytes", "current_blob_index", "current_blob_bytes",
    "current_blob_size"
  ]);
  if (result.review_sha256 !== reviewSha256 || result.operation_id !== operationId) {
    invalid("component pack progress identity differs");
  }
  enumValue(result.state, "component pack progress.state", new Set([
    "checking_cache", "waiting_for_network", "downloading",
    "verifying", "verifying_cached_files"
  ]));
  for (const field of [
    "unique_blob_count", "download_blob_count", "completed_blob_count",
    "download_bytes", "verified_bytes", "current_blob_index",
    "current_blob_bytes", "current_blob_size"
  ]) safeInteger(result[field], `component pack progress.${field}`);
  if (result.download_blob_count > result.unique_blob_count ||
      result.completed_blob_count > result.download_blob_count ||
      result.verified_bytes > result.download_bytes ||
      result.current_blob_index > result.download_blob_count ||
      result.current_blob_bytes > result.current_blob_size ||
      result.verified_bytes + result.current_blob_bytes > result.download_bytes) {
    invalid("component pack progress counters disagree");
  }
  return result;
}

function validateAcquiredPack(value, name) {
  const pack = exactRecord(value, name, ["entry_id", "lock_sha256", "files"]);
  identifier(pack.entry_id, `${name}.entry_id`);
  patternedText(pack.lock_sha256, `${name}.lock_sha256`, SHA256, 64);
  if (!Array.isArray(pack.files) || !pack.files.length || pack.files.length > 4096) {
    invalid(`${name}.files must be a bounded nonempty array`);
  }
  for (const [index, raw] of pack.files.entries()) {
    const fileName = `${name}.files[${index}]`;
    const file = exactRecord(raw, fileName, [
      "relative_path", "role", "sha256", "size_bytes", "source_origin",
      "source_uri_sha256", "cache_hit", "verified"
    ]);
    boundedText(file.relative_path, `${fileName}.relative_path`, 4096);
    boundedText(file.role, `${fileName}.role`, 128);
    patternedText(file.sha256, `${fileName}.sha256`, SHA256, 64);
    safeInteger(file.size_bytes, `${fileName}.size_bytes`, 1);
    validateHttpsOrigin(file.source_origin, `${fileName}.source_origin`);
    patternedText(file.source_uri_sha256, `${fileName}.source_uri_sha256`, SHA256, 64);
    booleanValue(file.cache_hit, `${fileName}.cache_hit`);
    if (file.verified !== true) invalid(`${fileName}.verified must be true`);
  }
  return pack;
}

function validatePackAcquisitionReceipt(value, review) {
  const result = exactRecord(value, "component pack acquisition", [
    "schema_version", "acquisition_id", "reviewed_bundle_sha256", "pack_count",
    "file_count", "unique_blob_count", "unique_bytes", "downloaded_blob_count",
    "cache_hit_blob_count", "request_sha256", "lease_id", "fencing_token",
    "started_at_ns", "completed_at_ns", "packs", "activation_performed",
    "live_python_mutation", "gpu_execution_performed", "license_acceptance_sha256",
    "installation_performed"
  ]);
  if (result.schema_version !== 1) invalid("component pack acquisition schema_version is invalid");
  patternedText(result.acquisition_id, "component pack acquisition.acquisition_id", PACK_ACQUISITION_ID);
  patternedText(result.reviewed_bundle_sha256, "component pack acquisition.reviewed_bundle_sha256", SHA256, 64);
  if (result.reviewed_bundle_sha256 !== review.review_sha256) invalid("component pack acquisition review identity differs");
  for (const field of ["pack_count", "file_count", "unique_blob_count", "unique_bytes", "downloaded_blob_count", "cache_hit_blob_count"]) {
    safeInteger(result[field], `component pack acquisition.${field}`);
  }
  if (result.pack_count < 1 || result.file_count < 1 || result.unique_blob_count < 1 ||
      result.downloaded_blob_count + result.cache_hit_blob_count !== result.unique_blob_count) {
    invalid("component pack acquisition counts are inconsistent");
  }
  nullablePatternedText(result.request_sha256, "component pack acquisition.request_sha256", SHA256, 64);
  if (result.lease_id !== null) boundedText(result.lease_id, "component pack acquisition.lease_id", 256);
  nullableSafeInteger(result.fencing_token, "component pack acquisition.fencing_token", 1);
  if ((result.downloaded_blob_count > 0) !== (result.request_sha256 !== null && result.lease_id !== null && result.fencing_token !== null)) {
    invalid("component pack acquisition lease evidence is inconsistent");
  }
  finiteInteger(result.started_at_ns, "component pack acquisition.started_at_ns", 1);
  finiteInteger(result.completed_at_ns, "component pack acquisition.completed_at_ns", result.started_at_ns);
  if (!Array.isArray(result.packs) || result.packs.length !== result.pack_count || result.packs.length > MAX_COMPONENTS + MAX_SHARED_GROUPS) {
    invalid("component pack acquisition packs disagree with pack_count");
  }
  result.packs.forEach((pack, index) => validateAcquiredPack(pack, `component pack acquisition.packs[${index}]`));
  if (result.packs.reduce((total, pack) => total + pack.files.length, 0) !== result.file_count) {
    invalid("component pack acquisition files disagree with file_count");
  }
  if (result.activation_performed !== false || result.live_python_mutation !== false ||
      result.gpu_execution_performed !== false || result.installation_performed !== false) {
    invalid("component pack acquisition effect truth is invalid");
  }
  const accepted = validateDigestMap(result.license_acceptance_sha256, "component pack acquisition.license_acceptance_sha256");
  if (!sameStringMap(accepted, review.required_license_acceptances)) {
    invalid("component pack acquisition license identity differs");
  }
  return result;
}

function validateRecoveryRows(value, name) {
  if (!Array.isArray(value) || value.length > MAX_COMPONENTS * 4) invalid(`${name} exceeds its bound`);
  value.forEach((raw, index) => {
    const selected = record(raw, `${name}[${index}]`);
    const keys = Object.keys(selected).sort();
    const identity = Object.hasOwn(selected, "transaction_id") ? "transaction_id" : "operation_id";
    if (keys.length !== 2 || !keys.includes(identity) || !keys.includes("outcome")) {
      invalid(`${name}[${index}] fields are invalid`);
    }
    if (identity === "transaction_id") patternedText(selected[identity], `${name}[${index}].${identity}`, TRANSACTION_ID);
    else patternedText(selected[identity], `${name}[${index}].${identity}`, OPERATION_ID, 128);
    enumValue(selected.outcome, `${name}[${index}].outcome`, new Set([
      "committed_after_restart", "rolled_back_after_restart", "completed_after_restart"
    ]));
  });
  return value;
}

function validatePackInstallReceipt(value, review, expectedOperationId) {
  const common = [
    "status", "operation_id", "plan_digest", "state_revision", "recovered_transactions",
    "review_sha256", "license_acceptance_sha256", "shared_blob_store",
    "shared_projection_store", "projection_storage", "projected_file_count",
    "logical_view_bytes", "isolated_copy_bytes", "live_python_mutation",
    "gpu_execution_performed"
  ];
  const status = record(value, "component pack installation").status;
  const keys = status === "installed"
    ? [...common, "transaction_id", "installed_components", "installed_dependency_groups"]
    : common;
  const result = exactRecord(value, "component pack installation", keys);
  enumValue(result.status, "component pack installation.status", new Set(["installed", "no_changes"]));
  patternedText(result.operation_id, "component pack installation.operation_id", OPERATION_ID, 128);
  if (result.operation_id !== expectedOperationId) invalid("component pack installation operation identity differs");
  patternedText(result.plan_digest, "component pack installation.plan_digest", PLAN_DIGEST, 71);
  if (result.plan_digest !== review.component_plan.plan_digest) invalid("component pack installation plan identity differs");
  safeInteger(result.state_revision, "component pack installation.state_revision");
  validateRecoveryRows(result.recovered_transactions, "component pack installation.recovered_transactions");
  patternedText(result.review_sha256, "component pack installation.review_sha256", SHA256, 64);
  if (result.review_sha256 !== review.review_sha256) invalid("component pack installation review identity differs");
  const accepted = validateDigestMap(result.license_acceptance_sha256, "component pack installation.license_acceptance_sha256");
  if (!sameStringMap(accepted, review.required_license_acceptances)) invalid("component pack installation license identity differs");
  if (result.shared_blob_store !== true) invalid("component pack installation shared blob truth is invalid");
  booleanValue(result.shared_projection_store, "component pack installation.shared_projection_store");
  enumValue(result.projection_storage, "component pack installation.projection_storage", new Set(["none", "shared-hardlink", "isolated-copy", "mixed"]));
  for (const field of ["projected_file_count", "logical_view_bytes", "isolated_copy_bytes"]) {
    safeInteger(result[field], `component pack installation.${field}`);
  }
  if (result.live_python_mutation !== false || result.gpu_execution_performed !== false) {
    invalid("component pack installation runtime effect truth is invalid");
  }
  if (result.status === "installed") {
    patternedText(result.transaction_id, "component pack installation.transaction_id", TRANSACTION_ID);
    uniqueStrings(result.installed_components, "component pack installation.installed_components", MAX_COMPONENTS, identifier);
    uniqueStrings(result.installed_dependency_groups, "component pack installation.installed_dependency_groups", MAX_SHARED_GROUPS, identifier);
  }
  return result;
}

function validatePackRecoveryProjection(value) {
  const result = exactRecord(value, "component pack recovery", ["recoveries"]);
  validateRecoveryRows(result.recoveries, "component pack recovery.recoveries");
  return result;
}

function validatePackVerification(value, expectedComponentId) {
  const result = exactRecord(value, "component pack verification", [
    "component_id", "lock_sha256", "verified_files", "integrity", "shared_blob_store",
    "shared_projection_store", "projection_storage", "isolated_copy_bytes"
  ]);
  identifier(result.component_id, "component pack verification.component_id");
  if (result.component_id !== expectedComponentId) invalid("component pack verification identity differs");
  patternedText(result.lock_sha256, "component pack verification.lock_sha256", SHA256, 64);
  safeInteger(result.verified_files, "component pack verification.verified_files", 1);
  if (result.integrity !== "verified" || result.shared_blob_store !== true) invalid("component pack integrity truth is invalid");
  booleanValue(result.shared_projection_store, "component pack verification.shared_projection_store");
  enumValue(result.projection_storage, "component pack verification.projection_storage", new Set(["shared-hardlink", "isolated-copy-or-mixed"]));
  safeInteger(result.isolated_copy_bytes, "component pack verification.isolated_copy_bytes");
  return result;
}

function validatePackActivation(value, expectedComponentId, expectedEnabled) {
  const result = exactRecord(value, "component pack activation", ["component_id", "status", "state_revision", "changed"]);
  identifier(result.component_id, "component pack activation.component_id");
  if (result.component_id !== expectedComponentId) invalid("component pack activation identity differs");
  if (result.status !== (expectedEnabled ? "installed" : "disabled")) invalid("component pack activation status differs");
  safeInteger(result.state_revision, "component pack activation.state_revision");
  booleanValue(result.changed, "component pack activation.changed");
  return result;
}

function validatePackRelease(value, expectedComponentId, expectedOperationId) {
  const result = exactRecord(value, "component pack release", [
    "component_id", "status", "operation_id", "state_revision",
    "retained_shared_artifact_ids", "retained_projection_count", "shared_blob_removal"
  ]);
  identifier(result.component_id, "component pack release.component_id");
  if (result.component_id !== expectedComponentId || result.status !== "absent") invalid("component pack release identity differs");
  patternedText(result.operation_id, "component pack release.operation_id", OPERATION_ID, 128);
  if (result.operation_id !== expectedOperationId) invalid("component pack release operation differs");
  safeInteger(result.state_revision, "component pack release.state_revision");
  uniqueStrings(result.retained_shared_artifact_ids, "component pack release.retained_shared_artifact_ids", 4096, boundedText);
  safeInteger(result.retained_projection_count, "component pack release.retained_projection_count");
  if (result.shared_blob_removal !== true) invalid("component pack release storage truth is invalid");
  return result;
}

function validateCurrentNativeReview(value, expectedComponentId) {
  const result = exactRecord(value, "current native review", ["schema_version", "component_id", "upstream_review", "executes_commands"]);
  if (result.schema_version !== 3 || result.component_id !== expectedComponentId || result.executes_commands !== false) invalid("current native review identity is invalid");
  const review = exactRecord(result.upstream_review, "current native review.source", ["schema_version", "review_reference", "component_id", "resolved_version", "source_revision", "source_channel", "checked_at_ns", "preparation", "selected_revision", "executes_commands", "notice"]);
  if (review.schema_version !== 1 || review.component_id !== expectedComponentId || review.executes_commands !== false) invalid("current native source identity is invalid");
  patternedText(review.review_reference, "current native review.reference", /^optional-release-review-[0-9a-f]{64}$/, 88);
  boundedText(review.resolved_version, "current native review.version", 256);
  patternedText(review.source_revision, "current native review.revision", /^[0-9a-f]{40}$/, 40);
  enumValue(review.source_channel, "current native review.channel", new Set(["stable", "default_branch", "explicit"]));
  patternedText(review.checked_at_ns, "current native review.checked", /^[0-9]{1,24}$/, 24);
  safeInteger(review.selected_revision, "current native review.selection");
  boundedText(review.notice, "current native review.notice", 2048);
  const preparation = exactRecord(review.preparation, "current native review.preparation", ["schema_version", "release", "architecture", "recipe", "cuda", "asset", "download_bytes_upper_bound", "expanded_bytes_upper_bound", "may_compile", "working_runtime_unchanged_during_preparation",
    ...(Object.hasOwn(review.preparation ?? {}, "runtime_asset") ? ["runtime_asset"] : []),
    ...(Object.hasOwn(review.preparation ?? {}, "python_version") ? ["python_version"] : []),
    ...(Object.hasOwn(review.preparation ?? {}, "runtime_support_sha256") ? ["runtime_support_sha256"] : []),
    ...["control_asset", "component_version", "control_version", "python_family", "adapter_sha256", "tool_id_patch_sha256", "native_build"].filter(key => Object.hasOwn(review.preparation ?? {}, key))]);
  if (preparation.schema_version !== 1 || preparation.working_runtime_unchanged_during_preparation !== true) invalid("current native preparation truth is invalid");
  enumValue(preparation.architecture, "current native preparation.architecture", new Set(["x86_64", "aarch64"]));
  enumValue(preparation.recipe, "current native preparation.recipe", new Set(["llama-cmake", "llama-linux-cpu-asset", "llama-linux-cuda-asset", "beellama-linux-cuda-asset", "isolated-python-wheels", "strata-release-components", "magnitude-linux-asset", "ninfer-linux-asset", "tqllm-cmake", "maya-cmake"]));
  booleanValue(preparation.cuda, "current native preparation.cuda");
  booleanValue(preparation.may_compile, "current native preparation.may_compile");
  safeInteger(preparation.download_bytes_upper_bound, "current native preparation.download", 1);
  safeInteger(preparation.expanded_bytes_upper_bound, "current native preparation.expanded", 1);
  const source = exactRecord(preparation.release, "current native preparation.source", ["schema_version", "component_id", "channel", "version", "revision", "upstream_ref", "source_url", "checked_at_ns", "metadata_sha256", "resolution_sha256"]);
  if (source.schema_version !== 1 || source.component_id !== expectedComponentId || source.version !== review.resolved_version || source.revision !== review.source_revision || source.channel !== review.source_channel || source.checked_at_ns !== review.checked_at_ns) invalid("current native preparation source differs");
  boundedText(source.upstream_ref, "current native source.ref", 256);
  if (typeof source.source_url !== "string" || !source.source_url.startsWith("https://github.com/")) invalid("current native source URL is invalid");
  patternedText(source.metadata_sha256, "current native source.metadata", SHA256, 64);
  patternedText(source.resolution_sha256, "current native source.resolution", SHA256, 64);
  if (preparation.asset !== null) {
    const asset = exactRecord(preparation.asset, "current native preparation.asset", ["url", "bytes", "sha256", "release_ref", "release_prerelease"]);
    if (typeof asset.url !== "string" || !asset.url.startsWith("https://github.com/")) invalid("current native asset URL is invalid");
    safeInteger(asset.bytes, "current native asset.bytes", 1);
    patternedText(asset.sha256, "current native asset.sha256", SHA256, 64);
    boundedText(asset.release_ref, "current native asset.ref", 256);
    booleanValue(asset.release_prerelease, "current native asset.prerelease");
  }
  if (preparation.runtime_asset !== undefined) {
    const runtime = exactRecord(preparation.runtime_asset, "current native CUDA runtime", ["url", "bytes", "sha256", "release_ref", "release_prerelease"]);
    const asset = preparation.asset;
    if (preparation.recipe === "ninfer-linux-asset") {
      if (typeof runtime.url !== "string" || !/^https:\/\/files\.pythonhosted\.org\/packages\/[a-f0-9/]+\/nvidia_cuda_runtime_cu12-12\.9\.79-py3-none-manylinux2014_x86_64\.manylinux_2_17_x86_64\.whl$/.test(runtime.url) ||
          runtime.release_ref !== "12.9.79" || runtime.release_prerelease || runtime.bytes > 8 * 1024 ** 2) invalid("NInfer CUDA runtime differs");
    } else if (!asset || preparation.recipe !== "llama-linux-cuda-asset" || preparation.cuda !== true ||
        typeof runtime.url !== "string" || runtime.url !== asset.url.replace(/[^/]+$/, name => `cudart-${name}`) ||
        runtime.release_ref !== asset.release_ref || runtime.release_prerelease !== asset.release_prerelease) invalid("current native CUDA runtime differs");
    safeInteger(runtime.bytes, "current native CUDA runtime.bytes", 1);
    patternedText(runtime.sha256, "current native CUDA runtime.sha256", SHA256, 64);
  } else if (preparation.recipe === "llama-linux-cuda-asset") invalid("current CUDA runtime is missing");
  if (preparation.recipe === "beellama-linux-cuda-asset") {
    const asset=preparation.asset;
    const expected=`https://github.com/Anbeeld/beellama.cpp/releases/download/${encodeURIComponent(source.upstream_ref)}/beellama-${source.upstream_ref}-bin-ubuntu-cuda-12.4-x64.tar.gz`;
    if (source.component_id !== "inference.beellama" || source.channel !== "stable" || source.upstream_ref !== `v${source.version}` ||
        source.source_url !== `https://github.com/Anbeeld/beellama.cpp/archive/${source.revision}.tar.gz` ||
        !/^v\d+\.\d+\.\d+$/.test(source.upstream_ref) || preparation.architecture !== "x86_64" ||
        !preparation.cuda || preparation.may_compile || !asset || asset.url !== expected || asset.release_ref !== source.upstream_ref ||
        asset.release_prerelease || asset.bytes > 1536*1024**2 || preparation.download_bytes_upper_bound !== 1536*1024**2 ||
        preparation.expanded_bytes_upper_bound !== 4*1024**3 || Object.hasOwn(preparation,"runtime_asset")) invalid("BeeLlama official CUDA 12.4 package differs");
  }
  if (preparation.recipe === "isolated-python-wheels") {
    patternedText(preparation.python_version, "current isolated Python version", /^3\.12\.[0-9]+$/, 32);
    if (preparation.asset !== null || preparation.runtime_asset !== undefined || preparation.may_compile) invalid("current Python wheel recipe differs");
  } else if (preparation.recipe === "tqllm-cmake") {
    patternedText(preparation.tool_id_patch_sha256, "tqLLM unique tool-call patch", SHA256, 64);
    patternedText(preparation.runtime_support_sha256, "tqLLM compiler support", SHA256, 64);
    patternedText(preparation.adapter_sha256, "tqLLM owned adapter", SHA256, 64);
    if (source.component_id !== "inference.tqllm" || preparation.architecture !== "x86_64" || !preparation.cuda || !preparation.may_compile ||
        preparation.asset !== null || preparation.runtime_asset !== undefined || preparation.python_version !== undefined ||
        ![512 * 1024 ** 2, 2 * 1024 ** 3].includes(preparation.download_bytes_upper_bound) || preparation.expanded_bytes_upper_bound !== 8 * 1024 ** 3) invalid("tqLLM current source recipe differs");
  } else if (preparation.recipe === "maya-cmake") {
    patternedText(preparation.runtime_support_sha256, "Project Maya compiler support", SHA256, 64);
    patternedText(preparation.adapter_sha256, "Project Maya owned adapter", SHA256, 64);
    if (source.component_id !== "inference.maya" || preparation.architecture !== "x86_64" || !preparation.cuda || !preparation.may_compile ||
        preparation.asset !== null || preparation.runtime_asset !== undefined || preparation.python_version !== undefined ||
        preparation.download_bytes_upper_bound !== 2 * 1024 ** 3 || preparation.expanded_bytes_upper_bound !== 8 * 1024 ** 3) invalid("Project Maya current source recipe differs");
  } else if (preparation.recipe === "ninfer-linux-asset") {
    patternedText(preparation.runtime_support_sha256, "NInfer pinned runtime support", SHA256, 64);
    const repo = source.source_url.split("/").slice(3, 5).join("/");
    const expected = `https://github.com/${repo}/releases/download/${encodeURIComponent(source.upstream_ref)}/ninfer-rtx3090-linux-x64-${source.version}.tar.gz`;
    if (source.component_id !== "inference.ninfer-3090" || !["ashalliants/ninfer-3090", "Don-Chad/ninfer-3090"].includes(repo) ||
        preparation.architecture !== "x86_64" || !preparation.cuda || preparation.may_compile || preparation.python_version !== undefined ||
        preparation.asset?.url !== expected || preparation.asset.release_ref !== source.upstream_ref || preparation.asset.release_prerelease ||
        preparation.asset.bytes > 2 * 1024 ** 3 || !preparation.runtime_asset || preparation.download_bytes_upper_bound !== preparation.asset.bytes + preparation.runtime_asset.bytes ||
        preparation.expanded_bytes_upper_bound !== 4 * 1024 ** 3) invalid("NInfer current Linux asset differs");
  } else if (preparation.recipe === "magnitude-linux-asset") {
    const expected = `https://github.com/magnitudedev/magnitude/releases/download/${encodeURIComponent(source.upstream_ref).replaceAll("%2F", "/")}/magnitude-icn-base-linux-x64-gnu.tar.gz`;
    patternedText(preparation.adapter_sha256, "Magnitude owned adapter", SHA256, 64);
    if (source.component_id !== "inference.magnitude" || preparation.architecture !== "x86_64" || !preparation.cuda ||
        preparation.python_version !== undefined || preparation.may_compile || preparation.runtime_asset !== undefined ||
        preparation.asset?.url !== expected || preparation.asset.release_ref !== source.upstream_ref ||
        preparation.asset.bytes > 2 * 1024 ** 3 || preparation.download_bytes_upper_bound !== preparation.asset.bytes + 256 * 1024 ||
        preparation.expanded_bytes_upper_bound !== 4 * 1024 ** 3) invalid("Magnitude released native recipe differs");
  } else if (preparation.recipe === "strata-release-components") {
    const nativeBuild = Object.hasOwn(preparation, "native_build") ? exactRecord(preparation.native_build, "Strata native build", [
      "recipe", "revision", "source_url", "builder_sha256", "patch_sha256", "preimage_sha256", "cmake_source_sha256", "toolchain_sha256", "cuda_architectures"
    ]) : null;
    if (nativeBuild) {
      const revision = "6f8800aefe27819ac89545c86f7686c094f099a4";
      if (nativeBuild.recipe !== "strata-hybrid-cgroup-native-v1" || nativeBuild.revision !== revision ||
          nativeBuild.source_url !== `https://github.com/Niko1221/Strata/archive/${revision}.tar.gz` ||
          !["06c3ec56ec9f93769f3eb6b855e4a87da7bfb39cc74e80358311f7856d854027", "c02c0a92b4e6e37fc7e15c70b2888884800909fc4f140d384856c00b6672d70d"].includes(nativeBuild.patch_sha256) ||
          nativeBuild.preimage_sha256 !== "17bc84f1fc3ac11616a1f73100551c00d08e6dc6761545bc38180a81d3176ef4" ||
          nativeBuild.cmake_source_sha256 !== "d2e25cbc915e3ae9ce200180b7274bdc1437a688f05f38c557e0d46004531928" ||
          preparation.asset?.sha256 !== "3e11a82e325cf4968a1734446e8945d7918a5657e964c6c5d2c262aa59258f57") invalid("Strata native source or patch differs");
      for (const key of ["builder_sha256", "toolchain_sha256"]) patternedText(nativeBuild[key], `Strata ${key}`, SHA256, 64);
      patternedText(nativeBuild.cuda_architectures, "Strata CUDA architectures", /^[1-9][0-9]{1,2}(?:;[1-9][0-9]{1,2})*$/, 256);
      const arches = nativeBuild.cuda_architectures.split(";").map(Number);
      if (nativeBuild.cuda_architectures !== [...new Set(arches)].sort((a,b)=>a-b).join(";")) invalid("Strata CUDA architectures repeat or are unordered");
    }
    const control = exactRecord(preparation.control_asset, "Strata control asset", ["url", "bytes", "sha256", "release_ref", "release_prerelease"]);
    patternedText(preparation.component_version, "Strata engine version", /^[0-9]+(?:\.[0-9]+){2,3}$/, 64);
    const controlVersion = Object.hasOwn(preparation, "control_version") ? preparation.control_version : preparation.component_version;
    patternedText(controlVersion, "Strata control version", /^[0-9]+(?:\.[0-9]+){2,3}$/, 64);
    patternedText(preparation.adapter_sha256, "Strata owned adapter", SHA256, 64);
    const assetPrefix = `https://github.com/Niko1221/Strata/releases/download/${encodeURIComponent(preparation.asset?.release_ref ?? source.upstream_ref)}/`;
    const controlPrefix = `https://github.com/Niko1221/Strata/releases/download/${encodeURIComponent(control.release_ref)}/`;
    const validEngineUrls = new Set([
      `${assetPrefix}strata-engine-${preparation.component_version}-linux-x86_64-cuda-cuda13.tar.gz`,
      `${assetPrefix}strata-q4-lite-${preparation.component_version}-linux-x86_64-cuda-cuda13.tar.gz`,
    ]);
    if (source.component_id !== "inference.strata" || preparation.architecture !== "x86_64" || !preparation.cuda ||
        preparation.python_family !== "3.12" || preparation.python_version !== undefined || preparation.may_compile !== Boolean(nativeBuild) || preparation.runtime_asset !== undefined ||
        !validEngineUrls.has(preparation.asset?.url) ||
        control.url !== `${controlPrefix}strata-control-${controlVersion}-linux-x86_64.tar.gz` ||
        (control.release_ref === preparation.asset.release_ref && control.release_prerelease !== preparation.asset.release_prerelease)) invalid("Strata paired component recipe differs");
    safeInteger(control.bytes, "Strata control bytes", 1, 256 * 1024 ** 2);
    patternedText(control.sha256, "Strata control SHA-256", SHA256, 64);
    if (preparation.asset.bytes > 2 * 1024 ** 3 || preparation.download_bytes_upper_bound !== preparation.asset.bytes + control.bytes + (nativeBuild ? 640 : 128) * 1024 ** 2 || preparation.expanded_bytes_upper_bound !== (nativeBuild ? 12 : 8) * 1024 ** 3) invalid("Strata reviewed size bounds differ");
  } else if (preparation.python_version !== undefined || preparation.may_compile !== (preparation.asset === null)) invalid("current native preparation build truth differs");
  if (preparation.recipe !== "strata-release-components" && ["control_asset", "component_version", "control_version", "python_family", "native_build"].some(key => Object.hasOwn(preparation, key))) invalid("Unexpected Strata preparation fields");
  if (preparation.recipe === "llama-cmake" && Object.hasOwn(preparation, "runtime_support_sha256")) patternedText(preparation.runtime_support_sha256, "Native build tools", SHA256, 64);
  if (!["ninfer-linux-asset", "tqllm-cmake", "maya-cmake", "llama-cmake"].includes(preparation.recipe) && Object.hasOwn(preparation, "runtime_support_sha256")) invalid("Unexpected native support field");
  if (!["strata-release-components", "magnitude-linux-asset", "tqllm-cmake", "maya-cmake"].includes(preparation.recipe) && Object.hasOwn(preparation, "adapter_sha256")) invalid("Unexpected native adapter field");
  if (preparation.recipe !== "tqllm-cmake" && Object.hasOwn(preparation, "tool_id_patch_sha256")) invalid("Unexpected tool-call patch field");
  return result;
}

function validateNativeReview(value, expectedComponentId) {
  if (value?.schema_version === 3) return validateCurrentNativeReview(value, expectedComponentId);
  const result = exactRecord(value, "native component review", [
    "schema_version", "component_id", "qualified_lock_sha256", "artifact",
    "reviewed_plan", "executes_commands"
  ]);
  if (![1, 2].includes(result.schema_version) || result.component_id !== expectedComponentId || result.executes_commands !== false) {
    invalid("native component review identity or effect truth is invalid");
  }
  patternedText(result.qualified_lock_sha256, "native component review.qualified_lock_sha256", SHA256, 64);
  const artifact = exactRecord(result.artifact, "native component review.artifact", ["file_name", "bytes", "sha256", "source_origin"]);
  boundedText(artifact.file_name, "native component review.artifact.file_name", 1024);
  safeInteger(artifact.bytes, "native component review.artifact.bytes", 1);
  patternedText(artifact.sha256, "native component review.artifact.sha256", SHA256, 64);
  if (result.schema_version === 2) {
    if (artifact.source_origin !== "ar-bundled://product") invalid("bundled native review source is invalid");
  } else validateHttpsOrigin(artifact.source_origin, "native component review.artifact.source_origin");
  const plan = validateReviewedComponentPlan(result.reviewed_plan, "native component review.reviewed_plan");
  if (plan.selected_components.length !== 1 || plan.selected_components[0] !== expectedComponentId) {
    invalid("native component review plan identity differs");
  }
  return result;
}

function validateNativeInstallReceipt(value, review, expectedOperationId) {
  const result = exactRecord(value, "native component installation", [
    "schema_version", "installation_id", "component_id", "qualified_lock_sha256",
    "operation_id", "plan_digest", "status", "transaction_id", "state_revision",
    "acquisition_id", "artifact_path", "artifact_sha256", "cache_hit", "h2_lease_id",
    "artifact_path_redacted"
  ]);
  if (result.schema_version !== 1 || result.component_id !== review.component_id ||
      result.qualified_lock_sha256 !== review.qualified_lock_sha256) {
    invalid("native component installation identity differs");
  }
  patternedText(result.installation_id, "native component installation.installation_id", NATIVE_INSTALLATION_ID);
  patternedText(result.qualified_lock_sha256, "native component installation.qualified_lock_sha256", SHA256, 64);
  patternedText(result.operation_id, "native component installation.operation_id", OPERATION_ID, 128);
  if (result.operation_id !== expectedOperationId) invalid("native component installation operation differs");
  patternedText(result.plan_digest, "native component installation.plan_digest", PLAN_DIGEST, 71);
  if (result.plan_digest !== review.reviewed_plan.plan_digest) invalid("native component installation plan differs");
  enumValue(result.status, "native component installation.status", new Set(["installed", "no_changes"]));
  nullablePatternedText(result.transaction_id, "native component installation.transaction_id", TRANSACTION_ID);
  safeInteger(result.state_revision, "native component installation.state_revision");
  nullablePatternedText(result.acquisition_id, "native component installation.acquisition_id", NATIVE_ACQUISITION_ID);
  if (result.artifact_path !== null || result.artifact_path_redacted !== true) invalid("native component path redaction is invalid");
  nullablePatternedText(result.artifact_sha256, "native component installation.artifact_sha256", SHA256, 64);
  nullableBoolean(result.cache_hit, "native component installation.cache_hit");
  if (result.h2_lease_id !== null) boundedText(result.h2_lease_id, "native component installation.h2_lease_id", 256);
  const installed = result.status === "installed";
  if (installed !== (result.transaction_id !== null && result.acquisition_id !== null && result.artifact_sha256 !== null && result.cache_hit !== null)) {
    invalid("native component installation evidence is inconsistent");
  }
  return result;
}

function validateNativeReleasePlan(value, expectedComponentId) {
  const result = exactRecord(value, "native component release plan", [
    "schema_version", "component_id", "qualified_lock_sha256", "state_revision",
    "installed_target", "action", "target_present", "qualified_source_present",
    "estimated_reclaim_bytes", "blocked_reason", "executes_commands", "plan_digest"
  ]);
  if (result.schema_version !== 1 || result.component_id !== expectedComponentId || result.executes_commands !== false) {
    invalid("native component release plan identity or effect truth is invalid");
  }
  patternedText(result.qualified_lock_sha256, "native component release plan.qualified_lock_sha256", SHA256, 64);
  safeInteger(result.state_revision, "native component release plan.state_revision");
  if (result.installed_target !== null) {
    const target = exactRecord(result.installed_target, "native component release plan.installed_target", ["version", "ref"]);
    nullableText(target.version, "native component release plan.installed_target.version");
    nullableText(target.ref, "native component release plan.installed_target.ref");
  }
  enumValue(result.action, "native component release plan.action", new Set(["remove", "no_changes", "blocked"]));
  booleanValue(result.target_present, "native component release plan.target_present");
  booleanValue(result.qualified_source_present, "native component release plan.qualified_source_present");
  safeInteger(result.estimated_reclaim_bytes, "native component release plan.estimated_reclaim_bytes");
  nullableText(result.blocked_reason, "native component release plan.blocked_reason");
  if ((result.action === "blocked") !== (result.blocked_reason !== null)) invalid("native component release plan blocked truth is inconsistent");
  patternedText(result.plan_digest, "native component release plan.plan_digest", PLAN_DIGEST, 71);
  return result;
}

function validateNativeReleaseReceipt(value, plan, expectedOperationId) {
  const result = exactRecord(value, "native component release", [
    "schema_version", "release_id", "component_id", "qualified_lock_sha256",
    "operation_id", "plan_digest", "status", "state_revision",
    "estimated_reclaim_bytes", "journal_phase", "recovered_release_ids", "h2_lease_id"
  ]);
  if (result.schema_version !== 1 || result.component_id !== plan.component_id ||
      result.qualified_lock_sha256 !== plan.qualified_lock_sha256 ||
      result.plan_digest !== plan.plan_digest) invalid("native component release identity differs");
  patternedText(result.release_id, "native component release.release_id", NATIVE_RELEASE_ID);
  patternedText(result.qualified_lock_sha256, "native component release.qualified_lock_sha256", SHA256, 64);
  patternedText(result.operation_id, "native component release.operation_id", OPERATION_ID, 128);
  if (result.operation_id !== expectedOperationId) invalid("native component release operation differs");
  patternedText(result.plan_digest, "native component release.plan_digest", PLAN_DIGEST, 71);
  enumValue(result.status, "native component release.status", new Set(["released", "no_changes"]));
  safeInteger(result.state_revision, "native component release.state_revision");
  safeInteger(result.estimated_reclaim_bytes, "native component release.estimated_reclaim_bytes");
  if (result.journal_phase !== null) boundedText(result.journal_phase, "native component release.journal_phase", 64);
  uniqueStrings(result.recovered_release_ids, "native component release.recovered_release_ids", 4096, (item, name) => patternedText(item, name, NATIVE_RELEASE_ID));
  if (result.h2_lease_id !== null) boundedText(result.h2_lease_id, "native component release.h2_lease_id", 256);
  if ((result.status === "released") !== (result.journal_phase === "completed")) invalid("native component release journal truth is inconsistent");
  return result;
}

function optionalSignal(value) {
  if (value === null) return null;
  if (typeof value !== "object" || typeof value.aborted !== "boolean" ||
      typeof value.addEventListener !== "function" ||
      typeof value.removeEventListener !== "function") {
    throw new TypeError("signal must be an AbortSignal or null");
  }
  return value;
}

function requestComponentIds(value, { nullable = false } = {}) {
  if (nullable && value === null) return null;
  if (!Array.isArray(value)) throw new TypeError("componentIds must be an array");
  if (value.length > MAX_COMPONENTS) throw new RangeError(`componentIds must contain at most ${MAX_COMPONENTS} entries`);
  const selected = value.map((item) => {
    if (typeof item !== "string" || item.length > 256 || !IDENTIFIER.test(item)) {
      throw new TypeError("componentIds contains an invalid identifier");
    }
    return item;
  });
  if (new Set(selected).size !== selected.length) throw new TypeError("componentIds must be unique");
  return selected;
}

function requestTimeout(value) {
  if (!Number.isSafeInteger(value) || value < 1 || value > MAX_TIMEOUT_MS) {
    throw new RangeError(`requestTimeoutMs must be within [1, ${MAX_TIMEOUT_MS}]`);
  }
  return value;
}

function requestOperationId(value) {
  if (typeof value !== "string" || !OPERATION_ID.test(value)) {
    throw new TypeError("operationId is invalid");
  }
  return value;
}

function requestComponentId(value) {
  if (typeof value !== "string" || value.length > 256 || !IDENTIFIER.test(value)) {
    throw new TypeError("componentId is invalid");
  }
  return value;
}

function requestTimeoutSeconds(value, maximum = MAX_UI_EFFECT_TIMEOUT_SECONDS) {
  if (typeof value !== "number" || !Number.isFinite(value) ||
      value < 1 || value > maximum) {
    throw new RangeError(`timeoutSeconds must be within [1, ${maximum}]`);
  }
  return value;
}

function requireConfirmation(value) {
  if (value !== true) throw new TypeError("confirmed must be true for this effect");
  return true;
}

function requestDigestMap(value, expected, name = "acceptedLicenses") {
  try {
    const selected = validateDigestMap(value, name);
    if (!sameStringMap(selected, expected)) invalid(`${name} differs from the exact review`);
    return selected;
  } catch (cause) {
    if (!(cause instanceof ComponentsProjectionError)) throw cause;
    throw new TypeError(cause.message, { cause });
  }
}

function requestProjection(value, validate, name) {
  try {
    return validate(value);
  } catch (cause) {
    if (!(cause instanceof ComponentsProjectionError)) throw cause;
    throw new TypeError(`${name} is not an exact validated server projection`, { cause });
  }
}

function actionTimeout(timeoutSeconds = null) {
  if (timeoutSeconds === null) return ACTION_TIMEOUT_MS;
  return Math.min(MAX_TIMEOUT_MS, Math.ceil(timeoutSeconds * 1000) + 5000);
}

function queryPath(action, parameters = {}) {
  const query = new URLSearchParams();
  query.set("action", action);
  for (const componentId of parameters.componentIds ?? []) query.append("component_ids", componentId);
  if (Object.hasOwn(parameters, "confirmExpensive")) {
    query.set("confirm_expensive", String(parameters.confirmExpensive));
  }
  if (Object.hasOwn(parameters, "reviewSha256")) query.set("review_sha256", parameters.reviewSha256);
  if (Object.hasOwn(parameters, "operationId")) query.set("operation_id", parameters.operationId);
  if (Object.hasOwn(parameters, "planDigest")) query.set("plan_digest", parameters.planDigest);
  const encoded = query.toString();
  if (encoded.length > MAX_QUERY_BYTES) throw new RangeError("component query exceeds its transport bound");
  return `${COMPONENTS_PATH}?${encoded}`;
}

function checkedResponse(result, validate, message) {
  try {
    return validate(result);
  } catch (cause) {
    if (!(cause instanceof ComponentsProjectionError)) throw cause;
    throw new ComponentsClientError(message, { cause });
  }
}

export class ComponentsClient {
  constructor(applicationClient, { requestTimeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must provide invoke()");
    }
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = requestTimeout(requestTimeoutMs);
  }

  async capabilities({ signal = null } = {}) {
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(
      queryPath("capabilities"),
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal }
    );
    return checkedResponse(result, validateCapabilitiesProjection, "Component capabilities response is invalid");
  }

  async firstRun({ signal = null, poll = false } = {}) {  // poll2: true for a timer's read only.
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(
      queryPath("first_run"),
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal, poll: poll === true }
    );
    return checkedResponse(result, validateFirstRunProjection, "Component first-run response is invalid");
  }

  async setupList({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(queryPath("setup_list"), {
      timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal)
    });
    if (!result || !Array.isArray(result.jobs) || result.jobs.length > 32) invalid("Setup list is invalid");
    for (const job of result.jobs) {
      patternedText(job.job_id, "job_id", /^component-setup-[0-9a-f]{40}$/, 80);
      safeInteger(job.revision, "revision");
      if (typeof job.active !== "boolean" || !Array.isArray(job.component_ids) || job.component_ids.length > 4) invalid("Setup row is invalid");
    }
    return result;
  }

  async setupAction(action, payload, { signal = null } = {}) {
    if (!["setup_start", "setup_cancel", "setup_remove"].includes(action)) invalid("Unsupported setup action");
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST", body: { ...payload, action }, timeoutMs: 30000, signal: optionalSignal(signal)
    });
    patternedText(result?.job_id, "job_id", /^component-setup-[0-9a-f]{40}$/, 80);
    if (payload.job_id && result.job_id !== payload.job_id) invalid("Setup response identity differs");
    return result;
  }

  async startSetup({ review, acceptedLicenses, confirmed, operationId, confirmExpensive = false, repairComponents = [], signal = null }) {
    const selected = requestProjection(review, validatePackReviewProjection, "review");
    return this.setupAction("setup_start", {
      review_reference: { review_sha256: selected.review_sha256,
        component_ids: selected.component_plan.selected_components,
        confirm_expensive: confirmExpensive, repair_components: repairComponents },
      accepted_license_sha256: requestDigestMap(acceptedLicenses, selected.required_license_acceptances),
      confirmed: requireConfirmation(confirmed), operation_id: requestOperationId(operationId)
    }, { signal });
  }

  async packInstallationStatus({ operationId, planDigest, signal = null } = {}) {
    const selectedOperation = requestOperationId(operationId);
    patternedText(planDigest, "planDigest", PLAN_DIGEST, 71);
    const result = await this._applicationClient.invoke(
      queryPath("pack_installation_status", { operationId: selectedOperation, planDigest }),
      { timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal) }
    );
    return checkedResponse(result, (value) => {
      const status = exactRecord(value, "pack installation status", [
        "operation_id", "plan_digest", "transaction_id", "phase", "steps_completed", "steps_total"
      ]);
      if (status.operation_id !== selectedOperation || status.plan_digest !== planDigest) invalid("pack installation status identity differs");
      nullablePatternedText(status.transaction_id, "transaction_id", TRANSACTION_ID);
      enumValue(status.phase, "phase", new Set(["unknown", "preparing", "prepared", "committing", "committed", "state_committed", "rolling_back", "rolled_back", "recovery_required", "completed"]));
      safeInteger(status.steps_total, "steps_total");
      safeInteger(status.steps_completed, "steps_completed");
      if (status.steps_total > 640 || status.steps_completed > status.steps_total) invalid("pack installation status counts are invalid");
      if ((status.phase === "unknown") !== (status.transaction_id === null)) invalid("pack installation status evidence is inconsistent");
      return status;
    }, "Component installation status response is invalid");
  }

  async packAcquisitionProgress({ reviewSha256, operationId, signal = null } = {}) {
    patternedText(reviewSha256, "reviewSha256", SHA256, 64);
    const selectedOperation = requestOperationId(operationId);
    const result = await this._applicationClient.invoke(
      queryPath("pack_acquisition_progress", { reviewSha256, operationId: selectedOperation }),
      { timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal) }
    );
    return checkedResponse(
      result,
      (value) => validatePackAcquisitionProgress(value, reviewSha256, selectedOperation),
      "Component pack progress response is invalid"
    );
  }

  async state({ signal = null } = {}) {
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(
      queryPath("state"),
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal }
    );
    return checkedResponse(result, validateStateProjection, "Component state response is invalid");
  }

  async plan(componentIds, { confirmExpensive = false, signal = null } = {}) {
    const selectedIds = requestComponentIds(componentIds);
    if (typeof confirmExpensive !== "boolean") throw new TypeError("confirmExpensive must be boolean");
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(
      queryPath("plan", { componentIds: selectedIds, confirmExpensive }),
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal }
    );
    const projection = checkedResponse(
      result,
      validatePlanProjection,
      "Component plan response is invalid"
    );
    if (
      projection.selected_components.length !== selectedIds.length ||
      projection.selected_components.some(
        (componentId, index) => componentId !== selectedIds[index]
      ) ||
      projection.confirmation.confirmed !== confirmExpensive
    ) {
      throw new ComponentsClientError(
        "Component plan response does not match the requested selection",
        { code: "components.client_response_identity_mismatch" }
      );
    }
    return projection;
  }

  async updates({ componentIds = null, signal = null } = {}) {
    const selectedIds = requestComponentIds(componentIds, { nullable: true });
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(
      queryPath("updates", selectedIds === null ? {} : { componentIds: selectedIds }),
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal }
    );
    return checkedResponse(result, validateUpdatesProjection, "Component updates response is invalid");
  }

  async reviewPack(componentIds, {
    confirmExpensive = false,
    repairComponents = [],
    signal = null
  } = {}) {
    const selectedIds = requestComponentIds(componentIds);
    const repairs = requestComponentIds(repairComponents);
    if (typeof confirmExpensive !== "boolean") throw new TypeError("confirmExpensive must be boolean");
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: "pack_review",
        component_ids: selectedIds,
        confirm_expensive: confirmExpensive,
        repair_components: repairs
      },
      // Reviews may hash large bundled inputs; status reads keep their short timeout.
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    const projection = checkedResponse(result, validatePackReviewProjection, "Component pack review response is invalid");
    const actualRepairs = [...projection.component_plan.repair_components].sort();
    const requestedRepairs = [...repairs].sort();
    if (projection.component_plan.selected_components.length !== selectedIds.length ||
        projection.component_plan.selected_components.some((componentId, index) => componentId !== selectedIds[index]) ||
        projection.component_plan.confirmation.confirmed !== confirmExpensive ||
        actualRepairs.length !== requestedRepairs.length ||
        actualRepairs.some((componentId, index) => componentId !== requestedRepairs[index])) {
      throw new ComponentsClientError("Component pack review does not match the requested selection", {
        code: "components.client_response_identity_mismatch"
      });
    }
    return projection;
  }

  async acquirePack({
    review,
    acceptedLicenses,
    confirmed,
    operationId,
    timeoutSeconds = 300,
    signal = null,
    onRequest = null
  } = {}) {
    const selectedReview = requestProjection(review, validatePackReviewProjection, "review");
    const accepted = requestDigestMap(
      acceptedLicenses,
      selectedReview.required_license_acceptances
    );
    const selectedTimeout = requestTimeoutSeconds(timeoutSeconds, MAX_PACK_TIMEOUT_SECONDS);
    const selectedOperation = requestOperationId(operationId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: "pack_acquire",
        reviewed_bundle: selectedReview,
        accepted_license_sha256: accepted,
        confirmed: requireConfirmation(confirmed),
        operation_id: selectedOperation,
        timeout_seconds: selectedTimeout
      },
      timeoutMs: Math.ceil(selectedTimeout * 1000) + 5000,
      signal: selectedSignal,
      onRequest
    });
    return checkedResponse(
      result,
      (value) => validatePackAcquisitionReceipt(value, selectedReview),
      "Component pack acquisition response is invalid"
    );
  }

  cancelPackRequest(identity) { return this._applicationClient.cancelRequest(identity); }

  async uploadPackFile({ review, entryId, fileIndex, file, acceptedLicenses, confirmed,
    signal = null, onProgress = () => {} } = {}) {
    const selectedReview = requestProjection(review, validatePackReviewProjection, "review");
    const pack = selectedReview.packs.find((item) => item.entry_id === entryId);
    const target = pack?.files.find((item) => item.file_index === fileIndex);
    if (!target || !target.source_origin?.startsWith("https://") ||
        !file || typeof file.slice !== "function" || file.size !== target.size_bytes || file.size > 8 * 1024 ** 3) {
      throw new TypeError("Choose the exact reviewed file (up to 8 GiB); its byte count must match.");
    }
    const accepted = requestDigestMap(acceptedLicenses, selectedReview.required_license_acceptances);
    requireConfirmation(confirmed);
    const uploadId = `vme-upload-${crypto.randomUUID().replaceAll("-", "")}`;
    const identity = { action: "pack_file_upload", entry_id: entryId, file_index: fileIndex,
      lock_sha256: pack.lock_sha256, upload_id: uploadId };
    const request = async (phase, fields = {}, selectedSignal = signal) => {
      const response = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
        method: "POST", body: { ...identity, phase, ...fields },
        timeoutMs: phase === "finish" ? ACTION_TIMEOUT_MS : 30000, signal: selectedSignal
      });
      return checkedResponse(response, (value) => {
        if (!value || value.upload_id !== uploadId || value.size_bytes !== file.size ||
            !Number.isSafeInteger(value.bytes_received) || value.bytes_received < 0 || value.bytes_received > file.size ||
            !["active", "complete", "aborted"].includes(value.state)) invalid("Local file upload response differs from request");
        return value;
      }, "Local package file response is invalid");
    };
    try {
      let state = await request("begin", { reviewed_bundle: selectedReview,
        accepted_license_sha256: accepted, confirmed: true });
      for (let offset = state.bytes_received; offset < file.size;) {
        signal?.throwIfAborted();
        const bytes = new Uint8Array(await file.slice(offset, offset + 512 * 1024).arrayBuffer());
        const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
          (byte) => byte.toString(16).padStart(2, "0")).join("");
        let binary = "";
        for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
        try {
          state = await request("chunk", { offset, data_base64: btoa(binary), chunk_sha256: digest });
        } catch (error) {
          if (signal?.aborted) throw error;
          // A lost response can hide a committed chunk. Read its saved offset; never append twice blindly.
          state = await request("status");
          if (state.bytes_received !== offset + bytes.length) throw error;
        }
        if (state.bytes_received !== offset + bytes.length) throw new Error("Local file upload offset differs");
        offset = state.bytes_received;
        onProgress(offset, file.size);
      }
      const result = await request("finish");
      if (result.verified !== true || result.artifact_id !== `sha256:${target.sha256}` ||
          result.entry_id !== entryId || result.file_index !== fileIndex) throw new Error("Local package file was not verified");
      return result;
    } catch (error) {
      try { await request("abort", {}, AbortSignal.timeout(5000)); } catch { /* Private staging also has bounded expiry. */ }
      throw error;
    }
  }

  async installPack({ review, acceptedLicenses, confirmed, operationId, signal = null } = {}) {
    const selectedReview = requestProjection(review, validatePackReviewProjection, "review");
    const accepted = requestDigestMap(
      acceptedLicenses,
      selectedReview.required_license_acceptances
    );
    const selectedOperation = requestOperationId(operationId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: "pack_install",
        reviewed_bundle: selectedReview,
        accepted_license_sha256: accepted,
        confirmed: requireConfirmation(confirmed),
        operation_id: selectedOperation
      },
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validatePackInstallReceipt(value, selectedReview, selectedOperation),
      "Component pack installation response is invalid"
    );
  }

  async recoverPacks({ signal = null } = {}) {
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: { action: "pack_recover" },
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    return checkedResponse(result, validatePackRecoveryProjection, "Component pack recovery response is invalid");
  }

  async verifyPack(componentId, { signal = null } = {}) {
    const selectedId = requestComponentId(componentId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: { action: "pack_verify", component_id: selectedId },
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validatePackVerification(value, selectedId),
      "Component pack verification response is invalid"
    );
  }

  async setPackEnabled(componentId, { enabled, operationId, signal = null } = {}) {
    const selectedId = requestComponentId(componentId);
    if (typeof enabled !== "boolean") throw new TypeError("enabled must be boolean");
    const selectedOperation = requestOperationId(operationId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: enabled ? "pack_enable" : "pack_disable",
        component_id: selectedId,
        operation_id: selectedOperation
      },
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    if (enabled && result?.job_id) {
      patternedText(result.job_id, "job_id", /^component-setup-[0-9a-f]{40}$/, 80);
      if (!Array.isArray(result.component_ids) || result.component_ids.length !== 1 || result.component_ids[0] !== selectedId) invalid("Setup response identity differs");
      return result;
    }
    return checkedResponse(
      result,
      (value) => validatePackActivation(value, selectedId, enabled),
      "Component pack activation response is invalid"
    );
  }

  async releasePack(componentId, {
    lockSha256,
    confirmation,
    operationId,
    signal = null
  } = {}) {
    const selectedId = requestComponentId(componentId);
    if (typeof lockSha256 !== "string" || !SHA256.test(lockSha256)) {
      throw new TypeError("lockSha256 is invalid");
    }
    const required = `remove:${selectedId}:${lockSha256}`;
    if (confirmation !== required) throw new TypeError("confirmation does not match the exact pack release token");
    const selectedOperation = requestOperationId(operationId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: "pack_release",
        component_id: selectedId,
        confirmation: required,
        operation_id: selectedOperation
      },
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validatePackRelease(value, selectedId, selectedOperation),
      "Component pack release response is invalid"
    );
  }

  async reviewNative(componentId, { confirmExpensive = false, releaseTarget = null, signal = null } = {}) {
    const selectedId = requestComponentId(componentId);
    if (typeof confirmExpensive !== "boolean") {
      throw new TypeError("confirmExpensive must be boolean");
    }
    const selectedSignal = optionalSignal(signal);
    if (releaseTarget !== null && !["latest", "bundled"].includes(releaseTarget)) throw new TypeError("releaseTarget must be latest or bundled");
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        ...(releaseTarget === null ? {} : { release_target: releaseTarget }),
        action: "native_review",
        component_id: selectedId,
        confirm_expensive: confirmExpensive
      },
      timeoutMs: this._requestTimeoutMs,
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validateNativeReview(value, selectedId),
      "Native component review response is invalid"
    );
  }

  async installNative(componentId, {
    review,
    confirmed,
    operationId,
    timeoutSeconds,
    signal = null
  } = {}) {
    const selectedId = requestComponentId(componentId);
    const selectedReview = requestProjection(
      review,
      (value) => validateNativeReview(value, selectedId),
      "review"
    );
    const selectedTimeout = requestTimeoutSeconds(
      timeoutSeconds === undefined ? nativeInstallDefaultTimeout(selectedReview) : timeoutSeconds,
      nativeInstallTimeoutLimit(selectedReview)
    );
    const selectedOperation = requestOperationId(operationId);
    const selectedSignal = optionalSignal(signal);
    if (selectedReview.schema_version === 3) {
      return createRuntimeUpdateClient(this._applicationClient).request("runtime_native_install", {
        component_id: selectedId, reviewed_bundle: selectedReview,
        confirmed: requireConfirmation(confirmed), operation_id: selectedOperation,
        timeout_seconds: selectedTimeout
      }, selectedSignal);
    }
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: "native_install",
        component_id: selectedId,
        reviewed_bundle: selectedReview,
        confirmed: requireConfirmation(confirmed),
        operation_id: selectedOperation,
        timeout_seconds: selectedTimeout
      },
      timeoutMs: actionTimeout(selectedTimeout),
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validateNativeInstallReceipt(value, selectedReview, selectedOperation),
      "Native component installation response is invalid"
    );
  }

  async reviewNativeRelease(componentId, { signal = null } = {}) {
    const selectedId = requestComponentId(componentId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: { action: "native_release_plan", component_id: selectedId },
      timeoutMs: this._requestTimeoutMs,
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validateNativeReleasePlan(value, selectedId),
      "Native component release plan response is invalid"
    );
  }

  async releaseNative(componentId, { plan, confirmed, operationId, signal = null } = {}) {
    const selectedId = requestComponentId(componentId);
    const selectedPlan = requestProjection(
      plan,
      (value) => validateNativeReleasePlan(value, selectedId),
      "plan"
    );
    const selectedOperation = requestOperationId(operationId);
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(COMPONENTS_ACTIONS_PATH, {
      method: "POST",
      body: {
        action: "native_release",
        component_id: selectedId,
        reviewed_plan: selectedPlan,
        confirmed: requireConfirmation(confirmed),
        operation_id: selectedOperation
      },
      timeoutMs: ACTION_TIMEOUT_MS,
      signal: selectedSignal
    });
    return checkedResponse(
      result,
      (value) => validateNativeReleaseReceipt(value, selectedPlan, selectedOperation),
      "Native component release response is invalid"
    );
  }
}
