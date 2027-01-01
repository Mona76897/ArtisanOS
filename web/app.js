"use strict";

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const MAX_EDGE = 1600;
const KEEP_AS_IS_BYTES = 1.5 * 1024 * 1024;
const ALLOWED_TYPES = ["image/jpeg", "image/png", "image/webp"];

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const MAX_BATCH = 10;
const ETSY_TAG_LIMIT = 20;
const ETSY_TAG_COUNT = 13;

const state = { profile: null, file: null, previewUrl: null, current: null, busy: false };

/* ---------- helpers ---------- */

class AppError extends Error {
  constructor(message, detail = "", status = 0, retryAfter = 0) {
    super(message);
    this.detail = detail;
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

function currencyCode() {
  return state.profile?.currency || "INR";
}

function money(value, currency = currencyCode()) {
  const whole = Number.isInteger(value);
  try {
    return new Intl.NumberFormat("en-IN", {
      style: "currency",
      currency,
      minimumFractionDigits: whole ? 0 : 2,
      maximumFractionDigits: 2,
    }).format(value);
  } catch {
    return `${currency} ${value}`;
  }
}

function currencySymbol(currency) {
  try {
    const parts = new Intl.NumberFormat("en-IN", { style: "currency", currency }).formatToParts(0);
    return parts.find((p) => p.type === "currency")?.value || currency;
  } catch {
    return currency;
  }
}

function detailText(body) {
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
  }
  return "";
}

function messageFor(status, detail) {
  if (status === 502) return "The AI model could not write the listing. Wait a minute and try again.";
  if (status === 413) return "That photo is larger than 5 MB.";
  if (status === 415) return "Use a JPEG, PNG or WebP photo.";
  if (status === 404 || status === 422 || status === 429) return detail || "Check the numbers and try again.";
  return "Something went wrong in the app. The terminal where it runs has the details.";
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new AppError("Cannot reach the app. Check that it is still running in your terminal.");
  }
  let body = null;
  try {
    body = await response.json();
  } catch {
    /* the body was not JSON */
  }
  if (response.status === 401) {
    // The session ended or there was never one: go to the login page and come back here.
    location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
    throw new AppError("Please log in", "", 401);
  }
  if (!response.ok) {
    const detail = detailText(body);
    const wait = Number(response.headers.get("Retry-After")) || 0;
    throw new AppError(messageFor(response.status, detail), detail, response.status, wait);
  }
  return body;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// A burst limit asks for a short wait; a whole batch should wait it out instead of failing.
async function postListing(item, onWait) {
  try {
    return await api("/listing", { method: "POST", body: listingForm(item) });
  } catch (err) {
    if (err.status !== 429 || err.retryAfter === 0 || err.retryAfter > 90) throw err;
    for (let left = err.retryAfter; left > 0; left -= 1) {
      onWait(left);
      await sleep(1000);
    }
    return api("/listing", { method: "POST", body: listingForm(item) });
  }
}

/* ---------- messages and toast ---------- */

function showMessage(target, text, detail = "") {
  target.replaceChildren();
  const p = document.createElement("p");
  p.textContent = text;
  target.append(p);
  if (detail && detail !== text) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Technical details";
    const pre = document.createElement("pre");
    pre.textContent = detail;
    details.append(summary, pre);
    target.append(details);
  }
  target.hidden = false;
}

function clearMessage(target) {
  target.hidden = true;
  target.replaceChildren();
}

const messageBox = $("#message");
const showError = (err, target = messageBox) =>
  showMessage(target, err.message || "Something went wrong.", err.detail || "");

let toastTimer;
function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
}

/* ---------- photo ---------- */

