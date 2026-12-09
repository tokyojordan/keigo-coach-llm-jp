"use strict";
const $ = id => document.getElementById(id);
const all = selector => [...document.querySelectorAll(selector)];
const LEVELS = ["colleague", "customer", "friendly"];
const EXAMPLES = {
  colleague: "資料の確認をお願いします。",
  customer: "資料をご確認いただけますと幸いです。",
  friendly: "お手すきのときに、資料をご確認いただけますか。",
};
const SAMPLE = "明日の打ち合わせについて連絡します。\n資料を送るので、今日中に見てください。\nよろしくお願いします。";
const preset = "llm-jp/llm-jp-4.1-33b-thinking";
const draftKey = "keigo.draft";
const jobKey = "keigo.job";
const localPrefsKey = "keigo.prefs.v1";
const localHistoryKey = "keigo.history.v1";
const memoryStore = {};
let demoMode = false;
let prefs = {ui: "en", explanation: "en", level: "customer", active_model: null};
let models = [], historyItems = [], recentItems = [];
let page = "write", entry = null, view = "corrected", editing = null, activeJob = null;
let errorCode = "", toastTimer, searchTimer, confirmAction;
let routeVersion = 0, searchVersion = 0, prefVersion = 0;
let preferenceWrites = Promise.resolve();

function t(key) { return COPY[prefs.ui][key] || COPY.en[key] || COPY[prefs.ui].server_error; }
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function button(key, cls, action) {
  const b = el("button", t(key), cls);
  b.type = "button";
  b.addEventListener("click", action);
  return b;
}
function storageRead(key) { try { return JSON.parse(sessionStorage.getItem(key)); } catch { return null; } }
function storageWrite(key, value) {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify(value));
  } catch { /* The current tab still works if browser storage is disabled. */ }
}
function localRead(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : JSON.parse(raw);
  } catch {
    return key in memoryStore ? memoryStore[key] : fallback;
  }
}
function localWrite(key, value) {
  memoryStore[key] = value;
  try {
    localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}
function localHistoryList() {
  const raw = localRead(localHistoryKey, []);
  return Array.isArray(raw)
    ? raw.filter(x => x && typeof x.id === "string" && typeof x.original === "string" && typeof x.corrected === "string")
    : [];
}
function saveLocalHistory(items) {
  let list = items.slice(0, 200);
  while (list.length && !localWrite(localHistoryKey, list)) {
    list = list.slice(0, Math.floor(list.length / 2));
  }
  if (!items.length) localWrite(localHistoryKey, []);
}
function localHistoryRows(query = "", recent = false) {
  const q = query.toLowerCase();
  const rows = localHistoryList()
    .filter(x => !q || `${x.subject || ""}\n${x.original}\n${x.corrected}`.toLowerCase().includes(q))
    .map(x => ({id: x.id, created: x.created, model: x.model, level: x.level, subject: x.subject || "", preview: x.original.slice(0, 140)}));
  return recent ? rows.slice(0, 3) : rows;
}
function showError(code = "") {
  errorCode = code;
  $("error-box").hidden = !code;
  $("error-text").textContent = code ? t(code) : "";
  $("error-models").hidden = !(code === "no_model" || code.startsWith("model_"));
}
function toast(key) {
  clearTimeout(toastTimer);
  $("toast").textContent = t(key);
  $("toast").hidden = false;
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 2500);
}
async function api(path, method = "GET", data) {
  let response;
  try {
    response = await fetch("/api/" + path, {
      method, headers: data === undefined ? {} : {"Content-Type": "application/json"},
      body: data === undefined ? undefined : JSON.stringify(data),
    });
  } catch { throw new Error("offline"); }
  let result;
  try { result = await response.json(); } catch { throw new Error("offline"); }
  if (!response.ok) throw new Error(result.error || "server_error");
  return result;
}
async function loadState() {
  const state = await api("state");
  demoMode = !!state.demo;
  models = state.models;
  if (demoMode) {
    const saved = localRead(localPrefsKey, {}) || {};
    const validIds = new Set(models.map(m => m.id));
    prefs = {
      ui: ["en", "ja"].includes(saved.ui) ? saved.ui : state.preferences.ui,
      explanation: ["en", "ja"].includes(saved.explanation) ? saved.explanation : state.preferences.explanation,
      level: LEVELS.includes(saved.level) ? saved.level : state.preferences.level,
      active_model: validIds.has(saved.active_model) ? saved.active_model : (models[0]?.id ?? null),
    };
  } else {
    prefs = state.preferences;
  }
}
function setPrefs(patch) {
  const version = ++prefVersion;
  Object.assign(prefs, patch);
  if (demoMode) {
    localWrite(localPrefsKey, prefs);
    render();
    return Promise.resolve();
  }
  render();
  const write = preferenceWrites.then(() => api("preferences", "POST", patch));
  preferenceWrites = write.catch(async err => {
    if (version === prefVersion) {
      try { await loadState(); render(); } catch { /* retain the selection for this tab */ }
    }
    showError(err.message);
  });
  return preferenceWrites;
}
function modelName(name) { return name === preset ? "LLM-jp 4.1 33B Thinking" : name; }
function dateText(date) {
  return new Intl.DateTimeFormat(prefs.ui === "en" ? "en-US" : "ja-JP", {dateStyle: "medium", timeStyle: "short"}).format(new Date(date));
}
function refreshDraft() {
  const count = Array.from($("draft").value).length;
  $("character-count").textContent = t("counter").replace("{n}", count.toLocaleString(prefs.ui));
  $("clear").hidden = !($("subject").value || $("draft").value);
  $("submit-draft").disabled = !!activeJob || !count || count > 6000;
  $("submit-draft").setAttribute("aria-busy", String(!!activeJob));
  $("submit-label").textContent = t(activeJob ? "correcting" : "correct");
  $("job-status").textContent = activeJob ? t("working") : "";
  for (const id of ["draft", "subject", "sample", "clear", "writing-model"]) $(id).disabled = !!activeJob;
  $("reuse").disabled = !!activeJob;
  for (const input of all("#levels input")) input.disabled = !!activeJob;
}
function rememberDraft() {
  storageWrite(draftKey, {draft: $("draft").value, subject: $("subject").value});
  refreshDraft();
}
function fillDraft(subject, draft) {
  $("subject").value = subject;
  $("draft").value = draft;
  rememberDraft();
}
function ask(titleKey, detailKey, actionKey, action) {
  confirmAction = action;
  $("confirm-title").textContent = t(titleKey);
  $("confirm-detail").textContent = t(detailKey);
  $("confirm-yes").textContent = t(actionKey);
  $("confirm-dialog").showModal();
  $("confirm-no").focus();
}
$("confirm-no").onclick = () => $("confirm-dialog").close();
$("confirm-yes").onclick = () => {
  const action = confirmAction;
  $("confirm-dialog").close();
  action?.();
};
$("confirm-dialog").onclose = () => { confirmAction = null; };

