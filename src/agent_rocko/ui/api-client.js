"use strict";

const ID = /^[a-z0-9][a-z0-9._-]{0,127}$/;
const SCOPE = /^[a-z0-9][a-z0-9._:-]{0,127}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const SCHEMA_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,255}\.json$/;
const MAX_CAPABILITIES = 256;
const MAX_ROUTES = 32;
const MAX_SCHEMAS = 256;
const MAX_EXAMPLES = 512;

export class ApiClientError extends Error {
  constructor(message) {
    super(message);
    this.name = "ApiClientError";
    this.code = "api.client_invalid_response";
  }
}

function fail(message) {
  throw new ApiClientError(message);
}

function object(value, name) {
  if (!value || typeof value !== "object" || Array.isArray(value)) fail(`${name} is invalid`);
  return value;
}

function boundedString(value, name, maximum = 1024) {
  if (typeof value !== "string" || value.length < 1 || value.length > maximum) fail(`${name} is invalid`);
  return value;
}

function safePositive(value, name) {
  if (!Number.isSafeInteger(value) || value < 1) fail(`${name} is invalid`);
  return value;
}

function optionalSignal(signal) {
  if (signal === null) return null;
  if (
    !signal || typeof signal !== "object" || typeof signal.aborted !== "boolean" ||
    typeof signal.addEventListener !== "function" || typeof signal.removeEventListener !== "function"
  ) throw new TypeError("signal must be an AbortSignal or null");
  return signal;
}

function validateStatus(value, capabilityId) {
  const status = object(value, "capability status");
  if (
    status.capability_id !== capabilityId ||
    !["available", "degraded", "unavailable"].includes(status.availability) ||
    typeof status.lifecycle_state !== "string" || status.lifecycle_state.length > 128 ||
    typeof status.confidence_grade !== "string" || status.confidence_grade.length > 128 ||
    typeof status.accepts_requests !== "boolean" || typeof status.partial !== "boolean" ||
    !Array.isArray(status.instance_ids) || status.instance_ids.length > 256
  ) fail("capability status is invalid");
  if (status.reason !== null && (typeof status.reason !== "string" || status.reason.length > 1024)) {
    fail("capability status reason is invalid");
  }
  return status;
}

