export function createRolePacksPanel({ panel, applicationClient, getRoles, getSelectedRole, selectRole }) {
  return function renderRolePacks() {
    const target = panel();
    const controller = new AbortController();
    const doc = target.ownerDocument;
    const root = el("div", "work-stack role-packs");
    const navigation = el("div", "role-packs-controls");
    const content = el("div", "work-stack");
    const status = el("p", "muted role-packs-status");
    status.setAttribute("role", "status");
    root.append(navigation, status, content);
    target.replaceChildren(root);

    let roles = getRoles();
    let loadedRoles = false;
    let selected = getSelectedRole() || roles[0]?.id || "";
    let view = "distill";
    let generation = 0;
    let busy = false;
    let seasoning = null;
    let drafts = null;
    let installed = [];
    let discovery = null;
    let importPreview = null;
    let exportPreview = null;
    let publishPreview = null;
    let source = "";
    let query = "";
    let sourceKind = "github";
    let communityKind = "role_pack";
    let packKind = "role_pack";
    let packId = "";
    let version = "";
    let repoName = "";
    let visibility = "private";
    let includeProfile = true;
    let includeLessons = true;
    let stageSkills = true;
    let publishAvailable = true;
    let thresholdDraft = "";

    function el(tag, className = "", label = "") {
      const node = doc.createElement(tag);
      if (className) node.className = className;
      node.textContent = label;
      return node;
    }

    function button(label, activate, { disabled = false, primary = false, focusKey = "" } = {}) {
      const node = el("button", primary ? "button primary" : "button", label);
      node.type = "button";
      node.disabled = disabled || busy;
      if (focusKey) node.dataset.focusKey = focusKey;
      node.addEventListener("click", activate);
      return node;
    }

    function section(title) {
      const node = el("section", "panel role-packs-card");
      node.append(el("h2", "", title));
      return node;
    }

    function field(label, input) {
      const node = el("label", "role-packs-field");
      node.append(el("span", "", label), input);
      return node;
    }

    function textField(label, value, onInput, placeholder = "") {
      const node = el("input");
      node.type = "text";
      node.value = value;
      node.placeholder = placeholder;
      node.disabled = busy;
      node.addEventListener("input", () => onInput(node.value));
      return field(label, node);
    }

    function selectField(label, choices, selectedValue, onChange) {
      const node = el("select");
      for (const [value, title] of choices) {
        const option = el("option", "", title);
        option.value = value;
        node.append(option);
      }
      node.value = selectedValue;
      node.disabled = busy;
      node.addEventListener("change", () => onChange(node.value));
      return field(label, node);
    }

    function checkbox(label, checked, onChange) {
      const node = el("input");
      node.type = "checkbox";
      node.checked = checked;
      node.disabled = busy;
      node.addEventListener("change", () => onChange(node.checked));
      const row = el("label", "role-packs-check");
      row.append(node, el("span", "", label));
      return row;
    }

    function facts(rows) {
      const node = el("dl", "role-packs-facts");
      for (const [label, value] of rows) {
        node.append(el("dt", "", label), el("dd", "", String(value ?? "—")));
      }
      return node;
    }

    const read = (action, values = {}) => applicationClient.invoke(
      "/history?" + new URLSearchParams({ action, ...values }), { signal: controller.signal },
    );
    const manage = (action, values = {}, readOnly = false) => applicationClient.invoke("/orchestrators/actions", {
      method: "POST", body: { action, capsule_id: selected, ...values }, signal: controller.signal, readOnly,
    });

    async function run(loading, request, onSuccess) {
      if (busy || controller.signal.aborted) return;
      const turn = generation;
      busy = true;
      status.textContent = loading;
      draw();
      try {
        const result = await request();
        if (turn === generation && !controller.signal.aborted) status.textContent = onSuccess(result) ?? "";
      } catch (error) {
        if (turn === generation && !controller.signal.aborted) status.textContent = error.message || "Request failed.";
      } finally {
        if (turn === generation && !controller.signal.aborted) {
          busy = false;
          draw();
        }
      }
    }

    async function loadRole() {
      const requested = selected;
      const turn = generation;
      await run("Reading role history…", async () => {
        const catalog = await read("role_packs_list");
        if (turn !== generation || controller.signal.aborted) return null;
        roles = catalog.roles;
        loadedRoles = true;
        installed = catalog.packs;
        publishAvailable = catalog.github_publish_available;
        selected = roles.some((role) => role.id === requested) ? requested : (roles[0]?.id || "");
        if (!selected) return null;
        return read("role_packs_seasoning", { capsule_id: selected });
      }, (summary) => {
        seasoning = summary;
        thresholdDraft = summary ? String(summary.milestone_threshold ?? "") : "";
        return summary ? "" : "No readable roles are available.";
      });
    }

    function changeRole(id) {
      selected = id;
      selectRole(id);
      generation += 1;
      busy = false;
      seasoning = drafts = importPreview = exportPreview = publishPreview = null;
      packId = version = repoName = thresholdDraft = "";
      draw();
      void loadRole();
    }

    function packInputs() {
      const options = el("div", "role-packs-controls");
      options.append(
        selectField("Pack kind", [["role_pack", "Role Pack"], ["skill_pack", "Skill Pack"]], packKind,
          (value) => { packKind = value; }),
        textField("Pack ID", packId, (value) => { packId = value; }, "my-workflows"),
        textField("Version", version, (value) => { version = value; }, seasoning?.suggested_version || "1.0.0"),
      );
      options.addEventListener("input", invalidateReleasePreview);
      options.addEventListener("change", invalidateReleasePreview);
      return options;
    }

    // Invalidate the reviewed content immediately while retaining focus in the edited field.
    function invalidateReleasePreview() {
      exportPreview = publishPreview = null;
      for (const preview of content.querySelectorAll("[data-role-pack-release-preview]")) preview.remove();
    }

    function packOptions() {
      const slug = packId.trim() || repoName.trim().toLowerCase() || "agent-workflows";
      return { pack_id: slug, pack_kind: packKind, version: version.trim() || seasoning?.suggested_version || "1.0.0" };
    }

    function previewCard(preview, title) {
      const card = section(title);
      const manifest = preview.manifest || {};
      const skills = Array.isArray(preview.skills) ? preview.skills : [];
      const lessons = Array.isArray(preview.lessons) ? preview.lessons : [];
      const knowledge = Array.isArray(preview.knowledge) ? preview.knowledge : [];
      const recommendedCaps = Array.isArray(preview.recommended_capabilities) ? preview.recommended_capabilities : [];
      const recommendedApps = Array.isArray(manifest.recommended_apps) ? manifest.recommended_apps : [];
      card.append(facts([
        ["Pack", manifest.name], ["Version", manifest.version], ["Secret scan", preview.secret_scan],
        ["Redactions", preview.redactions_applied],
        ...(preview.source?.commit_sha ? [["Commit SHA", preview.source.commit_sha]] : []),
        ...(preview.topic ? [["Repository", preview.repo_name], ["Visibility", preview.visibility], ["Topic", preview.topic]] : []),
        ...(preview.install_kind ? [["Install", preview.install_kind === "upgrade"
          ? "v" + preview.installed_version + " → v" + manifest.version
          : preview.install_kind === "fresh" ? "Fresh install" : "Same version"]] : []),
        ["Skills", skills.length], ["Lessons", lessons.length], ["Knowledge", knowledge.length],
        ["Capabilities", recommendedCaps.join(", ") || "None recommended"],
        ["Recommended apps", recommendedApps.join(", ") || "None"],
      ]));
      if (manifest.role_template) {
        card.append(el("p", "", manifest.role_template.objective));
      }
      const entries = [
        ...skills.map((item) => ["skill/" + item.name, item.description, item.procedure, Array.isArray(item.allowed_tools) ? item.allowed_tools : []]),
        ...lessons.map((item) => ["lesson/" + item.item_id, item.title, item.content, []]),
        ...knowledge.map((item) => ["knowledge/" + item.item_id, item.title, item.content, []]),
      ];
      const recent = new Map(
        Object.entries(preview.diff || {}).flatMap(([change, keys]) => (Array.isArray(keys) ? keys : []).map((key) => [key, change]))
      );
      for (const [key, titleText, body, tools] of entries) {
        const details = el("details", "role-packs-draft");
        const label = recent.has(key) ? titleText + " (" + recent.get(key) + ")" : titleText;
        details.append(el("summary", "", label));
        if (tools.length) details.append(el("p", "muted", "Tools · " + tools.join(", ")));
        details.append(el("pre", "role-packs-procedure", body));
        card.append(details);
      }
      if (preview.diff?.removed?.length) {
        card.append(el("p", "muted", preview.diff.removed.length + " items no longer shipped upstream. Local copies are retained."));
      }
      return card;
    }

    function renderDistill() {
      const card = section("My Roles & Distiller");
      if (seasoning) {
        card.append(facts([
          ["Mined patterns", seasoning.mined_pattern_count], ["Curated lessons", seasoning.curated_lesson_count],
          ["Knowledge records", seasoning.knowledge_count], ["Existing skills", seasoning.existing_skill_count],
          ["Published version", seasoning.last_published_version || "None"],
          ["New lessons", seasoning.delta_lessons], ["New skills", seasoning.delta_skills],
        ]));
        if (seasoning.update_ready) card.append(el("p", "role-packs-ready", "Update ready"));
        if (!thresholdDraft) thresholdDraft = String(seasoning.milestone_threshold ?? "");
        const milestone = el("div", "role-packs-controls");
        milestone.append(textField("Milestone threshold", thresholdDraft, (value) => { thresholdDraft = value; }),
          button("Save threshold", () => {
            const trimmed = thresholdDraft.trim();
            const parsed = trimmed && /^\d+$/.test(trimmed) ? Number(trimmed) : NaN;
            if (!Number.isSafeInteger(parsed) || parsed < 1) {
              status.textContent = "Enter a whole milestone threshold of at least 1.";
              return;
            }
            void run("Saving milestone…", () => manage("role_packs_configure_milestone", {
              milestone_threshold: parsed,
            }), (receipt) => {
              seasoning.milestone_threshold = receipt.milestone_threshold;
              thresholdDraft = String(receipt.milestone_threshold);
              seasoning.update_ready = seasoning.delta_lessons + seasoning.delta_skills >= receipt.milestone_threshold;
              return "Milestone threshold saved.";
            });
          }, { focusKey: "save-threshold" }));
        card.append(milestone);
      }
      card.append(button("Refresh readiness", () => { void loadRole(); }, { disabled: !selected, focusKey: "refresh-readiness" }));
      card.append(button("Distill Skills from History", () => run("Distilling skill drafts…",
        () => read("distill_skills_preview", { capsule_id: selected }),
        (result) => {
          drafts = Array.isArray(result?.candidates) ? result.candidates : [];
          return drafts.length ? "" : "No new skill drafts were found.";
        }), { primary: true, disabled: !selected, focusKey: "distill-skills" }));
      for (const draft of drafts || []) {
        const article = el("article", "role-packs-draft");
        const allowedTools = Array.isArray(draft.allowed_tools) ? draft.allowed_tools : [];
        article.append(el("h3", "", draft.description), facts([
          ["Skill name", draft.name], ["Tools", allowedTools.join(", ") || "None requested"],
          ["Redactions", draft.redactions_applied],
        ]), el("pre", "role-packs-procedure", draft.procedure),
        button("Stage to Skill Inbox", () => run("Running the mandatory Value Check…", () => manage("distill_skills_stage", {
          name: draft.name, expected_sha256: draft.expected_sha256,
        }), (receipt) => {
          if (receipt.status === "candidate_saved") {
            drafts = drafts.filter((item) => item !== draft);
            if (seasoning) seasoning.existing_skill_count += 1;
          }
          return receipt.warning_text;
        }), { focusKey: "stage:" + draft.name }));
        card.append(article);
      }
      const exporter = section("Export a pack ZIP");
      exporter.append(packInputs(), button("Preview ZIP export", () => run("Preparing ZIP preview…",
        () => manage("role_packs_export_preview", packOptions(), true), (result) => { exportPreview = result; }),
      { disabled: !selected }));
      if (exportPreview) {
        const preview = previewCard(exportPreview, "ZIP export preview");
        preview.dataset.rolePackReleasePreview = "true";
        preview.append(button("Export .rocko-role.zip", () => run("Writing the pack ZIP…",
          () => manage("role_packs_export_zip", { plan_id: exportPreview.plan_id }),
          (result) => { exportPreview = null; return "Pack ZIP saved to " + result.path; }), { primary: true }));
        exporter.append(preview);
      }
      content.append(card, exporter);
    }

    function setSource(value, kind) {
      source = value;
      sourceKind = kind;
      importPreview = null;
      for (const card of content.querySelectorAll("[data-role-pack-import-preview]")) card.remove();
    }

    function renderDiscover() {
      const card = section("Discover & Import");
      const search = el("div", "role-packs-controls");
      search.append(selectField("Community packs", [
        ["role_pack", "Role Packs (topic:agent-rocko-role)"],
        ["skill_pack", "Skill Packs (topic:agent-rocko-skill)"],
      ], communityKind, (value) => { communityKind = value; discovery = null; draw(); }),
      textField("Search GitHub", query, (value) => { query = value; }),
      button("Search", () => run("Searching GitHub…", () => read("role_packs_search_github", {
        query, pack_kind: communityKind,
      }), (result) => {
        discovery = result;
        return result.offline ? "GitHub is unavailable. You can import a local ZIP." : "";
      })));
      card.append(search);
      if (discovery) {
        const list = el("ul", "role-packs-repositories");
        for (const item of discovery.items) {
          const row = el("li");
          row.append(button("Use " + item.full_name, () => { setSource(item.html_url, "github"); draw(); }));
          if (item.description) row.append(el("p", "muted", item.description));
          list.append(row);
        }
        card.append(discovery.items.length ? list : el("p", "muted", "No repositories found."));
      }
      const sourceFields = el("div", "role-packs-controls");
      sourceFields.append(selectField("Source", [["github", "GitHub repository"], ["zip", "Local ZIP"]], sourceKind,
        (value) => { setSource("", value); draw(); }),
      textField(sourceKind === "zip" ? "ZIP path on this host" : "GitHub repository URL", source,
        (value) => setSource(value, sourceKind), sourceKind === "zip" ? "my-workflows-v1.0.0.rocko-role.zip" : "https://github.com/owner/repo"),
      button("Pre-Flight Preview", () => run("Verifying pack contents…", () => manage("role_packs_preflight", {
        source_kind: sourceKind, source: source.trim(),
      }, true), (result) => { importPreview = result; }), { primary: true, disabled: !selected }));
      card.append(sourceFields);
      if (importPreview) {
        const preview = previewCard(importPreview, "Install preview");
        preview.dataset.rolePackImportPreview = "true";
        if (importPreview.manifest.role_template) {
          preview.append(checkbox("Save role template to Agent Profiles", includeProfile, (value) => { includeProfile = value; }));
        }
        preview.append(checkbox("Import lessons and knowledge", includeLessons, (value) => { includeLessons = value; }),
          checkbox("Stage skills to Skill Inbox", stageSkills, (value) => { stageSkills = value; }),
          button(importPreview.install_kind === "upgrade" ? "Merge Update" : "Install", () => run("Installing reviewed pack…",
            () => manage("role_packs_install", {
              plan_id: importPreview.plan_id, import_profile: includeProfile, import_lessons: includeLessons,
              stage_skills: stageSkills,
            }), (result) => {
              installed = installed.filter((item) => item.pack_id !== result.pack_id || item.capsule_id !== selected);
              installed.push({ ...result, capsule_id: selected, name: importPreview.manifest.name });
              importPreview = null;
              return "Installed " + result.pack_id + " v" + result.version + ". "
                + result.changes.preserved.length + " local edits preserved.";
            }), { primary: true }));
        card.append(preview);
      }
      const saved = installed.filter((pack) => pack.capsule_id === selected);
      if (saved.length) {
        const catalog = section("Installed packs");
        for (const pack of saved) {
          const row = el("div", "role-packs-controls");
          row.append(el("p", "", pack.name + " v" + pack.version),
            button("Remove " + pack.name, () => run("Removing pack from the catalog…",
              () => manage("role_packs_remove", { pack_id: pack.pack_id }), (result) => {
                if (result.removed) installed = installed.filter((item) => item !== pack);
                return result.removed ? "Pack removed from the catalog." : "Pack already absent.";
              })));
          catalog.append(row);
        }
        content.append(card, catalog);
      } else {
        content.append(card);
      }
    }

    function renderPublish() {
      const card = section("Publish to GitHub");
      const destination = el("div", "role-packs-controls");
      destination.append(textField("Repository name", repoName, (value) => { repoName = value; }),
        selectField("Visibility", [["private", "Private"], ["public", "Public"]], visibility,
          (value) => { visibility = value; }));
      destination.addEventListener("input", invalidateReleasePreview);
      destination.addEventListener("change", invalidateReleasePreview);
      card.append(packInputs(), destination, button("Preview & Secret Scan", () => run("Preparing GitHub publication preview…",
        () => manage("role_packs_publish_preview", {
          ...packOptions(), repo_name: repoName.trim(), visibility,
        }, true), (result) => { publishPreview = result; }), { disabled: !selected }));
      if (!publishAvailable) card.append(el("p", "muted", "Connect GitHub in Settings to publish a pack."));
      if (publishPreview) {
        const preview = previewCard(publishPreview, "GitHub publication preview");
        preview.dataset.rolePackReleasePreview = "true";
        preview.append(button("Publish to GitHub", () => run("Publishing reviewed pack…",
          () => manage("role_packs_publish", { plan_id: publishPreview.plan_id }), (result) => {
            publishPreview = null;
            if (seasoning) {
              seasoning.last_published_version = result.version;
              const match = /^v?(\d+)\.(\d+)\.(\d+)/.exec(String(result.version || ""));
              if (match) {
                seasoning.suggested_version = Number(match[1]) + "." + (Number(match[2]) + 1) + ".0";
              }
              seasoning.delta_lessons = seasoning.delta_skills = 0;
              seasoning.update_ready = false;
            }
            version = "";
            return "Published " + result.repository + " v" + result.version + " at " + result.commit_sha + ".";
          }), { primary: true, disabled: !publishPreview.github_publish_available }));
        card.append(preview);
      }
      content.append(card);
    }

    function draw() {
      const choices = roles.map((role) => [role.id, role.name]);
      if (selected && !choices.some(([id]) => id === selected)) choices.unshift([selected, selected]);
      const role = selectField("Role", choices, selected, changeRole);
      navigation.replaceChildren(role);
      for (const [id, text] of [["distill", "My Roles & Distiller"], ["discover", "Discover & Import"], ["publish", "Publish to GitHub"]]) {
        const control = button(text, () => { view = id; status.textContent = ""; draw(); });
        control.setAttribute("aria-pressed", String(id === view));
        navigation.append(control);
      }
      const active = doc.activeElement?.closest?.(".role-packs") === root ? doc.activeElement : null;
      const focusKey = active?.dataset?.focusKey || null;
      const focusLabel = !focusKey && active?.tagName === "BUTTON" ? active.textContent : null;
      content.replaceChildren();
      ({ distill: renderDistill, discover: renderDiscover, publish: renderPublish })[view]();
      if (focusKey) {
        const next = Array.from(root.querySelectorAll("button")).find(
          (node) => !node.disabled && node.dataset?.focusKey === focusKey
        );
        next?.focus({ preventScroll: true });
      } else if (focusLabel) {
        const next = Array.from(root.querySelectorAll("button")).find((node) => !node.disabled && node.textContent === focusLabel);
        next?.focus({ preventScroll: true });
      }
    }

    draw();
    void loadRole();
    return {
      dispose: () => controller.abort(),
      onProductState: () => {
        if (loadedRoles || busy) return;
        roles = getRoles();
        if (!selected && roles.length) changeRole(getSelectedRole() || roles[0].id);
      },
    };
  };
}
