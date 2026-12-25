const form = document.getElementById("chat-form");
const input = document.getElementById("message-input");
const messages = document.getElementById("messages");
const welcome = document.getElementById("welcome");
const history = document.getElementById("history");
const modelButton = document.querySelector(".model-button");
const imageInput = document.getElementById("image-input");
const imagePreview = document.getElementById("image-preview");
const attachImageButton = document.getElementById("attach-image-button");

let pendingDocument = null;
function setChatDocument(path) {
  pendingDocument = path;
  const attachment = document.getElementById("chat-document");
  attachment.hidden = !path;
  attachment.querySelector("span").textContent = path || "";
}
document.getElementById("remove-chat-document").onclick = () => setChatDocument(null);

let pendingImages = [];
const MAX_IMAGES = 4;
const MAX_IMAGE_SIZE = 6 * 1024 * 1024;

function renderImagePreview() {
  imagePreview.querySelectorAll("img").forEach(image => {
    if (image.src.startsWith("blob:")) URL.revokeObjectURL(image.src);
  });
  imagePreview.innerHTML = "";
  imagePreview.hidden = pendingImages.length === 0;

  pendingImages.forEach((file, index) => {
    const item = document.createElement("div");
    item.className = "image-preview-item";

    const image = document.createElement("img");
    image.src = URL.createObjectURL(file);
    image.alt = file.name;

    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "×";
    remove.title = "Remove image";
    remove.addEventListener("click", () => {
      pendingImages.splice(index, 1);
      renderImagePreview();
    });

    item.append(image, remove);
    imagePreview.appendChild(item);
  });
}

attachImageButton.addEventListener("click", () => imageInput.click());

imageInput.addEventListener("change", () => {
  const accepted = Array.from(imageInput.files || []);
  const remaining = MAX_IMAGES - pendingImages.length;

  if (accepted.length > remaining) {
    alert(`You can attach up to ${MAX_IMAGES} images per message.`);
  }

  for (const file of accepted.slice(0, remaining)) {
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
      alert(`${file.name}: only PNG, JPEG, and WEBP images are supported.`);
      continue;
    }
    if (file.size > MAX_IMAGE_SIZE) {
      alert(`${file.name}: each image must be 6 MB or smaller.`);
      continue;
    }
    pendingImages.push(file);
  }

  imageInput.value = "";
  renderImagePreview();
});

function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
    reader.readAsDataURL(file);
  });
}


function groupTools(tools) {
  const groups = new Map();
  for (const tool of tools) {
    const app = tool.app_name || "Other connected capabilities";
    if (!groups.has(app)) groups.set(app, []);
    groups.get(app).push(tool);
  }
  return [...groups].sort(([a], [b]) => a.localeCompare(b));
}

let currentConversationId = null;
let busy = false;
let selectedModel = "";
let automaticModel = true;
const freeCatalogs = new Map();
let catalogRequest = 0;
let selectedProvider = "gemini";
let providerConfigs = {};
let workflowCapabilities = [];
let editingWorkflow = null;
let activeWorkflowRun = null;
let queuedWorkflowRunId = null;

const providerSelector = document.createElement("select");
providerSelector.id = "provider-selector";
providerSelector.setAttribute("aria-label", "Chat provider");
providerSelector.innerHTML = `
  <option value="gemini">Google Gemini</option>
  <option value="groq">Groq</option>
  <option value="openrouter">OpenRouter</option>
  <option value="__manage__">Provider Manager…</option>
`;
form.parentElement.insertBefore(providerSelector, form);

const modelSelector = document.createElement("select");
modelSelector.id = "model-selector";
modelSelector.setAttribute("aria-label", "Chat model");
const discoverOption = "__check_free_models__";
const modelDialog = document.getElementById("model-discovery");

function openModelDiscovery() {
  if (!selectedProvider || !providerConfigs[selectedProvider]?.enabled) {
    openProviderManagement();
    return;
  }
  const selectedConfig = providerConfigs[selectedProvider];
  const customConnection = Boolean(selectedConfig?.custom_api);
  const availableCatalog = selectedConfig?.catalog_type === "available";
  const modelCatalog = customConnection || availableCatalog;
  document.getElementById("discovery-heading").textContent =
    (selectedConfig?.name || selectedProvider) +
    (modelCatalog ? " models" : " free models");
  document.getElementById("check-models").hidden = customConnection;
  document.getElementById("check-models").textContent =
    customConnection ? "Refresh configured models"
      : availableCatalog ? "Refresh available models" : "Check for free models";
  for (const link of modelDialog.querySelectorAll("[data-provider]")) {
    link.closest("li").hidden = link.dataset.provider !== selectedProvider;
  }
  const keyForm = document.getElementById("external-key-form");
  keyForm.hidden = !providerConfigs[selectedProvider];
  keyForm.reset();
  document.getElementById("persist-key-option").hidden =
    !providerConfigs[selectedProvider]?.keychain_supported;
  document.getElementById("external-key-status").textContent =
    credentialLabel(providerConfigs[selectedProvider]);
  document.getElementById("remove-provider-key").hidden =
    !providerConfigs[selectedProvider]?.can_remove_key;
  modelDialog.showModal();
  checkCatalog(true);
}
document.getElementById("external-key-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const field = document.getElementById("external-key");
  const status = document.getElementById("external-key-status");
  const provider = selectedProvider;
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const response = await fetch("/api/provider-connection/" + encodeURIComponent(provider), {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        key: field.value.trim(),
        allow_unverified: document.getElementById("allow-unverified-key").checked,
        persist_key: document.getElementById("persist-provider-key").checked
      })
    });
    if (!response.ok) throw new Error((await response.json()).detail);
    const connection = await response.json();
    Object.assign(providerConfigs[provider], connection);
    if (selectedProvider !== provider) return;
    status.textContent = credentialLabel(connection);
    document.getElementById("remove-provider-key").hidden =
      !connection.can_remove_key;
    await checkCatalog(true);
  } catch (error) {
    status.textContent = error.message;
  } finally {
    field.value = "";
    button.disabled = false;
  }
});
function credentialLabel(config) {
  if (config?.credential_state === "storage_unavailable") {
    return "Keychain unavailable. Unlock it and retry.";
  }
  if (!config?.configured) return "No API key configured.";
  const source = config.credential_source === "session"
    ? "Server session"
    : config.credential_source === "keychain"
      ? "macOS Keychain"
      : "Environment configuration";
  return source + (config.credential_state === "verified"
    ? " · Authentication previously verified"
    : " · Key configured, authentication unverified");
}

document.getElementById("remove-provider-key").addEventListener("click", async event => {
  const button = event.currentTarget;
  const provider = selectedProvider;
  const status = document.getElementById("external-key-status");

  button.disabled = true;
  try {
    const response = await fetch(
      "/api/provider-connection/" + encodeURIComponent(provider),
      {method: "DELETE"}
    );

    const connection = await response.json();
    if (!response.ok) throw new Error(connection.detail);

    Object.assign(providerConfigs[provider], connection);

    if (selectedProvider !== provider) return;

    status.textContent = credentialLabel(connection);
    button.hidden = !connection.can_remove_key;
    await checkCatalog(true);
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

modelDialog.addEventListener("close", () => document.getElementById("external-key-form").reset());
modelButton.addEventListener("click", openModelDiscovery);

function getSelectedModelInfo() {
  const provider = providerConfigs[selectedProvider];
  return (provider?.models || []).find(model => model.id === selectedModel) ||
    freeCatalogs.get(selectedProvider)?.models.find(model => model.id === selectedModel);
}

const checkModels = document.getElementById("check-models");
const catalogStatus = document.getElementById("catalog-status");
const catalogResults = document.getElementById("catalog-results");
const priority = document.getElementById("model-priority");
let discoveredModels = [];
let newModelIds = new Set();


function renderDiscoveredModels() {
  catalogResults.replaceChildren();
  const score = model => {
    if (priority.value === "context") return model.context_length;
    if (priority.value === "created") return model.created;
    return Number(model.capabilities[priority.value]);
  };
  const sorted = priority.value === "practical" ? discoveredModels : [...discoveredModels].sort((a, b) =>
    score(b) - score(a) || b.created - a.created || a.id.localeCompare(b.id)
  );
  const current = getSelectedModelInfo();
  if (sorted.length) {
    const comparison = document.createElement("p");
    comparison.textContent = `Current: ${current?.name || selectedModel || "No model selected"}`;
    if (current?.context_length) comparison.textContent += ` · ${current.context_length.toLocaleString()} context`;
    catalogResults.append(comparison);
  }
  for (const model of sorted) {
    const row = document.createElement("article");
    const title = document.createElement("strong");
    title.textContent = model.name + (model.id === discoveredModels[0]?.id ? " · Top practical pick" : "") + (newModelIds.has(model.id) ? " · New since last check" : "");
    const info = document.createElement("small");
    const facts = [];
    if (current && selectedModel !== model.id) {
      if (current.context_length && model.context_length > current.context_length) facts.push("Longer context than current");
      if (current.capabilities?.tools === false && model.capabilities.tools) facts.push("Adds tool calling");
      if (current.capabilities?.image === false && model.capabilities.image) facts.push("Adds image input");
    }
    if (model.context_length) facts.push(`${model.context_length.toLocaleString()} context`);
    if (model.capabilities.tools) facts.push("Tool calling");
    if (model.capabilities.image) facts.push("Image input");
    if (model.created) facts.push(`Listed ${new Date(model.created * 1000).toLocaleDateString()}`);
    info.textContent = facts.join(" · ");
    const button = document.createElement("button");
    button.className = "refresh-usage";
    button.type = "button";
    const active = model.id === selectedModel;
    const configured = freeCatalogs.get(selectedProvider)?.configured;
    button.textContent = configured ? (active ? "Selected" : "Use in chat") : "Connect " + providerConfigs[selectedProvider]?.name;
    button.disabled = active && configured;
    button.onclick = () => {
      if (!configured) {
        const guide = document.getElementById("key-guide");
        guide.open = true;
        guide.scrollIntoView({block: "center"});
        guide.querySelector(`[data-provider="${selectedProvider}"]`)?.focus({preventScroll: true});
        return;
      }
      automaticModel = false;
      selectedModel = model.id;
      populateModelSelector();
      providerStatus.textContent = "● API key configured";
      providerStatus.className = "provider-ready";
      renderDiscoveredModels();
      modelDialog.close();
      document.querySelector('#mobile-navigation [data-page="chat"]').click();
    };
    row.append(title, info, button);
    catalogResults.append(row);
  }
}

async function checkCatalog(showResults) {
  const provider = selectedProvider;
  const name = providerConfigs[provider]?.name || provider;
  const request = ++catalogRequest;
  checkModels.disabled = true;
  discoveredModels = [];
  catalogResults.replaceChildren();
  catalogStatus.textContent = "Checking " + name + "…";
  try {
    const response = await fetch("/api/free-models?provider=" + encodeURIComponent(provider), {cache: "no-store"});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : "Could not verify " + name + "’s model catalog. Try again."
      );
    }
    if (request !== catalogRequest || provider !== selectedProvider) return;
    freeCatalogs.set(provider, data);
    discoveredModels = data.models;
    newModelIds = new Set();
    try {
      const key = "last-" + provider + "-free-models";
      const previous = JSON.parse(localStorage.getItem(key));
      const ids = discoveredModels.map(model => model.id);
      if (Array.isArray(previous)) newModelIds = new Set(ids.filter(id => !previous.includes(id)));
      if (showResults) localStorage.setItem(key, JSON.stringify(ids));
    } catch { /* Browser storage is optional. */ }
    populateModelSelector();
    providerStatus.textContent = data.configured ? (selectedModel ? "● API key configured" : "No default model available") : "API key missing";
    catalogStatus.textContent = data.catalog_type === "configured"
      ? (discoveredModels.length
          ? name + " · " + discoveredModels.length + " manually configured models. Pricing and availability are controlled by the API service."
          : "No models have been configured for " + name + ".")
      : data.catalog_type === "available"
        ? (discoveredModels.length
            ? name + " · " + discoveredModels.length + " models available through API Inference. Model costs, quotas, and access vary by model and account."
            : "No API-Inference models are currently available for " + name + ".")
        : (discoveredModels.length
            ? name + " · " + discoveredModels.length + " free-tier chat models. Account tier and rate limits apply."
            : "No qualifying chat models found for " + name + ".");
    renderDiscoveredModels();
  } catch (error) {
    if (request !== catalogRequest || provider !== selectedProvider) return;
    catalogStatus.textContent = error.message;
    if (!freeCatalogs.has(provider) && automaticModel) providerStatus.textContent = error.message;
  } finally {
    if (request === catalogRequest) checkModels.disabled = false;
  }
}
checkModels.addEventListener("click", () => checkCatalog(true));
priority.addEventListener("change", renderDiscoveredModels);

function populateModelSelector() {
  const provider = providerConfigs[selectedProvider];
  const catalog = freeCatalogs.get(selectedProvider);
  const models = catalog?.models || [];
  const catalogType = catalog?.catalog_type || provider?.catalog_type || "free";
  const hasProviderCatalog = catalogType === "configured" || catalogType === "available";
  const preferred = models.find(model => model.id === provider?.default_model);
  const recommended = hasProviderCatalog ? (preferred || models[0]) : preferred;
  const choices = new Map();
  for (const model of [...(hasProviderCatalog ? models : []), ...(provider?.models || [])]) {
    if (!choices.has(model.id)) choices.set(model.id, model);
  }
  if (!automaticModel && !choices.has(selectedModel)) automaticModel = true;
  if (automaticModel) selectedModel = provider?.default_model || recommended?.id || "";
  const defaultName = provider?.display_model || recommended?.name || "Best available";
  modelSelector.replaceChildren(new Option("Default · " + defaultName, "__default__"));
  for (const model of choices.values()) {
    const tier = provider?.custom_api ? " · configured"
      : catalogType === "available" ? " · API Inference"
      : models.some(item => item.id === model.id) ? " · free tier" : " · check pricing";
    modelSelector.add(new Option((model.name || model.id) + tier, model.id));
  }
  modelSelector.add(new Option(
    provider?.custom_api ? "Manage configured models…"
      : catalogType === "available" ? "Browse available models…" : "Check free models…",
    discoverOption
  ));
  modelSelector.value = automaticModel ? "__default__" : selectedModel;
  updateModelDisplay();
}

form.parentElement.insertBefore(modelSelector, form);

const providerStatus = document.createElement("span");
providerStatus.id = "composer-provider-status";
providerStatus.textContent = "Checking providers...";
form.parentElement.insertBefore(providerStatus, form);

function updateModelDisplay() {
  const provider = providerConfigs[selectedProvider];
  const providerName = provider
    ? providerDisplayName(provider)
    : "No provider selected";
  const model = getSelectedModelInfo()?.name || (selectedModel === provider?.default_model ? provider?.display_model : selectedModel) || "No model selected";

  modelButton.textContent = `${providerName} · ${model}`;
  modelButton.title = `Active provider: ${providerName}\nModel: ${model}`;
}

function providerDisplayName(provider) {
  return provider.configuration?.label || provider.name;
}

function rebuildProviderPicker(providers) {
  const visible = providers.filter(p =>
    p.enabled && (
      p.configuration?.mode === "enabled" ||
      !p.setup_url || p.configured
    )
  ).sort((a, b) => (a.id === "gemini" ? -1 : b.id === "gemini" ? 1 : 0));

  const previous = selectedProvider;

  providerSelector.replaceChildren();

  for (const provider of visible) {
    providerSelector.add(new Option(
      providerDisplayName(provider), provider.id
    ));
  }

  providerSelector.add(new Option("Provider Manager…", "__manage__"));

  selectedProvider = visible.some(p => p.id === previous)
    ? previous
    : (visible.find(p => p.id === "gemini")?.id ||
       visible.find(p => p.configured)?.id || visible[0]?.id || "");

  if (selectedProvider !== previous) {
    automaticModel = true;
    selectedModel = "";
  }

  providerSelector.value = selectedProvider;
}

async function configurationRequest(method = "GET", payload) {
  const options = {method, cache: "no-store"};

  if (payload !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(payload);
  }

  const response = await fetch("/api/provider-configuration", options);
  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.detail || "Configuration request failed.");
  }

  return data;
}