async function prepareImage(file) {
  if (!ALLOWED_TYPES.includes(file.type)) {
    throw new AppError("Use a JPEG, PNG or WebP photo.");
  }
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new AppError("This photo cannot be read. Try a JPEG, PNG or WebP file.");
  }
  const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
  if (scale === 1 && file.size <= KEEP_AS_IS_BYTES) {
    bitmap.close?.();
    return file;
  }
  const width = Math.round(bitmap.width * scale);
  const height = Math.round(bitmap.height * scale);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#ffffff"; /* flatten transparency before saving as JPEG */
  ctx.fillRect(0, 0, width, height);
  ctx.drawImage(bitmap, 0, 0, width, height);
  bitmap.close?.();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.86));
  if (!blob) throw new AppError("Could not prepare that photo. Try another one.");
  if (blob.size > MAX_UPLOAD_BYTES) {
    throw new AppError("That photo is still larger than 5 MB after shrinking. Try a smaller one.");
  }
  return new File([blob], "photo.jpg", { type: "image/jpeg" });
}

async function setPhoto(file) {
  clearMessage(messageBox);
  try {
    state.file = await prepareImage(file);
  } catch (err) {
    showError(err);
    return;
  }
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = URL.createObjectURL(state.file);
  const preview = $("#preview");
  preview.src = state.previewUrl;
  preview.hidden = false;
  $(".drop-change").hidden = false;
  $("#drop").classList.add("has-photo");
}

const drop = $("#drop");
$("#photo").addEventListener("change", (e) => {
  const file = e.target.files?.[0];
  if (file) setPhoto(file);
});
["dragenter", "dragover"].forEach((name) =>
  drop.addEventListener(name, (e) => {
    e.preventDefault();
    drop.classList.add("over");
  }),
);
["dragleave", "drop"].forEach((name) =>
  drop.addEventListener(name, () => drop.classList.remove("over")),
);
drop.addEventListener("drop", (e) => {
  e.preventDefault();
  const file = e.dataTransfer?.files?.[0];
  if (file) setPhoto(file);
});

/* ---------- making a listing ---------- */

function setBusy(busy) {
  state.busy = busy;
  const button = $("#make");
  button.disabled = busy;
  button.classList.toggle("busy", busy);
  button.textContent = busy ? "Making listing…" : "Make listing";
  $("#again").disabled = busy;
}

function listingForm({ file, materials, hours, notes }) {
  const body = new FormData();
  body.append("image", file);
  body.append("materials_cost", materials);
  body.append("hours", hours);
  if (notes.trim()) body.append("notes", notes.trim());
  return body;
}

async function makeListing() {
  if (state.busy) return;
  clearMessage(messageBox);
  if (!state.profile) {
    showMessage(messageBox, "Set your hourly rate in Shop settings first.");
    openSettings();
    return;
  }
  if (!state.file) {
    showMessage(messageBox, "Add a photo of your item first.");
    return;
  }
  if (!$("#make-form").reportValidity()) return;

  const body = listingForm({
    file: state.file,
    materials: $("#materials").value,
    hours: $("#hours").value,
    notes: $("#notes").value,
  });
  for (const [selector, key] of [["#packaging", "packaging_cost"], ["#courier", "courier_cost"]]) {
    const value = $(selector).value.trim();
    if (value !== "") body.append(key, value);
  }

  setBusy(true);
  try {
    const data = await api("/listing", { method: "POST", body });
    showResult(data, { fresh: true });
    toast("Listing ready");
    loadHistory();
  } catch (err) {
    showError(err);
  } finally {
    setBusy(false);
  }
}

$("#make-form").addEventListener("submit", (e) => {
  e.preventDefault();
  makeListing();
});
$("#again").addEventListener("click", makeListing);

/* ---------- showing a listing ---------- */

function hashtags(tags) {
  return tags
    .map((t) => t.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ""))
    .filter(Boolean)
    .map((t) => `#${t}`);
}

