import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";

import {
  ComponentsClient,
  ComponentsClientError
} from "../../src/agent_rocko/ui/components-client.js";

const FINGERPRINT = "a".repeat(64);
const PLAN_DIGEST = `sha256:${"b".repeat(64)}`;
const COMPONENT_ID = "inference.vllm";
const GROUP_ID = "python.vllm-runtime";

test("large package review has a bounded action budget while status reads stay short", async () => {
  const calls = [];
  const abort = new AbortController();
  const review = packReview();
  const client = new ComponentsClient({ async invoke(path, options) {
    calls.push({ path, options });
    if (options.body?.action === "pack_review") {
      // Model a valid review that needs more than the five-second status budget.
      if (options.timeoutMs < 8000) throw new Error("review timed out before verification finished");
      return review;
    }
    return state();
  } });
  assert.equal(await client.reviewPack([COMPONENT_ID], { confirmExpensive: true, signal: abort.signal }), review);
  await client.state();
  assert.equal(calls.length, 2);
  assert.equal(calls[0].options.signal, abort.signal);
  assert.ok(calls[0].options.timeoutMs <= 15 * 60 * 1000);
  assert.equal(calls[1].options.timeoutMs, 5000);
  assert.equal(calls[0].options.body.action, "pack_review");
});

test("python bundle offers and plans preserve reviewed rootfs installation eligibility", async () => {
  const offer = firstRun();
  offer.offers[0].install_method = "python_bundle";
  const review = plan();
  review.components[0].install_method = "python_bundle";
  const client = new ComponentsClient({ invoke: async path =>
    new URL(path, "http://localhost").searchParams.get("action") === "plan" ? review : offer });

  const result = await client.firstRun();
  assert.deepEqual(result, offer);
  assert.equal(result.offers[0].installed_status, "absent");
  assert.equal(result.offers[0].installability.lifecycle, "candidate_rootfs");
  assert.equal(result.offers[0].installability.driver_available, false);
  const planned = await client.plan([COMPONENT_ID], { confirmExpensive: true });
  assert.deepEqual(planned, review);
  assert.equal(planned.selection_ready, true);
  assert.equal(planned.execution_ready, false);
  assert.equal(planned.installation.ready, false);
  assert.equal(planned.installation.automatic_execution, false);
});

test("first-run accepts managed content without changing installability and rejects unknown methods", async () => {
  const projection = firstRun();
  projection.offers[0].install_method = "managed_content";
  const expected = structuredClone(projection);
  const client = new ComponentsClient({ invoke: async () => projection });

  const result = await client.firstRun();
  assert.deepEqual(result, expected);
  assert.equal(result.offers[0].installability.status, "blocked");
  assert.equal(result.offers[0].installability.driver_available, false);
  assert.equal(result.offers[0].installability.automatic_execution, false);

  projection.offers[0].install_method = "unknown_method";
  await assert.rejects(client.firstRun(), ComponentsClientError);
});

test("plans accept managed content without granting execution and reject unknown methods", async () => {
  const projection = plan();
  projection.components[0].install_method = "managed_content";
  const expected = structuredClone(projection);
  const client = new ComponentsClient({ invoke: async () => projection });

  const result = await client.plan([COMPONENT_ID], { confirmExpensive: true });
  assert.deepEqual(result, expected);
  assert.equal(result.execution_ready, false);
  assert.equal(result.installation.ready, false);
  assert.equal(result.installation.components[0].driver_available, false);
  assert.equal(result.installation.automatic_execution, false);
  assert.equal(result.executes_commands, false);

  projection.components[0].install_method = "unknown_method";
  await assert.rejects(
    client.plan([COMPONENT_ID], { confirmExpensive: true }),
    (error) => {
      assert.equal(error instanceof ComponentsClientError, true);
      assert.equal(error.code, "components.client_invalid_response");
      assert.equal(error.message, "Component plan response is invalid");
      assert.equal(error.cause.message.includes("components[0].install_method"), true);
      return true;
    }
  );
});

test("first-run offers may depend on built-in components omitted from the offers", async () => {
  const projection = firstRun();
  projection.offers[0].depends_on = ["core.python"];
  const client = new ComponentsClient({ invoke: async () => projection });
  assert.equal(await client.firstRun(), projection);
  projection.offers[0].depends_on = ["invalid dependency identifier"];
  await assert.rejects(client.firstRun(), ComponentsClientError);
});

function target() {
  return {
    version: "0.28.0",
    ref: null,
    source: "packaging/linux/requirements/qualified-vllm-runtime-cp314.lock",
    qualification_status: "qualified",
    update_policy: "explicit_check"
  };
}

function estimate() {
  return { download_bytes: null, install_seconds: null, build_seconds: 0 };
}

function blocker() {
  return {
    code: "whole_product_replacement_driver_unavailable",
    subject_id: COMPONENT_ID
  };
}

function installability({ includeId = false } = {}) {
  return {
    ...(includeId ? { id: COMPONENT_ID } : {}),
    status: "blocked",
    lifecycle: "candidate_rootfs",
    action_required: true,
    qualified_lock_available: true,
    driver_available: false,
    shared_groups_ready: true,
    blockers: [blocker()],
    omitted_blocker_count: 0,
    automatic_execution: false
  };
}