function validateCapability(value, index) {
  const capability = object(value, `capability[${index}]`);
  if (
    capability.schema_version !== 1 || capability.api_version !== "v1" ||
    typeof capability.capability_id !== "string" || !ID.test(capability.capability_id) ||
    typeof capability.authorized !== "boolean"
  ) fail(`capability[${index}] identity is invalid`);
  boundedString(capability.summary, `capability[${index}].summary`, 512);
  if (!Array.isArray(capability.routes) || capability.routes.length > MAX_ROUTES) fail("capability routes are invalid");
  capability.routes.forEach((raw, routeIndex) => {
    const route = object(raw, `capability route ${routeIndex}`);
    if (![typeof route.method === "string" && (route.method === "GET" || route.method === "POST"), typeof route.path === "string" && /^\/api\/v1\//.test(route.path)].every(Boolean)) {
      fail("capability route is invalid");
    }
  });
  if (!Array.isArray(capability.required_scopes) || capability.required_scopes.length > 32) {
    fail("capability scopes are invalid");
  }
  capability.required_scopes.forEach((scope) => {
    if (typeof scope !== "string" || !SCOPE.test(scope)) fail("capability scope is invalid");
  });
  validateStatus(capability.status, capability.capability_id);
  return capability;
}

export function validateCapabilityCatalog(value) {
  const catalog = object(value, "capability catalog");
  if (
    catalog.schema_version !== 1 || catalog.api_version !== "v1" ||
    !Array.isArray(catalog.capabilities) || catalog.capabilities.length > MAX_CAPABILITIES
  ) fail("capability catalog is invalid");
  catalog.capabilities.forEach(validateCapability);
  const ids = catalog.capabilities.map((item) => item.capability_id);
  if (ids.some((id, index) => index > 0 && ids[index - 1] >= id)) {
    fail("capability catalog is not unique and sorted");
  }
  return catalog;
}

function validateDocumentDescriptor(value, name) {
  const descriptor = object(value, name);
  boundedString(descriptor.document_id, `${name}.document_id`, 256);
  boundedString(descriptor.media_type, `${name}.media_type`, 256);
  safePositive(descriptor.size_bytes, `${name}.size_bytes`);
  if (typeof descriptor.sha256 !== "string" || !SHA256.test(descriptor.sha256)) fail(`${name}.sha256 is invalid`);
  return descriptor;
}

export function validateContractManifest(value) {
  const manifest = object(value, "contract manifest");
  if (
    manifest.schema_version !== 1 || manifest.api_version !== "v1" ||
    manifest.product_id !== "agent-rocko" || typeof manifest.package_version !== "string"
  ) fail("contract manifest identity is invalid");
  validateDocumentDescriptor(manifest.openapi, "OpenAPI descriptor");
  validateDocumentDescriptor(manifest.examples, "examples descriptor");
  if (!Array.isArray(manifest.schemas) || manifest.schemas.length > MAX_SCHEMAS) fail("contract schema inventory is invalid");
  manifest.schemas.forEach((raw, index) => {
    const descriptor = validateDocumentDescriptor({
      document_id: raw?.schema_id,
      media_type: raw?.media_type,
      size_bytes: raw?.size_bytes,
      sha256: raw?.sha256
    }, `schema descriptor ${index}`);
    if (!SCHEMA_ID.test(descriptor.document_id)) fail("schema identifier is invalid");
  });
  return manifest;
}

export function validateOpenApi(value) {
  const document = object(value, "OpenAPI document");
  if (document.openapi !== "3.1.0") fail("OpenAPI version is invalid");
  object(document.info, "OpenAPI info");
  object(document.paths, "OpenAPI paths");
  if (Object.keys(document.paths).length > MAX_CAPABILITIES) fail("OpenAPI path inventory is too large");
  return document;
}

export function validateExamples(value) {
  const catalog = object(value, "API examples");
  if (
    catalog.schema_version !== 1 || catalog.api_version !== "v1" ||
    catalog.product_id !== "agent-rocko" || !Array.isArray(catalog.examples) ||
    catalog.examples.length > MAX_EXAMPLES
  ) fail("API examples catalog is invalid");
  catalog.examples.forEach((raw, index) => {
    const example = object(raw, `API example ${index}`);
    if (
      typeof example.id !== "string" || !ID.test(example.id) ||
      typeof example.capability_id !== "string" || !ID.test(example.capability_id) ||
      !["GET", "POST"].includes(example.method) ||
      typeof example.path !== "string" || !example.path.startsWith("/api/v1/")
    ) fail(`API example ${index} is invalid`);
  });
  return catalog;
}

export class ApiClient {
  constructor(applicationClient) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must provide invoke()");
    }
    this._applicationClient = applicationClient;
  }

  async discover({ includeUnavailable = true, signal = null } = {}) {
    if (typeof includeUnavailable !== "boolean") throw new TypeError("includeUnavailable must be boolean");
    const query = new URLSearchParams({ include_unavailable: String(includeUnavailable) });
    return validateCapabilityCatalog(await this._applicationClient.invoke(`/capabilities?${query}`, {
      signal: optionalSignal(signal)
    }));
  }

  async manifest({ signal = null } = {}) {
    return validateContractManifest(await this._applicationClient.invoke("/contracts?action=manifest", {
      signal: optionalSignal(signal)
    }));
  }

  async openApi({ signal = null } = {}) {
    return validateOpenApi(await this._applicationClient.invoke("/contracts?action=openapi", {
      signal: optionalSignal(signal)
    }));
  }

  async examples({ signal = null } = {}) {
    return validateExamples(await this._applicationClient.invoke("/contracts?action=examples", {
      signal: optionalSignal(signal)
    }));
  }
}