async function appConfigurationRequest(
  path = "", method = "GET", payload, baseRevision
) {
  const options = {method, cache: "no-store"};

  if (payload !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    if (baseRevision) options.headers["If-Match"] = baseRevision;
    options.body = JSON.stringify(payload);
  }

  const response = await fetch(`/api/configuration${path}`, options);
  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.detail || "Configuration request failed.");
  }

  return data;
}

const managementDialog = document.getElementById("provider-management");
const managementList = document.getElementById("provider-management-list");
const managementStatus = document.getElementById("provider-management-status");

const customAPIList = document.getElementById("custom-api-list");
const customAPIForm = document.getElementById("custom-api-form");
const customAPIStatus = document.getElementById("custom-api-status");
const customAPIId = document.getElementById("custom-api-id");

async function customAPIRequest(path = "", method = "GET", payload) {
  const options = {method, cache: "no-store", mode: "same-origin"};
  if (payload !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(payload);
  }
  const response = await fetch("/api/custom-api-connections" + path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "Custom API request failed.");
  return data;
}

function customAPIFormReset() {
  customAPIForm.reset();
  customAPIId.value = "";
  document.getElementById("custom-api-key").required = true;
  document.getElementById("custom-api-key-label").hidden = false;
  document.getElementById("custom-api-unverified-label").hidden = false;
  document.getElementById("custom-api-form-heading").textContent = "Add a custom API";
  document.getElementById("save-custom-api").textContent = "Add connection";
  document.getElementById("cancel-custom-api-edit").hidden = true;
  customAPIStatus.textContent = "";
}

function editCustomAPIConnection(connection) {
  customAPIId.value = connection.id;
  document.getElementById("custom-api-name").value = connection.name;
  document.getElementById("custom-api-base-url").value = connection.base_url;
  document.getElementById("custom-api-model-ids").value = connection.model_ids.join("\n");
  document.getElementById("custom-api-default-model").value = connection.default_model;
  document.getElementById("custom-api-tools").checked = connection.supports_tools;
  document.getElementById("custom-api-image").checked = connection.supports_image;
  document.getElementById("custom-api-enabled").checked = connection.enabled;
  document.getElementById("custom-api-key").value = "";
  document.getElementById("custom-api-key").required = false;
  document.getElementById("custom-api-key-label").hidden = true;
  document.getElementById("custom-api-unverified-label").hidden = true;
  document.getElementById("custom-api-form-heading").textContent = "Edit " + connection.name;
  document.getElementById("save-custom-api").textContent = "Save changes";
  document.getElementById("cancel-custom-api-edit").hidden = false;
  customAPIStatus.textContent =
    "Changing the base URL removes the previous credential. Reconnect the API after saving.";
  customAPIForm.scrollIntoView({block: "nearest"});
}

function renderCustomAPIConnections(connections) {
  customAPIList.replaceChildren();
  if (!connections.length) {
    const empty = document.createElement("p");
    empty.textContent = "No custom API connections yet.";
    customAPIList.append(empty);
    return;
  }

  for (const connection of connections) {
    const row = document.createElement("article");
    row.className = "custom-api-connection";
    const heading = document.createElement("strong");
    heading.textContent = connection.name;
    const endpoint = document.createElement("p");
    endpoint.textContent = connection.base_url;
    const details = document.createElement("small");
    details.textContent =
      connection.model_ids.length + " model(s) · " +
      (connection.enabled ? "Enabled" : "Disabled") + " · " +
      credentialLabel(connection);
    row.append(heading, endpoint, details);

    const actions = document.createElement("div");
    actions.className = "provider-manager-actions";
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "refresh-usage";
    edit.textContent = "Edit";
    edit.onclick = () => editCustomAPIConnection(connection);

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "refresh-usage";
    toggle.textContent = connection.enabled ? "Disable" : "Enable";
    toggle.onclick = async () => {
      toggle.disabled = true;
      try {
        const body = {
          name: connection.name,
          base_url: connection.base_url,
          model_ids: connection.model_ids,
          default_model: connection.default_model,
          supports_tools: connection.supports_tools,
          supports_image: connection.supports_image,
          enabled: !connection.enabled
        };
        await customAPIRequest("/" + encodeURIComponent(connection.id), "PUT", body);
        invalidateCustomAPIModelCache(connection.id);
        await refreshProviderStatus();
        await loadCustomAPIConnections();
        customAPIStatus.textContent = connection.enabled
          ? "Connection disabled." : "Connection enabled.";
      } catch (error) {
        customAPIStatus.textContent = error.message;
      } finally {
        toggle.disabled = false;
      }
    };

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "refresh-usage";
    remove.textContent = "Remove";
    remove.onclick = async () => {
      if (!confirm("Remove " + connection.name + " and its stored API credential?")) return;
      remove.disabled = true;
      try {
        await customAPIRequest("/" + encodeURIComponent(connection.id), "DELETE");
        invalidateCustomAPIModelCache(connection.id);
        await refreshProviderStatus();
        await loadCustomAPIConnections();
        customAPIFormReset();
        customAPIStatus.textContent = "Connection and stored credential removed.";
      } catch (error) {
        customAPIStatus.textContent = error.message;
      } finally {
        remove.disabled = false;
      }
    };
    actions.append(edit, toggle, remove);
    row.append(actions);
    customAPIList.append(row);
  }
}

function invalidateCustomAPIModelCache(connectionId) {
  freeCatalogs.delete(connectionId);
  catalogRequest++;
  if (selectedProvider === connectionId) {
    selectedModel = "";
    automaticModel = true;
  }
}

async function loadCustomAPIConnections() {
  try {
    const data = await customAPIRequest();
    renderCustomAPIConnections(data.connections || []);
  } catch (error) {
    customAPIList.textContent = error.message;
  }
}

customAPIForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = document.getElementById("save-custom-api");
  button.disabled = true;
  customAPIStatus.textContent = "Saving custom API connection…";
  const modelIDs = parseCustomAPIModelIDs(
    document.getElementById("custom-api-model-ids").value
  );
  const payload = {
    name: document.getElementById("custom-api-name").value.trim(),
    base_url: document.getElementById("custom-api-base-url").value.trim(),
    model_ids: modelIDs,
    default_model: document.getElementById("custom-api-default-model").value.trim(),
    supports_tools: document.getElementById("custom-api-tools").checked,
    supports_image: document.getElementById("custom-api-image").checked,
    enabled: document.getElementById("custom-api-enabled").checked
  };
  try {
    const editing = Boolean(customAPIId.value);
    let connection;
    if (editing) {
      connection = await customAPIRequest(
        "/" + encodeURIComponent(customAPIId.value), "PUT", payload
      );
    } else {
      payload.key = document.getElementById("custom-api-key").value.trim();
      payload.allow_unverified = document.getElementById("custom-api-unverified").checked;
      connection = await customAPIRequest("", "POST", payload);
    }
    if (editing) invalidateCustomAPIModelCache(connection.id);
    else catalogRequest++;
    await refreshProviderStatus();
    await loadCustomAPIConnections();
    customAPIFormReset();
    customAPIStatus.textContent = editing
      ? "Custom API connection updated."
      : "Custom API connection added.";
    if (!editing && connection.id && connection.configured) {
      selectedProvider = providerSelector.value = connection.id;
      automaticModel = true;
      selectedModel = "";
      populateModelSelector();
      managementDialog.close();
      openModelDiscovery();
    }
  } catch (error) {
    customAPIStatus.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

document.getElementById("cancel-custom-api-edit").addEventListener(
  "click", customAPIFormReset
);

let providerSettingsDirty = false;
let providerDiscoveryLoaded = false;

function showProviderManagerTab(tab) {
  const discover = tab === "discover";

  document.getElementById("my-providers-panel").hidden = discover;
  document.getElementById("discover-providers-panel").hidden = !discover;

  document.getElementById("my-providers-tab")
    .setAttribute("aria-pressed", String(!discover));

  document.getElementById("discover-providers-tab")
    .setAttribute("aria-pressed", String(discover));

  if (discover && !providerDiscoveryLoaded) {
    providerDiscoveryLoaded = true;
    findProviders();
  }
}

document.getElementById("my-providers-tab").onclick =
  () => showProviderManagerTab("my");

document.getElementById("discover-providers-tab").onclick =
  () => showProviderManagerTab("discover");

document.getElementById("add-provider-shortcut").onclick =
  () => showProviderManagerTab("discover");

managementList.addEventListener("input", () => {
  providerSettingsDirty = true;
});

async function openProviderSetup(id) {
  if (providerSettingsDirty && !confirm(
    "Discard unsaved provider settings and continue?"
  )) return;

  const provider = providerConfigs[id];

  if (!provider) {
    alert("Provider configuration is unavailable.");
    return;
  }

  try {
    if (!provider.enabled ||
        ![...providerSelector.options].some(o => o.value === id)) {

      const configuration = await configurationRequest();

      configuration.providers[id] = {
        mode: "enabled",
        label: configuration.providers[id]?.label || ""
      };

      await applyProviderConfiguration(configuration);
    }

    selectedProvider = providerSelector.value = id;
    automaticModel = true;
    selectedModel = "";

    populateModelSelector();

    providerSettingsDirty = false;
    managementDialog.close();

    openModelDiscovery();

    if (!providerConfigs[id]?.configured) {
      document.getElementById("key-guide").open = true;
    }

  } catch (error) {
    managementStatus.textContent = error.message;
    alert(error.message);
  }
}

async function openProviderManagement() {
  managementList.replaceChildren();
  providerSettingsDirty = false;
  providerDiscoveryLoaded = false;
  showProviderManagerTab("my");
  managementStatus.textContent = "";
  managementDialog.showModal();

  try {
    const configuration = await configurationRequest();

    for (const provider of Object.values(providerConfigs)) {
      if (provider.custom_api) continue;
      const pref = configuration.providers[provider.id] || {
        mode: "auto", label: ""
      };

      if (!provider.configured &&
          provider.setup_url &&
          !provider.show_in_provider_manager &&
          pref.mode === "auto" &&
          !pref.label) continue;

      const row = document.createElement("article");
      row.dataset.provider = provider.id;

      const title = document.createElement("strong");
      title.textContent = provider.name;

      const mode = document.createElement("select");
      mode.setAttribute("aria-label", provider.name + " availability");

      for (const [value, label] of [
        ["auto", "Automatic"],
        ["enabled", "Enabled"],
        ["disabled", "Disabled"],
        ["removed", "Removed"]
      ]) {
        mode.add(new Option(label, value));
      }

      mode.value = pref.mode;

      const label = document.createElement("input");
      label.placeholder = "Optional display name";
      label.maxLength = 80;
      label.value = pref.label;

      const status = document.createElement("small");
      status.textContent = credentialLabel(provider);

      const setup = document.createElement("button");
      setup.type = "button";
      setup.className = "refresh-usage";
      setup.textContent = provider.enabled
        ? "Configure models & API key"
        : "Enable & configure";

      setup.onclick = () => openProviderSetup(provider.id);

      row.append(title, mode, label, status, setup);
      managementList.append(row);
    }
    await loadCustomAPIConnections();
  } catch (error) {
    managementStatus.textContent = error.message;
  }
}

async function applyProviderConfiguration(payload) {
  await configurationRequest("PUT", payload);

  freeCatalogs.clear();
  catalogRequest++;
  selectedModel = "";
  automaticModel = true;

  await refreshProviderStatus();
}

document.getElementById("save-provider-configuration").onclick = async () => {
  let providers;

  try {
    providers = (await configurationRequest()).providers;
  } catch (error) {
    managementStatus.textContent = error.message;
    return;
  }

  for (const row of managementList.querySelectorAll("[data-provider]")) {
    providers[row.dataset.provider] = {
      mode: row.querySelector("select").value,
      label: row.querySelector("input").value
    };
  }

  if (!Object.keys(providers).length) return;

  try {
    await applyProviderConfiguration({version: 1, providers});
    providerSettingsDirty = false;
    managementStatus.textContent = "Configuration saved.";
  } catch (error) {
    managementStatus.textContent = error.message;
  }
};

document.getElementById("export-provider-configuration").onclick = async () => {
  try {
    const configuration = await appConfigurationRequest();

    const url = URL.createObjectURL(new Blob(
      [JSON.stringify(configuration, null, 2)],
      {type: "application/json"}
    ));

    const link = document.createElement("a");
    link.href = url;
    link.download = "my-ai-agent-configuration.json";
    link.click();

    setTimeout(() => URL.revokeObjectURL(url), 1000);
    managementStatus.textContent = "Secret-free configuration exported.";
  } catch (error) {
    managementStatus.textContent = error.message;
  }
};

document.getElementById("import-provider-configuration").onchange = async event => {
  const file = event.target.files[0];

  if (!file) return;

  try {
    if (file.size > 5 * 1024 * 1024) {
      throw new Error("Configuration file is too large.");
    }

    const payload = JSON.parse(await file.text());
    const preview = await appConfigurationRequest(
      "/preview", "POST", payload
    );
    const sections = preview.sections;
    const changes = sections.providers.changes;
    const summary = [];
    if (changes.length) {
      summary.push(changes.map(item => {
        const provider = providerConfigs[item.provider];
        const fields = Object.entries(item.changes)
          .map(([field, change]) =>
            `${field}: ${JSON.stringify(change.from)} → ${JSON.stringify(change.to)}`
          )
          .join(", ");
        return `${provider?.name || item.provider}: ${fields}`;
      }).join("\n"));
    } else {
      summary.push("No provider settings will change.");
    }
    if (sections.preferences) {
      const preferenceChanges = Object.entries(sections.preferences.changes)
        .map(([key, change]) =>
          `${key}: ${JSON.stringify(change.from)} → ${JSON.stringify(change.to)}`
        );
      summary.push(preferenceChanges.length
        ? `Preferences:\n${preferenceChanges.join("\n")}`
        : "No preference changes.");
    }
    if (sections.workflows) {
      const workflowChanges = sections.workflows;
      const names = [
        ...workflowChanges.added.map(item => `Add: ${item.name}`),
        ...workflowChanges.updated.map(item => `Update: ${item.name}`),
        ...workflowChanges.removed.map(item => `Remove: ${item.name}`)
      ];
      summary.push(names.length
        ? `Saved workflows:\n${names.join("\n")}`
        : "No saved workflow changes.");
    }

    if (!confirm(
      `Import configuration? Listed sections will be replaced; credentials and unrelated data are not included or changed.\n\n${summary.join("\n\n")}`
    )) return;

    await appConfigurationRequest(
      "", "PUT", payload, preview.base_revision
    );
    freeCatalogs.clear();
    catalogRequest++;
    selectedModel = "";
    automaticModel = true;
    await refreshProviderStatus();

    managementDialog.close();
    await openProviderManagement();

    managementStatus.textContent = "Configuration imported.";
  } catch (error) {
    managementStatus.textContent = error.message;
  } finally {
    event.target.value = "";
  }
};

function selectProvider(id) {
  selectedProvider = providerSelector.value = id;
  automaticModel = true;
  populateModelSelector();
  const configured = providerConfigs[id]?.configured;
  providerStatus.textContent = configured ? "Checking best available model…" : "API key missing";
  if (configured) checkCatalog(false);
}

providerSelector.addEventListener("change", () => {
  if (providerSelector.value === "__manage__") {
    providerSelector.value = selectedProvider;
    openProviderManagement();
  } else {
    selectProvider(providerSelector.value);
  }
});

async function findProviders() {
  const list = document.getElementById("provider-offers");
  const refresh = document.getElementById("find-providers");
  if (refresh.disabled) return;
  refresh.disabled = true;
  list.textContent = "Checking the public provider directory…";
  try {
    const response = await fetch("/api/free-providers", {cache: "no-store"});
    if (!response.ok) throw new Error("Provider search failed. Try again.");
    const {providers} = await response.json();
    list.replaceChildren();
    let position = 0;
    let unknownHeading = false;
    for (const offer of providers) {
      if (!offer.comparable && !unknownHeading) {
        const heading = document.createElement("h3");
        heading.textContent = "Daily cap unverified · sorted by model capabilities";
        list.append(heading);
        unknownHeading = true;
      }
      const row = document.createElement("article");
      const title = document.createElement("strong");
      title.textContent = (offer.comparable ? (++position) + ". " : "") + offer.name;
      const strengths = document.createElement("p");
      strengths.textContent = offer.example ? offer.example + " · Good for " + offer.strengths + "." : offer.strengths;
      const limits = document.createElement("p");
      limits.textContent = offer.limits;
      const link = document.createElement("a");
      link.href = offer.limit_url || offer.url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = "Provider limits";
      row.append(title, strengths, limits, link);
      if (offer.supported) {
        const use = document.createElement("button");
        use.className = "refresh-usage";
        use.textContent = providerConfigs[offer.id]?.setup_url ? "Add provider" : "View models";
        use.textContent = providerConfigs[offer.id]?.configured
          ? "Configure provider"
          : "Add provider";

        use.onclick = () => openProviderSetup(offer.id);
        row.append(" ", use);
      } else {
        row.append(" · Sign up with the provider for API access. A compatible connection is still needed.");
      }
      list.append(row);
    }
  } catch (error) { list.textContent = error.message; }
  finally { refresh.disabled = false; }
}
document.getElementById("find-providers").addEventListener("click", findProviders);

modelSelector.addEventListener("change", () => {
  if (modelSelector.value === discoverOption) {
    modelSelector.value = automaticModel ? "__default__" : selectedModel;
    openModelDiscovery();
    return;
  }
  automaticModel = modelSelector.value === "__default__";
  if (!automaticModel) selectedModel = modelSelector.value;
  populateModelSelector();
  if (automaticModel && !selectedModel) openModelDiscovery();
});

async function refreshProviderStatus() {
  try {
    const response = await fetch("/api/providers");
    if (!response.ok) throw new Error("Status unavailable");

    const providers = await response.json();

    providerConfigs = {};
    document.getElementById("key-status").textContent = providers.map(p => p.name + " · " + credentialLabel(p)).join(" | ");
    providers.forEach(provider => {
      providerConfigs[provider.id] = provider;
    });

    rebuildProviderPicker(providers);

    const keyList = document.querySelector("#key-guide ul");
    keyList.querySelectorAll("[data-added-provider]").forEach(
      item => item.remove()
    );
    for (const provider of providers.filter(item => item.setup_url)) {
      const entry = document.createElement("li");
      entry.dataset.addedProvider = "true";
      const link = document.createElement("a");
      link.dataset.provider = provider.id;
      link.href = provider.setup_url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = provider.name + " key setup";
      const variable = document.createElement("code");
      variable.textContent = provider.key_variable;
      entry.append(link, " · ", variable);
      keyList.append(entry);
    }
    const current = providerConfigs[selectedProvider];

    providerStatus.textContent = current
      ? (current.configured ? "● API key configured" : "○ API key missing")
      : "Provider unavailable";

    providerStatus.className = current?.configured
      ? "provider-ready"
      : "provider-missing";

    populateModelSelector();
    if (current?.configured) void checkCatalog(false);

  } catch (error) {
    providerStatus.textContent = "Status unavailable";
    console.error(error);
  }
}

function scrollToBottom() {
  const area = document.getElementById("conversation");
  area.scrollTop = area.scrollHeight;
}

function renderTaskApprovalCard(message, pending) {
  const task = pending.proposal;
  const headings = {
    create: "Create Google Task",
    update: "Update Google Task",
    delete: "Delete Google Task"
  };
  if (!pending.pending_id || !task || !Object.hasOwn(headings, task.action)) return;

  const card = document.createElement("section");
  card.className = "calendar-approval-card";
  const heading = document.createElement("h3");
  heading.textContent = headings[task.action];
  card.appendChild(heading);

  function addDetail(label, value) {
    const row = document.createElement("p");
    const name = document.createElement("strong");
    name.textContent = `${label}: `;
    row.append(name, document.createTextNode(value));
    card.appendChild(row);
  }

  function display(field, value) {
    if (value == null || value === "") return "(none)";
    if (field === "status") {
      if (value === "completed") return "Completed";
      if (value === "needsAction") return "Incomplete";
    }
    return String(value);
  }

  addDetail("List", task.task_list_title);
  addDetail("Task", task.task_title);
  const labels = { title: "Title", notes: "Notes", due: "Due date", status: "Status" };
  for (const [field, label] of Object.entries(labels)) {
    if (task.action === "delete") {
      if (field !== "title" && task.current?.[field]) {
        addDetail(label, display(field, task.current[field]));
      }
      continue;
    }
    if (!Object.hasOwn(task.changes || {}, field)) continue;
    if (field === "title" && task.action === "create") continue;
    const next = display(field, task.changes[field]);
    addDetail(label, task.action === "update"
      ? `${display(field, task.current?.[field])} → ${next}`
      : next);
  }

  const approve = document.createElement("button");
  const decline = document.createElement("button");
  approve.type = decline.type = "button";
  approve.textContent = task.action === "delete" ? "Approve deletion" : "Approve";
  decline.textContent = "Decline";
  const status = document.createElement("p");
  status.setAttribute("role", "status");

  async function decide(approved) {
    if (approve.disabled) return;
    approve.disabled = decline.disabled = true;
    status.textContent = approved ? "Applying change…" : "Declining…";
    try {
      const response = await fetch("/api/google/tasks/approve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pending_id: pending.pending_id, approved })
      });
      const result = await response.json();
      if (!response.ok) {
        status.textContent = result.detail || "Could not confirm the decision.";
        return;
      }
      status.textContent = result.status === "declined"
        ? "Declined. No change was made."
        : result.status === "completed"
          ? "Google Task change completed."
          : "Could not confirm the decision.";
    } catch {
      status.textContent = "Connection interrupted. Check the task list before retrying.";
    }
  }

  approve.addEventListener("click", () => decide(true));
  decline.addEventListener("click", () => decide(false));
  card.append(approve, decline, status);
  message.appendChild(card);
}

