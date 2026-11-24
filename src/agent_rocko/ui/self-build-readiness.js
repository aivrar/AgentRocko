"use strict";

// Plain status text; exact backend evidence stays available in folded details.
export function promotionReadinessSummary(result) {
  if (!result || typeof result.source_candidate_qualified !== "boolean" ||
      result.ready_for_installed_promotion !== false) throw new TypeError("Invalid source readiness result");
  const admission = result.retained_data_admission;
  if (!admission || typeof admission.compatible !== "boolean" || !Array.isArray(admission.blockers))
    throw new TypeError("Missing retained-data compatibility result");
  const lines = [result.source_candidate_qualified ? "Source review passed." : "Source qualification and independent approval are still required."];
  if (admission.compatible) lines.push("Declared memory formats support recovery to the current build.");
  else {
    lines.push("Handoff blocked: retained-data compatibility is not established.");
    for (const issue of admission.blockers.slice(0, 8)) {
      if (issue.reason === "candidate_cannot_read_retained")
        lines.push(`${issue.format}: candidate cannot read retained versions ${issue.versions.join(", ")}.`);
      else if (issue.reason === "recovery_cannot_read_candidate_writes")
        lines.push(`${issue.format}: recovery build cannot read new versions ${issue.versions.join(", ")}.`);
      else lines.push("A valid format declaration is required. See technical details.");
    }
  }
  lines.push("Ordinary Python/UI changes can use Apply changes and restart after guardian compatibility checks. Dependency and native changes require a qualified portable build.");
  return lines.join("\n");
}
