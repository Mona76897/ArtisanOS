"use strict";

/* Orders: who ordered what, who still owes you, and what your time really earns.
   Shares helpers ($, api, money, toast, showError ...) with app.js, which loads first. */

const HOURS_CHIPS = [1, 2, 3, 5, 8];
const SOURCE_NAMES = {
  instagram: "Instagram",
  whatsapp: "WhatsApp",
  in_person: "In person",
  other: "Other",
};

const ordersState = { list: [], editing: null, paying: null, listings: null, fetchedAt: Date.now() };
const LONG_RUN_SECONDS = 4 * 3600;
const ordersMessage = $("#orders-message");
const orderDialog = $("#order-dialog");
const orderMessage = $("#order-message");
const payDialog = $("#pay-dialog");
const payMessage = $("#pay-message");

/* ---------- small helpers ---------- */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const wholeMoney = (value) => money(Math.round(value));

function startOfDay(date) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

function daysAgo(iso) {
  return Math.round((startOfDay(new Date()) - startOfDay(new Date(iso))) / 86400000);
}

function dueDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function shortDate(date) {
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

function whenText(days) {
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  return `${days} days ago`;
}

/* Seconds on the clock now: what the server counted when we loaded, plus the time since. */
function liveSeconds(o) {
  const extra = o.running ? Math.max(0, (Date.now() - ordersState.fetchedAt) / 1000) : 0;
  return Math.floor(o.tracked_seconds + extra);
}

function clockText(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function shortTime(seconds) {
  if (seconds > 0 && seconds < 60) return "under 1m";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return h > 0 ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

function sendPatch(id, body) {
  return api(`/orders/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/* ---------- tabs ---------- */

function route() {
  const onOrders = location.hash === "#orders";
  $("#view-listings").hidden = onOrders;
  $("#view-orders").hidden = !onOrders;
  const current = onOrders ? $("#tab-orders") : $("#tab-listings");
  const other = onOrders ? $("#tab-listings") : $("#tab-orders");
  current.setAttribute("aria-current", "page");
  other.removeAttribute("aria-current");
  if (onOrders) loadOrders();
}
window.addEventListener("hashchange", route);

/* ---------- loading and drawing ---------- */

async function loadOrders() {
  await appReady;
  clearMessage(ordersMessage);
  try {
    const [list, summary] = await Promise.all([api("/orders"), api("/orders/summary")]);
    ordersState.list = list;
    ordersState.fetchedAt = Date.now();
    renderStats(summary);
    renderGroups(list);
    renderAttention(list);
    renderLowest(summary.lowest);
    renderTimerBar();
    tick();
    $("#orders-empty").hidden = list.length > 0;
    $("#orders-export").hidden = list.length === 0;
    $("#customers").replaceChildren(
      ...[...new Set(list.map((o) => o.customer))].map((name) => {
        const option = el("option");
        option.value = name;
        return option;
      }),
    );
  } catch (err) {
    showError(err, ordersMessage);
  }
}

const isOwed = (o) => o.status === "delivered" && !o.paid_at;

// "due today", "due tomorrow", "due in 3 days", "late by 2 days". Late is the only red one.
function dueText(iso) {
  const days = Math.round((dueDate(iso) - startOfDay(new Date())) / 86400000);
  if (days < 0) return { text: `late by ${plural(-days, "day")}`, late: true, days };
  if (days === 0) return { text: "due today", late: false, days };
  if (days === 1) return { text: "due tomorrow", late: false, days };
  return { text: `due in ${days} days`, late: false, days };
}

const OWED_LATE_DAYS = 7;
const DUE_SOON_DAYS = 2;

// What needs you first: unpaid for a week, overdue, or due within two days.
function attentionItems(list) {
  const items = [];
  for (const o of list) {
    if (o.paid_at) continue;
    const last = o.changes?.[o.changes.length - 1];
    if (last && !last.agreed_at) {
      items.push({ o, rank: 1, text: `${o.customer} has not agreed to the new price yet` });
    }
    if (isOwed(o)) {
      const days = daysAgo(o.delivered_at || o.created_at);
      if (days >= OWED_LATE_DAYS) items.push({ o, rank: 0, text: `${o.customer} has not paid for ${days} days` });
    } else if (o.due_date) {
      const due = dueText(o.due_date);
      if (due.late) items.push({ o, rank: 1, text: `${o.customer}'s ${o.item} is ${due.text}` });
      else if (due.days <= DUE_SOON_DAYS) items.push({ o, rank: 2, text: `${o.customer}'s ${o.item} is ${due.text}` });
    }
  }
  return items.sort((a, b) => a.rank - b.rank);
}

function renderAttention(list) {
  const box = $("#attention");
  const items = attentionItems(list);
  box.hidden = items.length === 0;
  const shown = items.slice(0, 4);
  const more = items.length - shown.length;
  box.replaceChildren(
    el("strong", "", "Needs you first"),
    ...shown.map((i) => el("div", i.rank < 2 ? "late" : "", i.text)),
    ...(more > 0 ? [el("div", "", `and ${more} more`)] : []),
  );
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    legacyCopy(text);
  }
}

// Shows the message first so it can be read and edited, then copied.
function showTextDialog(title, sub, text) {
  $("#reminder-title").textContent = title;
  $("#reminder-sub").textContent = sub;
  $("#reminder-text").value = text;
  $("#reminder-dialog").showModal();
  $("#reminder-copy").focus();
}

async function openReceipt(o) {
  try {
    const r = await api(`/orders/${o.id}/receipt`);
    showTextDialog("Receipt", `For ${o.customer}. Send it once the money has arrived.`, r.message);
  } catch (err) {
    showError(err, ordersMessage);
  }
}

async function openReminder(o) {
  try {
    const r = await api(`/orders/${o.id}/reminder`);
    $("#reminder-title").textContent = "Payment reminder";
    $("#reminder-sub").textContent =
      `For ${o.customer}. ${r.days_waiting === 0 ? "Handed over today" : `Waiting ${plural(r.days_waiting, "day")}`}${r.firm ? ", so the wording is a little firmer." : "."}`;
    $("#reminder-text").value = r.message;
    $("#reminder-dialog").showModal();
    $("#reminder-copy").focus();
  } catch (err) {
    showError(err, ordersMessage);
  }
}

$("#reminder-copy").addEventListener("click", async () => {
  await copyText($("#reminder-text").value);
  toast("Copied. Paste it in WhatsApp.");
});
$("#reminder-close").addEventListener("click", () => $("#reminder-dialog").close());

function renderStats(s) {
  const owedOrders = ordersState.list.filter(isOwed);
  $("#st-owed").textContent = money(s.owed_total);
  $("#st-owed").closest(".stat").classList.toggle("owed", s.owed_total > 0);
  if (owedOrders.length === 0) {
    $("#st-owed-sub").textContent = "Nobody owes you right now.";
  } else {
    const oldest = Math.max(...owedOrders.map((o) => daysAgo(o.delivered_at || o.created_at)));
    $("#st-owed-sub").textContent =
      `${plural(owedOrders.length, "order")}` +
      (oldest > 0 ? `, oldest waiting ${plural(oldest, "day")}` : "");
  }

  if (s.avg_hourly === null) {
    $("#st-hourly").textContent = "–";
    $("#st-hourly-sub").textContent = "Add hours when you mark an order as paid to see this.";
  } else {
    $("#st-hourly").textContent = `${wholeMoney(s.avg_hourly)}/h`;
    let versus = "";
    if (s.planned_rate) {
      const diff = s.avg_hourly - s.planned_rate;
      if (diff < -0.5) versus = `${wholeMoney(-diff)} below the ${wholeMoney(s.planned_rate)} you plan. `;
      else if (diff > 0.5) versus = `${wholeMoney(diff)} above the ${wholeMoney(s.planned_rate)} you plan. `;
      else versus = `About the ${wholeMoney(s.planned_rate)} you plan. `;
    }
    $("#st-hourly-sub").textContent = `${versus}From ${plural(s.orders_with_hours, "paid order")} with hours.`;
  }

  $("#st-month").textContent = money(s.paid_this_month);
  $("#st-month-sub").textContent =
    s.discounts_this_month > 0 ? `${money(s.discounts_this_month)} given away as discounts.` : "";

  const nudge = $("#nudge");
  nudge.hidden = s.missing_hours === 0;
  if (s.missing_hours > 0) {
    const one = s.missing_hours === 1;
    nudge.textContent =
      `${plural(s.missing_hours, "paid order")} ${one ? "has" : "have"} no hours, ` +
      `so ${one ? "it is" : "they are"} left out of your hourly figure. Use Add hours on those orders.`;
  }
}

const GROUPS = [
  { title: "Waiting for payment", test: isOwed },
  { title: "Ready to hand over", test: (o) => o.status === "ready" && !o.paid_at },
  { title: "Being made", test: (o) => o.status === "making" && !o.paid_at },
  { title: "Paid", test: (o) => Boolean(o.paid_at), limit: 15 },
];

function byDueDate(a, b) {
  if (a.due_date && b.due_date) return a.due_date.localeCompare(b.due_date) || b.id - a.id;
  if (a.due_date) return -1;
  if (b.due_date) return 1;
  return b.id - a.id;
}

function renderGroups(list) {
  const nodes = [];
  for (const group of GROUPS) {
    let items = list.filter(group.test);
    if (items.length === 0) continue;
    if (group.title === "Ready to hand over" || group.title === "Being made") items.sort(byDueDate);
    const total = items.length;
    if (group.limit) items = items.slice(0, group.limit);

    const section = el("section", "group");
    const heading = el("h2", "", group.title);
    heading.append(el("span", "", total > items.length ? `${items.length} of ${total}` : String(total)));
    const ul = el("ul", "order-list");
    ul.append(...items.map(orderRow));
    section.append(heading, ul);
    nodes.push(section);
  }
  $("#order-groups").replaceChildren(...nodes);
}

function orderRow(o) {
  const li = el("li", "order");
  const info = el("div", "order-info");
  info.append(el("div", "order-item", o.item));
  if (o.lines?.length > 1) {
    info.append(el("div", "order-lines", o.lines.map((l) => `${l.name} ${money(l.price)}`).join(" · ")));
  }

  const meta = el("div", "order-meta");
  meta.append(`${o.customer} · ${SOURCE_NAMES[o.source] || o.source}`);
  const addPart = (text, className) => {
    meta.append(" · ");
    meta.append(className ? el("span", className, text) : text);
  };
  if (o.paid_at) {
    addPart(`paid ${shortDate(new Date(o.paid_at))}`);
    if (o.per_hour !== null) addPart(`${wholeMoney(o.per_hour)}/hour`, "good");
    else addPart("hours not added");
  } else if (isOwed(o)) {
    const days = daysAgo(o.delivered_at || o.created_at);
    addPart(`delivered ${whenText(days)}`, days >= 7 ? "late" : "");
  } else if (o.due_date) {
    const due = dueText(o.due_date);
    addPart(`${due.text} (${shortDate(dueDate(o.due_date))})`, due.late ? "late" : "");
  }
  if (o.changes?.length) {
    const last = o.changes[o.changes.length - 1];
    addPart(`changed ${o.changes.length}×, was ${money(o.changes[0].old_price)}`);
    if (!last.agreed_at) addPart("not agreed yet", "late");
  }
  info.append(meta);
  if (!o.paid_at && o.status !== "delivered") info.append(timerControls(o));

  const amount = el("div", "order-amount", money(o.amount));
  if (o.price_charged !== null && o.price_charged !== o.quoted_price) {
    amount.append(el("small", "", `quoted ${money(o.quoted_price)}`));
  }

  const actions = el("div", "order-actions");
  const action = (label, handler, primary = false) => {
    const b = el("button", `btn small${primary ? " primary" : ""}`, label);
    b.type = "button";
    b.addEventListener("click", handler);
    actions.append(b);
  };
  if (isOwed(o)) {
    action("Mark paid", () => openPayDialog(o), true);
    action("Reminder", () => void openReminder(o));
  }
  else if (o.status === "ready" && !o.paid_at) action("Mark delivered", () => advance(o, "delivered"), true);
  else if (o.status === "making" && !o.paid_at) action("Mark ready", () => advance(o, "ready"), true);
  else if (o.paid_at && o.per_hour === null) action("Add hours", () => openOrderDialog(o, "hours"), true);
  if (o.paid_at) action("Receipt", () => void openReceipt(o));
  if (!o.paid_at) action("Changed", () => openChangeDialog(o));
  action("Edit", () => openOrderDialog(o));

  li.append(info, amount, actions);
  return li;
}

/* ---------- timer ---------- */

async function timerAction(o, action) {
  clearMessage(ordersMessage);
  try {
    await sendPatch(o.id, { timer: action });
    toast(action === "start" ? "Timer started" : action === "pause" ? "Timer paused" : "Timer reset");
    await loadOrders();
  } catch (err) {
    showError(err, ordersMessage);
  }
}

function timerControls(o) {
  const box = el("div", "order-timer");
  if (o.running) box.append(el("span", "dot"));
  if (o.tracked_seconds > 0 || o.running) {
    const time = el("span", "time");
    time.dataset.timer = String(o.id);
    time.textContent = o.running ? clockText(liveSeconds(o)) : shortTime(o.tracked_seconds);
    box.append(time);
  }
  const label = o.running ? "Pause" : o.tracked_seconds > 0 ? "Resume" : "Start timer";
  const button = el("button", "btn small", label);
  button.type = "button";
  button.setAttribute("aria-label", `${label}: ${o.item} for ${o.customer}`);
  button.addEventListener("click", () => timerAction(o, o.running ? "pause" : "start"));
  box.append(button);
  return box;
}

const runningOrder = () => ordersState.list.find((o) => o.running);

function renderTimerBar() {
  const o = runningOrder();
  $("#timer-bar").hidden = !o;
  if (o) $("#timer-bar-what").textContent = `Working on ${o.item} for ${o.customer}`;
}

$("#timer-bar-pause").addEventListener("click", () => {
  const o = runningOrder();
  if (o) timerAction(o, "pause");
});

function tick() {
  if ($("#view-orders").hidden) return;
  const o = runningOrder();
  if (!o) return;
  const seconds = liveSeconds(o);
  $("#timer-bar-clock").textContent = clockText(seconds);
  $("#timer-bar-long").hidden = seconds < LONG_RUN_SECONDS;
  for (const node of $$(`[data-timer='${o.id}']`)) node.textContent = clockText(seconds);
}
setInterval(tick, 1000);

function renderLowest(lowest) {
  $("#lowest").hidden = lowest.length === 0;
  $("#lowest-list").replaceChildren(
    ...lowest.map((low) => {
      const li = el("li", "plain-row");
      li.append(el("span", "", `${low.item} for ${low.customer}`), el("b", "", `${wholeMoney(low.per_hour)}/hour`));
      return li;
    }),
  );
}

async function advance(o, status) {
  clearMessage(ordersMessage);
  try {
    await sendPatch(o.id, { status });
    toast(status === "delivered" ? "Marked as delivered" : "Marked as ready");
    await loadOrders();
  } catch (err) {
    showError(err, ordersMessage);
  }
}

/* ---------- hours chips ---------- */

function buildChips(container, input) {
  const sync = () => {
    for (const b of $$("button", container)) {
      const on = input.value !== "" && Number(input.value) === Number(b.dataset.hours);
      b.setAttribute("aria-pressed", String(on));
    }
  };
  container.replaceChildren(
    ...HOURS_CHIPS.map((h) => {
      const b = el("button", "", `${h}h`);
      b.type = "button";
      b.dataset.hours = String(h);
      b.addEventListener("click", () => {
        input.value = String(h);
        sync();
      });
      return b;
    }),
  );
  input.addEventListener("input", sync);
  return sync;
}

const syncOrderChips = buildChips($("#o-hours-chips"), $("#o-hours"));
const syncPayChips = buildChips($("#p-hours-chips"), $("#p-hours"));

/* ---------- order dialog (new and edit) ---------- */

async function fillListingChoices() {
  const select = $("#o-from");
  if (!ordersState.listings) {
    try {
      ordersState.listings = await api("/listings?limit=30");
    } catch {
      ordersState.listings = [];
    }
  }
  select.replaceChildren(el("option", "", "Choose a listing…"));
  select.firstChild.value = "";
  ordersState.listings.forEach((item, index) => {
    const option = el("option", "", `${item.listing.title}, ${money(item.price.price, item.price.currency)}`);
    option.value = String(index);
    select.append(option);
  });
}

$("#o-from").addEventListener("change", (e) => {
  const item = ordersState.listings?.[Number(e.target.value)];
  if (!item) return;
  $("#o-item").value = item.listing.title.slice(0, 120);
  $("#o-price").value = item.price.price;
  $("#o-materials").value = item.price.materials;
});

$("#o-paid").addEventListener("change", () => {
  $("#o-paid-fields").hidden = !$("#o-paid").checked;
});

let orderDeleteTimer;
function disarmOrderDelete() {
  clearTimeout(orderDeleteTimer);
  const button = $("#delete-order");
  button.classList.remove("armed");
  button.textContent = "Delete order";
}

function openOrderDialog(order, focus = "") {
  ordersState.editing = order ? order.id : null;
  clearMessage(orderMessage);
  disarmOrderDelete();
  $("#order-dialog-title").textContent = order ? "Edit order" : "New order";
  $("#save-order").textContent = order ? "Save changes" : "Save order";
  $("#o-from-wrap").hidden = Boolean(order);
  $("#o-voice-wrap").hidden = Boolean(order);
  voiceReset();
  $("#delete-order").hidden = !order;
  $("#o-more").open = Boolean(order);

  $("#o-item").value = order?.item ?? "";
  showRemember();
  $("#o-customer").value = order?.customer ?? "";
  $("#o-source").value = order?.source ?? "instagram";
  $("#o-due").value = order?.due_date ?? "";
  $("#o-price").value = order?.quoted_price ?? "";
  $("#o-materials").value = order?.materials_cost || "";
  $("#o-notes").value = order?.notes ?? "";
  $("#o-status").value = order?.status ?? "making";
  $("#o-hours").value = order?.hours ?? "";
  $("#o-charged").value = order?.price_charged ?? "";
  $("#o-paid").checked = Boolean(order?.paid_at);
  $("#o-paid-fields").hidden = !order?.paid_at;
  $("#o-method").value = order?.pay_method ?? "upi";
  $("#o-ref").value = order?.pay_ref ?? "";
  $("#o-suggest-hint").textContent = SUGGEST_HINT;
  loadLines(order);
  syncOrderChips();
  const line = $("#o-timer-line");
  line.hidden = !order || (order.tracked_seconds === 0 && !order.running);
  if (!line.hidden) {
    $("#o-timer-text").textContent =
      `Timer counted ${shortTime(order.tracked_seconds)}${order.running ? " so far" : ""}.`;
    $("#o-timer-use").hidden = order.tracked_hours === null;
  }

  if (!order) fillListingChoices();
  orderDialog.showModal();
  if (focus === "hours") $("#o-hours").focus();
}

$("#o-timer-use").addEventListener("click", () => {
  const order = ordersState.list.find((o) => o.id === ordersState.editing);
  if (!order || order.tracked_hours === null) return;
  $("#o-hours").value = String(order.tracked_hours);
  syncOrderChips();
  toast("Hours filled from the timer");
});

$("#o-timer-reset").addEventListener("click", async () => {
  const order = ordersState.list.find((o) => o.id === ordersState.editing);
  if (!order) return;
  try {
    await sendPatch(order.id, { timer: "reset" });
    orderDialog.close();
    toast("Timer reset");
    await loadOrders();
  } catch (err) {
    showError(err, orderMessage);
  }
});

$("#new-order").addEventListener("click", () => openOrderDialog(null));
$("#cancel-order").addEventListener("click", () => orderDialog.close());

$("#order-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearMessage(orderMessage);
  const base = {
    customer: $("#o-customer").value.trim(),
    item: $("#o-item").value.trim(),
    source: $("#o-source").value,
    quoted_price: Number($("#o-price").value),
    materials_cost: numberOr("#o-materials", 0),
    due_date: $("#o-due").value || null,
    notes: $("#o-notes").value.trim(),
  };
  const extras = readExtras();
  if (extras === null) return;
  let hoursPart = { hours: $("#o-hours").value.trim() };
  if (extras.length > 0) {
    base.lines = [
      {
        name: base.item,
        price: base.quoted_price,
        materials_cost: base.materials_cost,
        hours: numberOr("#o-hours", 0),
      },
      ...extras,
    ];
    // The server adds the items up. Hours are only sent for single-item orders.
    for (const key of ["item", "quoted_price", "materials_cost"]) delete base[key];
    hoursPart = {};
  } else if (ordersState.editing && ordersState.hadLines) {
    base.lines = [];
  }
  const adjustments = ordersState.editing ? ordersState.adjustments ?? [] : [];
  if (adjustments.length > 0) {
    base.lines = [
      ...(base.lines?.length ? base.lines : [
        {
          name: base.item,
          price: base.quoted_price,
          materials_cost: base.materials_cost,
          hours: numberOr("#o-hours", 0),
        },
      ]),
      ...adjustments,
    ];
    for (const key of ["item", "quoted_price", "materials_cost"]) delete base[key];
    hoursPart = {};
  }
  const paid = $("#o-paid").checked;
  const editing = ordersState.editing;
  const request = editing
    ? sendPatch(editing, {
        ...base,
        status: $("#o-status").value,
        ...hoursPart,
        price_charged: $("#o-charged").value.trim(),
        paid,
        pay_method: paid ? $("#o-method").value : "",
        pay_ref: paid ? $("#o-ref").value.trim() : "",
      })
    : api("/orders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(base),
      });
  const save = $("#save-order");
  save.disabled = true;
  try {
    await request;
    orderDialog.close();
    toast(editing ? "Order saved" : "Order added");
    await loadOrders();
  } catch (err) {
    showError(err, orderMessage);
  } finally {
    save.disabled = false;
  }
});

