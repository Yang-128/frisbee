"use strict";
const byId = id => document.getElementById(id);
let runId = null, patch = "", pollTimer = null, sourceCommit = "";
let activeToken = "";
let catalogModels = [];
let pendingStartAuthorization = null;
let pendingPublishAuthorization = null;
let pendingPrAuthorization = null;
let publishedCheckpoint = "";
let publishedPublicationIdentity = "";
let checkpoints = [];
async function api(path, method = "GET", body) {
  const headers = {"X-Coding-Token": activeToken};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {method, headers, cache: "no-store",
    ...(body !== undefined ? {body: JSON.stringify(body)} : {})});
  if (!response.ok) {
    let error = {};
    try { error = await response.json(); } catch (_) {}
    const failure = new Error(typeof error.detail === "string" ? error.detail : "Request failed: " + response.status);
    failure.status = response.status;
    throw failure;
  }
  return response.json();
}
function busy(value) {
  byId("start").disabled = value;
  for (const id of ["external-sessions", "external-export", "external-import", "external-files", "external-focus", "external-profile", "external-scope", "external-manual", "external-provider", "external-response", "external-export-approved", "external-import-approved"]) byId(id).disabled = value;
  byId("stop").disabled = !value;
  byId("token").disabled = value;
  for (const id of ["github-token", "github-connect", "github-disconnect", "use-github-source", "include-workplace-memory", "publish-approved", "publish-github", "pr-approved", "open-github-pr"]) byId(id).disabled = value;
  byId("issue").disabled = value;
  byId("approved").disabled = value;
  for (const id of ["discover", "checkpoint", "model-1", "model-2", "model-3"]) byId(id).disabled = value;
  byId("delete-checkpoint").disabled = value || !byId("checkpoint").value;
  byId("saved-patch").disabled = value || !byId("checkpoint").value;
}
function newConsentId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),
    value => value.toString(16).padStart(2, "0")).join("");
}
async function prepareAuthorization(path, parameters, pending, savePending) {
  const key = JSON.stringify(parameters);
  if (!pending || pending.key !== key) {
    pending = {key, consent_id: newConsentId(), authorization_id: null};
    savePending(pending);
  }
  if (!pending.authorization_id) {
    const grant = await api(path, "POST", {...parameters, approved: true, consent_id: pending.consent_id});
    pending.authorization_id = grant.authorization_id;
    savePending(pending);
  }
  return pending;
}
function resetOnRejectedAuthorization(error) {
  // Keep the same consent ID after an ambiguous transport/server failure. A
  // retry must replay the original authorization, never silently mint a new one.
  const status = error?.status;
  const transient = !Number.isInteger(status) || status === 408 || status === 425 ||
    status === 429 || status >= 500 ||
    (status === 409 && /active coding run|coding run is already active|active API coding run|active run|Wait for the active|Stop the active/i.test(error.message));
  return !transient;
}
function invalidateStartConsent({clearMemory = true} = {}) {
  pendingStartAuthorization = null;
  byId("approved").checked = false;
    if (clearMemory) byId("include-workplace-memory").checked = false;
}
function invalidatePullRequestConsent() {
  pendingPrAuthorization = null;
  byId("pr-approved").checked = false;
}
function invalidatePublicationConsent() {
  pendingPublishAuthorization = null;
  publishedCheckpoint = "";
  publishedPublicationIdentity = "";
  byId("publish-approved").checked = false;
  invalidatePullRequestConsent();
}
function invalidateAllCodingConsent() {
  invalidateStartConsent();
  invalidatePublicationConsent();
}
function publicationIdentity(publication) {
  return JSON.stringify([
    publication?.issue, publication?.checkpoint_id, publication?.branch,
    publication?.commit_sha, publication?.base_branch, publication?.base_branch_sha,
    publication?.base_sha, publication?.source_revision
  ]);
}
function setRunSummary(value) {
  const summary = String(value || "");
  if (byId("result").textContent !== summary) invalidatePullRequestConsent();
  byId("result").textContent = summary;
}
function selectedModels() {
  return ["model-1", "model-2", "model-3"].map(id => byId(id).value)
    .filter(Boolean).map(value => catalogModels[Number(value)]);
}