function buildLevelChoices() {
  for (const level of LEVELS) {
    const label = el("label", undefined, "level-option");
    const input = el("input");
    input.type = "radio"; input.name = "level"; input.value = level;
    input.onchange = () => { if (input.checked) setPrefs({level}); };
    const words = el("span");
    const name = el("strong"); name.dataset.t = level;
    const desc = el("small"); desc.dataset.t = level + "Desc";
    words.append(name, desc); label.append(input, words); $("levels").append(label);
  }
}
function renderEditor() {
  const modelSelect = $("writing-model");
  modelSelect.replaceChildren(...models.map(m => {
    const sharedName = models.some(other => other.id !== m.id && other.name === m.name);
    const label = sharedName && m.endpoint ? modelName(m.name) + " · " + m.endpoint : modelName(m.name);
    return new Option(label, String(m.id));
  }));
  if (!models.length) modelSelect.add(new Option(t("noModels"), ""));
  modelSelect.value = prefs.active_model === null ? "" : String(prefs.active_model);
  for (const input of all("#levels input")) {
    input.checked = input.value === prefs.level;
    input.closest("label").classList.toggle("selected", input.checked);
  }
  $("tone-example").textContent = EXAMPLES[prefs.level];
  refreshDraft();
}
function renderRows(container, rows, emptyKey) {
  const nodes = rows.map(row => {
    const link = el("a", undefined, "entry-row");
    link.href = "#/history/" + row.id;
    const preview = row.preview.trim();
    const main = el("span", undefined, "entry-main");
    main.append(el("strong", row.subject || preview.split("\n")[0] || t("unnamed")));
    if (row.subject) main.append(el("small", preview));
    const time = el("time", dateText(row.created));
    time.dateTime = row.created;
    const arrow = el("span", "→", "entry-arrow"); arrow.setAttribute("aria-hidden", "true");
    link.append(main, el("span", t(row.level), "tag"), time, arrow);
    return link;
  });
  container.replaceChildren(...(nodes.length ? nodes : [el("p", t(emptyKey), "empty")]));
}
async function loadHistory() {
  const version = ++searchVersion;
  const query = $("history-query").value.trim();
  const rows = demoMode ? localHistoryRows(query) : await api("history?q=" + encodeURIComponent(query));
  if (version !== searchVersion || page !== "history") return;
  historyItems = rows;
  renderRows($("history-list"), rows, query ? "noMatches" : "noHistory");
}
$("history-query").oninput = () => {
  ++searchVersion;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadHistory().catch(err => showError(err.message)), 140);
};
function renderModels() {
  $("add-model").hidden = demoMode;
  $("models-intro").textContent = t(demoMode ? "demoModelsIntro" : "modelsIntro");
  $("models-heading").textContent = t(demoMode ? "demoYourModels" : "yourModels");
  $("connection-heading").textContent = t(demoMode ? "demoConnection" : "connection");
  $("connection-info").textContent = t(demoMode ? "demoConnectionInfo" : "connectionInfo");
  $("key-info").textContent = t(demoMode ? "demoKeyInfo" : "keyInfo");
  $("guide-link").href = demoMode
    ? "https://github.com/tokyojordan/keigo-coach-llm-jp"
    : "https://github.com/llm-jp/llm-jp-4-cookbook#vllm-chat-server";
  $("guide-label").textContent = t(demoMode ? "demoStandalone" : "setupGuide");
  const rows = models.map(model => {
    const row = el("div", undefined, "model-row");
    const title = el("div", undefined, "model-title");
    title.append(el("strong", model.name));
    if (model.id === prefs.active_model) title.append(el("span", t("active"), "tag"));
    const actions = el("div", undefined, "model-buttons");
    if (model.id !== prefs.active_model) actions.append(button("useModel", "text-button", () => setPrefs({active_model: model.id})));
    if (!demoMode) {
      actions.append(button("edit", "text-button", () => openModel(model)));
      actions.append(button("delete", "text-button subdued", () => ask("removeModelTitle", "removeModelDetail", "delete", async () => {
        try {
          await api("models/" + model.id, "DELETE");
          await loadState(); render(); toast("profileRemoved");
        } catch (err) { showError(err.message); }
      })));
    }
    row.append(title, el("p", demoMode ? t("hostedModel") : model.endpoint, "model-url"), actions);
    return row;
  });
  $("model-list").replaceChildren(...(rows.length ? rows : [el("p", t("noModels"), "empty")]));
}
function openModel(model = null) {
  editing = model;
  $("model-form").reset();
  $("model-dialog-title").textContent = t(model ? "editModel" : "addModel");
  $("model-name").value = model?.name || "";
  $("model-endpoint").value = model?.endpoint || "";
  $("key-options").hidden = !model?.has_key;
  $("model-key").disabled = false;
  $("model-key").placeholder = t(model?.has_key ? "keySaved" : "keyPlaceholder");
  $("key-help").textContent = t(model?.has_key ? "keepKey" : "emptyKey");
  $("model-error").textContent = "";
  $("model-dialog").showModal();
  $("model-name").focus();
}
$("add-model").onclick = () => openModel();
$("cancel-model").onclick = () => $("model-dialog").close();
$("model-dialog").onclose = () => { $("model-key").value = ""; editing = null; };
$("remove-key").onchange = () => { $("model-key").disabled = $("remove-key").checked; };
$("model-form").onsubmit = async event => {
  event.preventDefault();
  const payload = {name: $("model-name").value, endpoint: $("model-endpoint").value};
  if ($("remove-key").checked) payload.api_key = "";
  else if ($("model-key").value) payload.api_key = $("model-key").value;
  $("model-error").textContent = "";
  const submit = event.currentTarget.querySelector("[type=submit]");
  submit.disabled = true;
  try {
    await api(editing ? "models/" + editing.id : "models", "POST", payload);
    $("model-dialog").close();
    await loadState(); render(); showError(); toast("profileSaved");
  } catch (err) {
    if ($("model-dialog").open) $("model-error").textContent = t(err.message);
    else showError(err.message);
  } finally { submit.disabled = false; }
};
function renderReview() {
  if (!entry) return;
  $("entry-title").textContent = entry.subject || t("reviewTitle");
  $("entry-meta").replaceChildren(el("span", t(entry.level), "tag"), el("span", dateText(entry.created)), el("span", modelName(entry.model)));
  for (const b of all("[data-view]")) b.setAttribute("aria-pressed", String(b.dataset.view === view));
  const result = $("result-text");
  result.replaceChildren();
  result.lang = view === "corrected" ? "ja" : "";
  if (view === "diff") {
    for (const part of entry.diff) {
      if (part.op === "equal") result.append(document.createTextNode(part.a));
      else {
        if (part.a) result.append(el("del", part.a));
        if (part.b) result.append(el("ins", part.b));
      }
    }
  } else result.textContent = entry[view];
  $("diff-legend").hidden = view !== "diff";
  const notes = $("notes-body");
  const lang = prefs.explanation;
  notes.replaceChildren(el("h3", t("changes")));
  if (!entry.changes.length) notes.append(el("p", t(entry.original === entry.corrected ? "noChanges" : "noReasons"), "quiet"));
  for (const change of entry.changes) {
    const item = el("div", undefined, "change"), quotes = el("p", undefined, "quotes");
    quotes.append(el("span", change.before, "before"), document.createTextNode(" → "), el("span", change.after, "after"));
    const reason = el("p", change.reason[lang]); reason.lang = lang;
    item.append(quotes, reason); notes.append(item);
  }
  if (entry.advice.length) {
    const tips = el("ul", undefined, "tips"); tips.lang = lang;
    for (const tip of entry.advice) tips.append(el("li", tip[lang]));
    notes.append(el("h3", t("advice")), tips);
  }
}
for (const b of all("[data-view]")) b.onclick = () => { view = b.dataset.view; renderReview(); };
$("copy-result").onclick = async () => {
  if (!entry) return;
  try {
    if (!navigator.clipboard?.writeText) throw new Error();
    await navigator.clipboard.writeText(entry.corrected);
  } catch {
    const input = el("textarea"); input.value = entry.corrected;
    document.body.append(input); input.select();
    const copied = document.execCommand("copy");
    input.remove(); $("copy-result").focus();
    if (!copied) { showError("clipboard_error"); return; }
  }
  toast("copied");
};
$("reuse").onclick = () => {
  if (!entry || activeJob) return;
  const item = entry;
  const reuse = () => {
    fillDraft(item.subject, item.original);
    setPrefs({level: item.level});
    location.hash = "#/write";
  };
  const different = $("draft").value !== item.original || $("subject").value !== item.subject;
  if (different && ($("draft").value || $("subject").value)) ask("replaceDraft", "replaceDetail", "backDraft", reuse);
  else reuse();
};
$("delete-entry").onclick = () => {
  if (!entry) return;
  const id = entry.id;
  ask("deleteEntryTitle", "deleteEntryDetail", "delete", async () => {
    try {
      if (demoMode) saveLocalHistory(localHistoryList().filter(x => x.id !== id));
      else await api("history/" + id, "DELETE");
      location.hash = "#/history"; toast("deleted");
    }
    catch (err) { showError(err.message); }
  });
};
function render() {
  document.documentElement.lang = prefs.ui;
  document.title = t(page === "write" ? "desk" : page === "review" ? "reviewTitle" : page) + " · " + t("brand");
  for (const node of all("[data-t]")) node.textContent = t(node.dataset.t);
  for (const node of all("[data-label]")) node.setAttribute("aria-label", t(node.dataset.label));
  for (const node of all("[data-placeholder]")) node.placeholder = t(node.dataset.placeholder);
  for (const b of all("[data-ui]")) b.setAttribute("aria-pressed", String(b.dataset.ui === prefs.ui));
  for (const sel of all("[data-lang-select]")) sel.value = prefs.explanation;
  for (const item of all("[data-page]")) item.hidden = item.dataset.page !== page;
  for (const link of all("[data-nav]")) {
    if (link.dataset.nav === (page === "review" ? "history" : page)) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  renderEditor();
  renderModels();
  renderRows($("recent-list"), recentItems, "noRecent");
  renderRows($("history-list"), historyItems, $("history-query").value.trim() ? "noMatches" : "noHistory");
  if (page === "review") renderReview();
  showError(errorCode);
}
async function route(moveFocus = true) {
  const version = ++routeVersion;
  const path = location.hash.replace(/^#\/?/, "");
  const review = /^history\/([0-9a-f-]{36})$/.exec(path);
  page = review ? "review" : ["models", "history"].includes(path) ? path : "write";
  entry = null; view = "corrected"; showError();
  if (review) {
    $("entry-title").textContent = t("loading");
    $("entry-meta").replaceChildren(); $("notes-body").replaceChildren(); $("result-text").replaceChildren();
    $("diff-legend").hidden = true;
    $("copy-result").disabled = $("delete-entry").disabled = true;
  }
  render();
  if (moveFocus) {
    const heading = document.querySelector('[data-page="' + page + '"] h1');
    heading?.focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
  try {
    if (review) {
      let item;
      if (demoMode) {
        item = localHistoryList().find(x => x.id === review[1]);
        if (!item) throw new Error("missing_entry");
      } else {
        item = await api("history/" + review[1]);
      }
      if (version !== routeVersion) return;
      entry = item;
      $("copy-result").disabled = $("delete-entry").disabled = false;
      renderReview();
    } else if (page === "history") await loadHistory();
    else if (page === "write") {
      const rows = demoMode ? localHistoryRows("", true) : await api("history?recent=1");
      if (version !== routeVersion) return;
      recentItems = rows; renderRows($("recent-list"), recentItems, "noRecent");
    } else {
      await preferenceWrites;
      if (version !== routeVersion) return;
      await loadState(); render();
    }
  } catch (err) {
    if (version !== routeVersion) return;
    if (page === "review") $("entry-title").textContent = t("reviewTitle");
    showError(err.message);
  }
}
async function monitor(id) {
  if (id !== activeJob) return;
  let job;
  try { job = await api("jobs/" + id); }
  catch (err) {
    showError(err.message);
    setTimeout(() => monitor(id), 2400); return;
  }
  if (job.status === "running") {
    if (errorCode === "offline") showError();
    setTimeout(() => monitor(id), 900); return;
  }
  activeJob = null; storageWrite(jobKey, null); refreshDraft();
  if (job.status === "failed") { showError(job.error); return; }
  if (page === "write") location.hash = "#/history/" + id;
  else if (page === "history") loadHistory().catch(err => showError(err.message));
}
$("draft-form").onsubmit = async event => {
  event.preventDefault();
  if (activeJob) return;
  if (!$("draft").value.trim() || Array.from($("draft").value).length > 6000) { showError("invalid_draft"); return; }
  if (!prefs.active_model) { showError("no_model"); return; }
  const id = crypto.randomUUID();
  activeJob = id;
  if (!demoMode) storageWrite(jobKey, id);
  refreshDraft(); showError();
  try {
    const reply = await api("corrections", "POST", {id, subject: $("subject").value, draft: $("draft").value,
      model: prefs.active_model, explanation: prefs.explanation, level: prefs.level});
    if (demoMode) {
      saveLocalHistory([reply, ...localHistoryList().filter(x => x.id !== reply.id)]);
      activeJob = null; refreshDraft();
      location.hash = "#/history/" + reply.id;
      return;
    }
    monitor(id);
  } catch (err) {
    if (!demoMode && err.message === "offline") { showError("offline"); setTimeout(() => monitor(id), 1200); return; }
    activeJob = null; storageWrite(jobKey, null); refreshDraft(); showError(err.message);
  }
};
$("draft").oninput = $("subject").oninput = rememberDraft;
$("sample").onclick = () => {
  const fill = () => { fillDraft(t("sampleSubject"), SAMPLE); $("draft").focus(); };
  if ($("draft").value || $("subject").value) ask("confirmSample", "confirmSampleDetail", "useExample", fill);
  else fill();
};
$("clear").onclick = () => ask("confirmClear", "confirmClearDetail", "clear", () => { fillDraft("", ""); $("draft").focus(); });
$("writing-model").onchange = event => {
  const found = models.find(m => String(m.id) === event.target.value);
  if (found) setPrefs({active_model: found.id});
};
for (const b of all("[data-ui]")) b.onclick = () => setPrefs({ui: b.dataset.ui});
for (const sel of all("[data-lang-select]")) {
  sel.add(new Option("English", "en")); sel.add(new Option("日本語", "ja"));
  sel.onchange = () => setPrefs({explanation: sel.value});
}
window.addEventListener("hashchange", () => route());
async function init() {
  buildLevelChoices();
  const saved = storageRead(draftKey);
  if (saved && typeof saved.draft === "string") fillDraft(saved.subject || "", saved.draft);
  activeJob = storageRead(jobKey);
  try {
    await loadState();
    if (demoMode) { activeJob = null; storageWrite(jobKey, null); }
    await route(false);
  }
  catch (err) { render(); showError(err.message); }
  if (activeJob && !demoMode) monitor(activeJob);
}
init();