$("#delete-order").addEventListener("click", async () => {
  const button = $("#delete-order");
  if (!button.classList.contains("armed")) {
    button.classList.add("armed");
    button.textContent = "Click again to delete";
    orderDeleteTimer = setTimeout(disarmOrderDelete, 3500);
    return;
  }
  disarmOrderDelete();
  try {
    await api(`/orders/${ordersState.editing}`, { method: "DELETE" });
    orderDialog.close();
    toast("Order deleted");
    await loadOrders();
  } catch (err) {
    if (err.status === 404) {
      orderDialog.close();
      await loadOrders();
    } else {
      showError(err, orderMessage);
    }
  }
});

/* ---------- mark as paid ---------- */

const payMethod = () => $("input[name='p-method']:checked").value;

function showRefField() {
  $("#p-ref-wrap").hidden = payMethod() !== "upi";
}
$$("input[name='p-method']").forEach((radio) => radio.addEventListener("change", showRefField));

function openPayDialog(order) {
  ordersState.paying = order.id;
  clearMessage(payMessage);
  $("#pay-sub").textContent = `${order.item} for ${order.customer}. You quoted ${money(order.quoted_price)}.`;
  $("#p-amount").value = order.amount;
  $("#p-hours").value = order.hours ?? order.tracked_hours ?? "";
  const hint = $("#p-timer-hint");
  hint.hidden = order.tracked_hours === null;
  if (!hint.hidden) {
    hint.textContent = `Your timer counted ${shortTime(order.tracked_seconds)}${
      order.hours !== null && order.hours !== order.tracked_hours ? `. You had saved ${order.hours} hours.` : "."
    } Change it if the timer missed some work.`;
  }
  $("#p-costs").value = "";
  $("#p-costs-hint").textContent = "Taken off your earnings per hour. Leave it empty if it cost nothing.";
  void api(`/orders/${order.id}/suggested-costs`)
    .then((guess) => {
      if (ordersState.paying !== order.id || $("#p-costs").value !== "") return;
      $("#p-costs").value = guess.amount || "";
      $("#p-costs-hint").textContent = `From your Shop settings: ${guess.summary}. Change it if this order cost something different.`;
    })
    .catch(() => {});
  $("#p-ref").value = "";
  $("input[name='p-method'][value='upi']").checked = true;
  showRefField();
  syncPayChips();
  payDialog.showModal();
}