function updateApprovalDisclosure() {
  const hydrogenSelected = selectedModels().some(model => model?.model === "gemini-4-hydrogen");
  const general = "I reviewed the issue and public source; they contain no personal, sensitive, confidential, or secret-bearing data. I confirmed that the selected model is listed as free and that my provider account is eligible for its Free Tier.";
  const hydrogen = " For Gemini Hydrogen, I am at least 18. I acknowledge that my intended use of this service is personal and non-business, Google's terms state that Gemini API use is for professional or business purposes, not consumer use. I choose to proceed with that understanding, knowing this acknowledgement does not change Google's terms or establish permission. This API Client is not directed towards or likely to be accessed by individuals under 18. I confirm that my Gemini API key belongs to an AI Studio Free Tier project with Cloud Billing disabled. For Unpaid Services, Google uses submitted content and generated responses to improve its products and machine-learning technologies; human reviewers may read, annotate, and process API inputs and outputs. Do not submit personal, confidential, or sensitive information. If I, as the developer/API user, am in the European Economic Area, Switzerland, or the United Kingdom, Paid Services data-use terms apply to all Services, including unpaid Gemini API quota. Prompts and responses are not used to improve Google's products and are processed in accordance with the Data Processing Addendum. Google may still log prompts and responses for a limited period solely for service safety, security, and required legal or regulatory disclosures. This data-use provision does not itself activate paid API access or create an active Cloud Billing account. Separately, API Clients made available to users in the European Economic Area, Switzerland, or the United Kingdom must use Paid Services. Frisbee has no paid inference path, so this Free-Tier-only API Client must not be made available to users in those regions. Frisbee does not verify regional eligibility.";
  const approvalCopy = byId("approved-copy");
  approvalCopy.textContent = general + (hydrogenSelected ? hydrogen : "") +
    " I approve sending this task and source to the selected provider. Nothing is applied or published without separate approval.";

  let termsLink = byId("hydrogen-terms-link");
  if (!termsLink) {
    termsLink = document.createElement("p");
    termsLink.id = "hydrogen-terms-link";
    const anchor = document.createElement("a");
    anchor.href = "https://ai.google.dev/gemini-api/terms";
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    anchor.textContent = "Google Gemini API Additional Terms of Service";
    termsLink.append(anchor);
    approvalCopy.insertAdjacentElement("afterend", termsLink);
  }
  termsLink.hidden = !hydrogenSelected;
}
function verificationStatus(result) {
  const verification = result?.verification;
  if (verification?.status === "passed" && Number.isSafeInteger(verification.exit_code) && verification.exit_code === 0)
    return "passed";
  if (verification?.status === "failed" && Number.isSafeInteger(verification.exit_code) && verification.exit_code !== 0)
    return "failed";
  return "unavailable";
}
function verificationText(verification) {
  const status = verificationStatus({verification});
  if (status === "passed")
    return "Passed (exit code 0)";
  if (status === "failed")
    return "Failed (exit code " + verification.exit_code + ")";
  return "Unavailable (no valid result for the latest checkpoint snapshot)";
}
function showCheckpointVerification(verification) {
  byId("checkpoint-verification").textContent = verification
    ? "Latest recorded verification: " + verificationText(verification)
    : "Select a checkpoint to view its latest recorded verification.";
}
function fillCheckpoints(items, selected = "") {
  checkpoints = items;
  const select = byId("checkpoint");
  const previous = select.value;
  select.replaceChildren(new Option("New coding session", ""));
  for (const item of items) select.add(new Option(
    "Issue #" + item.issue + " — " + (item.last_model || "saved") + " — checks " +
    (item.verification_status || item.verification?.status || "unavailable") +
    " — base " + item.revision.slice(0, 8) + " — " + item.id.slice(0, 8), item.id));
  select.value = selected;
  if (select.value !== previous) invalidateAllCodingConsent();
  byId("delete-checkpoint").disabled = !select.value;
  byId("saved-patch").disabled = !select.value;
  const chosen = items.find(item => item.id === select.value);
  showCheckpointVerification(chosen?.verification);
}
async function refreshCheckpoints(selected = "") {
  const result = await api("/api/coding/checkpoints");
  fillCheckpoints(result.checkpoints || [], selected);
}
byId("checkpoint").addEventListener("change", () => {
  const record = checkpoints.find(c => c.id === byId("checkpoint").value);
  if (record) byId("issue").value = record.issue;
  byId("delete-checkpoint").disabled = !record;
  byId("saved-patch").disabled = !record;
  patch = ""; sourceCommit = ""; byId("review").hidden = true;
  invalidateAllCodingConsent();
  showCheckpointVerification(record?.verification);
});
byId("discover").addEventListener("click", async () => {
  activeToken = byId("token").value.trim();
  byId("discover").disabled = true;
  try {
    await refreshCheckpoints();
    const result = await api("/api/coding/catalog");
    invalidateStartConsent();
    catalogModels = [...(result.models || [])];
    for (const id of ["model-1", "model-2", "model-3"]) {
      const select = byId(id);
      select.replaceChildren(new Option(id === "model-1" ? "Default (best free model)" : "None", ""));
      catalogModels.forEach((m, i) => {
        const label = m.developer_only
          ? " — Free Tier price · dedicated developer route · explicit Google terms acknowledgement required"
          : " — Free Tier listed";
        select.add(new Option(
          m.provider + " / " + m.name + label + " (" + m.model + ")",
          String(i)
        ));
      });
    }
    byId("models").hidden = false;
    byId("approved").checked = false;
    updateApprovalDisclosure();
    byId("status").textContent = "Loaded " + (result.models || []).length + " Free Tier-listed models. " +
      ((result.unavailable || []).length ? "Discovery unavailable: " + result.unavailable.join(", ") + "." : "");
  } catch (error) { byId("status").textContent = error.message; }
  finally { byId("discover").disabled = false; }
});
byId("delete-checkpoint").addEventListener("click", async () => {
  const id = byId("checkpoint").value;
  if (!id || !confirm("Delete this saved coding checkpoint?")) return;
  try {
    await api("/api/coding/checkpoints/" + encodeURIComponent(id), "DELETE");
    await refreshCheckpoints();
  } catch (error) { byId("status").textContent = error.message; }
});
for (const id of ["model-1", "model-2", "model-3"]) byId(id).addEventListener("change", () => {
  invalidateStartConsent();
  updateApprovalDisclosure();
});
byId("use-github-source").addEventListener("change", () => invalidateStartConsent());
byId("include-workplace-memory").addEventListener("change", () => invalidateStartConsent({clearMemory: false}));
async function refreshGitHubStatus() {
  try {
    const result = await api("/api/coding/github/status");
    byId("github-status").textContent = result.configured ? "Connected · " + result.repository + " · " + result.default_branch + " · " + result.storage : (result.message || "Not connected");
  } catch (error) { byId("github-status").textContent = error.message; }
}
byId("github-connect").addEventListener("click", async () => {
  activeToken = byId("token").value.trim();
  const token = byId("github-token").value.trim();
  if (!token) { byId("github-status").textContent = "Enter a fine-grained GitHub token."; return; }
  try {
    const result = await api("/api/coding/github/connect", "POST", {token});
    invalidateAllCodingConsent();
    byId("github-token").value = "";
    byId("github-status").textContent = "Connected · " + result.repository + " · " + result.default_branch + " · " + result.storage;
  } catch (error) { byId("github-status").textContent = error.message; }
});
byId("github-disconnect").addEventListener("click", async () => {
  activeToken = byId("token").value.trim();
  try {
    await api("/api/coding/github/connect", "DELETE");
    invalidateAllCodingConsent();
    await refreshGitHubStatus();
  }
  catch (error) { byId("github-status").textContent = error.message; }
});
byId("token").addEventListener("change", () => {
  invalidateAllCodingConsent();
  activeToken = byId("token").value.trim();
  refreshGitHubStatus();
});
async function poll() {
  try {
    const run = await api("/api/coding/" + encodeURIComponent(runId));
    byId("activity").textContent = run.events.map(e =>
      e.kind.toUpperCase() + " " + JSON.stringify(e.data)).join("\n\n");
    byId("activity").scrollTop = byId("activity").scrollHeight;
    if (run.status === "running") {
      byId("status").textContent = "Working on issue #" + run.issue + "…";
      pollTimer = setTimeout(poll, 1500);
      return;
    }
    busy(false);
    const result = run.result || {};
    byId("approved").checked = false;
    byId("include-workplace-memory").checked = false;
    byId("status").textContent = result.message || ("Run ended: " + run.status + (result.reason ? " — " + result.reason : ""));
    if (result.checkpoint_id) {
      try { await refreshCheckpoints(result.checkpoint_id); } catch (_) { /* Saved checkpoint remains on disk. */ }
    }
    patch = result.patch || "";
    sourceCommit = result.source_commit || "";
    byId("review").hidden = !patch;
    if (patch) {
      const summary = (run.status === "review" ? "Standard checks returned exit code 0. Review before applying." :
        run.status === "partial_review" ? "Partial patch: standard checks passed, but the issue is not confirmed complete." :
        run.status === "quota_blocked" ? "Gemini Hydrogen Free Tier quota blocked this run. The current workspace is checkpointed; no retry or provider fallback occurred." :
        run.status === "temporarily_unavailable" ? "Gemini Hydrogen Free Tier is temporarily unavailable. The current workspace is checkpointed; no retry or provider fallback occurred." :
        run.status === "eligibility_blocked" ? "Gemini Hydrogen is unavailable to the configured API key or the request was rejected. No retry or provider fallback occurred; check the model listing and your AI Studio Free Tier project before resuming." :
        "Standard checks did not pass; this is an unverified proposed patch.") + "\n" + (result.summary || "");
      setRunSummary(summary);
      byId("commit").textContent = "Source commit: " + sourceCommit;
      byId("patch").textContent = patch;
    }
  } catch (error) {
    byId("status").textContent = "Polling interrupted: " + error.message + ". Retrying; the run may still be active.";
    pollTimer = setTimeout(poll, 4000);
  }
}
byId("start").addEventListener("click", async () => {
  const issue = Number(byId("issue").value);
  const approved = byId("approved").checked;
  const includeWorkplaceMemory = byId("include-workplace-memory").checked;
  // Capture and consume every one-run consent before any validation/early exit.
  byId("approved").checked = false;
    byId("include-workplace-memory").checked = false;
  try {
    if (!Number.isInteger(issue) || issue < 1 || issue > 1000000 || !approved) {
      pendingStartAuthorization = null;
      throw new Error("Enter an issue number and approve the workspace and data sharing.");
    }
    activeToken = byId("token").value.trim();
    clearTimeout(pollTimer);
    byId("review").hidden = true;
    byId("activity").textContent = "";
    busy(true);
    let models = selectedModels();
    if (!byId("model-1").value && models.length) {
      const primary = catalogModels.find(model => !model.developer_only);
      if (!primary) throw new Error("No general Free Tier model is currently listed. Select Gemini 4 Hydrogen explicitly to use its separate developer route.");
      models = [primary, ...models];
    }
    const hydrogenSelected = models.some(m => m.model === "gemini-4-hydrogen");
    if (hydrogenSelected && models.length !== 1) throw new Error("Gemini 4 Hydrogen Free Tier must run alone; remove all fallback models.");
    const keys = models.map(m => m.provider + "/" + m.model);
    if (new Set(keys).size !== keys.length) throw new Error("Choose distinct models.");
    const parameters = {
      issue, models: models.map(({provider, model}) => ({provider, model})),
      checkpoint_id: byId("checkpoint").value || null,
      use_github_source: byId("use-github-source").checked,
      include_workplace_memory: includeWorkplaceMemory,
    };
    pendingStartAuthorization = await prepareAuthorization(
      "/api/coding/start/authorize", parameters, pendingStartAuthorization,
      value => { pendingStartAuthorization = value; }
    );
    // A start attempt may replace the source/checkpoint context even when its
    // response is lost. Do not leave a previous publication eligible for PR.
    invalidatePublicationConsent();
    const run = await api("/api/coding/start", "POST", {
      ...parameters, authorization_id: pendingStartAuthorization.authorization_id
    });
    pendingStartAuthorization = null;
    runId = run.run_id;
    poll();
  } catch (error) {
    if (resetOnRejectedAuthorization(error)) pendingStartAuthorization = null;
    byId("status").textContent = error.message;
    busy(false);
  } finally {
    byId("approved").checked = false;
    byId("include-workplace-memory").checked = false;
  }
});
byId("stop").addEventListener("click", async () => {
  if (!runId) return;
  try {
    await api("/api/coding/" + encodeURIComponent(runId) + "/stop", "POST", {});
    byId("status").textContent = "Cancellation requested; waiting for current operation to stop.";
  } catch (error) { byId("status").textContent = error.message; }
});
byId("saved-patch").addEventListener("click", async () => {
  if (externalBusy) return;
  const identifier = byId("checkpoint").value;
  if (!identifier) return;
  activeToken = byId("token").value.trim();
  lockExternal(true);
  try {
    const result = await api("/api/coding/checkpoints/" + encodeURIComponent(identifier) + "/patch");
    patch = result.patch || "";
    sourceCommit = result.source_commit || "";
    byId("review").hidden = !patch;
    setRunSummary(verificationStatus(result) === "passed" ?
      "Standard checks passed. Review before applying." : "Saved proposed changes are not verified.");
    showCheckpointVerification(result.verification);
    byId("commit").textContent = "Source commit: " + sourceCommit;
    byId("patch").textContent = patch;
    showExternalReport(result.summary, result.checks);
    showIssueRoadmap(result.issue_progress, verificationStatus(result) === "passed");
    if (patch) {
      byId("download").click();
      byId("external-status").textContent = "Latest cumulative patch retrieved.";
    } else {
      byId("external-status").textContent = "This checkpoint contains no proposed changes. Select the session with development progress.";
    }
  } catch (error) {
    byId("external-status").textContent = error.message;
  } finally { lockExternal(false); }
});
byId("download").addEventListener("click", () => {
  if (!patch) return;
  const url = URL.createObjectURL(new Blob([patch], {type: "text/plain;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "issue-fix-" + sourceCommit.slice(0, 12) + ".patch";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

let externalBusy = false;
function lockExternal(value) {
  externalBusy = value;
  busy(value);
  byId("stop").disabled = true;
}
function externalIssue() {
  const issue = Number(byId("issue").value);
  if (!Number.isInteger(issue) || issue < 1 || issue > 1000000) throw new Error("Enter a valid issue number.");
  activeToken = byId("token").value.trim();
  return issue;
}
function showIssueRoadmap(roadmap, checksPassed) {
  const section = byId("external-roadmap");
  section.hidden = !roadmap;
  if (!roadmap) return;
  const current = (roadmap.items || []).find(item => item.id === roadmap.current_id);
  byId("external-current-task").textContent = "Current / next task: " + roadmap.current_task;
  const count = roadmap.reported_done || 0;
  const total = roadmap.total || 0;
  byId("external-coverage").textContent = count + " / " + total + " requirements reported complete (not independently verified)" +
    (checksPassed ? " · Standard checks passed" : "");
  const bar = byId("external-coverage-bar");
  bar.max = Math.max(1, total);
  bar.value = count;
  bar.hidden = !total;
  const list = byId("external-roadmap-items");
  list.replaceChildren();
  for (const item of roadmap.items || []) {
    const li = document.createElement("li");
    const label = item.status === "reported_done" ? "Reported complete" :
      item.status === "blocked" ? "Blocked" : item.status === "pending" ? "Pending" : "Not yet reported";
    li.textContent = (item === current ? "CURRENT — " : "") + label + " · " + item.text;
    if (item.evidence) {
      const evidence = document.createElement("p");
      evidence.textContent = item.evidence;
      li.appendChild(evidence);
    }
    list.appendChild(li);
  }
}
function showSavedRoadmap() {
  const saved = checkpoints.find(c => c.id === byId("checkpoint").value);
  showIssueRoadmap(saved?.issue_progress, verificationStatus({verification: saved?.verification}) === "passed");
}
function showExternalReport(summary, checks) {
  const details = byId("external-details");
  details.open = false;
  details.hidden = !summary && !checks;
  byId("external-summary").textContent = summary || "";
  byId("external-summary").hidden = !summary;
  byId("external-checks").hidden = !checks;
  byId("external-checks").textContent = checks ? JSON.stringify(checks, null, 2) : "";
}
function externalNextStatus(result) {
  if (verificationStatus(result) === "failed")
    return "Checks failed. Generate latest prompt to repair this session.";
  if (verificationStatus(result) === "unavailable" || result.status === "untested")
    return "Checks could not finish. Review test details before continuing.";
  if (verificationStatus(result) === "passed" && result.issue_progress?.total > 0 &&
      result.issue_progress.reported_done === result.issue_progress.total)
    return "All requirements reported complete. Review the patch and verify the feature before publication.";
  if (result.status === "no_changes")
    return "No edits this round. Generate latest prompt to continue with updated context.";
  if (result.status === "partial_review" && verificationStatus(result) === "passed")
    return "Checks passed. Generate latest prompt to continue.";
  return "Review the development report before continuing.";
}
function clearExternalPrompt() {
  byId("external-prompt").value = "";
  byId("external-copy").disabled = true;
  byId("external-version").textContent = "";
  byId("external-import-approved").checked = false;
}
byId("external-manual").addEventListener("change", () => {
  byId("external-files").readOnly = !byId("external-manual").checked;
});
byId("checkpoint").addEventListener("change", () => { clearExternalPrompt(); showSavedRoadmap(); });
byId("issue").addEventListener("change", () => {
  invalidateAllCodingConsent();
  clearExternalPrompt();
  showIssueRoadmap(null);
});
byId("external-sessions").addEventListener("click", async () => {
  if (externalBusy) return;
  activeToken = byId("token").value.trim();
  lockExternal(true);
  try {
    const selected = byId("checkpoint").value;
    await refreshCheckpoints(selected);
    if (!selected) {
      const latest = checkpoints.find(c => c.issue === Number(byId("issue").value));
      if (latest) {
        byId("checkpoint").value = latest.id;
        invalidateAllCodingConsent();
        showCheckpointVerification(latest.verification);
      }
    }
    clearExternalPrompt();
    showExternalReport("", null);
    showSavedRoadmap();
    byId("external-status").textContent = "Saved sessions loaded. Select your existing checkpoint.";
  } catch (error) {
    byId("external-status").textContent = error.message;
  } finally { lockExternal(false); }
});
byId("external-export").addEventListener("click", async () => {
  if (externalBusy) return;
  try {
    const issue = externalIssue();
    if (!byId("external-export-approved").checked) throw new Error("Approve preparing the selected source first.");
    lockExternal(true);
    const paths = byId("external-files").value.split(/\n/).map(x => x.trim()).filter(Boolean);
    const result = await api("/api/coding/external/export", "POST", {
      issue, checkpoint_id: byId("checkpoint").value || null,
      paths: byId("external-manual").checked ? paths : null,
      focus: byId("external-focus").value.trim(), profile: byId("external-profile").value, work_scope: byId("external-scope").value, approved: true
    });
    await refreshCheckpoints(result.session_id);
    byId("external-files").value = result.paths.join("\n");
    byId("external-budget").textContent = "Prompt: " + Math.ceil(result.prompt_bytes / 1000) + " / " + Math.ceil(result.prompt_budget / 1000) + " KB\n" +
      "Files shown as exact excerpts: " + ((result.partial_paths || []).join(", ") || "none");
    const omitted = result.omitted_paths || [];
    byId("external-omitted").hidden = !omitted.length;
    byId("external-omitted").textContent = omitted.length ?
      "Related files not included in this package (scope or size limit):\n" + omitted.join("\n") +
      "\nThe next automatic package can prioritize omitted files if the developer requests them." : "";
    byId("external-available").textContent = result.available_paths.join("\n");
    byId("external-prompt").value = result.prompt;
    byId("external-version").textContent = "Base: " + result.base_commit + "\nWorkspace: " + result.workspace_version +
      "\nPrompt: " + result.package_id + "\nChanged files: " + (result.changed_paths.join(", ") || "none");
    byId("external-copy").disabled = false;
    byId("external-response").value = "";
    byId("external-import-approved").checked = false;
    byId("external-export-approved").checked = false;
    showExternalReport("", result.checks);
    showIssueRoadmap(result.issue_progress, verificationStatus(result) === "passed");
    showCheckpointVerification(result.verification);
    byId("external-status").textContent = "Latest prompt generated for issue #" + issue + ". Review, copy, and paste into any web developer.";
  } catch (error) {
    byId("external-status").textContent = error.message;
  } finally { lockExternal(false); }
});
byId("external-copy").addEventListener("click", async () => {
  const field = byId("external-prompt");
  try {
    await navigator.clipboard.writeText(field.value);
    byId("external-status").textContent = "Prompt copied. Paste into your chosen provider.";
  } catch (_) {
    field.focus();
    field.select();
    byId("external-status").textContent = "Copy the selected prompt manually.";
  }
});
byId("external-import").addEventListener("click", async () => {
  if (externalBusy) return;
  try {
    const issue = externalIssue();
    const checkpoint = byId("checkpoint").value;
    if (!checkpoint || !byId("external-import-approved").checked) throw new Error("Select the saved session and approve isolated testing.");
    const response = byId("external-response").value.trim();
    const provider = byId("external-provider").value.trim();
    if (!response || !provider) throw new Error("Enter the provider label and paste its complete JSON response.");
    lockExternal(true);
    byId("external-status").textContent = "Validating response and running isolated checks…";
    const result = await api("/api/coding/external/import", "POST", {
      issue, checkpoint_id: checkpoint, response, provider, approved: true
    });
    invalidateAllCodingConsent();
    await refreshCheckpoints(result.checkpoint_id);
    const priorPaths = byId("external-files").value.split(/\n/).map(x => x.trim()).filter(Boolean);
    if (byId("external-manual").checked) {
      byId("external-files").value = [...new Set([...priorPaths, ...result.changed_paths])].join("\n");
    } else {
      byId("external-files").value = "";
    }
    byId("external-focus").value = "";
    byId("external-omitted").hidden = true;
    byId("external-budget").textContent = "";
    clearExternalPrompt();
    byId("external-response").value = "";
    byId("external-version").textContent = "Base: " + result.source_commit + "\nLatest workspace: " + result.workspace_version +
      "\nChanged files: " + (result.changed_paths.join(", ") || "none");
    byId("external-status").textContent = externalNextStatus(result);
    showIssueRoadmap(result.issue_progress, verificationStatus(result) === "passed");
    showExternalReport([result.message, result.summary].filter(Boolean).join("\n\n"), result.checks);
    showCheckpointVerification(result.verification);
    patch = result.patch || "";
    sourceCommit = result.source_commit || "";
    byId("review").hidden = !patch;
    setRunSummary(verificationStatus(result) === "passed" ?
      "Standard checks passed. Issue coverage still requires review." : "Saved proposed changes are not verified.");
    byId("commit").textContent = "Source commit: " + sourceCommit;
    byId("patch").textContent = patch;
  } catch (error) {
    byId("external-status").textContent = error.message + " Reload saved sessions if the request was interrupted.";
  } finally {
    byId("external-import-approved").checked = false;
    lockExternal(false);
  }
});

refreshGitHubStatus();

byId("publish-github").addEventListener("click", async () => {
  const checkpoint = byId("checkpoint").value;
  const issue = Number(byId("issue").value);
  const approved = byId("publish-approved").checked;
  try {
    if (!checkpoint || !approved) {
      pendingPublishAuthorization = null;
      throw new Error("Select a saved checkpoint and explicitly approve branch publication.");
    }
    // Freeze the complete approval context until authorization and publication
    // finish; otherwise a change event could invalidate the ID during an await.
    busy(true);
    byId("stop").disabled = true;
    activeToken = byId("token").value.trim();
    const parameters = {issue, checkpoint_id: checkpoint};
    pendingPublishAuthorization = await prepareAuthorization(
      "/api/coding/github/publish/authorize", parameters, pendingPublishAuthorization,
      value => { pendingPublishAuthorization = value; }
    );
    const result = await api("/api/coding/github/publish", "POST", {
      ...parameters, authorization_id: pendingPublishAuthorization.authorization_id
    });
    pendingPublishAuthorization = null;
    const nextPublicationIdentity = publicationIdentity(result);
    if (publishedCheckpoint !== checkpoint || publishedPublicationIdentity !== nextPublicationIdentity)
      invalidatePullRequestConsent();
    publishedCheckpoint = checkpoint;
    publishedPublicationIdentity = nextPublicationIdentity;
    showCheckpointVerification(result.verification);
    byId("github-publish-status").textContent = "Published " + result.branch + " · " + result.commit_sha.slice(0, 12) +
      " · " + result.changed_paths.length + " files · checks " + verificationText(result.verification) +
      ". Review the branch before opening a PR.";
  } catch (error) {
    if (resetOnRejectedAuthorization(error)) pendingPublishAuthorization = null;
    byId("github-publish-status").textContent = error.message;
  } finally {
    byId("publish-approved").checked = false;
    busy(false);
  }
});
byId("open-github-pr").addEventListener("click", async () => {
  const checkpoint = byId("checkpoint").value;
  const issue = Number(byId("issue").value);
  const summary = byId("result").textContent;
  const approved = byId("pr-approved").checked;
  try {
    if (!checkpoint || checkpoint !== publishedCheckpoint || !publishedPublicationIdentity || !approved) {
      pendingPrAuthorization = null;
      throw new Error("Publish this checkpoint first, then separately approve opening its draft PR.");
    }
    // Freeze issue/checkpoint/summary and repository identity while the
    // separately approved draft-PR operation is in flight.
    busy(true);
    byId("stop").disabled = true;
    activeToken = byId("token").value.trim();
    const parameters = {issue, checkpoint_id: checkpoint, summary};
    pendingPrAuthorization = await prepareAuthorization(
      "/api/coding/github/pull-request/authorize", parameters, pendingPrAuthorization,
      value => { pendingPrAuthorization = value; }
    );
    const result = await api("/api/coding/github/pull-request", "POST", {
      ...parameters, authorization_id: pendingPrAuthorization.authorization_id
    });
    pendingPrAuthorization = null;
    if (!result || result.state !== "open" || result.draft !== true
        || !Number.isInteger(result.number) || typeof result.url !== "string" || !result.url) {
      throw new Error("GitHub did not confirm an open draft pull request. Review GitHub manually before retrying.");
    }
    byId("github-publish-status").textContent = "Draft PR #" + result.number + " opened: " + result.url;
  } catch (error) {
    if (resetOnRejectedAuthorization(error)) pendingPrAuthorization = null;
    byId("github-publish-status").textContent = error.message;
  } finally {
    byId("pr-approved").checked = false;
    busy(false);
  }
});