function showResult({ id, listing, price }, { fresh = false, scroll } = {}) {
  state.current = { id, listing, price };
  endEdit();
  disarmDelete();
  const currency = price.currency || currencyCode();

  $("#empty").hidden = true;
  $("#result").hidden = false;
  $("#again").hidden = !fresh;

  $("#r-title").textContent = listing.title;
  $("#r-caption").textContent = listing.caption;
  $("#tags").replaceChildren(
    ...listing.tags.map((tag) => {
      const li = document.createElement("li");
      li.textContent = tag;
      return li;
    }),
  );

  $("#tag").classList.remove("is-empty");
  $("#price").textContent = money(price.price, currency);
  $("#copy-price").hidden = false;
  const rows = [
    ["Materials", price.materials],
    ["Packaging", price.packaging],
    ["Your time", price.labour],
    ["Profit margin", price.margin],
    ["Courier", price.courier],
    ["Platform fees", price.fees],
  ].filter(([, amount]) => amount > 0);
  $("#lines").replaceChildren(
    ...rows.map(([label, amount]) => {
      const li = document.createElement("li");
      const k = document.createElement("span");
      const lead = document.createElement("span");
      const v = document.createElement("span");
      k.textContent = label;
      lead.className = "lead";
      v.textContent = money(amount, currency);
      li.append(k, lead, v);
      return li;
    }),
  );

  const wrap = $("#tag-wrap");
  wrap.classList.remove("swing");
  if (fresh) {
    void wrap.offsetWidth; /* restart the animation */
    wrap.classList.add("swing");
  }
  const shouldScroll = scroll ?? (!fresh || window.matchMedia("(max-width: 860px)").matches);
  if (shouldScroll) $("#result-col").scrollIntoView({ block: "start" });
}

function clearResult() {
  state.current = null;
  $("#result").hidden = true;
  $("#empty").hidden = false;
  $("#tag").classList.add("is-empty");
  $("#price").textContent = "—";
  $("#lines").replaceChildren();
  $("#copy-price").hidden = true;
  $("#tag-wrap").classList.remove("swing");
}

/* ---------- edit and delete ---------- */

const editor = $("#editor");
const editorMessage = $("#editor-message");