$("#cancel-pay").addEventListener("click", () => payDialog.close());

$("#pay-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearMessage(payMessage);
  const save = $("#save-pay");
  save.disabled = true;
  try {
    await sendPatch(ordersState.paying, {
      paid: true,
      price_charged: Number($("#p-amount").value),
      pay_method: payMethod(),
      pay_ref: payMethod() === "upi" ? $("#p-ref").value.trim() : "",
      hours: $("#p-hours").value.trim(),
      other_costs: $("#p-costs").value.trim(),
    });
    payDialog.close();
    toast("Marked as paid");
    await loadOrders();
  } catch (err) {
    showError(err, payMessage);
  } finally {
    save.disabled = false;
  }
});

route();

/* ---------- quote a customer ---------- */

const quoteDialog = $("#quote-dialog");
const syncQuoteChips = buildChips($("#q-hours-chips"), $("#q-hours"));
const quoteMessage = $("#quote-message");
let lastQuote = null;

function resetQuote() {
  lastQuote = null;
  clearMessage(quoteMessage);
  $("#quote-result").hidden = true;
  $("#quote-copy").hidden = true;
  $("#quote-order").hidden = true;
  $("#quote-go").textContent = "Work out the price";
}

$("#new-quote").addEventListener("click", () => {
  $("#quote-form").reset();
  resetQuote();
  syncQuoteChips();
  quoteDialog.showModal();
});