function renderMessageContent(message, text) {
  const markers = [
    { marker: "<!--CALENDAR_APPROVAL:", type: "calendar" },
    { marker: "<!--TASK_APPROVAL:", type: "task" },
    { marker: "<!--GMAIL_APPROVAL:", type: "gmail" }
  ];
  const foundMarkers = markers
    .map(item => ({ ...item, start: text.indexOf(item.marker) }))
    .filter(item => item.start !== -1)
    .sort((a, b) => a.start - b.start);
  const found = foundMarkers[0];
  const markerStart = found ? found.start : -1;
  let proposalType = found?.type || "";
  let visibleText = text;
  let proposal = null;

  if (found) {
    const jsonStart = markerStart + found.marker.length;
    const markerEnd = text.indexOf("-->", jsonStart);
    if (markerEnd !== -1) {
      try {
        proposal = JSON.parse(text.slice(jsonStart, markerEnd));
        visibleText = text.slice(0, markerStart).trimEnd();
      } catch (error) {
        console.error("Invalid approval proposal payload", error);
      }
    }
  }

  message.replaceChildren();

  if (window.marked && window.DOMPurify) {
    message.innerHTML = DOMPurify.sanitize(marked.parse(visibleText || ""));
  } else {
    message.textContent = visibleText;
  }

  if (proposalType === "task" && proposal) {
    renderTaskApprovalCard(message, proposal);
    return;
  }

  const pendingIds = proposalType === "calendar" && proposal
    ? (Array.isArray(proposal.pending_ids)
        ? proposal.pending_ids
        : proposal.pending_id
          ? [proposal.pending_id]
          : [])
    : [];

  const proposals = proposalType === "calendar" && proposal
    ? (Array.isArray(proposal.proposals)
        ? proposal.proposals
        : proposal.pending_id
          ? [proposal]
          : [])
    : [];

  if (pendingIds.length && proposals.length) {
    const card = document.createElement("section");
    card.className = "calendar-approval-card";
    card.style.cssText = "margin-top:14px;padding:16px;border:1px solid var(--border-color,#888);border-radius:12px";

    const heading = document.createElement("strong");
    heading.textContent = `Review ${proposals.length} calendar change${proposals.length === 1 ? "" : "s"}`;
    card.appendChild(heading);

    const CALENDAR_TIME_ZONE = "America/Vancouver";

    function getCalendarDateParts(value) {
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return null;
      const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: CALENDAR_TIME_ZONE,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23"
      }).formatToParts(date);
      return Object.fromEntries(parts.map(part => [part.type, part.value]));
    }

    function formatDate(value, allDay = false) {
      if (!value) return "";
      if (allDay) {
        const parts = value.split("-").map(Number);
        const date = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2], 12));
        return Number.isNaN(date.getTime())
          ? value
          : date.toLocaleDateString([], { timeZone: "UTC", dateStyle: "full" });
      }
      const date = new Date(value);
      return Number.isNaN(date.getTime())
        ? value
        : date.toLocaleString([], {
            timeZone: CALENDAR_TIME_ZONE,
            dateStyle: "full",
            timeStyle: "short"
          });
    }

    const proposalTimeInputs = [];

    function toDateTimeLocal(value) {
      if (!value) return "";
      const parts = getCalendarDateParts(value);
      if (!parts) return "";
      return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
    }

    proposals.forEach((item, index) => {
      const action = item.action || "create";
      const event = item.event || item.proposal?.event || item;
      const section = document.createElement("div");
      section.style.cssText = "margin-top:12px;padding-top:10px;border-top:1px solid var(--border-color,#888)";

      const title = document.createElement("strong");
      title.textContent = `${index + 1}. ${
        { create: "Create", update: "Update", delete: "Delete" }[action] || "Change"
      }`;
      section.appendChild(title);

      if (action === "create" || action === "update") {
        const titleLabel = document.createElement("label");
        titleLabel.textContent = "Event title";
        titleLabel.style.cssText = "display:block;margin-top:10px;font-size:0.9em";
        const titleInput = document.createElement("input");
        titleInput.type = "text";
        titleInput.maxLength = 200;
        titleInput.required = true;
        titleInput.value = event.summary || item.summary || "";
        titleInput.placeholder = "Enter event title";
        titleInput.setAttribute("aria-label", `Event ${index + 1} title`);
        titleInput.style.cssText = "display:block;box-sizing:border-box;width:100%;max-width:480px;margin-top:6px;padding:10px;border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);font:inherit";
        titleLabel.appendChild(titleInput);
        section.appendChild(titleLabel);

        const descriptionLabel = document.createElement("label");
        descriptionLabel.textContent = "Description (optional)";
        descriptionLabel.style.cssText = "display:block;margin-top:10px;font-size:0.9em";
        const descriptionInput = document.createElement("textarea");
        descriptionInput.maxLength = 5000;
        descriptionInput.rows = 2;
        descriptionInput.value = event.description || "";
        descriptionInput.placeholder = "Add notes or details";
        descriptionInput.style.cssText = "display:block;box-sizing:border-box;width:100%;max-width:480px;margin-top:6px;padding:10px;border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);font:inherit;resize:vertical";
        descriptionLabel.appendChild(descriptionInput);
        section.appendChild(descriptionLabel);

        const locationLabel = document.createElement("label");
        locationLabel.textContent = "Location (optional)";
        locationLabel.style.cssText = "display:block;margin-top:10px;font-size:0.9em";
        const locationInput = document.createElement("input");
        locationInput.type = "text";
        locationInput.maxLength = 500;
        locationInput.value = event.location || "";
        locationInput.placeholder = "Add a location";
        locationInput.style.cssText = "display:block;box-sizing:border-box;width:100%;max-width:480px;margin-top:6px;padding:10px;border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);font:inherit";
        locationLabel.appendChild(locationInput);
        section.appendChild(locationLabel);
        item._calendarEditor = { titleInput, descriptionInput, locationInput };
      }

      const details = document.createElement("div");
      details.style.cssText = "margin-top:6px;white-space:pre-line";
      const lines = [];

      if (action === "create" || action === "update") {
        const allDay = Boolean(
          event.start?.date && !event.start?.dateTime &&
          event.end?.date && !event.end?.dateTime
        );
        const startValue = event.start?.dateTime || event.start?.date || event.start_time;
        const endValue = event.end?.dateTime || event.end?.date || event.end_time;
        if (startValue) lines.push(`Start: ${formatDate(startValue, allDay)}`);
        if (endValue) lines.push(
          allDay
            ? `End date (exclusive): ${formatDate(endValue, true)}`
            : `End: ${formatDate(endValue)}`
        );
        if (event.recurrence?.length) {
          const rule = event.recurrence[0] || "";
          const frequency = /FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)/i.exec(rule)?.[1]?.toUpperCase();
          const dayNames = {
            MO: "Monday", TU: "Tuesday", WE: "Wednesday", TH: "Thursday",
            FR: "Friday", SA: "Saturday", SU: "Sunday"
          };
          const days = /BYDAY=([^;]+)/i.exec(rule)?.[1]
            ?.split(",").map(day => dayNames[day.toUpperCase()]).filter(Boolean) || [];
          const descriptions = {
            DAILY: "Every day",
            WEEKLY: days.length ? `Every week on ${days.join(", ")}` : "Every week",
            MONTHLY: "Every month",
            YEARLY: "Every year"
          };
          if (frequency) lines.push(`Repeats: ${descriptions[frequency]}`);
        }
        if (event.location) lines.push(`Location: ${event.location}`);
        if (event.description) lines.push(`Description: ${event.description}`);
      } else if (action === "delete") {
        lines.push("This event will be permanently deleted from Google Calendar.");
        if (event.summary || item.summary) lines.push(event.summary || item.summary);
      }

      details.textContent = lines.join("\n");
      section.appendChild(details);

      if (action === "create" || action === "update") {
        const allDay = Boolean(
          event.start?.date && !event.start?.dateTime &&
          event.end?.date && !event.end?.dateTime
        );
        function getDateAndTime(value, fallbackDate = "") {
          const local = toDateTimeLocal(value);
          if (local) {
            return {
              date: local.slice(0, 10),
              hour: String(Number(local.slice(11, 13)) % 12 || 12),
              minute: local.slice(14, 16),
              period: Number(local.slice(11, 13)) >= 12 ? "PM" : "AM"
            };
          }
          return { date: fallbackDate, hour: "", minute: "", period: "" };
        }

        const startOriginal = getDateAndTime(
          event.start?.dateTime || event.start_time,
          event.start?.date || ""
        );
        const endOriginal = getDateAndTime(
          event.end?.dateTime || event.end_time,
          event.end?.date || ""
        );

        const startInput = document.createElement("input");
        startInput.type = "date";
        startInput.value = event.start?.date || startOriginal.date || "";
        startInput.setAttribute("aria-label", `Event ${index + 1} start date`);

        const endInput = document.createElement("input");
        endInput.type = "date";
        endInput.value = event.end?.date || endOriginal.date || "";
        endInput.setAttribute("aria-label", `Event ${index + 1} end date`);

        const dateInputStyle = "display:block;width:100%;max-width:320px;margin-top:8px;padding:9px;border:1px solid var(--border-color,#888);border-radius:8px;background:var(--input-bg,transparent);color:inherit";
        startInput.style.cssText = dateInputStyle;
        endInput.style.cssText = dateInputStyle;

        function makeTimePicker(initial, label) {
          const wrap = document.createElement("div");
          wrap.style.cssText = "display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;max-width:320px;margin-top:8px";

          function makeSelect(ariaLabel, values, selected, placeholder) {
            const select = document.createElement("select");
            select.setAttribute("aria-label", ariaLabel);
            select.style.cssText = "min-width:0;width:100%;padding:9px;border:1px solid var(--border-color,#888);border-radius:8px;background:var(--input-bg,transparent);color:inherit";
            const blank = document.createElement("option");
            blank.value = "";
            blank.textContent = placeholder;
            select.appendChild(blank);
            values.forEach(value => {
              const option = document.createElement("option");
              option.value = value;
              option.textContent = value;
              select.appendChild(option);
            });
            select.value = selected || "";
            return select;
          }

          const hour = makeSelect(`${label} hour`,
            Array.from({ length: 12 }, (_, i) => String(i + 1)),
            initial.hour, "Hour");
          const minute = document.createElement("input");
          minute.type = "number";
          minute.min = "0";
          minute.max = "59";
          minute.step = "1";
          minute.placeholder = "Minute";
          minute.value = initial.minute || "";
          minute.inputMode = "numeric";
          minute.setAttribute("aria-label", `${label} minute`);
          minute.style.cssText = "min-width:0;width:100%;box-sizing:border-box;padding:9px;border:1px solid var(--border-color,#888);border-radius:8px;background:var(--input-bg,transparent);color:inherit";
          const period = makeSelect(`${label} AM or PM`,
            ["AM", "PM"], initial.period, "AM/PM");
          wrap.append(hour, minute, period);
          return {
            element: wrap,
            controls: [hour, minute, period],
            hasInvalidMinute() {
              if (!minute.value.trim()) return false;
              const value = Number(minute.value);
              return !Number.isInteger(value) || value < 0 || value > 59;
            },
            values() {
              const minuteValue = minute.value.trim();
              if (
                !hour.value ||
                !minuteValue ||
                !period.value ||
                this.hasInvalidMinute()
              ) return "";
              let h = Number(hour.value) % 12;
              if (period.value === "PM") h += 12;
              return `${String(h).padStart(2, "0")}:${minuteValue.padStart(2, "0")}`;
            }
          };
        }

        const startTime = makeTimePicker(startOriginal, `Event ${index + 1} start`);
        const endTime = makeTimePicker(endOriginal, `Event ${index + 1} end`);

        const recurrenceRules = Array.isArray(event.recurrence) ? event.recurrence : [];
        const originalRule = recurrenceRules[0] || "";
        const originalFrequency = /FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)/i.exec(originalRule)?.[1]?.toLowerCase() || "none";
        const recurrenceLabel = document.createElement("label");
        recurrenceLabel.textContent = "Repeat";
        recurrenceLabel.style.cssText = "display:block;margin-top:12px;font-size:0.9em";
        const recurrenceSelect = document.createElement("select");
        recurrenceSelect.setAttribute("aria-label", `Event ${index + 1} repeat frequency`);
        recurrenceSelect.style.cssText = "display:block;width:100%;max-width:320px;margin-top:8px;padding:9px;border:1px solid var(--border-color,#888);border-radius:8px;background:var(--input-bg,transparent);color:inherit";
        [
          ["none", "Does not repeat"],
          ["daily", "Every day"],
          ["weekly", "Every week"],
          ["monthly", "Every month"],
          ["yearly", "Every year"]
        ].forEach(([value, label]) => {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = label;
          recurrenceSelect.appendChild(option);
        });
        recurrenceSelect.value = originalFrequency;
        recurrenceLabel.appendChild(recurrenceSelect);

        const weekdayWrap = document.createElement("div");
        weekdayWrap.style.cssText = "display:flex;flex-wrap:wrap;gap:8px;margin-top:9px";
        const weekdayInputs = {};
        const weekdayOptions = [
          ["MO", "Mon"], ["TU", "Tue"], ["WE", "Wed"], ["TH", "Thu"],
          ["FR", "Fri"], ["SA", "Sat"], ["SU", "Sun"]
        ];
        const originalDays = /BYDAY=([^;]+)/i.exec(originalRule)?.[1]
          ?.split(",").map(day => day.toUpperCase()) || [];
        if (!originalDays.length && originalFrequency === "weekly") {
          const anchor = new Date(`${startInput.value || startOriginal.date}T12:00:00`);
          if (!Number.isNaN(anchor.getTime())) {
            originalDays.push(["SU", "MO", "TU", "WE", "TH", "FR", "SA"][anchor.getDay()]);
          }
        }
        weekdayOptions.forEach(([value, label]) => {
          const dayLabel = document.createElement("label");
          dayLabel.style.cssText = "display:inline-flex;align-items:center;gap:4px;font-size:0.85em";
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.value = value;
          checkbox.checked = originalDays.includes(value);
          dayLabel.append(checkbox, document.createTextNode(label));
          weekdayWrap.appendChild(dayLabel);
          weekdayInputs[value] = checkbox;
        });
        function updateWeekdayVisibility() {
          weekdayWrap.hidden = recurrenceSelect.value !== "weekly";
        }
        recurrenceSelect.addEventListener("change", updateWeekdayVisibility);
        updateWeekdayVisibility();
        section.append(recurrenceLabel, weekdayWrap);

        const recurrenceEditor = {
          values() {
            const frequency = recurrenceSelect.value.toUpperCase();
            if (frequency === "NONE") return [];
            if (frequency === "WEEKLY") {
              const days = weekdayOptions
                .filter(([value]) => weekdayInputs[value].checked)
                .map(([value]) => value);
              if (!days.length) return null;
              return [`RRULE:FREQ=WEEKLY;BYDAY=${days.join(",")}`];
            }
            return [`RRULE:FREQ=${frequency}`];
          }
        };

        const allDayLabel = document.createElement("label");
        allDayLabel.style.cssText = "display:block;margin-top:10px;font-size:0.9em";
        const allDayToggle = document.createElement("input");
        allDayToggle.type = "checkbox";
        allDayToggle.checked = allDay;
        allDayToggle.style.marginRight = "7px";
        allDayLabel.append(allDayToggle, document.createTextNode("All-day event"));

        const startLabel = document.createElement("label");
        startLabel.textContent = "Start date";
        startLabel.style.cssText = "display:block;margin-top:10px;font-size:0.9em";
        startLabel.appendChild(startInput);

        const endLabel = document.createElement("label");
        endLabel.textContent = allDay ? "End date (exclusive)" : "End date";
        endLabel.style.cssText = "display:block;margin-top:8px;font-size:0.9em";
        endLabel.appendChild(endInput);

        const startTimeLabel = document.createElement("label");
        startTimeLabel.textContent = "Start time";
        startTimeLabel.style.cssText = "display:block;margin-top:8px;font-size:0.9em";
        startTimeLabel.appendChild(startTime.element);

        const endTimeLabel = document.createElement("label");
        endTimeLabel.textContent = "End time";
        endTimeLabel.style.cssText = "display:block;margin-top:8px;font-size:0.9em";
        endTimeLabel.appendChild(endTime.element);

        function updateTimeVisibility() {
          startTimeLabel.hidden = allDayToggle.checked;
          endTimeLabel.hidden = allDayToggle.checked;
          endLabel.firstChild.textContent = allDayToggle.checked
            ? "End date (exclusive)"
            : "End date";
        }
        allDayToggle.addEventListener("change", updateTimeVisibility);
        updateTimeVisibility();

        section.append(
          allDayLabel, startLabel, startTimeLabel, endLabel, endTimeLabel
        );
        proposalTimeInputs.push({
          startInput, endInput, startTime, endTime, allDayToggle,
          recurrenceEditor, recurrenceSelect, weekdayWrap,
          section, action
        });

        function refreshDetails() {
          const currentLines = [];
          const isAllDay = allDayToggle.checked;
          const startClock = isAllDay ? "" : startTime.values();
          const endClock = isAllDay ? "" : endTime.values();

          if (startInput.value) {
            currentLines.push(`Start: ${formatDate(
              startClock ? `${startInput.value}T${startClock}` : startInput.value,
              !startClock
            )}`);
          }
          if (endInput.value) {
            currentLines.push(isAllDay
              ? `End date (exclusive): ${formatDate(endInput.value, true)}`
              : `End: ${formatDate(
                  endClock ? `${endInput.value}T${endClock}` : endInput.value,
                  !endClock
                )}`);
          }

          const selectedRecurrence = recurrenceEditor.values();
          if (selectedRecurrence?.length) {
            const rule = selectedRecurrence[0];
            const frequency = /FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)/i.exec(rule)?.[1]?.toUpperCase();
            const dayNames = {
              MO: "Monday", TU: "Tuesday", WE: "Wednesday", TH: "Thursday",
              FR: "Friday", SA: "Saturday", SU: "Sunday"
            };
            const days = /BYDAY=([^;]+)/i.exec(rule)?.[1]
              ?.split(",").map(day => dayNames[day.toUpperCase()]).filter(Boolean) || [];
            const descriptions = {
              DAILY: "Every day",
              WEEKLY: days.length ? `Every week on ${days.join(", ")}` : "Every week",
              MONTHLY: "Every month",
              YEARLY: "Every year"
            };
            if (frequency) currentLines.push(`Repeats: ${descriptions[frequency]}`);
          }

          const editor = item._calendarEditor || {};
          const location = editor.locationInput?.value.trim();
          const description = editor.descriptionInput?.value.trim();
          if (location) currentLines.push(`Location: ${location}`);
          if (description) currentLines.push(`Description: ${description}`);
          details.textContent = currentLines.join("\n");
        }

        [startInput, endInput].forEach(input => {
          input.addEventListener("input", refreshDetails);
          input.addEventListener("change", refreshDetails);
        });
        [startTime, endTime].forEach(picker => {
          picker.controls.forEach(control => {
            control.addEventListener("input", refreshDetails);
            control.addEventListener("change", refreshDetails);
          });
        });
        [recurrenceSelect, weekdayWrap, allDayToggle].forEach(element => {
          element.addEventListener("change", refreshDetails);
        });
        const editor = item._calendarEditor || {};
        [editor.descriptionInput, editor.locationInput].forEach(input => {
          input?.addEventListener("input", refreshDetails);
        });
        refreshDetails();
      } else {
        proposalTimeInputs.push(null);
      }

      item._calendarSection = section;
      card.appendChild(section);
    });

    const actions = document.createElement("div");
    actions.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:14px";

    const approve = document.createElement("button");
    approve.type = "button";
    approve.textContent = `Approve all ${pendingIds.length} change${pendingIds.length === 1 ? "" : "s"}`;

    const decline = document.createElement("button");
    decline.type = "button";
    decline.textContent = "Decline all";
    decline.className = "secondary";

    const status = document.createElement("p");
    status.style.margin = "10px 0 0";
    status.hidden = true;

    async function decide(approved) {
      let hasValidationErrors = false;
      if (approved) {
        proposalTimeInputs.forEach((fields, index) => {
          if (!fields || fields.action === "delete") return;
          const editor = proposals[index]._calendarEditor || {};
          const isTimed = !fields.allDayToggle.checked;
          const invalidTitle = !editor.titleInput?.value.trim();
          const invalidStartDate = !fields.startInput.value;
          const invalidEndDate = !fields.endInput.value || (
            fields.allDayToggle.checked &&
            fields.endInput.value <= fields.startInput.value
          );
          const invalidStartTime = isTimed && !fields.startTime.values();
          const invalidEndTime = isTimed && !fields.endTime.values();
          const invalidMinute = isTimed && (
            fields.startTime.hasInvalidMinute() || fields.endTime.hasInvalidMinute()
          );
          const invalidRecurrence = fields.recurrenceEditor.values() === null;
          const invalid = invalidTitle || invalidStartDate || invalidEndDate ||
            invalidStartTime || invalidEndTime || invalidMinute || invalidRecurrence;
          hasValidationErrors ||= invalid;

          function markInvalid(element, value) {
            if (!element) return;
            element.style.borderColor = value ? "#d93025" : "";
            element.style.outline = value ? "2px solid rgba(217,48,37,.3)" : "";
            element.setAttribute("aria-invalid", String(Boolean(value)));
          }

          markInvalid(editor.titleInput, invalidTitle);
          markInvalid(fields.startInput, invalidStartDate);
          markInvalid(fields.endInput, invalidEndDate);
          markInvalid(fields.startTime.element, invalidStartTime || invalidMinute);
          markInvalid(fields.endTime.element, invalidEndTime || invalidMinute);
          fields.startTime.controls.forEach((control, index) => {
            markInvalid(control, invalidStartTime || (invalidMinute && index === 1));
          });
          fields.endTime.controls.forEach((control, index) => {
            markInvalid(control, invalidEndTime || (invalidMinute && index === 1));
          });
          markInvalid(fields.recurrenceSelect, invalidRecurrence);
          markInvalid(fields.weekdayWrap, invalidRecurrence);
          fields.section.style.outline = invalid ? "2px solid #d93025" : "";
          fields.section.style.outlineOffset = invalid ? "3px" : "";
          fields.section.style.borderRadius = invalid ? "8px" : "";
          fields.section.style.background = invalid ? "rgba(217,48,37,.05)" : "";
        });
      }

      if (approved && hasValidationErrors) {
        status.hidden = false;
        status.textContent = "Please fix the highlighted events and fields before approving. Timed events need complete start and end times; weekly events need at least one weekday.";
        return;
      }

      approve.disabled = true;
      decline.disabled = true;
      status.hidden = false;
      status.textContent = approved
        ? "Applying calendar changes…"
        : "Declining calendar changes…";

      try {
        const response = await fetch("/api/google/calendar/approve", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pending_ids: pendingIds,
            approved,
            times: proposalTimeInputs.map((fields, index) => {
              if (!fields) return {};
              const editor = proposals[index]._calendarEditor || {};
              const common = {
                summary: editor.titleInput?.value.trim() || "",
                description: editor.descriptionInput?.value.trim() || "",
                location: editor.locationInput?.value.trim() || "",
                recurrence: fields.recurrenceEditor.values()
              };
              return fields.allDayToggle.checked
                ? {
                    ...common,
                    start_date: fields.startInput.value,
                    end_date: fields.endInput.value
                  }
                : {
                    ...common,
                    start_time: `${fields.startInput.value}T${fields.startTime.values()}`,
                    end_time: `${fields.endInput.value}T${fields.endTime.values()}`
                  };
            })
          })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "Could not process this proposal.");

        if (!approved) {
          actions.remove();
          status.textContent = `${data.declined || pendingIds.length} calendar change(s) declined.`;
          return;
        }

        const results = data.results || [];
        const succeeded = results.filter(item => item.success).length;
        const failed = results.length - succeeded;
        status.textContent = `${succeeded} change(s) completed${failed ? `; ${failed} failed` : ""}.`;

        results.forEach((item, index) => {
          const resultLine = document.createElement("div");
          resultLine.style.cssText = "margin-top:6px";
          resultLine.textContent = item.success
            ? `${item.summary || item.action || "Calendar change"}: completed.`
            : `Calendar change failed: ${item.error || "Unknown error"}`;
          card.appendChild(resultLine);

          if (item.success && item.html_link) {
            const link = document.createElement("a");
            link.href = item.html_link;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            link.textContent = "Open event in Google Calendar";
            link.style.display = "block";
            card.appendChild(link);
          }
        });

        if (failed) {
          const failedIndices = results
            .map((item, index) => item.success ? -1 : index)
            .filter(index => index >= 0);
          const failedIds = failedIndices.map(index => pendingIds[index]);
          const failedProposals = failedIndices.map(index => proposals[index]);
          const failedInputs = failedIndices.map(index => proposalTimeInputs[index]);

          proposals.forEach((item, index) => {
            if (!failedIndices.includes(index)) item._calendarSection?.remove();
          });

          pendingIds.splice(0, pendingIds.length, ...failedIds);
          proposals.splice(0, proposals.length, ...failedProposals);
          proposalTimeInputs.splice(0, proposalTimeInputs.length, ...failedInputs);
          heading.textContent = `Review ${failed} remaining calendar change${failed === 1 ? "" : "s"}`;
          approve.textContent = `Retry ${failed} failed change${failed === 1 ? "" : "s"}`;
          approve.disabled = false;
          decline.disabled = false;
          status.textContent += ". Failed changes remain available to retry.";
        } else {
          actions.remove();
        }
      } catch (error) {
        status.textContent = error.message;
        approve.disabled = false;
        decline.disabled = false;
      }
    }

    approve.addEventListener("click", () => decide(true));
    decline.addEventListener("click", () => decide(false));
    actions.append(approve, decline);
    card.append(actions, status);
    message.appendChild(card);
  }

  if (proposalType === "gmail" && proposal?.pending_id && proposal?.message) {
    const card = document.createElement("section");
    card.className = "calendar-approval-card";
    card.style.cssText = "margin-top:14px;padding:16px;border:1px solid var(--border-color,#888);border-radius:12px";

    const heading = document.createElement("strong");
    heading.textContent = "Review and edit email before sending";
    card.appendChild(heading);

    const email = proposal.message;
    const fields = {};
    const fieldSpecs = [
      ["To", "to", "email"],
      ["Cc", "cc", "text"],
      ["Bcc", "bcc", "text"],
      ["Reply-To", "reply_to", "email"],
      ["Subject", "subject", "text"]
    ];

    function addField(labelText, key, type = "text") {
      const wrapper = document.createElement("label");
      wrapper.style.cssText = "display:block;margin-top:10px;font-size:13px";
      wrapper.textContent = labelText;
      const input = document.createElement("input");
      input.type = type;
      input.value = email[key] || "";
      input.style.cssText = "display:block;box-sizing:border-box;width:100%;margin-top:4px;padding:9px;border:1px solid var(--border-color,#888);border-radius:7px;background:var(--input-bg,var(--background));color:inherit;font:inherit";
      input.autocomplete = "off";
      wrapper.appendChild(input);
      card.appendChild(wrapper);
      fields[key] = input;
    }

    fieldSpecs.forEach(([label, key, type]) => addField(label, key, type));

    const bodyLabel = document.createElement("label");
    bodyLabel.textContent = "Message";
    bodyLabel.style.cssText = "display:block;margin-top:12px;font-size:13px";
    const bodyInput = document.createElement("textarea");
    bodyInput.value = email.body || "";
    bodyInput.rows = 8;
    bodyInput.style.cssText = "display:block;box-sizing:border-box;width:100%;margin-top:4px;padding:10px;border:1px solid var(--border-color,#888);border-radius:7px;background:var(--input-bg,var(--background));color:inherit;font:inherit;resize:vertical";
    bodyLabel.appendChild(bodyInput);
    card.appendChild(bodyLabel);

    const attachmentHeading = document.createElement("strong");
    attachmentHeading.textContent = "Attachments";
    attachmentHeading.style.cssText = "display:block;margin-top:16px";
    card.appendChild(attachmentHeading);

    const attachmentHelp = document.createElement("p");
    attachmentHelp.textContent = "Select files from Documents / My AI Agent. You can add or remove attachments before sending.";
    attachmentHelp.style.cssText = "margin:5px 0;font-size:12px;opacity:.75";
    card.appendChild(attachmentHelp);

    const attachmentList = document.createElement("div");
    attachmentList.style.cssText = "max-height:220px;overflow:auto;border:1px solid var(--border-color,#888);border-radius:8px;padding:8px";
    card.appendChild(attachmentList);

    const selectedAttachments = new Set(
      Array.isArray(email.attachments) ? email.attachments : []
    );

    function renderAttachments(items) {
      attachmentList.replaceChildren();
      const available = new Map(items.map(item => [item.path, item]));
      for (const path of selectedAttachments) {
        if (!available.has(path)) {
          available.set(path, { path, name: path, size: null });
        }
      }

      if (!available.size) {
        const empty = document.createElement("p");
        empty.textContent = "No attachable documents found.";
        empty.style.cssText = "margin:4px;font-size:13px;opacity:.7";
        attachmentList.appendChild(empty);
        return;
      }

      for (const item of available.values()) {
        const label = document.createElement("label");
        label.style.cssText = "display:flex;align-items:center;gap:8px;padding:6px 2px;font-size:13px;overflow-wrap:anywhere";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = selectedAttachments.has(item.path);
        checkbox.addEventListener("change", () => {
          if (checkbox.checked) selectedAttachments.add(item.path);
          else selectedAttachments.delete(item.path);
        });
        const name = document.createElement("span");
        name.textContent = item.name;
        name.style.flex = "1";
        const size = document.createElement("span");
        size.textContent = Number.isFinite(item.size)
          ? `${(item.size / 1024).toFixed(1)} KB`
          : "";
        size.style.opacity = ".65";
        label.append(checkbox, name, size);
        attachmentList.appendChild(label);
      }
    }

    renderAttachments([]);
    fetch("/api/google/gmail/attachments")
      .then(response => {
        if (!response.ok) throw new Error("Could not load available documents.");
        return response.json();
      })
      .then(data => renderAttachments(Array.isArray(data.items) ? data.items : []))
      .catch(error => {
        const warning = document.createElement("p");
        warning.textContent = error.message;
        warning.style.cssText = "font-size:12px;color:var(--danger-color,#c44)";
        attachmentList.appendChild(warning);
      });

    const actions = document.createElement("div");
    actions.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:14px";

    const approve = document.createElement("button");
    approve.type = "button";
    approve.textContent = "Approve and send";
    const decline = document.createElement("button");
    decline.type = "button";
    decline.textContent = "Decline";
    decline.className = "secondary";

    const status = document.createElement("p");
    status.style.cssText = "margin:10px 0 0;white-space:pre-wrap";
    status.hidden = true;

    async function decide(approved) {
      approve.disabled = true;
      decline.disabled = true;
      status.hidden = false;
      status.textContent = approved ? "Sending email…" : "Declining email…";

      try {
        const response = await fetch("/api/google/gmail/approve", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pending_id: proposal.pending_id,
            approved,
            message: approved ? {
              to: fields.to.value.trim(),
              cc: fields.cc.value.trim(),
              bcc: fields.bcc.value.trim(),
              reply_to: fields.reply_to.value.trim(),
              subject: fields.subject.value.trim(),
              body: bodyInput.value,
              attachments: [...selectedAttachments]
            } : undefined
          })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "Could not process this email.");

        actions.remove();
        status.textContent = approved
          ? `Email sent to ${data.recipient}. ${data.attachment_count || 0} attachment(s) included.`
          : "Email declined; nothing was sent.";
      } catch (error) {
        status.textContent = error.message;
        approve.disabled = false;
        decline.disabled = false;
      }
    }

    approve.addEventListener("click", () => decide(true));
    decline.addEventListener("click", () => decide(false));
    actions.append(approve, decline);
    card.append(actions, status);
    message.appendChild(card);
  }
}