function sharedGroup() {
  return {
    id: GROUP_ID,
    display_name: "Narrow vLLM runtime root",
    kind: "python",
    install_scope: "shared_once",
    target: target(),
    estimate: estimate()
  };
}

function firstRun() {
  return {
    schema_version: 1,
    product_id: "agent-rocko",
    base_install: "lean",
    python: {
      version: "3.14.7",
      installation_mode: "direct",
      virtual_environment_policy: "none_by_default"
    },
    unselected_downloads_or_starts: false,
    explicit_selection_required: true,
    offers: [{
      id: COMPONENT_ID,
      display_name: "vLLM",
      kind: "inference-engine",
      description: "Optional vLLM inference server.",
      installed_status: "absent",
      selected_by_default: false,
      starts_automatically: false,
      activation_policy: "on_demand",
      expensive: true,
      requires_build: false,
      install_method: "python_package",
      target: target(),
      estimate: estimate(),
      compatibility: {
        python: "3.14.7",
        environment: "shared_python",
        notes: "Installed only through a reviewed immutable candidate."
      },
      depends_on: [],
      shared_dependency_groups: [GROUP_ID],
      capabilities: [COMPONENT_ID],
      installability: installability(),
      license: { status: "unknown", identifier: null, acceptance_required: null },
      hardware: { status: "unknown", requirements: [] },
      cost: { status: "unknown", estimated_microunits: null }
    }],
    shared_dependency_groups: [sharedGroup()],
    state_revision: 0,
    catalog_changed: false
  };
}

function capabilities() {
  return {
    schema_version: 1,
    read_actions: [
      "capabilities", "first_run", "catalog", "dependency_graph", "state", "plan", "updates"
    ],
    manage_actions: ["plan", "pack_review", "native_review"],
    base_is_lean: true,
    one_python_default: true,
    automatic_expensive_work: false,
    native_execution_available: true,
    qualified_native_component_ids: ["cli.codex"],
    general_pack_lifecycle_available: true,
    general_pack_acquisition_available: true,
    general_python_source_and_model_drivers_qualified: false,
    qualified_general_pack_ids: [],
    qualified_shared_python_build_groups: [GROUP_ID],
    installation_ready_component_ids: ["cli.codex"],
    whole_product_replacement_installation_available: false
  };
}

function state() {
  return {
    schema_version: "1.0.0",
    product_id: "agent-rocko",
    revision: 0,
    updated_at: "1970-01-01T00:00:00+00:00",
    catalog_fingerprint: FINGERPRINT,
    components: {},
    shared_dependency_groups: {},
    catalog_changed: false,
    change_token: `components:sha256:${"c".repeat(24)}`
  };
}

function plan() {
  return {
    schema_version: "1.0.0",
    catalog_fingerprint: FINGERPRINT,
    state_revision: 0,
    selected_components: [COMPONENT_ID],
    resolved_components: [COMPONENT_ID],
    shared_dependency_groups: [{
      id: GROUP_ID,
      display_name: "Narrow vLLM runtime root",
      kind: "python",
      action: "install",
      target: target(),
      estimate: estimate(),
      blocked_reasons: []
    }],
    components: [{
      id: COMPONENT_ID,
      display_name: "vLLM",
      kind: "inference-engine",
      install_method: "python_package",
      action: "install",
      target: target(),
      estimate: estimate(),
      expensive: true,
      requires_build: false,
      requires_confirmation: true,
      shared_dependency_groups: [GROUP_ID],
      blocked_reasons: []
    }],
    estimated_cost: {
      known_totals: { download_bytes: 0, install_seconds: 0, build_seconds: 0 },
      unknown_counts: { download_bytes: 1, install_seconds: 1, build_seconds: 0 }
    },
    confirmation: {
      required: true,
      expensive_components: [COMPONENT_ID],
      confirmed: true
    },
    build_update_requirements: [],
    blocked: true,
    selection_ready: true,
    execution_ready: false,
    installation: {
      ready: false,
      automatic_execution: false,
      components: [installability({ includeId: true })],
      blockers: [{ component_id: COMPONENT_ID, ...blocker() }],
      omitted_blocker_count: 0
    },
    executes_commands: false,
    repair_components: [],
    plan_digest: PLAN_DIGEST
  };
}

function updates() {
  return {
    schema_version: 1,
    checked_components: [COMPONENT_ID],
    catalog_changed: false,
    state_revision: 0,
    requirements: [{
      id: COMPONENT_ID,
      action: "update",
      required_version: "0.28.0",
      required_ref: null,
      qualification_status: "qualified",
      reason: "Installed version differs from the qualified target"
    }],
    plan_digest: PLAN_DIGEST,
    automatic_execution: false,
    upstream_cli_updates: {
      schema_version: 1,
      automatic_check_on_startup: true,
      automatic_installation: false,
      checked_at_ns: 1_788_512_937_585_615_400,
      components: [{
        component_id: "cli.codex",
        catalog_version: "0.153.2",
        latest_version: "0.153.2",
        status: "current",
        source: "live",
        source_url: "https://api.github.com/repos/openai/codex/releases/latest",
        checked_at_ns: 1_788_512_937_585_615_400
      }]
    }
  };
}