$("#quote-close").addEventListener("click", () => quoteDialog.close());

// Any change to the inputs makes the shown price out of date.
$("#quote-form").addEventListener("input", (e) => {
  if (lastQuote && e.target.id !== "quote-text") resetQuote();
});

$("#quote-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearMessage(quoteMessage);
  const days = $("#q-days").value;
  try {
    lastQuote = await api("/quote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item: $("#q-item").value.trim(),
        customer: $("#q-customer").value.trim(),
        materials_cost: Number($("#q-materials").value),
        hours: Number($("#q-hours").value),
        days: days ? Number(days) : null,
        deposit_pct: Number($("#q-deposit").value),
      }),
    });
  } catch (err) {
    showError(err, quoteMessage);
    return;
  }
  $("#quote-price").textContent = money(lastQuote.price);
  $("#quote-text").value = lastQuote.message;
  $("#quote-result").hidden = false;
  $("#quote-copy").hidden = false;
  $("#quote-order").hidden = false;
  $("#quote-go").textContent = "Work out again";
});

$("#quote-copy").addEventListener("click", async () => {
  const text = $("#quote-text").value;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    legacyCopy(text);
  }
  toast("Message copied");
});

$("#quote-order").addEventListener("click", () => {
  if (!lastQuote) return;
  const item = $("#q-item").value.trim();
  const customer = $("#q-customer").value.trim();
  const materials = $("#q-materials").value;
  const hours = $("#q-hours").value;
  const price = lastQuote.price;
  quoteDialog.close();
  openOrderDialog(null);
  $("#o-item").value = item;
  $("#o-customer").value = customer;
  $("#o-price").value = String(price);
  $("#o-materials").value = materials;
  $("#o-source").value = "whatsapp";
  const note = `Quoted ${money(price)} for ${hours} h.`;
  $("#o-notes").value = note;
});