function addMessage(text, role, images = []) {
  welcome.style.display = "none";

  const message = document.createElement("div");
  message.className = `message ${role}`;

  if (role === "agent") {
    renderMessageContent(message, text || "");
  } else if (text) {
    message.textContent = text;
  }

  if (images.length) {
    const gallery = document.createElement("div");
    gallery.className = "message-image-gallery";

    images.forEach(imageData => {
      const image = document.createElement("img");
      image.src = typeof imageData === "string" ? imageData : imageData.data_url;
      image.alt = "Attached image";
      image.loading = "lazy";
      gallery.appendChild(image);
    });

    message.appendChild(gallery);
  }

  messages.appendChild(message);
  scrollToBottom();
  return message;
}

const historyDialog = document.getElementById("history-dialog");
const historyLabel = document.querySelector(".history-label");
document.getElementById("open-history").addEventListener("click", () => {
  historyDialog.append(history);
  historyDialog.showModal();
});

historyDialog.addEventListener("close", () => historyLabel.after(history));
window.matchMedia("(max-width: 700px)").addEventListener("change", event => {
  if (!event.matches && historyDialog.open) historyDialog.close();
});

async function refreshHistory() {
  const response = await fetch("/api/conversations");
  if (!response.ok) throw new Error("Could not load conversation history");

  const conversations = await response.json();
  const items = document.createDocumentFragment();

  conversations.forEach(conversation => {
    const item = document.createElement("button");
    item.className = "history-item";
    item.textContent = conversation.title;
    item.title = conversation.title;

    if (conversation.id === currentConversationId) {
      item.classList.add("selected");
    }

    item.addEventListener("click", () => openConversation(conversation.id));
    items.appendChild(item);
  });
  history.replaceChildren(items);
}