function reviewedPlan() {
  const value = plan();
  delete value.selection_ready;
  delete value.installation;
  value.blocked = false;
  value.execution_ready = true;
  value.confirmation = {
    required: false,
    expensive_components: [COMPONENT_ID],
    confirmed: true
  };
  return value;
}

function packReview() {
  return {
    schema_version: 1,
    component_plan: reviewedPlan(),
    packs: [{
      entry_id: COMPONENT_ID,
      lock_sha256: "d".repeat(64),
      activation: "managed_content_view",
      file_count: 1,
      total_bytes: 12,
      sbom: {
        format: "cyclonedx-json",
        file: "sbom/cyclonedx.json",
        sha256: "e".repeat(64)
      },
      gpu_execution_required: false,
      files: [{
        file_index: 0,
        relative_path: "bin/vllm",
        role: "runtime",
        sha256: "f".repeat(64),
        size_bytes: 12,
        media_type: "application/octet-stream",
        license_id: "apache-2.0",
        executable: true,
        source_origin: "https://github.com",
        source_uri_sha256: "1".repeat(64)
      }]
    }],
    required_license_acceptances: { "apache-2.0": "2".repeat(64) },
    blockers: [],
    acquisition_blockers: [],
    execution_ready: true,
    acquisition_required: true,
    acquisition_ready: true,
    https_file_count: 1,
    bundled_file_count: 0,
    automatic_execution: false,
    live_python_mutation: false,
    gpu_execution_performed: false,
    storage_preflight: {
      shared_blob_store: true,
      projection_strategy: "canonical-mode-hardlink-with-isolated-copy-fallback",
      file_instances: 1,
      logical_view_bytes: 12,
      unique_cas_blob_bytes: 12,
      unique_canonical_projection_bytes: 12,
      installed_manifest_bytes_upper_bound: 10,
      best_case_new_disk_bytes: 34,
      worst_case_new_disk_bytes: 46,
      isolated_copy_fallback_bytes_upper_bound: 12
    },
    review_sha256: "3".repeat(64)
  };
}

test("local package file upload recovers an acknowledged chunk and never installs", async () => {
  const review = packReview();
  const data = new Uint8Array(600 * 1024).fill(42);
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)), b => b.toString(16).padStart(2, "0")).join("");
  review.packs[0].files[0].size_bytes = data.length;
  review.packs[0].files[0].sha256 = digest;
  review.packs[0].total_bytes = data.length;
  const file = new Blob([data]);
  const phases = [], chunks = [];
  let received = 0, lost = false;
  const client = new ComponentsClient({ async invoke(_path, { body }) {
    assert.equal(body.action, "pack_file_upload");
    phases.push(body.phase);
    if (body.phase === "chunk") {
      assert.equal(body.offset, received);
      const chunk = Buffer.from(body.data_base64, "base64");
      assert.ok(chunk.length <= 512 * 1024);
      assert.equal(body.chunk_sha256, Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", chunk)), b => b.toString(16).padStart(2, "0")).join(""));
      chunks.push(chunk); received += chunk.length;
      if (!lost) { lost = true; throw new Error("lost response"); }
    }
    return { upload_id: body.upload_id, state: body.phase === "finish" ? "complete" : "active",
      size_bytes: data.length, bytes_received: received, artifact_id: `sha256:${digest}`,
      verified: body.phase === "finish", entry_id: body.entry_id, file_index: 0 };
  } });
  const result = await client.uploadPackFile({ review, entryId: COMPONENT_ID, fileIndex: 0, file,
    acceptedLicenses: review.required_license_acceptances, confirmed: true });
  assert.equal(result.verified, true);
  assert.deepEqual(phases, ["begin", "chunk", "status", "chunk", "finish"]);
  assert.deepEqual(Buffer.concat(chunks), Buffer.from(data));
  const previous = phases.length;
  await assert.rejects(client.uploadPackFile({ review, entryId: COMPONENT_ID, fileIndex: 0, file: new Blob(["wrong"]),
    acceptedLicenses: review.required_license_acceptances, confirmed: true }), /byte count/);
  assert.equal(phases.length, previous);
});

function packAcquisition(review) {
  return {
    schema_version: 1,
    acquisition_id: `pack-acquire-${"4".repeat(48)}`,
    reviewed_bundle_sha256: review.review_sha256,
    pack_count: 1,
    file_count: 1,
    unique_blob_count: 1,
    unique_bytes: 12,
    downloaded_blob_count: 1,
    cache_hit_blob_count: 0,
    request_sha256: "5".repeat(64),
    lease_id: "lease-components",
    fencing_token: 1,
    started_at_ns: 1,
    completed_at_ns: 2,
    packs: [{
      entry_id: COMPONENT_ID,
      lock_sha256: "d".repeat(64),
      files: [{
        relative_path: "bin/vllm",
        role: "runtime",
        sha256: "f".repeat(64),
        size_bytes: 12,
        source_origin: "https://github.com",
        source_uri_sha256: "1".repeat(64),
        cache_hit: false,
        verified: true
      }]
    }],
    activation_performed: false,
    live_python_mutation: false,
    gpu_execution_performed: false,
    license_acceptance_sha256: review.required_license_acceptances,
    installation_performed: false
  };
}

