"use strict";

const ECOSYSTEM_PACKS_READ_PATH = "/orchestrators?action=ecosystem_packs_list";
const ECOSYSTEM_PACKS_ACTION_PATH = "/orchestrators/actions";
const INSTALL_TIMEOUT_MS = 10 * 60 * 1000;
const ACTION_TIMEOUT_MS = 60 * 1000;
const SAFE_REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

function repositoryUrlFor(pack) {
  if (typeof pack?.repository === "string" && SAFE_REPO_RE.test(pack.repository)) {
    return `https://github.com/${pack.repository}`;
  }
  return null;
}

function statusDescriptor(pack) {
  const status = pack?.preflight?.status || (pack?.installed ? "unverified_license" : "not_installed");
  if (status === "ready") {
    return { label: "Ready", className: "ecosystem-pack-badge ecosystem-pack-status-ready" };
  }
  if (status === "unverified_license") {
    return { label: "License unverified", className: "ecosystem-pack-badge ecosystem-pack-status-warn" };
  }
  if (status === "invalid_installation") {
    return { label: "Invalid installation", className: "ecosystem-pack-badge ecosystem-pack-status-error" };
  }
  return { label: "Not Installed", className: "ecosystem-pack-badge ecosystem-pack-status-absent" };
}

export function createEcosystemPacksPanel({ panel, applicationClient }) {
  return function renderEcosystemPacks() {
    const target = panel();
    const controller = new AbortController();
    const doc = target.ownerDocument;
    const section = el("section", "panel ecosystem-packs-panel");
    const header = el("div", "ecosystem-packs-header");
    const headingCopy = el("div");
    headingCopy.append(
      el("span", "panel-kicker", "NATIVE ECOSYSTEM PACKS"),
      el("h2", "", "Optional Ecosystem Packs"),
      el(
        "p",
        "",
        "Install optional local tools for 48 kHz audio restoration, public web research, headless browsing, and isolated computer automation."
      )
    );
    const refreshButton = el("button", "button", "Refresh packs");
    refreshButton.type = "button";
    header.append(headingCopy, refreshButton);

    const statusLine = el("p", "muted ecosystem-packs-status");
    statusLine.setAttribute("role", "status");
    statusLine.setAttribute("aria-live", "polite");

    const list = el("div", "ecosystem-packs-grid");
    section.append(header, statusLine, list);
    target.replaceChildren(section);

    let packs = [];
    let loading = false;
    let busy = false;
    let busyPackId = null;
    let busyVerb = "";
    let errorMessage = "";
    const acceptedLicenses = Object.create(null);
    const testResults = Object.create(null);

    function el(tag, className = "", text = "") {
      const node = doc.createElement(tag);
      if (className) node.className = className;
      if (text) node.textContent = text;
      return node;
    }

    function actionButton(label, onClick, { disabled = false, primary = false, danger = false } = {}) {
      const classes = ["button"];
      if (primary) classes.push("primary");
      if (danger) classes.push("danger");
      const node = el("button", classes.join(" "), label);
      node.type = "button";
      node.disabled = disabled || busy || loading;
      node.addEventListener("click", onClick);
      return node;
    }

    refreshButton.addEventListener("click", () => {
      void loadPacks();
    });

    async function loadPacks() {
      if (loading || busy || controller.signal.aborted) return;
      loading = true;
      errorMessage = "";
      statusLine.textContent = "Checking optional ecosystem packs…";
      draw();
      try {
        const result = await applicationClient.invoke(ECOSYSTEM_PACKS_READ_PATH, {
          signal: controller.signal
        });
        if (controller.signal.aborted) return;
        packs = Array.isArray(result?.packs) ? result.packs : [];
        statusLine.textContent = "";
      } catch (error) {
        if (controller.signal.aborted) return;
        errorMessage = error?.message || "Could not load optional ecosystem packs.";
        statusLine.textContent = errorMessage;
      } finally {
        if (!controller.signal.aborted) {
          loading = false;
          draw();
        }
      }
    }

    async function runPackAction(pack, verb, loadingLabel, body, timeoutMs, onSuccess) {
      if (busy || loading || controller.signal.aborted) return;
      busy = true;
      busyPackId = pack.pack_id;
      busyVerb = verb;
      errorMessage = "";
      statusLine.textContent = loadingLabel;
      draw();
      try {
        const result = await applicationClient.invoke(ECOSYSTEM_PACKS_ACTION_PATH, {
          method: "POST",
          body,
          timeoutMs,
          signal: controller.signal
        });
        if (controller.signal.aborted) return;
        if (Array.isArray(result?.packs)) {
          packs = result.packs;
        }
        statusLine.textContent = onSuccess(result) || "";
      } catch (error) {
        if (controller.signal.aborted) return;
        errorMessage = error?.message || `${verb} failed for ${pack.name || pack.pack_id}.`;
        statusLine.textContent = errorMessage;
      } finally {
        if (!controller.signal.aborted) {
          busy = false;
          busyPackId = null;
          busyVerb = "";
          draw();
        }
      }
    }

    function renderPackCard(pack) {
      const displayName = pack.name || pack.pack_id;
      const card = el("article", "ecosystem-pack-card");
      card.dataset.packId = pack.pack_id;

      const top = el("div", "ecosystem-pack-card-header");
      const titleGroup = el("div", "ecosystem-pack-title-group");
      titleGroup.append(
        el("h3", "ecosystem-pack-title", displayName),
        el("code", "ecosystem-pack-id", pack.pack_id)
      );

      const badges = el("div", "ecosystem-pack-badges");
      badges.append(el("span", "ecosystem-pack-badge ecosystem-pack-license", pack.license || "Unknown"));
      const stateBadge = statusDescriptor(pack);
      badges.append(el("span", stateBadge.className, stateBadge.label));
      top.append(titleGroup, badges);
      card.append(top);

      if (pack.description) {
        card.append(el("p", "ecosystem-pack-description", pack.description));
      }

      const meta = el("div", "ecosystem-pack-meta");
      const repoUrl = repositoryUrlFor(pack);
      if (repoUrl) {
        const link = el("a", "ecosystem-pack-repo", pack.repository);
        link.href = repoUrl;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        meta.append(link);
      } else if (pack.repository) {
        meta.append(el("span", "ecosystem-pack-repo", pack.repository));
      }
      if (pack.version) {
        meta.append(el("span", "muted", `Version: ${pack.version}`));
      }
      if (pack.entrypoint) {
        meta.append(el("code", "ecosystem-pack-entrypoint", pack.entrypoint));
      }
      card.append(meta);

      const isReady = Boolean(pack.installed && pack.preflight?.ready);
      const canRemove = Boolean(pack.installed || pack.preflight?.status === "invalid_installation");
      const accepted = acceptedLicenses[pack.pack_id] === true;

      const licenseRow = el("label", "ecosystem-pack-license-check");
      const checkbox = el("input");
      checkbox.type = "checkbox";
      checkbox.checked = accepted;
      checkbox.disabled = busy || loading;
      checkbox.dataset.packLicense = pack.pack_id;
      checkbox.addEventListener("change", () => {
        acceptedLicenses[pack.pack_id] = checkbox.checked;
        draw();
      });
      licenseRow.append(
        checkbox,
        el("span", "", `I accept the ${pack.license} license for ${displayName}`)
      );
      card.append(licenseRow);

      const actions = el("div", "ecosystem-pack-actions");
      const isThisBusy = busy && busyPackId === pack.pack_id;
      const installLabel = isThisBusy && busyVerb === "install"
        ? "Installing…"
        : (pack.installed ? "Reinstall" : "Install");
      const testLabel = isThisBusy && busyVerb === "test" ? "Testing…" : "Test";
      const removeLabel = isThisBusy && busyVerb === "remove" ? "Removing…" : "Remove";

      actions.append(
        actionButton(
          installLabel,
          () => runPackAction(
            pack,
            "install",
            `Installing ${displayName}…`,
            {
              action: "ecosystem_pack_install",
              pack_id: pack.pack_id,
              accept_license: true
            },
            INSTALL_TIMEOUT_MS,
            (result) => {
              delete testResults[pack.pack_id];
              const installedVersion = result?.pack?.version;
              return installedVersion
                ? `Installed ${displayName} (${installedVersion}).`
                : `Installed ${displayName}.`;
            }
          ),
          { primary: !isReady, disabled: !accepted }
        ),
        actionButton(
          testLabel,
          () => runPackAction(
            pack,
            "test",
            `Testing ${displayName}…`,
            {
              action: "ecosystem_pack_test",
              pack_id: pack.pack_id
            },
            ACTION_TIMEOUT_MS,
            (result) => {
              testResults[pack.pack_id] = result;
              return result?.ok
                ? `${displayName} smoke test passed.`
                : `${displayName} smoke test failed.`;
            }
          ),
          { disabled: !isReady }
        ),
        actionButton(
          removeLabel,
          () => runPackAction(
            pack,
            "remove",
            `Removing ${displayName}…`,
            {
              action: "ecosystem_pack_remove",
              pack_id: pack.pack_id
            },
            ACTION_TIMEOUT_MS,
            (result) => {
              delete testResults[pack.pack_id];
              acceptedLicenses[pack.pack_id] = false;
              return result?.removed ? `Removed ${displayName}.` : `${displayName} was already absent.`;
            }
          ),
          { danger: true, disabled: !canRemove }
        )
      );
      card.append(actions);

      const testOutcome = testResults[pack.pack_id];
      if (testOutcome) {
        const resultBox = el(
          "div",
          testOutcome.ok ? "ecosystem-pack-test-result is-ok" : "ecosystem-pack-test-result is-fail"
        );
        resultBox.append(
          el(
            "strong",
            "",
            testOutcome.ok
              ? `Test passed (exit ${testOutcome.returncode ?? 0})`
              : `Test failed (exit ${testOutcome.returncode ?? -1})`
          )
        );
        if (testOutcome.output) {
          resultBox.append(el("pre", "ecosystem-pack-test-output", String(testOutcome.output)));
        }
        card.append(resultBox);
      }

      return card;
    }

    function draw() {
      refreshButton.disabled = loading || busy;
      refreshButton.textContent = loading ? "Refreshing…" : "Refresh packs";
      list.replaceChildren();
      if (!packs.length) {
        if (!loading && !errorMessage) {
          list.append(el("p", "muted", "No optional ecosystem packs reported."));
        }
        return;
      }
      for (const pack of packs) {
        list.append(renderPackCard(pack));
      }
    }

    draw();
    void loadPacks();

    return {
      dispose() {
        controller.abort();
      },
      refresh() {
        return loadPacks();
      }
    };
  };
}