/* ---------- speak an order ---------- */

const speakBtn = $("#o-speak");
const voiceStatus = $("#o-voice-status");
const heardLine = $("#o-heard");
const VOICE_HINT = "Say it in Tamil, English or both.";
const MAX_RECORD_MS = 60000;
let recorder = null;
let recordStream = null;
let recordChunks = [];
let recordTimer = null;
let recordDiscard = false;

function releaseMic() {
  clearTimeout(recordTimer);
  recordStream?.getTracks().forEach((t) => t.stop());
  recordStream = null;
  recorder = null;
}

function voiceReset() {
  if (recorder && recorder.state !== "inactive") {
    recordDiscard = true;
    recorder.stop();
  } else {
    releaseMic();
  }
  speakBtn.classList.remove("recording");
  speakBtn.disabled = false;
  speakBtn.textContent = "Speak the order";
  voiceStatus.textContent = VOICE_HINT;
  heardLine.hidden = true;
}

function pickAudioType() {
  for (const t of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(t)) return t;
  }
  return "";
}

function applyVoice(v) {
  const fills = [
    ["#o-customer", v.customer],
    ["#o-item", v.item],
    ["#o-source", v.source],
    ["#o-due", v.due_date],
    ["#o-price", v.quoted_price],
    ["#o-materials", v.materials_cost],
    ["#o-hours", v.hours],
    ["#o-notes", v.notes],
  ];
  let filled = 0;
  for (const [sel, value] of fills) {
    if (value === null || value === undefined || value === "") continue;
    $(sel).value = String(value);
    filled += 1;
  }
  if (v.hours) syncOrderChips();
  if (v.lines?.length >= 2) {
    applyVoiceLines(v);
    filled += 1;
  }
  heardLine.textContent = v.heard ? `I heard: ${v.heard}` : "";
  heardLine.hidden = !v.heard;
  if (!voiceStatus.textContent.startsWith("Check the details below. The")) {
    voiceStatus.textContent = filled
      ? "Check the details below, then save."
      : "I could not find order details. Try again, a little slower.";
  }
}

async function sendRecording(blob) {
  speakBtn.disabled = true;
  speakBtn.textContent = "Working it out…";
  voiceStatus.textContent = "";
  try {
    const form = new FormData();
    form.append("audio", blob, "order.webm");
    applyVoice(await api("/orders/voice", { method: "POST", body: form }));
  } catch (err) {
    showError(err, orderMessage);
    voiceStatus.textContent = VOICE_HINT;
  } finally {
    speakBtn.disabled = false;
    speakBtn.textContent = "Speak again";
  }
}