function packInstallation(review, operationId) {
  return {
    status: "installed",
    transaction_id: `tx-${"6".repeat(32)}`,
    operation_id: operationId,
    plan_digest: review.component_plan.plan_digest,
    state_revision: 1,
    installed_components: [COMPONENT_ID],
    installed_dependency_groups: [GROUP_ID],
    recovered_transactions: [],
    review_sha256: review.review_sha256,
    license_acceptance_sha256: review.required_license_acceptances,
    shared_blob_store: true,
    shared_projection_store: true,
    projection_storage: "shared-hardlink",
    projected_file_count: 1,
    logical_view_bytes: 12,
    isolated_copy_bytes: 0,
    live_python_mutation: false,
    gpu_execution_performed: false
  };
}

function nativeReview() {
  const reviewed = reviewedPlan();
  reviewed.selected_components = ["cli.codex"];
  reviewed.resolved_components = ["cli.codex"];
  reviewed.components[0].id = "cli.codex";
  return {
    schema_version: 1,
    component_id: "cli.codex",
    qualified_lock_sha256: "7".repeat(64),
    artifact: {
      file_name: "codex.tar.gz",
      bytes: 42,
      sha256: "8".repeat(64),
      source_origin: "https://github.com"
    },
    reviewed_plan: reviewed,
    executes_commands: false
  };
}

function nativeReleasePlan() {
  return {
    schema_version: 1,
    component_id: "cli.codex",
    qualified_lock_sha256: "7".repeat(64),
    state_revision: 2,
    installed_target: { version: "1.0.0", ref: null },
    action: "remove",
    target_present: true,
    qualified_source_present: true,
    estimated_reclaim_bytes: 42,
    blocked_reason: null,
    executes_commands: false,
    plan_digest: `sha256:${"9".repeat(64)}`
  };
}

test("CLI status accepts dynamic installed releases and rejects unknown phases", async () => {
  const value = updates();
  const upstream = value.upstream_cli_updates;
  upstream.schema_version = 2;
  upstream.automatic_check_on_startup = false;
  Object.assign(upstream.components[0], { installed_version: "0.154.0", latest_version: "0.154.0",
    update_phase: "updated", detail: "Current release is ready." });
  const client = new ComponentsClient({ invoke: async () => value });
  assert.equal((await client.updates()).upstream_cli_updates.components[0].installed_version, "0.154.0");
  upstream.components.push({ ...upstream.components[0], component_id: "cli.claude", catalog_version: null,
    installed_version: "0.2.160", latest_version: "0.2.160" });
  assert.equal((await client.updates()).upstream_cli_updates.components[1].catalog_version, null);
  upstream.components[0].catalog_version = null;
  await assert.rejects(client.updates(), ComponentsClientError);
  upstream.components[0].catalog_version = "0.153.2";
  upstream.components[0].update_phase = "pretend_success";
  await assert.rejects(client.updates(), ComponentsClientError);
});

test("ComponentsClient performs finite GET reads and preserves AbortSignal ownership", async () => {
  const calls = [];
  const responses = new Map([
    ["capabilities", capabilities()],
    ["first_run", firstRun()],
    ["state", state()],
    ["plan", plan()],
    ["updates", updates()]
  ]);
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      return responses.get(new URL(`https://agent-rocko.local${path}`).searchParams.get("action"));
    }
  };
  const abort = new AbortController();
  const client = new ComponentsClient(applicationClient, { requestTimeoutMs: 4321 });

  assert.equal(await client.firstRun({ signal: abort.signal }), responses.get("first_run"));
  await client.capabilities({ signal: abort.signal });
  await client.state({ signal: abort.signal });
  await client.plan([COMPONENT_ID], {
    confirmExpensive: true,
    signal: abort.signal
  });
  await client.updates({ componentIds: [COMPONENT_ID], signal: abort.signal });

  assert.deepEqual(calls.map(({ path }) => path), [
    "/components?action=first_run",
    "/components?action=capabilities",
    "/components?action=state",
    "/components?action=plan&component_ids=inference.vllm&confirm_expensive=true",
    "/components?action=updates&component_ids=inference.vllm"
  ]);
  assert.ok(calls.every(({ options }) => options.timeoutMs === 4321));
  assert.ok(calls.every(({ options }) => options.signal === abort.signal));
  assert.ok(calls.every(({ options }) => !Object.hasOwn(options, "method")));
});

test("updates without a selection asks for the server-owned installed set", async () => {
  const paths = [];
  const client = new ComponentsClient({
    async invoke(path) {
      paths.push(path);
      return updates();
    }
  });
  await client.updates();
  assert.deepEqual(paths, ["/components?action=updates"]);

  const fractionalClock = updates();
  fractionalClock.upstream_cli_updates.checked_at_ns = 0.5;
  const invalidClient = new ComponentsClient({ async invoke() { return fractionalClock; } });
  await assert.rejects(
    invalidClient.updates(),
    (error) => error instanceof ComponentsClientError &&
      /positive integer/.test(error.cause?.message || "")
  );
});