function parseTags(raw) {
  const seen = new Set();
  for (const part of raw.split(/[,\n]/)) {
    const tag = part.trim().replace(/^#+/, "").replace(/\s+/g, " ").toLowerCase();
    if (tag) seen.add(tag);
  }
  return [...seen];
}

function startEdit() {
  if (!state.current) return;
  $("#e-title").value = state.current.listing.title;
  $("#e-caption").value = state.current.listing.caption;
  $("#e-tags").value = state.current.listing.tags.join(", ");
  clearMessage(editorMessage);
  $("#view").hidden = true;
  editor.hidden = false;
  $("#e-title").focus();
}

function endEdit() {
  editor.hidden = true;
  $("#view").hidden = false;
}

$("#edit").addEventListener("click", startEdit);
$("#cancel-edit").addEventListener("click", endEdit);

editor.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.current?.id) return;
  clearMessage(editorMessage);
  const tags = parseTags($("#e-tags").value);
  if (tags.length < 3 || tags.length > ETSY_TAG_COUNT) {
    showMessage(editorMessage, `Use 3 to 13 tags. You have ${tags.length}.`);
    return;
  }
  const save = $("#save-edit");
  save.disabled = true;
  try {
    const saved = await api(`/listings/${state.current.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("#e-title").value.trim(),
        caption: $("#e-caption").value.trim(),
        tags,
      }),
    });
    showResult(saved, { scroll: false });
    toast("Changes saved");
    loadHistory();
  } catch (err) {
    showError(err, editorMessage);
  } finally {
    save.disabled = false;
  }
});

let deleteTimer;
function disarmDelete() {
  clearTimeout(deleteTimer);
  const button = $("#delete");
  button.classList.remove("armed");
  button.textContent = "Delete";
}

$("#delete").addEventListener("click", async () => {
  const button = $("#delete");
  if (!state.current?.id) return;
  if (!button.classList.contains("armed")) {
    button.classList.add("armed");
    button.textContent = "Click again to delete";
    deleteTimer = setTimeout(disarmDelete, 3500);
    return;
  }
  disarmDelete();
  const id = state.current.id;
  button.disabled = true;
  try {
    await api(`/listings/${id}`, { method: "DELETE" });
    batch.items = batch.items.filter((item) => item.result?.id !== id);
    renderBatch();
    clearResult();
    toast("Listing deleted");
    loadHistory();
  } catch (err) {
    if (err.status === 404) {
      clearResult();
      loadHistory();
    } else {
      toast(err.message);
    }
  } finally {
    button.disabled = false;
  }
});

/* ---------- copy ---------- */

/* Etsy allows 13 tags of up to 20 characters each. Longer ones are left out, not cut. */
function etsyTags(tags) {
  const fits = tags.filter((t) => t.length <= ETSY_TAG_LIMIT);
  const kept = fits.slice(0, ETSY_TAG_COUNT);
  return { kept, dropped: tags.length - kept.length };
}

const copyValue = {
  title: (c) => c.listing.title,
  caption: (c) => c.listing.caption,
  tags: (c) => c.listing.tags.join(", "),
  hashtags: (c) => hashtags(c.listing.tags).join(" "),
  price: (c) => String(c.price.price),
  instagram: (c) => [c.listing.caption, hashtags(c.listing.tags).join(" ")].join("\n\n"),
  "etsy-title": (c) => c.listing.title,
  "etsy-tags": (c) => etsyTags(c.listing.tags).kept.join(","),
  all: (c) => [c.listing.title, c.listing.caption, hashtags(c.listing.tags).join(" ")].join("\n\n"),
};

function legacyCopy(text) {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.cssText = "position:fixed;opacity:0;top:0;left:0";
  document.body.append(area);
  area.select();
  document.execCommand("copy");
  area.remove();
}

document.addEventListener("click", async (e) => {
  const button = e.target.closest("[data-copy]");
  if (!button || !state.current) return;
  const text = copyValue[button.dataset.copy](state.current);
  if (!text) {
    toast("Nothing to copy");
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    legacyCopy(text);
  }
  const label = $(".label", button);
  if (!button.dataset.label) button.dataset.label = label.textContent;
  label.textContent = "Copied";
  clearTimeout(button._timer);
  button._timer = setTimeout(() => (label.textContent = button.dataset.label), 1400);
  const { dropped } = etsyTags(state.current.listing.tags);
  toast(
    button.dataset.copy === "etsy-tags" && dropped > 0
      ? `Copied. ${dropped} tag${dropped === 1 ? " was" : "s were"} left out: over ${ETSY_TAG_LIMIT} characters or more than ${ETSY_TAG_COUNT}.`
      : "Copied",
  );
});

/* ---------- history ---------- */

function renderHistory(items) {
  $("#history-empty").hidden = items.length > 0;
  $("#export").hidden = items.length === 0;
  $("#history").replaceChildren(
    ...items.map((item) => {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "row";
      const title = document.createElement("span");
      const price = document.createElement("span");
      const date = document.createElement("span");
      title.className = "row-title";
      price.className = "row-price";
      date.className = "row-date";
      title.textContent = item.listing.title;
      price.textContent = money(item.price.price, item.price.currency);
      date.textContent = new Date(item.created_at).toLocaleDateString("en-IN", {
        day: "numeric",
        month: "short",
      });
      button.append(title, price, date);
      button.addEventListener("click", () => showResult(item));
      li.append(button);
      return li;
    }),
  );
}

async function loadHistory() {
  try {
    renderHistory(await api("/listings?limit=20"));
  } catch {
    /* history is a convenience; the rest of the page still works */
  }
}

/* ---------- shop settings ---------- */

const dialog = $("#settings");
const settingsMessage = $("#settings-message");

function applyProfile() {
  const symbol = currencySymbol(currencyCode());
  $$(".cur").forEach((el) => (el.textContent = symbol));
  if (state.profile) {
    $("#packaging").placeholder = String(state.profile.packaging_cost);
    $("#courier").placeholder = String(state.profile.courier_cost);
  }
  if (!batch.running) renderBatch();
}

function fillSettings(profile) {
  $("#s-rate").value = profile?.hourly_rate ?? "";
  $("#s-margin").value = profile ? +(profile.margin_pct * 100).toFixed(4) : "";
  $("#s-packaging").value = profile?.packaging_cost ?? "";
  $("#s-courier").value = profile?.courier_cost ?? "";
  $("#s-fee").value = profile ? +(profile.fee_pct * 100).toFixed(4) : "";
  $("#s-fixed").value = profile?.fixed_fee ?? "";
  $("#s-round").value = profile?.round_to ?? "";
  $("#s-currency").value = profile?.currency ?? "";
  $("#s-voice").value = profile?.voice ?? "";
  $("#s-upi").value = profile?.upi_id ?? "";
}

function openSettings() {
  fillSettings(state.profile);
  clearMessage(settingsMessage);
  if (!dialog.open) dialog.showModal();
}

const numberOr = (selector, fallback) => {
  const raw = $(selector).value.trim();
  return raw === "" ? fallback : Number(raw);
};

$("#settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearMessage(settingsMessage);
  const body = {
    hourly_rate: numberOr("#s-rate", 0),
    margin_pct: numberOr("#s-margin", 0) / 100,
    packaging_cost: numberOr("#s-packaging", 0),
    courier_cost: numberOr("#s-courier", 0),
    fee_pct: numberOr("#s-fee", 0) / 100,
    fixed_fee: numberOr("#s-fixed", 0),
    round_to: numberOr("#s-round", 1),
    currency: ($("#s-currency").value.trim() || "INR").toUpperCase(),
    voice: $("#s-voice").value.trim(),
    upi_id: $("#s-upi").value.trim(),
  };
  const save = $("#save-settings");
  save.disabled = true;
  try {
    state.profile = await api("/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    applyProfile();
    dialog.close();
    clearMessage(messageBox);
    toast("Settings saved");
  } catch (err) {
    showError(err, settingsMessage);
  } finally {
    save.disabled = false;
  }
});

$("#open-settings").addEventListener("click", openSettings);
$("#cancel-settings").addEventListener("click", () => dialog.close());

/* ---------- several items at once ---------- */

const batch = { items: [], running: false, stop: false, nextKey: 1 };
const batchMessage = $("#batch-message");

function setMode(mode) {
  const many = mode === "many";
  $("#make-form").hidden = many;
  $("#batch-form").hidden = !many;
  $("#mode-one").setAttribute("aria-pressed", String(!many));
  $("#mode-many").setAttribute("aria-pressed", String(many));
}
$("#mode-one").addEventListener("click", () => setMode("one"));
$("#mode-many").addEventListener("click", () => setMode("many"));

async function addBatchPhotos(files) {
  clearMessage(batchMessage);
  const room = MAX_BATCH - batch.items.length;
  const wanted = [...files];
  const problems = [];
  if (wanted.length > room) {
    problems.push(`Up to ${MAX_BATCH} items at a time. Added the first ${Math.max(room, 0)}.`);
  }
  for (const file of wanted.slice(0, Math.max(room, 0))) {
    try {
      const prepared = await prepareImage(file);
      batch.items.push({
        key: batch.nextKey++,
        file: prepared,
        thumb: URL.createObjectURL(prepared),
        materials: "",
        hours: "",
        notes: "",
        status: "waiting",
        error: "",
        result: null,
      });
    } catch (err) {
      problems.push(`${file.name}: ${err.message}`);
    }
  }
  renderBatch();
  if (problems.length) showMessage(batchMessage, problems.join(" "));
}

$("#batch-photos").addEventListener("change", (e) => {
  const files = e.target.files;
  if (files?.length) addBatchPhotos(files).finally(() => (e.target.value = ""));
});
const batchDrop = $("#batch-drop");
["dragenter", "dragover"].forEach((name) =>
  batchDrop.addEventListener(name, (e) => {
    e.preventDefault();
    batchDrop.classList.add("over");
  }),
);
["dragleave", "drop"].forEach((name) =>
  batchDrop.addEventListener(name, () => batchDrop.classList.remove("over")),
);
batchDrop.addEventListener("drop", (e) => {
  e.preventDefault();
  if (e.dataTransfer?.files?.length) addBatchPhotos(e.dataTransfer.files);
});

function batchInput(item, field, label, attrs) {
  const wrap = document.createElement("label");
  wrap.className = "mini";
  wrap.append(attrs.caption);
  const input = document.createElement("input");
  input.type = attrs.type || "number";
  if (input.type === "number") {
    input.inputMode = "decimal";
    input.min = "0";
    input.step = "any";
  }
  if (attrs.required) input.required = true;
  if (attrs.maxLength) input.maxLength = attrs.maxLength;
  input.placeholder = attrs.placeholder || "";
  input.value = item[field];
  input.setAttribute("aria-label", label);
  input.disabled = batch.running || item.status === "done";
  input.addEventListener("input", () => (item[field] = input.value));
  wrap.append(input);
  return wrap;
}

function batchStatus(item) {
  const box = document.createElement("div");
  box.className = "batch-status";
  const text = document.createElement("span");
  box.append(text);
  if (item.status === "done") {
    box.classList.add("ok");
    text.textContent = `${item.result.listing.title}, ${money(item.result.price.price, item.result.price.currency)}`;
    const view = document.createElement("button");
    view.type = "button";
    view.className = "btn small";
    view.textContent = "View";
    view.addEventListener("click", () => showResult(item.result, { scroll: true }));
    box.append(view);
  } else if (item.status === "making") {
    text.textContent = "Making…";
  } else if (item.status === "failed") {
    box.classList.add("err");
    text.textContent = `Not made. ${item.error}`;
  } else {
    text.textContent = "Waiting";
  }
  return box;
}

function renderBatch() {
  const pending = batch.items.filter((i) => i.status !== "done").length;
  const list = $("#batch-list");
  list.replaceChildren(
    ...batch.items.map((item, index) => {
      const li = document.createElement("li");
      li.className = "batch-item";
      const img = document.createElement("img");
      img.src = item.thumb;
      img.alt = `Photo ${index + 1}`;

      const fields = document.createElement("div");
      fields.className = "batch-fields";
      const pair = document.createElement("div");
      pair.className = "pair";
      pair.append(
        batchInput(item, "materials", `Materials cost for photo ${index + 1}`, {
          required: true,
          caption: `Materials (${currencySymbol(currencyCode())})`,
        }),
        batchInput(item, "hours", `Hours spent on photo ${index + 1}`, {
          required: true,
          caption: "Hours spent",
        }),
      );
      fields.append(
        pair,
        batchInput(item, "notes", `Notes for photo ${index + 1}`, {
          type: "text",
          maxLength: 300,
          caption: "Notes (optional)",
          placeholder: "What it is, what it is made of",
        }),
        batchStatus(item),
      );

      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "batch-remove";
      remove.setAttribute("aria-label", `Remove photo ${index + 1}`);
      remove.textContent = "×";
      remove.disabled = batch.running;
      remove.addEventListener("click", () => {
        URL.revokeObjectURL(item.thumb);
        batch.items = batch.items.filter((i) => i !== item);
        renderBatch();
      });
      li.append(img, fields, remove);
      return li;
    }),
  );
  const make = $("#batch-make");
  make.disabled = batch.running || pending === 0;
  make.classList.toggle("busy", batch.running);
  if (!batch.running) {
    make.textContent = pending > 1 ? `Make ${pending} listings` : "Make listing";
  }
  $("#batch-stop").hidden = !batch.running;
  $("#batch-photos").disabled = batch.running || batch.items.length >= MAX_BATCH;
}

$("#batch-stop").addEventListener("click", () => {
  batch.stop = true;
  $("#batch-stop").disabled = true;
});

$("#batch-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (batch.running || state.busy) return;
  clearMessage(batchMessage);
  if (!state.profile) {
    showMessage(batchMessage, "Set your hourly rate in Shop settings first.");
    openSettings();
    return;
  }
  const todo = batch.items.filter((i) => i.status !== "done");
  if (!todo.length) return;
  if (!$("#batch-form").reportValidity()) return;

  batch.running = true;
  batch.stop = false;
  state.busy = true;
  $("#batch-stop").disabled = false;
  let made = 0;
  let failed = 0;
  let lost = false;
  let limitMessage = "";

  for (const [n, item] of todo.entries()) {
    if (batch.stop) break;
    item.status = "making";
    renderBatch();
    $("#batch-make").textContent = `Making ${n + 1} of ${todo.length}…`;
    try {
      item.result = await postListing(item, (left) => {
        $("#batch-make").textContent = `Waiting ${left}s for the AI limit…`;
      });
      item.status = "done";
      made += 1;
    } catch (err) {
      item.status = "failed";
      item.error = err.message;
      failed += 1;
      // No connection, or today's AI requests are used up: the rest of the batch cannot work.
      if (err.status === 0) lost = true;
      if (err.status === 429) limitMessage = err.message;
    }
    renderBatch();
    $("#batch-make").textContent = `Making ${Math.min(n + 2, todo.length)} of ${todo.length}…`;
    if (lost || limitMessage) break;
  }

  for (const item of batch.items) if (item.status === "making") item.status = "waiting";
  batch.running = false;
  state.busy = false;
  renderBatch();
  loadHistory();

  const last = [...batch.items].reverse().find((i) => i.status === "done" && i.result);
  if (made && last) showResult(last.result, { fresh: true, scroll: false });
  if (lost) showMessage(batchMessage, "Cannot reach the app. Check that it is still running in your terminal.");
  else if (limitMessage) showMessage(batchMessage, `${limitMessage} The photos that are not made yet stay here.`);
  else if (failed) showMessage(batchMessage, `${made} made, ${failed} not made. Failed items are marked above.`);
  toast(made ? `${made} listing${made === 1 ? "" : "s"} ready` : "No listings were made");
});

/* ---------- start ---------- */

async function init() {
  try {
    state.profile = await api("/profile");
  } catch (err) {
    if (err.status !== 404) showError(err);
  }
  applyProfile();
  if (!state.profile) openSettings();
  loadHistory();
}

const themePick = $("#theme");
try {
  themePick.value = localStorage.getItem("artisan-theme") || "";
} catch {
  /* storage blocked: the theme still works for this visit */
}
themePick.addEventListener("change", () => {
  const value = themePick.value;
  if (value) document.documentElement.dataset.theme = value;
  else delete document.documentElement.dataset.theme;
  try {
    if (value) localStorage.setItem("artisan-theme", value);
    else localStorage.removeItem("artisan-theme");
  } catch {
    /* ignore */
  }
});

const appReady = init();

$("#logout").addEventListener("click", async () => {
  try {
    await fetch("/auth/logout", { method: "POST" });
  } finally {
    location.href = "/login";
  }
});

// ---- recovery key: a signed-in person makes a new one, after typing their password ----
{
  const keyDialog = $("#key-dialog");
  const keyMessage = $("#key-message");
  const resetKeyDialog = () => {
    $("#key-password").value = "";
    $("#key-ask").hidden = false;
    $("#key-make").hidden = false;
    $("#key-shown").hidden = true;
    $("#key-shown").textContent = "";
    $("#key-copy-app").hidden = true;
    keyMessage.hidden = true;
  };
  $("#open-key").addEventListener("click", () => {
    dialog.close();
    resetKeyDialog();
    keyDialog.showModal();
    $("#key-password").focus();
  });
  $("#key-close").addEventListener("click", () => keyDialog.close());
  $("#key-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    keyMessage.hidden = true;
    const password = $("#key-password").value;
    if (!password) {
      keyMessage.textContent = "Enter your password first.";
      keyMessage.hidden = false;
      return;
    }
    try {
      // Plain fetch: a wrong password answers 401, which must not send her to the login page.
      const response = await fetch("/auth/recovery-key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        keyMessage.textContent = detailText(body) || "That did not work. Try again.";
        keyMessage.hidden = false;
        return;
      }
      $("#key-ask").hidden = true;
      $("#key-make").hidden = true;
      $("#key-shown").textContent = body.recovery_key;
      $("#key-shown").hidden = false;
      $("#key-copy-app").hidden = false;
      $("#key-copy-app").onclick = async () => {
        try {
          await navigator.clipboard.writeText(body.recovery_key);
          $("#key-copy-app").textContent = "Copied";
        } catch {
          $("#key-copy-app").textContent = "Select the key and copy it";
        }
      };
    } catch {
      keyMessage.textContent = "Cannot reach the app. Check that it is still running.";
      keyMessage.hidden = false;
    }
  });
}