speakBtn.addEventListener("click", async () => {
  if (recorder?.state === "recording") {
    recorder.stop();
    return;
  }
  clearMessage(orderMessage);
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    voiceStatus.textContent = "This browser cannot record. Use Chrome or Edge.";
    return;
  }
  try {
    recordStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    voiceStatus.textContent = "The microphone is blocked. Allow it in the address bar, then try again.";
    return;
  }
  recordChunks = [];
  recordDiscard = false;
  const type = pickAudioType();
  recorder = new MediaRecorder(recordStream, type ? { mimeType: type } : undefined);
  const mine = recorder;
  recorder.addEventListener("dataavailable", (e) => e.data.size && recordChunks.push(e.data));
  recorder.addEventListener("stop", () => {
    const blob = new Blob(recordChunks, { type: mine.mimeType || type || "audio/webm" });
    const discard = recordDiscard;
    releaseMic();
    speakBtn.classList.remove("recording");
    if (discard) return;
    if (blob.size < 1000) {
      speakBtn.textContent = "Speak the order";
      voiceStatus.textContent = "I did not hear anything. Try again.";
      return;
    }
    void sendRecording(blob);
  });
  recorder.start();
  speakBtn.classList.add("recording");
  speakBtn.textContent = "Stop";
  voiceStatus.textContent = "Listening… press Stop when you are done.";
  recordTimer = setTimeout(() => recorder?.state === "recording" && recorder.stop(), MAX_RECORD_MS);
});

orderDialog.addEventListener("close", voiceReset);

/* ---------- suggest a price for an order ---------- */

const SUGGEST_HINT = "Uses the materials cost and hours with your shop settings.";
const suggestBtn = $("#o-suggest");
const suggestHint = $("#o-suggest-hint");

suggestBtn.addEventListener("click", async () => {
  clearMessage(orderMessage);
  const materials = $("#o-materials").value;
  const hours = Number($("#o-hours").value);
  if (materials === "") {
    suggestHint.textContent = "Enter the materials cost first (0 if none).";
    $("#o-materials").focus();
    return;
  }
  if (!(hours > 0)) {
    suggestHint.textContent = "Add the hours it takes or took, then press Suggest a price again.";
    $("#o-hours").focus();
    return;
  }
  suggestBtn.disabled = true;
  try {
    const quote = await api("/quote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item: $("#o-item").value.trim() || "order",
        materials_cost: Number(materials),
        hours,
      }),
    });
    $("#o-price").value = String(quote.price);
    suggestHint.textContent = `Suggested ${money(quote.price)} for ${hours} h. Change it if you like.`;
  } catch (err) {
    showError(err, orderMessage);
  } finally {
    suggestBtn.disabled = false;
  }
});

/* ---------- several items in one order ---------- */

const extraList = $("#o-extra-items");
const totalLine = $("#o-total");

function extraField(cls, label, attrs) {
  const wrap = el("div", cls);
  const id = `x${Math.random().toString(36).slice(2, 8)}`;
  const lab = el("label", "", label);
  lab.htmlFor = id;
  const input = document.createElement("input");
  input.id = id;
  for (const [k, v] of Object.entries(attrs)) input.setAttribute(k, v);
  wrap.append(lab, input);
  return { wrap, input };
}

function addExtra(values = {}) {
  const li = el("li", "extra-item");
  const name = extraField("f-name", "Item name", { type: "text", maxlength: "80" });
  const price = extraField("", "Price (₹)", { type: "number", inputmode: "decimal", min: "0", step: "any" });
  const materials = extraField("", "Materials (₹)", { type: "number", inputmode: "decimal", min: "0", step: "any", placeholder: "0" });
  const hours = extraField("", "Hours", { type: "number", inputmode: "decimal", min: "0", step: "any" });
  name.input.setAttribute("list", "products");
  name.input.value = values.name ?? "";
  price.input.value = values.price ?? "";
  materials.input.value = values.materials_cost || "";
  hours.input.value = values.hours ?? "";

  const actions = el("div", "extra-actions");
  const suggest = el("button", "btn small", "Suggest a price");
  suggest.type = "button";
  const remove = el("button", "btn small ghost", "Remove item");
  remove.type = "button";
  const hint = el("span", "hint extra-hint", values.note ?? "");
  actions.append(suggest, remove, hint);
  li.append(name.wrap, price.wrap, materials.wrap, hours.wrap, actions);

  suggest.addEventListener("click", async () => {
    if (materials.input.value === "" || !(Number(hours.input.value) > 0)) {
      hint.textContent = "Enter the materials cost and hours first.";
      return;
    }
    suggest.disabled = true;
    try {
      const quote = await api("/quote", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          item: name.input.value.trim() || "item",
          materials_cost: Number(materials.input.value),
          hours: Number(hours.input.value),
        }),
      });
      price.input.value = String(quote.price);
      hint.textContent = `Suggested ${money(quote.price)}. Change it if you like.`;
      showTotal();
    } catch (err) {
      showError(err, orderMessage);
    } finally {
      suggest.disabled = false;
    }
  });
  remove.addEventListener("click", () => {
    li.remove();
    showTotal();
  });
  li.addEventListener("input", showTotal);
  name.input.addEventListener("change", () => fillFromProduct(name.input, materials.input, hours.input));
  extraList.append(li);
  showTotal();
  return name.input;
}

function extraValues() {
  return $$(".extra-item", extraList).map((li) => {
    const [name, price, materials, hours] = $$("input", li);
    return { name: name.value.trim(), price: price.value, materials: materials.value, hours: hours.value };
  });
}

function showTotal() {
  const extras = extraValues();
  totalLine.hidden = extras.length === 0;
  $("#o-suggest-all").hidden = extras.length === 0;
  $("#o-hours-label").textContent = extras.length === 0 ? "Hours it took" : "Hours for this item";
  if (extras.length === 0) return;
  const items = [
    { price: $("#o-price").value, materials: $("#o-materials").value, hours: $("#o-hours").value },
    ...extras,
  ];
  const sum = (key) => items.reduce((t, i) => t + (Number(i[key]) || 0), 0);
  const allHours = items.every((i) => Number(i.hours) > 0);
  totalLine.textContent =
    `Order total ${money(sum("price"))}, materials ${money(sum("materials"))}` +
    (allHours ? `, ${+sum("hours").toFixed(2)} h.` : ". Hours are missing for some items.");
}