test("invalid requests fail before transport", async () => {
  let calls = 0;
  const client = new ComponentsClient({ async invoke() { calls += 1; return {}; } });
  await assert.rejects(client.plan([COMPONENT_ID, COMPONENT_ID]), /unique/);
  await assert.rejects(client.plan(["NOT VALID"]), /invalid identifier/);
  await assert.rejects(client.plan([COMPONENT_ID], { confirmExpensive: "yes" }), /boolean/);
  await assert.rejects(client.firstRun({ signal: {} }), /AbortSignal/);
  const review = packReview();
  await assert.rejects(client.acquirePack({
    review,
    acceptedLicenses: review.required_license_acceptances,
    confirmed: true,
    operationId: "component-timeout-bound",
    timeoutSeconds: 1796
  }), /within \[1, 1795\]/);
  assert.equal(calls, 0);
  assert.throws(
    () => new ComponentsClient({ invoke() {} }, { requestTimeoutMs: 0 }),
    RangeError
  );
});

test("plan responses are bound to the requested component identities", async () => {
  const mismatched = plan();
  mismatched.selected_components = ["cli.codex"];
  const client = new ComponentsClient({ async invoke() { return mismatched; } });
  await assert.rejects(
    client.plan([COMPONENT_ID], { confirmExpensive: true }),
    (error) => error instanceof ComponentsClientError &&
      error.code === "components.client_response_identity_mismatch"
  );
});

test("projection validation fails closed and retains the precise cause", async () => {
  const malformed = firstRun();
  malformed.offers[0].unexpected = true;
  const client = new ComponentsClient({ async invoke() { return malformed; } });
  await assert.rejects(
    client.firstRun(),
    (error) => error instanceof ComponentsClientError &&
      error.code === "components.client_invalid_response" &&
      error.cause?.name === "ComponentsProjectionError"
  );
});

test("transport failures are authoritative and reads are never retried or cached", async () => {
  const failure = new Error("transport unavailable");
  let calls = 0;
  const client = new ComponentsClient({
    async invoke() {
      calls += 1;
      throw failure;
    }
  });
  await assert.rejects(client.firstRun(), failure);
  await assert.rejects(client.firstRun(), failure);
  assert.equal(calls, 2);
});

test("reviewed pack acquisition and installation preserve exact server documents", async () => {
  const calls = [];
  const review = packReview();
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      if (options.body.action === "pack_review") return review;
      if (options.body.action === "pack_acquire") return packAcquisition(review);
      if (options.body.action === "pack_install") {
        return packInstallation(review, options.body.operation_id);
      }
      throw new Error("unexpected action");
    }
  };
  const client = new ComponentsClient(applicationClient);
  const accepted = { "apache-2.0": "2".repeat(64) };
  const reviewed = await client.reviewPack([COMPONENT_ID], {
    confirmExpensive: true,
    repairComponents: []
  });
  const acquired = await client.acquirePack({
    review: reviewed,
    acceptedLicenses: accepted,
    confirmed: true,
    operationId: "component-acquire-1",
    timeoutSeconds: 120
  });
  const installed = await client.installPack({
    review: reviewed,
    acceptedLicenses: accepted,
    confirmed: true,
    operationId: "component-install-1"
  });

  assert.equal(acquired.installation_performed, false);
  assert.equal(installed.status, "installed");
  assert.deepEqual(calls.map((call) => call.path), [
    "/components/actions", "/components/actions", "/components/actions"
  ]);
  assert.strictEqual(calls[1].options.body.reviewed_bundle, reviewed);
  assert.strictEqual(calls[2].options.body.reviewed_bundle, reviewed);
  assert.equal(calls[1].options.body.timeout_seconds, 120);
  assert.ok(calls.every((call) => call.options.method === "POST"));
  assert.ok(calls.every((call) => !Object.hasOwn(call.options.body, "idempotency_key")));
});

test("reviewed pack progress checks exact identity and bounded counters", async () => {
  const review = packReview();
  const operationId = "component-acquire-progress";
  const progress = {
    review_sha256: review.review_sha256, operation_id: operationId,
    state: "downloading", unique_blob_count: 2, download_blob_count: 2,
    completed_blob_count: 0, download_bytes: 200, verified_bytes: 0,
    current_blob_index: 1, current_blob_bytes: 50, current_blob_size: 100
  };
  const calls = [];
  const client = new ComponentsClient({ async invoke(path) { calls.push(path); return progress; } });
  assert.deepEqual(await client.packAcquisitionProgress({
    reviewSha256: review.review_sha256, operationId
  }), progress);
  assert.match(calls[0], /action=pack_acquisition_progress/);
  assert.match(calls[0], /review_sha256=/);
  progress.current_blob_bytes = 201;
  await assert.rejects(client.packAcquisitionProgress({
    reviewSha256: review.review_sha256, operationId
  }), ComponentsClientError);
  assert.equal((await new ComponentsClient({ async invoke() { return { state: "inactive" }; } })
    .packAcquisitionProgress({ reviewSha256: review.review_sha256, operationId })).state, "inactive");
});