async function openConversation(id) {
  if (busy) return;
  showChat();

  const response = await fetch(`/api/conversations/${id}`);
  if (!response.ok) {
    alert("Could not open this conversation.");
    return;
  }

  const data = await response.json();

  if (historyDialog.open) {
    historyDialog.close();
    document.querySelectorAll("#mobile-navigation [data-page]").forEach(button => {
      const active = button.dataset.page === "chat";
      button.classList.toggle("active", active);
      button.setAttribute("aria-current", active ? "page" : "false");
    });
  }
  if (currentConversationId !== id) setChatDocument(null);
  currentConversationId = id;
  messages.innerHTML = "";
  welcome.style.display = data.messages.length ? "none" : "block";

  data.messages.forEach(message => {
    addMessage(
      message.content,
      message.role === "user" ? "user" : "agent",
      message.images || []
    );
  });

  await refreshHistory();
  await restoreExecutionProgress(id);
}

async function newChat() {
  if (busy) return;
  showChat();
  setChatDocument(null);
  currentConversationId = null;
  pendingImages = [];
  renderImagePreview();
  messages.replaceChildren();
  welcome.style.display = "block";
  input.value = "";
  await refreshHistory();
  input.focus();
}

function updateExecutionProgress(node, event) {
  const labels = {
    run_start: "Working on your request…",
    tool_start: event.detail ? `Using ${event.detail}…` : "Running a tool…",
    tool_end: event.detail ? `Finished ${event.detail}` : "Step completed",
    tool_failed: event.detail ? `Could not complete ${event.detail}` : "A step failed",
    approval_needed: event.detail || "Waiting for your approval",
    approval_resolved: event.detail || "Approval decision recorded",
    run_completed: "Completed",
    run_failed: event.detail || "The request failed"
  };
  node.textContent = labels[event.kind] || "Working…";
  node.dataset.status = event.status || "running";
  node.hidden = false;
}

async function pollExecutionProgress(runId, node, shouldStop, initialSeq = 0) {
  let lastSeq = initialSeq;
  while (!shouldStop()) {
    try {
      const response = await fetch(
        `/api/executions/${encodeURIComponent(runId)}?after_seq=${lastSeq}`,
        { cache: "no-store" }
      );
      if (response.ok) {
        const data = await response.json();
        for (const event of data.events || []) {
          if (!Number.isInteger(event.seq) || event.seq <= lastSeq) continue;
          lastSeq = event.seq;
          updateExecutionProgress(node, event);
        }
        const state = data.run?.status;
        if (["completed", "failed", "interrupted"].includes(state)) {
          return { status: state, lastSeq };
        }
      }
    } catch (error) {
      // A transient polling failure must not interrupt the response stream.
    }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  return { status: "stopped", lastSeq };
}

async function restoreExecutionProgress(conversationId) {
  try {
    const response = await fetch(
      `/api/conversations/${encodeURIComponent(conversationId)}/execution`,
      { cache: "no-store" }
    );
    if (!response.ok) return;
    const data = await response.json();
    if (!data.run || ![
      "running", "waiting_for_approval", "interrupted", "failed"
    ].includes(data.run.status)) return;
    const lastMessage = messages.lastElementChild;
    const target = lastMessage?.classList.contains("agent")
      ? lastMessage
      : addMessage("", "agent");
    const progressNode = document.createElement("div");
    progressNode.className = "execution-progress";
    target.appendChild(progressNode);
    const latest = (data.events || []).slice(-1)[0];
    if (data.run.status === "interrupted") {
      updateExecutionProgress(progressNode, {
        kind: "run_failed",
        status: "interrupted",
        detail: "Execution was interrupted by a server restart"
      });
    } else if (data.run.status === "failed") {
      updateExecutionProgress(progressNode, latest?.kind === "run_failed" ? latest : {
        kind: "run_failed",
        status: "failed",
        detail: "The request failed"
      });
    } else if (latest) {
      updateExecutionProgress(progressNode, latest);
    }
    if (["interrupted", "failed"].includes(data.run.status)) return;
    let stop = false;
    pollExecutionProgress(data.run.run_id, progressNode, () => stop, data.run.latest_seq)
      .then(() => { stop = true; });
  } catch (error) {
    console.warn("Could not restore execution progress", error);
  }
}

async function sendMessage(text) {
  const workflowRunId = queuedWorkflowRunId;
  queuedWorkflowRunId = null;
  if ((!text.trim() && !pendingImages.length) || busy) return;

  const projectMemoryToggle = document.getElementById("project-memory-toggle");
  const projectKey = projectMemoryToggle?.checked ? "frisbee" : null;
  // Consume the one-turn association before validation or setup can return.
  if (projectMemoryToggle) projectMemoryToggle.checked = false;

  if (!selectedProvider || !providerConfigs[selectedProvider]?.enabled) {
    alert("Enable a provider before sending a message.");
    return;
  }

  const userMessage = text.trim();
  const documentPath = workflowRunId ? null : pendingDocument;
  const attachedFiles = workflowRunId ? [] : [...pendingImages];

  if (attachedFiles.length) {
    const modelInfo = getSelectedModelInfo();
    if (!modelInfo?.capabilities?.image) {
      alert("The selected model does not support image input. Please choose a vision-capable model.");
      return;
    }
  }

  let imageData = [];
  try {
    imageData = await Promise.all(attachedFiles.map(fileToDataUrl));
  } catch (error) {
    alert(error.message);
    return;
  }

  if (!currentConversationId) {
    const response = await fetch("/api/conversations", {method: "POST"});
    if (!response.ok) {
      alert("Could not start a conversation.");
      return;
    }
    currentConversationId = (await response.json()).id;
  }

  addMessage(userMessage, "user", imageData);
  if (!workflowRunId) {
    pendingImages = [];
    renderImagePreview();
  }

  input.value = "";
  input.disabled = true;
  busy = true;

  const responseMessage = addMessage("Thinking...", "agent");
  responseMessage.classList.add("loading");
  const progressNode = document.createElement("div");
  progressNode.className = "execution-progress";
  progressNode.setAttribute("role", "status");
  progressNode.setAttribute("aria-live", "polite");
  responseMessage.appendChild(progressNode);

  let stopProgressPolling = false;
  let progressTask = Promise.resolve();

  try {
    if (!selectedModel) {
      throw new Error("Please select a model before sending a message.");
    }

    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        conversation_id: currentConversationId,
        message: userMessage,
        images: imageData,
        document_path: documentPath,
        provider: selectedProvider,
        model: selectedModel,
        project_key: projectKey,
        ...(workflowRunId ? {workflow_run_id: workflowRunId} : {})
      })
    });

    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.detail || "The request failed");
    }

    if (pendingDocument === documentPath) setChatDocument(null);

    if (!response.body) {
      throw new Error("Streaming is not supported by this browser");
    }

    const runId = response.headers.get("X-Run-ID");
    if (runId) {
      progressTask = pollExecutionProgress(
        runId, progressNode, () => stopProgressPolling
      );
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let responseRaw = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      responseRaw += decoder.decode(value, { stream: true });
    }

    responseRaw += decoder.decode();

    const followReply =
      conversationPage.scrollHeight -
      conversationPage.clientHeight -
      conversationPage.scrollTop <= 8;

    renderMessageContent(responseMessage, responseRaw);
    responseMessage.classList.remove("loading");
    // renderMessageContent replaces the message body; keep the live status
    // attached so a pending approval can update it after the text is complete.
    responseMessage.appendChild(progressNode);

    if (!responseMessage.textContent.trim()) {
      responseMessage.textContent = "The model returned an empty response.";
    }

    if (followReply) scrollToBottom();
    await refreshHistory();

  } catch (error) {
    stopProgressPolling = true;
    await progressTask.catch(() => {});
    responseMessage.classList.remove("loading");
    progressNode.textContent = "Error: " + error.message;
    progressNode.dataset.status = "failed";
  } finally {
    input.disabled = false;
    input.focus({ preventScroll: true });
    busy = false;
  }
}

async function sendWorkflowMessage(text, runId) {
  assertWorkflowChatReady();
  queuedWorkflowRunId = runId;
  await sendMessage(text);
}