// Returns the extra items for saving, or null (after showing a message) if one is incomplete.
function readExtras() {
  const rows = extraValues();
  for (const [i, row] of rows.entries()) {
    if (!row.name || row.price === "") {
      showMessage(orderMessage, `Item ${i + 2} needs a name and a price. Press Suggest a price, or type one.`);
      return null;
    }
  }
  return rows.map((r) => ({
    name: r.name,
    price: Number(r.price),
    materials_cost: Number(r.materials) || 0,
    hours: Number(r.hours) > 0 ? Number(r.hours) : null,
  }));
}

function loadLines(order) {
  extraList.replaceChildren();
  // Customer changes are kept as they are; they are edited with the "Changed" button instead.
  ordersState.adjustments = (order?.lines ?? []).filter((l) => l.adjustment);
  const regular = (order?.lines ?? []).filter((l) => !l.adjustment);
  ordersState.hadLines = regular.length > 0 && Boolean(order?.lines?.length);
  if (regular.length > 0) {
    const [first, ...rest] = regular;
    $("#o-item").value = first.name;
    $("#o-price").value = first.price;
    $("#o-materials").value = first.materials_cost || "";
    $("#o-hours").value = first.hours ?? "";
    for (const line of rest) addExtra(line);
  }
  showTotal();
}

$("#o-add-item").addEventListener("click", () => addExtra().focus());
for (const sel of ["#o-price", "#o-materials", "#o-hours"]) $(sel).addEventListener("input", showTotal);

// Several items were spoken: the first goes in the main boxes, the rest become extra rows.
// Totals said once for the whole order are shared equally between items that have no value.
function applyVoiceLines(v) {
  const n = v.lines.length;
  const share = (total) => (total ? +(total / n).toFixed(2) : null);
  const sharedMaterials = v.lines.some((l) => l.materials_cost == null) && Boolean(v.materials_cost);
  const sharedHours = v.lines.some((l) => l.hours == null) && Boolean(v.hours);
  const items = v.lines.map((l) => ({
    name: l.name,
    price: l.price,
    materials_cost: l.materials_cost ?? share(v.materials_cost),
    hours: l.hours ?? share(v.hours),
    note: [
      l.materials_cost == null && v.materials_cost ? "materials cost" : "",
      l.hours == null && v.hours ? "hours" : "",
    ]
      .filter(Boolean)
      .join(" and "),
  }));
  const [first, ...rest] = items;
  extraList.replaceChildren();
  $("#o-item").value = first.name;
  $("#o-price").value = first.price ?? "";
  $("#o-materials").value = first.materials_cost ?? "";
  $("#o-hours").value = first.hours ?? "";
  for (const item of rest) {
    addExtra({ ...item, note: item.note ? `The ${item.note} was shared equally. Change it if needed.` : "" });
  }
  if (sharedMaterials || sharedHours) {
    const what = [sharedMaterials ? "materials cost" : "", sharedHours ? "hours" : ""].filter(Boolean).join(" and ");
    voiceStatus.textContent = `Check the details below. The ${what} you said once was shared equally between the items.`;
  }
  syncOrderChips();
  showTotal();
}

// One press fills the price of every item that has its materials cost and hours.
$("#o-suggest-all").addEventListener("click", async () => {
  clearMessage(orderMessage);
  const rows = [
    {
      name: $("#o-item").value.trim(),
      materials: $("#o-materials").value,
      hours: $("#o-hours").value,
      setPrice: (v) => ($("#o-price").value = v),
    },
    ...$$(".extra-item", extraList).map((li) => {
      const [name, price, materials, hours] = $$("input", li);
      return { name: name.value.trim(), materials: materials.value, hours: hours.value, setPrice: (v) => (price.value = v) };
    }),
  ];
  const button = $("#o-suggest-all");
  button.disabled = true;
  let done = 0;
  try {
    for (const row of rows) {
      if (row.materials === "" || !(Number(row.hours) > 0)) continue;
      const quote = await api("/quote", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item: row.name || "item", materials_cost: Number(row.materials), hours: Number(row.hours) }),
      });
      row.setPrice(String(quote.price));
      done += 1;
    }
  } catch (err) {
    showError(err, orderMessage);
  } finally {
    button.disabled = false;
  }
  showTotal();
  const skipped = rows.length - done;
  toast(
    skipped > 0
      ? `Suggested ${done} of ${rows.length} prices. The others need materials cost and hours.`
      : "Prices suggested. Change any you like.",
  );
});


/* ---------- my items (saved materials and hours) ---------- */

const itemsState = { list: [] };
const itemsMessage = $("#items-message");

async function loadProducts() {
  try {
    itemsState.list = await api("/products");
  } catch {
    itemsState.list = [];
  }
  $("#products").replaceChildren(
    ...itemsState.list.map((p) => {
      const option = el("option");
      option.value = p.name;
      return option;
    }),
  );
}

const findProduct = (name) => itemsState.list.find((p) => p.name.toLowerCase() === name.trim().toLowerCase());

// Fills materials and hours from a saved item, but never overwrites what was already typed.
function fillFromProduct(nameInput, materialsInput, hoursInput) {
  const product = findProduct(nameInput.value);
  if (!product) return false;
  let filled = false;
  if (materialsInput.value === "" && product.materials_cost > 0) {
    materialsInput.value = String(product.materials_cost);
    filled = true;
  }
  if (hoursInput.value === "" && product.hours) {
    hoursInput.value = String(product.hours);
    filled = true;
  }
  if (filled) toast(`Filled in from your saved ${product.name}`);
  return filled;
}

$("#o-item").addEventListener("change", () => {
  fillFromProduct($("#o-item"), $("#o-materials"), $("#o-hours"));
  showRemember();
});
$("#o-item").addEventListener("input", showRemember);
$("#q-item").addEventListener("change", () => fillFromProduct($("#q-item"), $("#q-materials"), $("#q-hours")));

// "Remember this item" appears for a name that is not saved yet.
function showRemember() {
  const name = $("#o-item").value.trim();
  $("#o-remember").hidden = name === "" || Boolean(findProduct(name));
}