test("pack reviews accept verified bundled content and distinguish it from downloads", async () => {
  const review = packReview();
  review.packs[0].files[0].source_origin = "ar-bundled://product";
  review.https_file_count = 0;
  review.bundled_file_count = 1;
  review.acquisition_required = false;
  review.acquisition_ready = false;
  const client = new ComponentsClient({ async invoke() { return review; } });
  const result = await client.reviewPack([COMPONENT_ID], { confirmExpensive: true });
  assert.equal(result.execution_ready, true);
  assert.equal(result.acquisition_required, false);
  review.bundled_file_count = 2;
  await assert.rejects(client.reviewPack([COMPONENT_ID]), /invalid/i);
  review.bundled_file_count = 1;
  review.packs[0].files[0].source_origin = "ar-bundled://untrusted";
  await assert.rejects(client.reviewPack([COMPONENT_ID]), /invalid/i);
});

test("pack effects reject missing confirmation and changed license digests before transport", async () => {
  let calls = 0;
  const client = new ComponentsClient({ async invoke() { calls += 1; return {}; } });
  const review = packReview();
  await assert.rejects(client.acquirePack({
    review,
    acceptedLicenses: { "apache-2.0": "0".repeat(64) },
    confirmed: true,
    operationId: "component-acquire-2"
  }), /differs from the exact review/);
  await assert.rejects(client.installPack({
    review,
    acceptedLicenses: review.required_license_acceptances,
    confirmed: false,
    operationId: "component-install-2"
  }), /confirmed must be true/);
  assert.equal(calls, 0);
});

test("pack verification activation recovery and exact release are strictly bound", async () => {
  const calls = [];
  const lock = "a".repeat(64);
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      switch (options.body.action) {
        case "pack_recover": return { recoveries: [] };
        case "pack_verify": return {
          component_id: COMPONENT_ID,
          lock_sha256: lock,
          verified_files: 2,
          integrity: "verified",
          shared_blob_store: true,
          shared_projection_store: true,
          projection_storage: "shared-hardlink",
          isolated_copy_bytes: 0
        };
        case "pack_disable": return {
          component_id: COMPONENT_ID,
          status: "disabled",
          state_revision: 2,
          changed: true
        };
        case "pack_release": return {
          component_id: COMPONENT_ID,
          status: "absent",
          operation_id: options.body.operation_id,
          state_revision: 3,
          retained_shared_artifact_ids: [],
          retained_projection_count: 0,
          shared_blob_removal: true
        };
        default: throw new Error("unexpected action");
      }
    }
  };
  const client = new ComponentsClient(applicationClient);
  await client.recoverPacks();
  await client.verifyPack(COMPONENT_ID);
  await client.setPackEnabled(COMPONENT_ID, {
    enabled: false,
    operationId: "component-disable-1"
  });
  await assert.rejects(client.releasePack(COMPONENT_ID, {
    lockSha256: lock,
    confirmation: "remove:wrong",
    operationId: "component-release-1"
  }), /exact pack release token/);
  await client.releasePack(COMPONENT_ID, {
    lockSha256: lock,
    confirmation: `remove:${COMPONENT_ID}:${lock}`,
    operationId: "component-release-1"
  });
  assert.deepEqual(calls.map((call) => call.options.body.action), [
    "pack_recover", "pack_verify", "pack_disable", "pack_release"
  ]);
});

test("enable accepts an exact background setup without claiming it completed", async () => {
  const job = {job_id: `component-setup-${"a".repeat(40)}`, component_ids: [COMPONENT_ID], state: "queued"};
  const client = new ComponentsClient({async invoke(_path, options) {
    assert.equal(options.body.action, "pack_enable");
    return job;
  }});
  assert.equal(await client.setPackEnabled(COMPONENT_ID, {enabled: true, operationId: "enable"}), job);
  job.component_ids = ["cli.other"];
  await assert.rejects(client.setPackEnabled(COMPONENT_ID, {enabled: true, operationId: "enable"}), /identity differs/);
});

test("native install and removal keep review and release-plan identities exact", async () => {
  const calls = [];
  const review = nativeReview();
  const releasePlan = nativeReleasePlan();
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      switch (options.body.action) {
        case "native_review": return review;
        case "native_install": return {
          schema_version: 1,
          installation_id: `install-${"b".repeat(48)}`,
          component_id: "cli.codex",
          qualified_lock_sha256: review.qualified_lock_sha256,
          operation_id: options.body.operation_id,
          plan_digest: review.reviewed_plan.plan_digest,
          status: "installed",
          transaction_id: `tx-${"c".repeat(32)}`,
          state_revision: 2,
          acquisition_id: `acquire-${"d".repeat(48)}`,
          artifact_path: null,
          artifact_sha256: "e".repeat(64),
          cache_hit: false,
          h2_lease_id: "lease-native",
          artifact_path_redacted: true
        };
        case "native_release_plan": return releasePlan;
        case "native_release": return {
          schema_version: 1,
          release_id: `release-${"f".repeat(32)}`,
          component_id: "cli.codex",
          qualified_lock_sha256: releasePlan.qualified_lock_sha256,
          operation_id: options.body.operation_id,
          plan_digest: releasePlan.plan_digest,
          status: "released",
          state_revision: 3,
          estimated_reclaim_bytes: 42,
          journal_phase: "completed",
          recovered_release_ids: [],
          h2_lease_id: "lease-release"
        };
        default: throw new Error("unexpected action");
      }
    }
  };
  const client = new ComponentsClient(applicationClient);
  const reviewed = await client.reviewNative("cli.codex");
  await client.installNative("cli.codex", {
    review: reviewed,
    confirmed: true,
    operationId: "native-install-1",
    timeoutSeconds: 180
  });
  const planned = await client.reviewNativeRelease("cli.codex");
  await client.releaseNative("cli.codex", {
    plan: planned,
    confirmed: true,
    operationId: "native-release-1"
  });
  assert.strictEqual(calls[1].options.body.reviewed_bundle, reviewed);
  assert.strictEqual(calls[3].options.body.reviewed_plan, planned);
  assert.deepEqual(calls.map((call) => call.options.body.action), [
    "native_review", "native_install", "native_release_plan", "native_release"
  ]);
});