function assertWorkflowChatReady() {
  if (busy) throw new Error("Wait for the current chat response before running a workflow.");
  if (!selectedProvider || !providerConfigs[selectedProvider]?.enabled) {
    throw new Error("Enable a provider before running a workflow.");
  }
  if (!selectedModel) throw new Error("Select a model before running a workflow.");
}

form.addEventListener("submit", event => {
  event.preventDefault();
  sendMessage(input.value);
});

input.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

function useSuggestion(text) {
  sendMessage(text);
}

async function initialize() {
  try {
    await refreshProviderStatus();
    currentConversationId = null;
    setChatDocument(null);
    messages.replaceChildren();
    welcome.style.display = "block";
    await refreshHistory();
  } catch (error) {
    console.error(error);
    alert("Could not initialize conversation history: " + error.message);
  }
}

initialize();

const chatNav = document.getElementById("chat-nav");
const usageNav = document.getElementById("usage-nav");
const toolsNav = document.getElementById("tools-nav");
const filesNav = document.getElementById("files-nav");
const toolsPage = document.getElementById("tools-page");
const filesPage = document.getElementById("files-page");
const usagePage = document.getElementById("usage-page");
const conversationPage = document.getElementById("conversation");
const composerArea = document.querySelector(".composer-area");
const breadcrumb = document.querySelector(".breadcrumb");

async function showUsage() {
  conversationPage.style.display = "none";
  composerArea.style.display = "none";
  toolsPage.style.display = "none";
  filesPage.style.display = "none";
  usagePage.style.display = "block";

  chatNav.classList.remove("active");
  toolsNav.classList.remove("active");
  usageNav.classList.add("active");
  breadcrumb.innerHTML = "Usage";

  await refreshUsage();
}

function showChat() {
  usagePage.style.display = "none";
  toolsPage.style.display = "none";
  filesPage.style.display = "none";
  conversationPage.style.display = "flex";
  composerArea.style.display = "";

  usageNav.classList.remove("active");
  toolsNav.classList.remove("active");
  chatNav.classList.add("active");
  breadcrumb.innerHTML = "Chat";

  refreshHistory();
}