$("#o-remember").addEventListener("click", async () => {
  const name = $("#o-item").value.trim();
  try {
    await saveProduct({ name, materials_cost: numberOr("#o-materials", 0), hours: $("#o-hours").value || null });
    toast(`Saved ${name} to My items`);
    showRemember();
  } catch (err) {
    showError(err, orderMessage);
  }
});

async function saveProduct(body) {
  const saved = await api("/products", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  await loadProducts();
  return saved;
}

function drawItems() {
  $("#items-empty").hidden = itemsState.list.length > 0;
  $("#items-list").replaceChildren(
    ...itemsState.list.map((p) => {
      const li = el("li", "items-row");
      const text = [`${p.name}`, `materials ${money(p.materials_cost)}`, p.hours ? `${p.hours} h` : "no hours saved"];
      const label = el("span", "", text.join(" · "));
      const edit = el("button", "btn small ghost", "Edit");
      edit.type = "button";
      edit.addEventListener("click", () => {
        $("#i-name").value = p.name;
        $("#i-materials").value = p.materials_cost || "";
        $("#i-hours").value = p.hours ?? "";
        $("#i-materials").focus();
      });
      const remove = el("button", "btn small ghost", "Remove");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        try {
          await api(`/products/${p.id}`, { method: "DELETE" });
          await loadProducts();
          drawItems();
        } catch (err) {
          showError(err, itemsMessage);
        }
      });
      li.append(label, edit, remove);
      return li;
    }),
  );
}

$("#my-items").addEventListener("click", async () => {
  clearMessage(itemsMessage);
  await loadProducts();
  drawItems();
  $("#items-dialog").showModal();
});
$("#items-close").addEventListener("click", () => $("#items-dialog").close());

$("#items-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearMessage(itemsMessage);
  try {
    await saveProduct({
      name: $("#i-name").value.trim(),
      materials_cost: numberOr("#i-materials", 0),
      hours: $("#i-hours").value || null,
    });
    drawItems();
    $("#items-form").reset();
    toast("Item saved");
    $("#i-name").focus();
  } catch (err) {
    showError(err, itemsMessage);
  }
});

void appReady.then(loadProducts);


/* ---------- customer changes ---------- */

const changeDialog = $("#change-dialog");
const changeMessage = $("#change-message");

function agreedText(change) {
  return change.agreed_at ? `agreed ${shortDate(new Date(change.agreed_at))}` : "not agreed yet";
}

function drawChanges(order) {
  $("#change-sub").textContent =
    `${order.item} for ${order.customer}. The price is now ${money(order.quoted_price)}` +
    (order.hours ? `, about ${order.hours} hours.` : ".");
  $("#change-history").replaceChildren(
    ...order.changes.map((change, index) => {
      const li = el("li", "change-row");
      const text = el("span", "");
      text.append(
        el("strong", "", `Change ${index + 1}: `),
        `${change.note}. ${money(change.old_price)} to ${money(change.new_price)}, `,
        el("span", change.agreed_at ? "good" : "late", agreedText(change)),
      );
      const message = el("button", "btn small ghost", "Message");
      message.type = "button";
      message.addEventListener("click", () => void openChangeMessage(order, index));
      li.append(text, message);
      if (!change.agreed_at) {
        const agree = el("button", "btn small", "Mark agreed");
        agree.type = "button";
        agree.addEventListener("click", () => void markAgreed(order, index));
        li.append(agree);
      }
      return li;
    }),
  );
}

async function openChangeMessage(order, index) {
  try {
    const r = await api(`/orders/${order.id}/changes/${index}/message`);
    showTextDialog("Message about the change", `For ${order.customer}. Send it and wait for a yes.`, r.message);
  } catch (err) {
    showError(err, changeMessage);
  }
}

async function markAgreed(order, index) {
  try {
    const updated = await api(`/orders/${order.id}/changes/${index}/agree`, { method: "POST" });
    ordersState.changing = updated;
    drawChanges(updated);
    toast("Marked as agreed");
    await loadOrders();
  } catch (err) {
    showError(err, changeMessage);
  }
}

function openChangeDialog(order) {
  ordersState.changing = order;
  clearMessage(changeMessage);
  $("#change-form").reset();
  $("#c-total").textContent = "";
  drawChanges(order);
  changeDialog.showModal();
  $("#c-note").focus();
}

function showChangeTotal() {
  const order = ordersState.changing;
  const delta = Number($("#c-price").value) || 0;
  $("#c-total").textContent = order ? `New total: ${money(order.quoted_price + delta)} (was ${money(order.quoted_price)}).` : "";
}
$("#c-price").addEventListener("input", showChangeTotal);

$("#c-suggest").addEventListener("click", async () => {
  clearMessage(changeMessage);
  const hours = Number($("#c-hours").value);
  const materials = Number($("#c-materials").value) || 0;
  if (!(hours > 0) || materials < 0) {
    showMessage(changeMessage, "Enter the extra hours first (a number above 0), then press Suggest a price.");
    return;
  }
  try {
    const quote = await api("/quote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ item: $("#c-note").value.trim() || "Extra work", materials_cost: materials, hours, extra: true }),
    });
    $("#c-price").value = quote.price;
    showChangeTotal();
  } catch (err) {
    showError(err, changeMessage);
  }
});

$("#close-change").addEventListener("click", () => changeDialog.close());

$("#change-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearMessage(changeMessage);
  const order = ordersState.changing;
  const save = $("#save-change");
  save.disabled = true;
  try {
    const updated = await api(`/orders/${order.id}/changes`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        note: $("#c-note").value.trim(),
        price_delta: Number($("#c-price").value) || 0,
        materials_delta: Number($("#c-materials").value) || 0,
        hours_delta: Number($("#c-hours").value) || 0,
        new_due_date: $("#c-due").value || null,
        agreed: $("#c-agreed").checked,
      }),
    });
    changeDialog.close();
    await loadOrders();
    await openChangeMessage(updated, updated.changes.length - 1);
  } catch (err) {
    showError(err, changeMessage);
  } finally {
    save.disabled = false;
  }
});