test("bundled native reviews use their explicit source version and reject mixed identities", async () => {
  const review = nativeReview();
  review.schema_version = 2;
  review.artifact.source_origin = "ar-bundled://product";
  const client = new ComponentsClient({ invoke: async () => structuredClone(review) });
  assert.equal((await client.reviewNative("cli.codex")).schema_version, 2);
  review.schema_version = 1;
  await assert.rejects(() => client.reviewNative("cli.codex"));
  review.schema_version = 2;
  review.artifact.source_origin = "https://github.com";
  await assert.rejects(() => client.reviewNative("cli.codex"));
});


test("install status is a finite identity-bound read and rejects invalid progress", async () => {
  const identity = { operationId: "install-one", planDigest: PLAN_DIGEST };
  const original = { operation_id: identity.operationId, plan_digest: PLAN_DIGEST,
    transaction_id: `tx-${"a".repeat(32)}`, phase: "preparing", steps_completed: 0, steps_total: 1 };
  let response = original;
  const requests = [];
  const client = new ComponentsClient({ invoke: async (...args) => { requests.push(args); return response; } });
  const controller = new AbortController();
  assert.deepEqual(await client.packInstallationStatus({ ...identity, signal: controller.signal }), original);
  const [path, options] = requests[0];
  const query = new URL(path, "http://localhost").searchParams;
  assert.equal(query.get("action"), "pack_installation_status");
  assert.equal(query.get("operation_id"), identity.operationId);
  assert.equal(query.get("plan_digest"), PLAN_DIGEST);
  assert.equal(options.method, undefined);
  assert.equal(options.signal, controller.signal);
  for (const patch of [{ operation_id: "other" }, { plan_digest: `sha256:${"0".repeat(64)}` },
    { steps_total: 641 }, { steps_completed: 2 }, { steps_total: -1 }, { phase: "invented" },
    { phase: "unknown" }, { transaction_id: null }, { private_path: "/never-expose" }]) {
    response = { ...original, ...patch };
    await assert.rejects(client.packInstallationStatus(identity), ComponentsClientError);
  }
  response = { ...original, phase: "unknown", transaction_id: null, steps_total: 0 };
  assert.equal((await client.packInstallationStatus(identity)).phase, "unknown");
});


test("pack acquisition uses the supported download budget with a cleanup margin", async () => {
  const review = packReview();
  const calls = [];
  const client = new ComponentsClient({ async invoke(path, options) {
    calls.push({ path, options }); return packAcquisition(review);
  }});
  const abort = new AbortController();
  await client.acquirePack({ review, acceptedLicenses: review.required_license_acceptances,
    confirmed: true, operationId: "pack-long-download", timeoutSeconds: 1795, signal: abort.signal });
  assert.equal(calls[0].path, "/components/actions");
  assert.equal(calls[0].options.timeoutMs, 1800000);
  assert.equal(calls[0].options.body.timeout_seconds, 1795);
  assert.equal(calls[0].options.signal, abort.signal);
});

test("pack terminal progress preserves exact cleanup facts and rejects wrong identity", async () => {
  const review = packReview();
  const request = { reviewSha256: review.review_sha256, operationId: "terminal" };
  const result = { state: "cancelled", review_sha256: request.reviewSha256,
    operation_id: request.operationId, cleanup_complete: false };
  const client = new ComponentsClient({ async invoke() { return result; } });
  assert.deepEqual(await client.packAcquisitionProgress(request), result);
  for (const state of ["completed", "failed"]) {
    result.state = state; result.cleanup_complete = true;
    assert.deepEqual(await client.packAcquisitionProgress(request), result);
  }
  result.operation_id = "another";
  await assert.rejects(client.packAcquisitionProgress(request), ComponentsClientError);
  result.operation_id = request.operationId; result.cleanup_complete = "true";
  await assert.rejects(client.packAcquisitionProgress(request), ComponentsClientError);
});

test("isolated inference packs expose their optional install and peak disk review", async () => {
  const projection = firstRun();
  projection.offers[0].install_method = "isolated_python";
  projection.offers[0].compatibility.environment = "isolated_python";
  projection.offers[0].compatibility.python = "3.12.14";
  const review = packReview();
  review.packs[0].activation = "isolated_python_runtime";
  review.storage_preflight.isolated_runtime_expansion_bytes_upper_bound = 1000;
  review.storage_preflight.isolated_runtime_assembly_bytes_upper_bound = 2500;
  const client = new ComponentsClient({ invoke: async path =>
    new URL(path, "http://localhost").searchParams.get("action") === "first_run" ? projection : review });
  assert.equal((await client.firstRun()).offers[0].install_method, "isolated_python");
  assert.equal((await client.reviewPack([COMPONENT_ID], { confirmExpensive: true })).packs[0].activation,
    "isolated_python_runtime");
  delete review.storage_preflight.isolated_runtime_assembly_bytes_upper_bound;
  await assert.rejects(client.reviewPack([COMPONENT_ID]), ComponentsClientError);
});

