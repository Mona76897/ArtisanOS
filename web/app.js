"use strict";

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const MAX_EDGE = 1600;
const KEEP_AS_IS_BYTES = 1.5 * 1024 * 1024;
const ALLOWED_TYPES = ["image/jpeg", "image/png", "image/webp"];

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const state = { profile: null, file: null, previewUrl: null, current: null, busy: false };

/* ---------- helpers ---------- */

class AppError extends Error {
  constructor(message, detail = "", status = 0) {
    super(message);
    this.detail = detail;
    this.status = status;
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
  if (status === 404 || status === 422) return detail || "Check the numbers and try again.";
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
  if (!response.ok) {
    const detail = detailText(body);
    throw new AppError(messageFor(response.status, detail), detail, response.status);
  }
  return body;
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

  const body = new FormData();
  body.append("image", state.file);
  body.append("materials_cost", $("#materials").value);
  body.append("hours", $("#hours").value);
  const notes = $("#notes").value.trim();
  if (notes) body.append("notes", notes);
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

function showResult({ listing, price }, { fresh = false } = {}) {
  state.current = { listing, price };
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
  if (!fresh || window.matchMedia("(max-width: 860px)").matches) {
    $("#result-col").scrollIntoView({ block: "start" });
  }
}

/* ---------- copy ---------- */

const copyValue = {
  title: (c) => c.listing.title,
  caption: (c) => c.listing.caption,
  tags: (c) => c.listing.tags.join(", "),
  hashtags: (c) => hashtags(c.listing.tags).join(" "),
  price: (c) => String(c.price.price),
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
  toast("Copied");
});

/* ---------- history ---------- */

function renderHistory(items) {
  $("#history-empty").hidden = items.length > 0;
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

init();