function updateResetCountdowns() {
  document.querySelectorAll(".usage-reset").forEach(cell => {
    const duration = cell.dataset.duration;
    const updatedAt = Date.parse(cell.dataset.updated);

    if (!duration || !Number.isFinite(updatedAt)) {
      cell.textContent = "Not exposed";
      return;
    }

    const match = duration.match(/(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?/);

    if (!match || !match[0]) {
      cell.textContent = duration;
      return;
    }

    const seconds = Number(match[1] || 0) * 3600
      + Number(match[2] || 0) * 60
      + Number(match[3] || 0);

    const remaining = Math.max(0, Math.ceil(
      seconds - (Date.now() - updatedAt) / 1000
    ));

    if (remaining === 0) {
      cell.textContent = "Reset window elapsed";
    } else {
      const hours = Math.floor(remaining / 3600);
      const minutes = Math.floor((remaining % 3600) / 60);
      const secs = remaining % 60;

      const parts = [];
      if (hours) parts.push(`${hours}h`);
      if (hours || minutes) parts.push(`${minutes}m`);
      parts.push(`${secs.toString().padStart(2, "0")}s`);

      cell.textContent = parts.join(" ");
    }
  });
}

setInterval(updateResetCountdowns, 1000);

async function refreshUsage() {
  const summary = document.getElementById("usage-summary");
  const rows = document.getElementById("usage-rows");
  const providerStatus = document.getElementById("provider-status");

  summary.textContent = "Refreshing live usage...";
  rows.innerHTML = "";

  try {
    const refreshResponse = await fetch("/api/usage/refresh", {
      method: "POST"
    });

    if (!refreshResponse.ok) {
      const error = await refreshResponse.json();
      throw new Error(error.detail || "Could not refresh provider usage");
    }

    const response = await fetch("/api/usage");
    if (!response.ok) throw new Error("Could not load usage data");

    const result = await response.json();
    const data = Array.isArray(result.daily) ? result.daily : [];
    const turns = Array.isArray(result.turns) ? result.turns : [];

    const totalTokens = data.reduce(
      (sum, item) => sum + (item.tokens_used || 0), 0
    );

    const knownRemaining = data
      .filter(item => item.requests_remaining !== null)
      .reduce((sum, item) => sum + item.requests_remaining, 0);

    const knownModels = data.filter(
      item => item.requests_remaining !== null
    ).length;

    const totalTurns = turns.reduce(
      (sum, item) => sum + item.turns, 0
    );

    const averageTokens = totalTurns
      ? Math.round(turns.reduce(
          (sum, item) => sum + item.total_tokens, 0
        ) / totalTurns)
      : null;

    summary.innerHTML = `
      <div class="usage-card">
        <span>Models tracked</span>
        <strong>${data.length}</strong>
      </div>
      <div class="usage-card">
        <span>Known requests remaining</span>
        <strong>${knownModels ? knownRemaining.toLocaleString() : "—"}</strong>
      </div>
      <div class="usage-card">
        <span>Total tokens recorded today</span>
        <strong>${totalTokens.toLocaleString()}</strong>
      </div>
      <div class="usage-card">
        <span>Average tokens per turn</span>
        <strong>${averageTokens === null ? "—" : averageTokens.toLocaleString()}</strong>
      </div>
      <div class="usage-card">
        <span>Turns recorded</span>
        <strong>${totalTurns.toLocaleString()}</strong>
      </div>
    `;

    function isDailyLimitReached(item) {
      const checks = [
        [item.rpd_used, item.rpd_limit],
        [item.tpd_used, item.tpd_limit]
      ].filter(([used, limit]) =>
        used !== null && used !== undefined &&
        limit !== null && limit !== undefined
      );

      return checks.length > 0 &&
        checks.some(([used, limit]) => Number(used) >= Number(limit));
    }

    function hasKnownDailyLimit(item) {
      return (
        item.rpd_limit !== null && item.rpd_limit !== undefined
      ) || (
        item.tpd_limit !== null && item.tpd_limit !== undefined
      );
    }

    const providerGroups = {};
    data.forEach(item => {
      (providerGroups[item.provider] ||= []).push(item);
    });

    const providerLabels = {
      gemini: "Google Gemini",
      groq: "Groq",
      openrouter: "OpenRouter"
    };

    providerStatus.innerHTML = "";

    ["gemini", "groq", "openrouter"].forEach(providerId => {
      const models = providerGroups[providerId] || [];
      const card = document.createElement("div");
      card.className = "provider-status-card";

      const header = document.createElement("div");
      header.className = "provider-status-header";

      const heading = document.createElement("strong");
      heading.textContent = providerLabels[providerId];
      header.appendChild(heading);

      const detail = document.createElement("p");
      detail.className = "provider-status-detail";

      const status = document.createElement("span");
      status.className = "provider-status-value";

      if (providerId === "openrouter") {
        const freeModels = models.filter(item =>
          item.model.endsWith(":free")
        );

        if (!freeModels.length) {
          status.textContent = "Unknown";
          detail.textContent = "No free-model quota data recorded yet.";
        } else {
          const limits = freeModels
            .map(item => item.rpd_limit)
            .filter(value => value !== null && value !== undefined)
            .map(Number);

          const limit = limits.length ? Math.max(...limits) : null;
          const used = freeModels.reduce(
            (sum, item) => sum + Number(item.rpd_used || 0), 0
          );

          if (limit === null) {
            status.textContent = "Limit not exposed";
            detail.textContent =
              `${used.toLocaleString()} free-model requests recorded today.`;
          } else {
            const remaining = Math.max(0, limit - used);
            status.textContent = remaining > 0
              ? "Available"
              : "Daily limit reached";
            detail.textContent =
              `${used.toLocaleString()} / ${limit.toLocaleString()} shared free-model requests today · ${remaining.toLocaleString()} remaining`;
          }
        }
      } else {
        const knownModels = models.filter(hasKnownDailyLimit);
        const availableModels = knownModels.filter(
          item => !isDailyLimitReached(item)
        );

        if (!knownModels.length) {
          status.textContent = "Unknown";
          detail.textContent = models.length
            ? "No model daily limits are available to determine status."
            : "No usage data recorded for this provider yet.";
        } else {
          status.textContent = availableModels.length
            ? "Below tracked limits"
            : "Tracked limits reached";
          detail.textContent = "Model-level limits. Your provider account may have additional limits.";
        }
      }

      status.classList.add("provider-status-value");
      status.classList.toggle(
        "status-available",
        status.textContent === "Available"
      );
      status.classList.toggle(
        "status-unavailable",
        status.textContent === "Unavailable" ||
        status.textContent === "Daily limit reached"
      );

      header.appendChild(status);
      card.appendChild(header);
      card.appendChild(detail);
      providerStatus.appendChild(card);
    });

    function quotaText(used, limit) {
      if (used === null || used === undefined) return "—";
      const usage = Number(used).toLocaleString();
      return limit === null || limit === undefined
        ? `${usage} / —`
        : `${usage} / ${Number(limit).toLocaleString()}`;
    }

    data.forEach(item => {
      const provider = providerConfigs[item.provider];
      const providerName = provider?.name || item.provider;
      const modelInfo = provider?.models?.find(model => model.id === item.model);
      const modelNameOverrides = {
        "openai/gpt-oss-120b": "GPT OSS 120B",
        "nvidia/nemotron-3.5-super-vl:free": "Nemotron 3.5 Super VL",
        "gemini-3.5-flash-lite": "Gemini 3.5 Flash Lite",
        "gemma-4-26b-a4b-it": "Gemma 4 26B A4B IT"
      };
      const modelName = modelNameOverrides[item.model] || modelInfo?.name || item.model;

      const rpm = quotaText(item.rpm_used, item.rpm_limit);
      const tpm = quotaText(item.tpm_used, item.tpm_limit);
      const rpd = quotaText(item.rpd_used, item.rpd_limit);
      const tpd = quotaText(item.tpd_used, item.tpd_limit);

      const modelTurns = turns.find(turn =>
        turn.provider === item.provider && turn.model === item.model
      );

      const turnCount = modelTurns ? modelTurns.turns : 0;
      const modelAverage = modelTurns
        ? Math.round(modelTurns.total_tokens / turnCount)
        : null;

      const average = modelAverage === null
        ? "—"
        : `${modelAverage.toLocaleString()} (${turnCount} ${turnCount === 1 ? "turn" : "turns"})`;

      const card = document.createElement("article");
      card.className = "usage-model-card";

      const modelStatus = hasKnownDailyLimit(item)
        ? (isDailyLimitReached(item) ? "Tracked limit reached" : "Below tracked limits")
        : "Limit unknown";

      card.innerHTML = `
        <div class="usage-model-header">
          <div class="usage-model-identity">
            <span class="usage-model-provider"></span>
            <strong class="usage-model-name"></strong>
          </div>
          <span class="usage-model-status"></span>
        </div>
        <div class="usage-model-metrics"></div>
        <div class="usage-model-footer">
          <div class="usage-model-average">
            <span>Average tokens / turn</span>
            <strong></strong>
          </div>
          <div class="usage-model-reset">
            <span>Next reset</span>
            <strong class="usage-reset"></strong>
          </div>
        </div>
      `;

      card.querySelector(".usage-model-provider").textContent = providerName;
      card.querySelector(".usage-model-name").textContent = modelName;

      const statusBadge = card.querySelector(".usage-model-status");
      statusBadge.textContent = modelStatus;
      statusBadge.classList.add(
        modelStatus === "Below tracked limits" ? "status-available" :
        modelStatus === "Tracked limit reached" ? "status-unavailable" :
        "status-unknown"
      );

      const metrics = [
        ["RPM", rpm, "Last 60 seconds"],
        ["TPM", tpm, "Last 60 seconds"],
        ["RPD", rpd, "Today"],
        ["TPD", tpd, "Today"]
      ];

      const metricsContainer = card.querySelector(".usage-model-metrics");
      metrics.forEach(([label, value, period]) => {
        const metric = document.createElement("div");
        metric.className = "usage-model-metric";
        const heading = document.createElement("span");
        heading.textContent = label;
        const amount = document.createElement("strong");
        amount.textContent = value;
        const caption = document.createElement("small");
        caption.textContent = period + " · " + (item.quota_sources?.[label.toLowerCase()] || "Limit unknown");
        metric.append(heading, amount, caption);
        metricsContainer.appendChild(metric);
      });

      card.querySelector(".usage-model-average strong").textContent = average;

      const resetCell = card.querySelector(".usage-reset");
      resetCell.dataset.duration = item.requests_reset || "";
      resetCell.dataset.updated = item.updated_at || "";

      rows.appendChild(card);
    });

    updateResetCountdowns();

  } catch (error) {
    summary.textContent = "Could not refresh usage: " + error.message;
  }
}
chatNav.addEventListener("click", showChat);
filesNav.addEventListener("click", showFiles);
usageNav.addEventListener("click", showUsage);
toolsNav.addEventListener("click", showTools);

document.querySelectorAll("#mobile-navigation button[data-page]").forEach(button => {
  button.addEventListener("click", () => {
    const page = button.dataset.page;
    const navigation = {
      chat: chatNav,
      tools: toolsNav,
      files: filesNav,
      usage: usageNav
    };

    navigation[page]?.click();

    document.querySelectorAll("#mobile-navigation button").forEach(item => {
      const active = item === button;
      item.classList.toggle("active", active);
      item.setAttribute("aria-current", active ? "page" : "false");
    });
  });
});

document.getElementById("refresh-usage")
  .addEventListener("click", refreshUsage);
document.getElementById("refresh-tools")
  .addEventListener("click", refreshTools);

const settingsDialog = document.getElementById("settings-dialog");
let preferencesRevision = "";

document.getElementById("settings-button").addEventListener("click", async () => {
  const status = document.getElementById("preferences-status");
  status.textContent = "Loading settings...";
  settingsDialog.showModal();
  try {
    const response = await fetch("/api/preferences", {cache: "no-store"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not load settings.");
    document.getElementById("response-verbosity").value =
      data.preferences.response_verbosity;
    preferencesRevision = data.revision;
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message;
  }
});

async function savePreferences(reset = false) {
  const status = document.getElementById("preferences-status");
  status.textContent = "Saving...";
  try {
    const response = await fetch(
      reset ? "/api/preferences/reset" : "/api/preferences",
      {
        method: reset ? "POST" : "PUT",
        headers: {
          ...(reset ? {} : {"Content-Type": "application/json"}),
          "If-Match": preferencesRevision
        },
        ...(!reset ? {
          body: JSON.stringify({
            version: 1,
            preferences: {
              response_verbosity:
                document.getElementById("response-verbosity").value
            }
          })
        } : {})
      }
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not save settings.");
    preferencesRevision = data.revision;
    document.getElementById("response-verbosity").value =
      data.preferences.response_verbosity;
    status.textContent = "Settings saved.";
  } catch (error) {
    status.textContent = error.message;
  }
}

document.getElementById("save-preferences")
  .addEventListener("click", () => savePreferences());
document.getElementById("reset-preferences")
  .addEventListener("click", () => savePreferences(true));

const workflowEditor = document.getElementById("workflow-editor");
const workflowEditorForm = document.getElementById("workflow-editor-form");
const workflowSteps = document.getElementById("workflow-steps");
const workflowParameters = document.getElementById("workflow-parameters");
const workflowStatus = document.getElementById("workflow-status");
const workflowRunDialog = document.getElementById("workflow-run-dialog");
const workflowRunForm = document.getElementById("workflow-run-form");

async function loadWorkflowCapabilities() {
  const response = await fetch("/api/apps", {cache: "no-store"});
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "Could not load apps.");
  workflowCapabilities = data;
}

function addWorkflowParameter(parameter = {}) {
  const row = document.createElement("div");
  row.className = "workflow-parameter-row";
  row.innerHTML = `
    <label>Input ID <input data-field="id" pattern="[a-z][a-z0-9_-]{0,39}"
      maxlength="40" required></label>
    <label>Label <input data-field="label" maxlength="80" required></label>
    <label>Type <select data-field="type">
      <option value="string">Text</option><option value="integer">Whole number</option>
      <option value="number">Number</option><option value="boolean">Yes / no</option>
    </select></label>
    <label><input data-field="required" type="checkbox"> Required</label>
    <button type="button" class="refresh-usage" data-remove>Remove</button>
  `;
  row.querySelector('[data-field="id"]').value = parameter.id || "";
  row.querySelector('[data-field="label"]').value = parameter.label || "";
  row.querySelector('[data-field="type"]').value = parameter.type || "string";
  row.querySelector('[data-field="required"]').checked =
    parameter.required ?? true;
  row.querySelector("[data-remove]").addEventListener("click", () => row.remove());
  workflowParameters.append(row);
}

function selectedWorkflowStepIds(exceptRow) {
  return [...workflowSteps.querySelectorAll(".workflow-step-row")]
    .filter(row => row !== exceptRow)
    .map(row => row.querySelector('[data-field="id"]').value.trim())
    .filter(Boolean);
}

function stepCapability(row) {
  const id = row.querySelector('[data-field="capability"]').value;
  return workflowCapabilities.flatMap(app => app.capabilities)
    .find(capability => capability.id === id);
}

function refreshWorkflowStepChoices() {
  const rows = [...workflowSteps.querySelectorAll(".workflow-step-row")];
  rows.forEach((row, index) => {
    const earlierRows = rows.slice(0, index);
    const dependencies = row.querySelector('[data-field="dependencies"]');
    const oldDependencies = new Set(
      [...dependencies.selectedOptions].map(option => option.value)
    );
    dependencies.replaceChildren();
    earlierRows.forEach(previous => {
      const stepId = previous.querySelector('[data-field="id"]').value.trim();
      if (!stepId) return;
      const option = new Option(stepId, stepId);
      option.selected = oldDependencies.has(stepId);
      dependencies.append(option);
    });

    row.querySelectorAll(".workflow-mapping-row").forEach(mapping => {
      const source = mapping.querySelector('[data-field="source"]');
      const oldSource = source.value;
      source.replaceChildren(new Option("Choose a prior step", ""));
      earlierRows.forEach(previous => {
        const stepId = previous.querySelector('[data-field="id"]').value.trim();
        if (stepId) source.append(new Option(stepId, stepId));
      });
      source.value = oldSource;
    });
  });
}

function addWorkflowMapping(row, mapping = {}) {
  const entry = document.createElement("div");
  entry.className = "workflow-mapping-row";
  const target = document.createElement("select");
  target.dataset.field = "target";
  target.setAttribute("aria-label", "Capability input");
  const capability = stepCapability(row);
  const properties = capability?.input_schema?.properties || {};
  Object.entries(properties)
    .filter(([, schema]) => schema.type === "string")
    .forEach(([name]) => target.append(new Option(name, name)));
  target.value = mapping.target || target.options[0]?.value || "";

  const source = document.createElement("select");
  source.dataset.field = "source";
  source.setAttribute("aria-label", "Earlier step output");
  source.append(new Option("Choose a prior step", ""));
  selectedWorkflowStepIds(row).forEach(id => source.append(new Option(id, id)));
  source.value = mapping.from_step || "";

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "refresh-usage";
  remove.textContent = "Remove mapping";
  remove.addEventListener("click", () => entry.remove());
  entry.append(target, source, remove);
  row.querySelector(".workflow-mappings").append(entry);
  refreshWorkflowStepChoices();
}

function nextWorkflowStepId() {
  const existing = new Set(
    [...workflowSteps.querySelectorAll('[data-field="id"]')]
      .map(input => input.value.trim())
  );
  let suffix = workflowSteps.children.length + 1;
  while (existing.has(`step-${suffix}`)) suffix++;
  return `step-${suffix}`;
}

function addWorkflowStep(step = {}) {
  const row = document.createElement("article");
  row.className = "workflow-step-row";
  const heading = document.createElement("h4");
  heading.textContent = "Workflow step";
  const fields = document.createElement("div");
  fields.className = "workflow-step-fields";
  fields.innerHTML = `
    <label>Step ID <input data-field="id" pattern="[a-z][a-z0-9_-]{0,39}"
      maxlength="40" required></label>
    <label>Capability <select data-field="capability" required></select></label>
    <label>What should this step do?
      <textarea data-field="instruction" maxlength="2000" rows="3" required></textarea>
    </label>
    <label>Fixed capability inputs (optional JSON)
      <textarea data-field="inputs" rows="2">{}</textarea>
    </label>
    <label>Depends on <select data-field="dependencies" multiple></select></label>
  `;
  row.append(heading, fields);
  const mappingsTitle = document.createElement("strong");
  mappingsTitle.textContent = "Use an earlier step's result as an input";
  const mappings = document.createElement("div");
  mappings.className = "workflow-mappings";
  const addMapping = document.createElement("button");
  addMapping.type = "button";
  addMapping.className = "refresh-usage";
  addMapping.textContent = "Add output mapping";
  addMapping.addEventListener("click", () => addWorkflowMapping(row));
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "refresh-usage";
  remove.textContent = "Remove step";
  remove.addEventListener("click", () => {
    row.remove();
    refreshWorkflowStepChoices();
  });
  row.append(mappingsTitle, mappings, addMapping, remove);

  const capabilitySelect = row.querySelector('[data-field="capability"]');
  workflowCapabilities.forEach(app => {
    const group = document.createElement("optgroup");
    group.label = app.name;
    app.capabilities.filter(capability => capability.workflow_supported)
      .forEach(capability => {
        group.append(new Option(
          `${capability.name}${capability.requires_approval ? " · approval required" : ""}`,
          capability.id
        ));
      });
    if (group.children.length) capabilitySelect.append(group);
  });
  row.querySelector('[data-field="id"]').value =
    step.id || nextWorkflowStepId();
  row.querySelector('[data-field="instruction"]').value =
    step.instruction || "";
  row.querySelector('[data-field="inputs"]').value =
    JSON.stringify(step.inputs || {}, null, 2);
  row.querySelector('[data-field="capability"]').value =
    step.capability_id || capabilitySelect.querySelector("option")?.value || "";
  row.querySelector('[data-field="capability"]')
    .addEventListener("change", () => {
      row.querySelector(".workflow-mappings").replaceChildren();
    });
  const dependencies = row.querySelector('[data-field="dependencies"]');
  (step.depends_on || []).forEach(id => {
    dependencies.append(new Option(id, id, true, true));
  });
  workflowSteps.append(row);
  refreshWorkflowStepChoices();
  Object.entries(step.mappings || {}).forEach(([target, value]) => {
    addWorkflowMapping(row, {
      target,
      from_step: value.from_step,
    });
  });
}

function readWorkflowDefinition() {
  const parameters = [...workflowParameters.children].map(row => ({
    id: row.querySelector('[data-field="id"]').value.trim(),
    label: row.querySelector('[data-field="label"]').value.trim(),
    type: row.querySelector('[data-field="type"]').value,
    required: row.querySelector('[data-field="required"]').checked
  }));
  const steps = [...workflowSteps.querySelectorAll(".workflow-step-row")]
    .map(row => {
      let inputs;
      try {
        inputs = JSON.parse(row.querySelector('[data-field="inputs"]').value || "{}");
      } catch {
        throw new Error("Fixed capability inputs must be valid JSON.");
      }
      if (!inputs || typeof inputs !== "object" || Array.isArray(inputs)) {
        throw new Error("Fixed capability inputs must be a JSON object.");
      }
      const mappings = {};
      row.querySelectorAll(".workflow-mapping-row").forEach(mapping => {
        const target = mapping.querySelector('[data-field="target"]').value;
        const source = mapping.querySelector('[data-field="source"]').value;
        if (!target || !source) throw new Error("Complete each output mapping.");
        if (mappings[target]) throw new Error("Each capability input can have one mapping.");
        mappings[target] = {from_step: source};
      });
      const dependencies = [
        ...row.querySelector('[data-field="dependencies"]').selectedOptions
      ].map(option => option.value);
      Object.values(mappings).forEach(mapping => {
        if (!dependencies.includes(mapping.from_step)) {
          dependencies.push(mapping.from_step);
        }
      });
      return {
        id: row.querySelector('[data-field="id"]').value.trim(),
        capability_id: row.querySelector('[data-field="capability"]').value,
        instruction: row.querySelector('[data-field="instruction"]').value.trim(),
        depends_on: dependencies,
        inputs,
        mappings
      };
    });
  return {
    version: 1,
    name: document.getElementById("workflow-name").value.trim(),
    description: document.getElementById("workflow-description").value.trim(),
    parameters,
    steps
  };
}

async function openWorkflowEditor(workflow = null) {
  const status = document.getElementById("workflow-editor-status");
  status.textContent = "Loading capabilities...";
  try {
    await loadWorkflowCapabilities();
    editingWorkflow = workflow;
    workflowEditorForm.reset();
    workflowParameters.replaceChildren();
    workflowSteps.replaceChildren();
    document.getElementById("workflow-editor-heading").textContent =
      workflow ? "Edit workflow" : "New workflow";
    document.getElementById("workflow-name").value =
      workflow?.definition.name || "";
    document.getElementById("workflow-description").value =
      workflow?.definition.description || "";
    (workflow?.definition.parameters || []).forEach(addWorkflowParameter);
    (workflow?.definition.steps || []).forEach(addWorkflowStep);
    if (!workflow) addWorkflowStep();
    status.textContent = "";
    workflowEditor.showModal();
  } catch (error) {
    status.textContent = error.message;
    workflowEditor.showModal();
  }
}

async function refreshWorkflows() {
  const list = document.getElementById("workflow-list");
  if (!list) return;
  list.textContent = "Loading workflows...";
  workflowStatus.textContent = "";
  try {
    const [workflowResponse, runResponse] = await Promise.all([
      fetch("/api/workflows", {cache: "no-store"}),
      fetch("/api/workflow-runs", {cache: "no-store"})
    ]);
    const workflows = await workflowResponse.json();
    const runs = await runResponse.json();
    if (!workflowResponse.ok || !runResponse.ok) {
      throw new Error(workflows.detail || runs.detail || "Could not load workflows.");
    }
    const latestRuns = new Map();
    runs.forEach(run => {
      if (!latestRuns.has(run.workflow_id)) latestRuns.set(run.workflow_id, run);
    });
    list.replaceChildren();
    if (!workflows.length) {
      list.textContent = "No saved workflows yet.";
      return;
    }
    workflows.forEach(workflow => {
      const card = document.createElement("article");
      card.className = "saved-workflow-card";
      const title = document.createElement("h3");
      title.textContent = workflow.definition.name;
      const description = document.createElement("p");
      description.textContent = workflow.definition.description
        || `${workflow.definition.steps.length} steps`;
      const run = latestRuns.get(workflow.id);
      if (run) {
        const runStatus = document.createElement("small");
        runStatus.textContent = `Latest run: ${run.status.replaceAll("_", " ")}`;
        card.append(title, description, runStatus);
      } else {
        card.append(title, description);
      }
      const actions = document.createElement("div");
      actions.className = "workflow-actions";
      const button = (label, action) => {
        const control = document.createElement("button");
        control.type = "button";
        control.className = "refresh-usage";
        control.textContent = label;
        control.addEventListener("click", action);
        actions.append(control);
      };
      button("Run", () => openWorkflowRun(workflow));
      if (run && ["queued", "paused"].includes(run.status)) {
        button(run.status === "queued" ? "Continue" : "Resume",
          () => resumeWorkflow(run));
      }
      button("Edit", () => openWorkflowEditor(workflow));
      button("Clone", () => cloneWorkflow(workflow));
      button("Delete", () => removeWorkflow(workflow));
      card.append(actions);
      list.append(card);
    });
    const savedIds = new Set(workflows.map(workflow => workflow.id));
    runs.filter(run =>
      !savedIds.has(run.workflow_id)
      && ["queued", "running", "waiting_for_approval", "paused"]
        .includes(run.status)
    ).forEach(run => {
      const card = document.createElement("article");
      card.className = "saved-workflow-card";
      const title = document.createElement("h3");
      title.textContent = `${run.workflow_name} · saved definition removed`;
      const status = document.createElement("p");
      status.textContent =
        `Run status: ${run.status.replaceAll("_", " ")}. Its definition snapshot is retained.`;
      const actions = document.createElement("div");
      actions.className = "workflow-actions";
      const open = document.createElement("button");
      open.type = "button";
      open.className = "refresh-usage";
      open.textContent = "Open conversation";
      open.addEventListener("click", () => openConversation(run.conversation_id));
      actions.append(open);
      if (["queued", "paused"].includes(run.status)) {
        const resume = document.createElement("button");
        resume.type = "button";
        resume.className = "refresh-usage";
        resume.textContent = "Resume";
        resume.addEventListener("click", () => resumeWorkflow(run));
        actions.append(resume);
      }
      card.append(title, status, actions);
      list.append(card);
    });
  } catch (error) {
    list.textContent = "Could not load workflows: " + error.message;
  }
}

async function cloneWorkflow(workflow) {
  const definition = structuredClone(workflow.definition);
  definition.name = `${definition.name} copy`.slice(0, 80);
  try {
    const response = await fetch("/api/workflows", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(definition)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not clone workflow.");
    await refreshWorkflows();
  } catch (error) {
    workflowStatus.textContent = error.message;
  }
}

async function removeWorkflow(workflow) {
  if (!confirm(`Delete the workflow "${workflow.definition.name}"?`)) return;
  try {
    const response = await fetch(`/api/workflows/${workflow.id}`, {
      method: "DELETE"
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not delete workflow.");
    await refreshWorkflows();
  } catch (error) {
    workflowStatus.textContent = error.message;
  }
}

async function openWorkflowRun(workflow) {
  activeWorkflowRun = workflow;
  const fields = document.getElementById("workflow-run-fields");
  fields.replaceChildren();
  document.getElementById("workflow-run-heading").textContent =
    `Run ${workflow.definition.name}`;
  workflow.definition.parameters.forEach(parameter => {
    const label = document.createElement("label");
    label.textContent = parameter.label;
    const control = document.createElement("input");
    control.dataset.parameter = parameter.id;
    if (parameter.type === "boolean") {
      control.type = "checkbox";
    } else {
      control.required = parameter.required;
      control.type = parameter.type === "string" ? "text" : "number";
      if (parameter.type === "string") control.maxLength = 4000;
      if (parameter.type === "integer") control.step = "1";
      if (parameter.type === "number") control.step = "any";
    }
    label.append(control);
    fields.append(label);
  });
  document.getElementById("workflow-run-status").textContent = "";
  workflowRunDialog.showModal();
}

async function startWorkflowRun(workflow, inputs) {
  const status = document.getElementById("workflow-run-status");
  status.textContent = "Starting workflow...";
  try {
    assertWorkflowChatReady();
    const response = await fetch(`/api/workflows/${workflow.id}/run`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({inputs})
    });
    const run = await response.json();
    if (!response.ok) throw new Error(run.detail || "Could not start workflow.");
    workflowRunDialog.close();
    await openConversation(run.conversation_id);
    await sendWorkflowMessage(run.prompt, run.run_id);
    await refreshWorkflows();
  } catch (error) {
    status.textContent = error.message;
  }
}

async function resumeWorkflow(run) {
  try {
    const response = await fetch(`/api/workflow-runs/${run.run_id}`, {
      cache: "no-store"
    });
    const current = await response.json();
    if (!response.ok) throw new Error(current.detail || "Could not load workflow run.");
    if (!["queued", "paused"].includes(current.status)) {
      throw new Error("This workflow run is not ready to resume.");
    }
    assertWorkflowChatReady();
    await openConversation(current.conversation_id);
    await sendWorkflowMessage("Resume the saved workflow.", current.run_id);
    await refreshWorkflows();
  } catch (error) {
    workflowStatus.textContent = error.message;
  }
}

document.getElementById("create-workflow")
  .addEventListener("click", () => openWorkflowEditor());
document.getElementById("add-workflow-parameter")
  .addEventListener("click", () => addWorkflowParameter());
document.getElementById("add-workflow-step")
  .addEventListener("click", () => addWorkflowStep());
document.getElementById("close-workflow-editor")
  .addEventListener("click", () => workflowEditor.close());
document.getElementById("close-workflow-run")
  .addEventListener("click", () => workflowRunDialog.close());

workflowSteps.addEventListener("input", refreshWorkflowStepChoices);

workflowEditorForm.addEventListener("submit", async event => {
  event.preventDefault();
  const status = document.getElementById("workflow-editor-status");
  status.textContent = "Saving...";
  try {
    const definition = readWorkflowDefinition();
    const editing = editingWorkflow;
    const response = await fetch(
      editing ? `/api/workflows/${editing.id}` : "/api/workflows",
      {
        method: editing ? "PUT" : "POST",
        headers: {
          "Content-Type": "application/json",
          ...(editing ? {"If-Match": editing.revision} : {})
        },
        body: JSON.stringify(definition)
      }
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not save workflow.");
    workflowEditor.close();
    await refreshWorkflows();
  } catch (error) {
    status.textContent = error.message;
  }
});

workflowRunForm.addEventListener("submit", event => {
  event.preventDefault();
  const inputs = {};
  for (const control of workflowRunForm.querySelectorAll("[data-parameter]")) {
    const parameter = activeWorkflowRun.definition.parameters.find(
      item => item.id === control.dataset.parameter
    );
    if (parameter.type === "boolean") {
      inputs[parameter.id] = control.checked;
    } else if (control.value !== "") {
      const value = parameter.type === "string"
        ? control.value : Number(control.value);
      if (parameter.type === "integer" && !Number.isInteger(value)) {
        control.setCustomValidity("Enter a whole number.");
        control.reportValidity();
        control.setCustomValidity("");
        return;
      }
      if (parameter.type === "number" && !Number.isFinite(value)) {
        control.setCustomValidity("Enter a valid number.");
        control.reportValidity();
        control.setCustomValidity("");
        return;
      }
      inputs[parameter.id] = value;
    }
  }
  startWorkflowRun(activeWorkflowRun, inputs);
});


async function refreshTools() {
  const summary = document.getElementById("tools-summary");
  const list = document.getElementById("tools-list");
  summary.textContent = "Loading apps...";
  list.innerHTML = "";

  try {
    const response = await fetch("/api/tools");
    if (!response.ok) throw new Error("Could not load available apps");
    const tools = await response.json();
    summary.textContent = "";
    list.replaceChildren();
    if (!tools.length) {
      list.textContent = "No apps or capabilities are currently available.";
      return;
    }
    for (const [group, members] of groupTools(tools)) {
      const section = document.createElement("details");
      section.className = "capability-group";
      const heading = document.createElement("summary");
      heading.textContent = `${group} · ${members.length} capabilities`;
      section.append(heading);
      list.append(section);
      members.forEach(tool => {
        const card = document.createElement("details");
        card.className = "tool-card";

        const header = document.createElement("summary");
        header.className = "tool-card-header";

        const name = document.createElement("strong");
        name.className = "tool-name";
        name.textContent = tool.name.replace(/^mcp_/, "").replaceAll("_", " ");

        const source = document.createElement("span");
        source.className = `tool-source ${tool.source === "MCP" ? "mcp" : "builtin"}`;
        source.textContent = tool.source;
        header.append(name, source);

        const properties = tool.parameters?.properties || {};
        const required = tool.parameters?.required || [];
        const parameterArea = document.createElement("div");
        parameterArea.className = "tool-parameters";

        if (Object.keys(properties).length) {
          const title = document.createElement("span");
          title.className = "tool-parameters-title";
          title.textContent = "Inputs";
          parameterArea.appendChild(title);
        } else {
          const empty = document.createElement("span");
          empty.className = "tool-parameters-title";
          empty.textContent = "No inputs";
          parameterArea.appendChild(empty);
        }

        const controls = {};

        Object.entries(properties).forEach(([key, parameter]) => {
          const field = document.createElement("label");
          field.className = "tool-test-field";

          const label = document.createElement("span");
          label.textContent = `${key}${required.includes(key) ? " *" : ""}`;

          let control;
          if (Array.isArray(parameter.enum)) {
            control = document.createElement("select");
            parameter.enum.forEach(value => {
              const option = document.createElement("option");
              option.value = String(value);
              option.textContent = String(value);
              control.appendChild(option);
            });
          } else if (parameter.type === "boolean") {
            control = document.createElement("input");
            control.type = "checkbox";
          } else {
            control = document.createElement("input");
            control.type = ["integer", "number"].includes(parameter.type) ? "number" : "text";
            if (parameter.type === "integer") control.step = "1";
            if (parameter.type === "number") control.step = "any";
            control.placeholder = parameter.description || `Enter ${key}`;
          }

          control.name = key;
          control.required = required.includes(key);
          if (parameter.default !== undefined && parameter.type !== "boolean") {
            control.value = String(parameter.default);
          }

          field.append(label, control);
          parameterArea.appendChild(field);
          controls[key] = { control, schema: parameter };
        });

        const runButton = document.createElement("button");
        runButton.type = "button";
        runButton.className = "tool-run-button";
        runButton.textContent = "Test capability";

        const result = document.createElement("pre");
        result.className = "tool-run-result";
        result.hidden = true;

        runButton.addEventListener("click", async () => {
          const args = {};

          for (const [key, entry] of Object.entries(controls)) {
            const { control, schema } = entry;
            const raw = control.type === "checkbox" ? control.checked : control.value;

            if (control.required && raw === "") {
              control.reportValidity();
              return;
            }

            if (schema.type === "boolean") {
              args[key] = raw;
            } else if (raw !== "") {
              if (schema.type === "integer") {
                const value = Number(raw);
                if (!Number.isInteger(value)) {
                  control.setCustomValidity("Enter a whole number.");
                  control.reportValidity();
                  control.setCustomValidity("");
                  return;
                }
                args[key] = value;
              } else if (schema.type === "number") {
                const value = Number(raw);
                if (!Number.isFinite(value)) return;
                args[key] = value;
              } else {
                args[key] = raw;
              }
            }
          }

          runButton.disabled = true;
          runButton.textContent = "Running...";
          result.hidden = false;
          result.textContent = "Executing...";
          result.classList.remove("error");

          try {
            const response = await fetch(
              `/api/tools/${encodeURIComponent(tool.name)}/run`,
              {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(args)
              }
            );
            const payload = await response.json();
            if (!response.ok) throw new Error(payload.detail || "Tool execution failed");
            result.textContent = payload.result ?? "Completed successfully.";
          } catch (error) {
            result.textContent = error.message;
            result.classList.add("error");
          } finally {
            runButton.disabled = false;
            runButton.textContent = "Test capability";
          }
        });

        card.append(header, parameterArea, runButton, result);
        section.appendChild(card);
      });
    }
  } catch (error) {
    summary.textContent = "Could not load apps: " + error.message;
    list.textContent = "Check that the application and connected capability server are running.";
  }
}
async function showTools() {
  conversationPage.style.display = "none";
  composerArea.style.display = "none";
  usagePage.style.display = "none";
  filesPage.style.display = "none";
  toolsPage.style.display = "block";

  chatNav.classList.remove("active");
  usageNav.classList.remove("active");
  toolsNav.classList.add("active");
  breadcrumb.innerHTML = "Tools";

  await Promise.all([refreshTools(), refreshWorkflows()]);
}



let currentFilesPath = "";
let folderRequest = 0;
let previewRequest = 0;


async function loadFiles(path = currentFilesPath) {
  const request = ++folderRequest;
  previewRequest++;
  const list = document.getElementById("files-list");
  const breadcrumb = document.getElementById("files-breadcrumb");
  const upButton = document.getElementById("files-up");
  const preview = document.getElementById("file-preview");
  const endpoint = "/api/documents";

  list.textContent = "Loading...";
  upButton.disabled = true;
  preview.innerHTML = '<div class="file-preview-empty">Select a file to preview its contents.</div>';

  try {
    const response = await fetch(`${endpoint}?path=${encodeURIComponent(path)}`);
    const data = await response.json();
    if (request !== folderRequest) return;
    if (!response.ok) throw new Error(data.detail || "Could not load files");

    currentFilesPath = data.path;
    const rootLabel = "My AI Agent Documents";
    breadcrumb.textContent = rootLabel + (data.path ? " / " + data.path : "");
    upButton.disabled = !data.path;
    upButton.onclick = () => loadFiles(data.parent || "");

    list.replaceChildren();

    if (!data.items.length) {
      list.textContent = "This folder is empty.";
      return;
    }

    data.items.forEach(item => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "file-item";

      const icon = document.createElement("span");
      icon.className = "file-item-icon";
      icon.textContent = item.type === "directory" ? "📁" : "📄";

      const name = document.createElement("span");
      name.className = "file-item-name";
      name.textContent = item.name;

      const meta = document.createElement("small");
      meta.textContent = item.type === "directory" ? "Folder" : formatFileSize(item.size);

      row.append(icon, name, meta);
      row.addEventListener("click", () => {
        if (item.type === "directory") {
          loadFiles(item.path);
        } else {
          previewFile(item.path);
        }
      });
      list.append(row);
    });
  } catch (error) {
    if (request !== folderRequest) return;
    upButton.disabled = !currentFilesPath;
    list.textContent = "Error: " + error.message;
  }
}

function formatFileSize(bytes) {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function renderDocumentLayout(blocks) {
  const layout = document.createElement("div");
  layout.className = "document-layout";
  for (const block of blocks) {
    if (block.kind === "paragraph") {
      const heading = /^Heading ([1-6])$/.exec(block.style);
      const paragraph = document.createElement(heading ? "h" + heading[1] : block.style === "Title" ? "h1" : "p");
      paragraph.textContent = block.text || "\u00a0";
      layout.append(paragraph);
    } else if (block.kind === "table") {
      const table = document.createElement("table");
      if (block.title) table.createCaption().textContent = block.title;
      for (const row of block.rows) {
        const tr = table.insertRow();
        for (const value of row) tr.insertCell().textContent = value;
      }
      const scroll = document.createElement("div");
      scroll.className = "document-table";
      scroll.append(table);
      layout.append(scroll);
    } else if (block.kind === "slide") {
      const title = document.createElement("h3");
      title.textContent = block.title;
      const slide = document.createElement("div");
      slide.className = "document-slide";
      if (Number.isFinite(block.aspect) && block.aspect > 0) slide.style.aspectRatio = block.aspect;
      for (const shape of block.shapes) {
        const box = document.createElement(shape.heading ? "strong" : "div");
        box.textContent = shape.text;
        for (const key of ["left", "top", "width", "height"]) box.style[key] = shape[key] + "%";
        slide.append(box);
      }
      layout.append(title, slide);
    }
  }
  return layout;
}

async function previewFile(path) {
  const request = ++previewRequest;
  const preview = document.getElementById("file-preview");
  const endpoint = "/api/documents/content";
  const download = document.createElement("a");
  download.href = "/api/documents/download?path=" + encodeURIComponent(path);
  download.textContent = "Download original";
  const status = document.createElement("p");
  status.textContent = "Loading preview...";
  preview.replaceChildren(download, status);
  const extension = path.split(".").pop().toLowerCase();
  let pdf;
  if (extension === "pdf") {
    const url = "/api/documents/pdf?path=" + encodeURIComponent(path);
    const open = document.createElement("a");
    open.href = url;
    open.target = "_blank";
    open.rel = "noopener";
    open.textContent = "Open PDF in a new tab";
    pdf = document.createElement("iframe");
    pdf.className = "document-pdf";
    pdf.title = path.split("/").pop();
    pdf.src = url;
    preview.append(open, pdf);
  }

  try {
    const response = await fetch(`${endpoint}?layout=true&path=${encodeURIComponent(path)}`);
    const data = await response.json();
    if (request !== previewRequest) return;
    if (!response.ok) throw new Error(data.detail || "Could not preview file");

    if (!pdf) preview.replaceChildren();

    const heading = document.createElement("div");
    heading.className = "file-preview-heading";

    const name = document.createElement("strong");
    name.textContent = data.name;

    const size = document.createElement("small");
    size.textContent = `${data.path} · ${formatFileSize(data.size)}`;

    heading.append(name, size);

    const content = document.createElement("pre");
    content.className = "file-preview-content";
    content.textContent = data.content;

    const format = document.createElement("small");
    format.className = "file-preview-format";
    format.textContent = extension.toUpperCase() + (data.layout ? " · Layout preview" : " · Text preview");

    const attach = document.createElement("button");
    attach.type = "button";
    attach.textContent = "Attach text to chat";
    attach.disabled = data.content.length > 12000;
    if (attach.disabled) attach.title = "Chat attachments are limited to 12,000 characters.";
    attach.onclick = () => {
      setChatDocument(data.path);
      document.querySelector('#mobile-navigation [data-page="chat"]').click();
      input.focus();
    };
    if (pdf) {
      status.remove();
      pdf.before(heading, attach);
    } else {
      preview.append(heading, download, attach, format,
        data.layout ? renderDocumentLayout(data.layout) : content);
    }
  } catch (error) {
    if (request === previewRequest) status.textContent = (pdf ? "Text attachment unavailable: " : "Could not preview file: ") + error.message;
  }
}

async function showFiles() {
  conversationPage.style.display = "none";
  composerArea.style.display = "none";
  usagePage.style.display = "none";
  toolsPage.style.display = "none";
  filesPage.style.display = "block";

  chatNav.classList.remove("active");
  usageNav.classList.remove("active");
  toolsNav.classList.remove("active");
  filesNav.classList.add("active");

  breadcrumb.innerHTML = "Files";

  await loadFiles("");
}

document.getElementById("refresh-files").addEventListener("click", () => {
  loadFiles();
});


// Google Calendar and Gmail connection controls
async function refreshGoogleCalendarStatus() {
  const status = document.getElementById("google-calendar-status");
  const connect = document.getElementById("google-calendar-connect");

  try {
    const response = await fetch("/api/google/calendar/status");
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not check Google Calendar.");

    if (data.connected) {
      status.textContent = `Connected: ${data.calendar}${data.timezone ? ` (${data.timezone})` : ""}`;
      connect.textContent = "Disconnect Google account";
    } else {
      status.textContent = data.error
        ? `Not connected: ${data.error}`
        : "Google Calendar is not connected.";
      connect.textContent = "Connect Google account";
    }
  } catch (error) {
    status.textContent = error.message;
  }
}

async function refreshGoogleGmailStatus() {
  const status = document.getElementById("google-gmail-status");
  const connect = document.getElementById("google-gmail-connect");

  try {
    const response = await fetch("/api/google/gmail/status");
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not check Gmail.");

    if (data.connected) {
      status.textContent = `Connected: ${data.email || "Gmail account"}`;
      connect.textContent = "Gmail connected";
      connect.disabled = true;
    } else {
      status.textContent = data.error
        ? `Not connected: ${data.error}`
        : "Gmail is not connected.";
      connect.textContent = "Connect Google account";
      connect.disabled = false;
    }
  } catch (error) {
    status.textContent = error.message;
  }
}

document.getElementById("google-calendar-connect")?.addEventListener("click", async () => {
  const button = document.getElementById("google-calendar-connect");
  const status = document.getElementById("google-calendar-status");

  if (button.textContent.includes("Disconnect")) {
    if (!confirm("Disconnect the Google account from My AI Agent? This disconnects both Calendar and Gmail.")) return;

    try {
      const response = await fetch("/api/google/calendar/disconnect", { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Disconnect failed.");
      await Promise.all([refreshGoogleCalendarStatus(), refreshGoogleGmailStatus()]);
    } catch (error) {
      status.textContent = error.message;
    }
    return;
  }

  window.location.href = "/api/google/connect";
});

document.getElementById("google-gmail-connect")?.addEventListener("click", () => {
  window.location.href = "/api/google/connect";
});

refreshGoogleCalendarStatus();
refreshGoogleGmailStatus();


function parseCustomAPIModelIDs(value) {
  return String(value ?? "")
    .split(/[\r\n,]/)
    .map(entry => entry.trim())
    .filter(Boolean);
}