test("native inference pack review accepts only the declared activation kind", async () => {
  const review = packReview();
  review.packs[0].activation = "native_inference_runtime";
  const client = new ComponentsClient({ invoke: async () => review });
  assert.equal((await client.reviewPack([COMPONENT_ID], { confirmExpensive: true })).packs[0].activation,
    "native_inference_runtime");
  review.packs[0].activation = "unknown_native_runtime";
  await assert.rejects(client.reviewPack([COMPONENT_ID]), ComponentsClientError);
});


test("first-run validates the real catalog's independently owned Python versions", async () => {
  const catalog = JSON.parse(readFileSync(new URL("../../config/product/optional-components.json", import.meta.url), "utf8"));
  const isolated = catalog.components.filter(component => component.install_method === "isolated_python");
  assert.ok(isolated.length >= 2);
  const projection = firstRun();
  projection.offers = isolated.map(component => ({
    ...structuredClone(projection.offers[0]), id: component.id,
    install_method: component.install_method, compatibility: component.compatibility
  }));
  const client = new ComponentsClient({ invoke: async () => projection });
  assert.deepEqual(await client.firstRun(), projection);
  const compatibility = projection.offers[0].compatibility;
  for (const version of ["3.11.9", "3.12", "3.12.14-extra", 3.12]) {
    compatibility.python = version;
    await assert.rejects(client.firstRun(), ComponentsClientError);
  }
  compatibility.python = "3.12.14";
  compatibility.environment = "shared_python";
  await assert.rejects(client.firstRun(), ComponentsClientError);
});

test("installed native generation identity survives the state client without admitting group identities", async () => {
  const result = state();
  const entry = { status: "installed", installed_version: "1", installed_ref: "old-target",
    installed_native_authority_sha256: "d".repeat(64), shared_dependency_groups: [],
    last_operation_id: "install-old", failure_summary: null, updated_at: result.updated_at };
  result.components["inference.llama-cpp.stock"] = entry;
  const client = new ComponentsClient({ invoke: async () => result });
  assert.deepEqual(await client.state(), result);
  entry.installed_native_authority_sha256 = "bad";
  await assert.rejects(client.state(), ComponentsClientError);
  entry.installed_native_authority_sha256 = "d".repeat(64);
  result.shared_dependency_groups[GROUP_ID] = entry;
  await assert.rejects(client.state(), ComponentsClientError);
});


test("native reviews preserve generation locks and reject incomplete identities", async () => {
  const review = nativeReview();
  const row = { installed_native_authority_sha256: "a".repeat(64),
    installed_lock_sha256: "b".repeat(64), offered_lock_sha256: "c".repeat(64) };
  review.reviewed_plan.native_generations = { "cli.codex": row };
  const client = new ComponentsClient({ invoke: async () => review });
  assert.deepEqual(await client.reviewNative("cli.codex"), review);
  row.installed_lock_sha256 = null;
  await assert.rejects(client.reviewNative("cli.codex"), ComponentsClientError);
  row.installed_native_authority_sha256 = null;
  assert.deepEqual(await client.reviewNative("cli.codex"), review);
  row.offered_lock_sha256 = "invalid";
  await assert.rejects(client.reviewNative("cli.codex"), ComponentsClientError);
});


test("background setup checks exact license acceptance and rejects a mismatched cancel identity", async () => {
  const calls=[];
  const client=new ComponentsClient({invoke:async(path,options)=>{
    calls.push([path,options]);return {job_id:"component-setup-"+"a".repeat(40)};
  }});
  const review=packReview();
  await assert.rejects(()=>client.startSetup({review,acceptedLicenses:{},confirmed:true,operationId:"setup-one"}));
  assert.equal(calls.length,0);
  await client.startSetup({review,acceptedLicenses:review.required_license_acceptances,confirmed:true,operationId:"setup-one",confirmExpensive:true});
  assert.deepEqual(calls[0][1].body.review_reference,{review_sha256:review.review_sha256,component_ids:review.component_plan.selected_components,confirm_expensive:true,repair_components:[]});
  assert.equal(calls[0][1].body.action,"setup_start");
  await assert.rejects(()=>client.setupAction("setup_cancel",{job_id:"component-setup-"+"b".repeat(40)}),/identity differs/);
});

test("current native support is explicit and optional on older servers", async()=>{
  const result=capabilities();
  const client=new ComponentsClient({async invoke(){return result;}});
  assert.equal(await client.capabilities(),result);
  result.current_native_component_ids=["inference.llama-cpp.stock"];
  assert.equal(await client.capabilities(),result);
  result.current_native_component_ids=["invalid space"];
  await assert.rejects(()=>client.capabilities(),ComponentsClientError);
});
