/* Kanzlei-Zeiterfassung – Web-Oberfläche (ohne externe Bibliotheken). */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const app = $("#app");
const state = { me: null, kanzlei: "Kanzlei", timer: null, users: null };

/* ------------------------------------------------------------------ Hilfen */
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
function fmtMin(m) {
  if (m === null || m === undefined) return "–";
  const s = m < 0 ? "-" : "";
  m = Math.abs(Math.round(m));
  return `${s}${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;
}
function fmtSigned(m) {
  if (!m) return "0:00";
  return (m > 0 ? "+" : "") + fmtMin(m);
}
function signClass(m) { return m > 0 ? "pos" : m < 0 ? "neg" : ""; }
/** "8", "7,5", "7.5", "7:30" -> Minuten */
function parseHours(s) {
  s = String(s || "").trim().replace(",", ".");
  if (!s) return 0;
  const neg = s.startsWith("-");
  if (neg) s = s.slice(1);
  let m;
  if (s.includes(":")) {
    const [h, mm] = s.split(":");
    m = (parseInt(h || "0", 10) * 60) + parseInt(mm || "0", 10);
  } else {
    m = Math.round(parseFloat(s) * 60);
  }
  if (Number.isNaN(m)) throw new Error(`„${s}“ ist keine gültige Stundenangabe.`);
  return neg ? -m : m;
}
const WD = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
  "September", "Oktober", "November", "Dezember"];
function fmtDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}.${m}.${y}`;
}
function fmtDateTime(iso) {
  if (!iso) return "";
  return `${fmtDate(iso)} ${iso.slice(11, 16)}`;
}
function timeOf(iso) { return iso ? iso.slice(11, 16) : ""; }
function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function monthLabel(ym) { const [y, m] = ym.split("-"); return `${MONTHS[+m - 1]} ${y}`; }
function shiftMonth(ym, delta) {
  let [y, m] = ym.split("-").map(Number);
  m += delta;
  while (m < 1) { m += 12; y--; }
  while (m > 12) { m -= 12; y++; }
  return `${y}-${String(m).padStart(2, "0")}`;
}
function addDays(iso, n) {
  const d = new Date(iso + "T12:00:00");
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, 3500);
}
function query() {
  const q = location.hash.split("?")[1] || "";
  return Object.fromEntries(new URLSearchParams(q));
}

class ApiError extends Error {
  constructor(status, msg) { super(msg); this.status = status; }
}
async function api(method, url, body) {
  const opts = { method, headers: { "X-KZ": "1" }, credentials: "same-origin" };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let resp;
  try {
    resp = await fetch(url, opts);
  } catch {
    throw new ApiError(0, "Der Server ist nicht erreichbar. Sind Sie im Kanzleinetz?");
  }
  let data = null;
  try { data = await resp.json(); } catch { /* leer */ }
  if (!resp.ok) {
    let msg = data && data.detail;
    if (Array.isArray(msg)) msg = "Bitte die Eingaben prüfen (" + msg.map((e) => e.loc?.slice(-1)[0]).join(", ") + ").";
    if (resp.status === 401 && !url.endsWith("/login")) {
      state.me = null;
      renderLogin();
    }
    throw new ApiError(resp.status, msg || `Fehler ${resp.status}`);
  }
  return data;
}

/** Dialog mit Formular. fields: HTML-String. onSubmit(form) -> true schließt. */
function openDialog({ title, body, submitLabel = "Speichern", danger = false, onSubmit, cancelLabel = "Abbrechen" }) {
  const dlg = $("#dialog");
  dlg.innerHTML = `
    <form method="dialog" novalidate>
      <div class="dlg-head">${esc(title)}</div>
      <div class="dlg-body">${body}<div class="error" hidden></div></div>
      <div class="dlg-foot">
        ${cancelLabel ? `<button type="button" data-cancel>${esc(cancelLabel)}</button>` : ""}
        ${submitLabel ? `<button type="submit" class="${danger ? "stop" : "primary"}">${esc(submitLabel)}</button>` : ""}
      </div>
    </form>`;
  const form = $("form", dlg);
  const err = $(".error", dlg);
  const cancel = $("[data-cancel]", dlg);
  if (cancel) cancel.onclick = () => dlg.close();
  form.onsubmit = async (e) => {
    e.preventDefault();
    err.hidden = true;
    const btn = $("button[type=submit]", form);
    if (btn) btn.disabled = true;
    try {
      const done = onSubmit ? await onSubmit(form) : true;
      if (done !== false) dlg.close();
    } catch (ex) {
      err.textContent = ex.message;
      err.hidden = false;
    } finally {
      if (btn) btn.disabled = false;
    }
  };
  dlg.showModal();
  const first = $("input:not([type=hidden]), select, textarea", form);
  if (first) first.focus();
  return dlg;
}

/* --------------------------------------------------------------- Rahmen */
function renderNav() {
  const me = state.me;
  $("#topbar").hidden = false;
  $("#kanzlei").textContent = state.kanzlei + " · Zeiterfassung";
  document.title = `Zeiterfassung – ${state.kanzlei}`;
  const items = [["#/", "Stempeluhr"], ["#/zeiten", "Meine Zeiten"], ["#/protokoll", "Protokoll"]];
  if (me.role === "partner" || me.is_admin) items.splice(2, 0, ["#/partner", "Übersicht"]);
  if (me.is_admin) items.push(["#/verwaltung", "Verwaltung"]);
  const cur = "#/" + (location.hash.slice(2).split("?")[0].split("/")[0] || "");
  $("#nav").innerHTML = items.map(([h, l]) =>
    `<a href="${h}" class="${cur === h ? "active" : ""}">${l}</a>`).join("");
  $("#whoami").textContent = me.display_name;
}

async function boot() {
  try {
    const data = await api("GET", "/api/me");
    state.me = data.user;
    state.kanzlei = data.kanzlei_name;
    route();
  } catch (e) {
    if (e.status !== 401) app.innerHTML = `<div class="error">${esc(e.message)}</div>`;
    else renderLogin();
  }
}

function route() {
  clearInterval(state.timer);
  if (!state.me) return renderLogin();
  if (state.me.must_change_password) return renderForcePassword();
  renderNav();
  const path = location.hash.slice(1).split("?")[0] || "/";
  const parts = path.split("/").filter(Boolean);
  const views = {
    "": viewClock, zeiten: viewMonth, protokoll: viewAudit, partner: viewPartner,
    verwaltung: viewAdmin, konto: viewAccount,
  };
  const view = views[parts[0] || ""] || viewClock;
  view(parts.slice(1)).catch((e) => {
    app.innerHTML = `<div class="error">${esc(e.message)}</div>`;
  });
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------- Anmeldung */
function renderLogin() {
  clearInterval(state.timer);
  $("#topbar").hidden = true;
  app.innerHTML = `
    <div class="card login">
      <span class="logo-big" aria-hidden="true"></span>
      <h1>Zeiterfassung</h1>
      <form id="login">
        <label>Benutzername<input name="username" autocomplete="username" required autofocus></label>
        <label>Passwort<input name="password" type="password" autocomplete="current-password" required></label>
        <div class="error" hidden></div>
        <button class="primary" style="width:100%">Anmelden</button>
      </form>
      <p class="muted small center">Passwort vergessen? Bitte an die Verwaltung wenden.</p>
    </div>`;
  $("#login").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const err = $(".error", f);
    err.hidden = true;
    try {
      const d = await api("POST", "/api/auth/login", { username: f.username.value, password: f.password.value });
      state.me = d.user;
      await boot();
    } catch (ex) {
      err.textContent = ex.message;
      err.hidden = false;
    }
  };
}

function passwordForm(id) {
  return `
    <form id="${id}">
      <label>Bisheriges Passwort<input name="old" type="password" autocomplete="current-password" required></label>
      <label>Neues Passwort (mind. 10 Zeichen)<input name="new1" type="password" autocomplete="new-password" required minlength="10"></label>
      <label>Neues Passwort wiederholen<input name="new2" type="password" autocomplete="new-password" required></label>
      <div class="error" hidden></div>
      <button class="primary">Passwort speichern</button>
    </form>`;
}
function bindPasswordForm(id, after) {
  $("#" + id).onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const err = $(".error", f);
    err.hidden = true;
    try {
      if (f.new1.value !== f.new2.value) throw new Error("Die beiden neuen Passwörter stimmen nicht überein.");
      await api("POST", "/api/me/password", { old_password: f.old.value, new_password: f.new1.value });
      toast("Passwort geändert.");
      after();
    } catch (ex) {
      err.textContent = ex.message;
      err.hidden = false;
    }
  };
}
function renderForcePassword() {
  $("#topbar").hidden = true;
  app.innerHTML = `
    <div class="card login">
      <h1>Eigenes Passwort festlegen</h1>
      <p class="muted">Willkommen, ${esc(state.me.display_name)}. Bitte ersetzen Sie das vorläufige Passwort durch ein eigenes.</p>
      ${passwordForm("pw")}
    </div>`;
  bindPasswordForm("pw", () => { state.me.must_change_password = false; location.hash = "#/"; route(); });
}

/* ------------------------------------------------------------ Stempeluhr */
async function viewClock() {
  const st = await api("GET", "/api/clock/status");
  const t = st.today;
  const loadedAt = Date.now();
  const hadWorkToday = t.entries.length > 0;
  const _n = new Date();
  const nowHM = `${String(_n.getHours()).padStart(2, "0")}:${String(_n.getMinutes()).padStart(2, "0")}`;
  const paint = () => {
    const extra = st.running ? Math.floor((Date.now() - loadedAt) / 60000) : 0;
    const worked = t.net + extra;
    const remaining = Math.max(0, t.target - worked);
    const bal = st.balance_including_today + extra;
    $("#worked").textContent = fmtMin(worked);
    $("#remaining").textContent = t.target ? fmtMin(remaining) : "–";
    const b = $("#balance");
    b.textContent = fmtSigned(bal);
    b.className = "value " + signClass(bal);
  };
  let dayInfo = "";
  if (t.holiday) dayInfo = `<span class="badge">${esc(t.holiday)}</span>`;
  else if (t.special) dayInfo = `<span class="badge">${esc(t.special)}</span>`;
  else if (t.absence) dayInfo = `<span class="badge">${esc(t.absence.label)}</span>`;

  app.innerHTML = `
    <h1>Guten ${new Date().getHours() < 11 ? "Morgen" : new Date().getHours() < 17 ? "Tag" : "Abend"}, ${esc(state.me.display_name.split(" ")[0])}</h1>
    <div class="card clock">
      <div class="state"><span class="dot ${st.running ? "on" : ""}"></span>
        ${st.running ? `Sie arbeiten seit <b>${esc(timeOf(st.running_since))} Uhr</b>`
                     : hadWorkToday ? "Pause oder Feierabend" : "Noch nicht begonnen"} ${dayInfo}</div>
      <div class="big" id="worked">0:00</div>
      <div class="muted small" style="margin:-.9rem 0 1rem">heute gearbeitet</div>
      <div class="buttons">
        ${st.running
          ? `<button class="btn-xl" data-act="stop" data-msg="Pause – gute Erholung!">Pause</button>
             <button class="btn-xl stop" data-act="stop" data-msg="Feierabend gebucht. Schönen Abend!">Feierabend</button>`
          : `<label class="start-at"><span class="muted small">${hadWorkToday ? "Weiter ab" : "Beginn"}</span>
               <input type="time" id="startAt" value="${nowHM}" aria-label="Startzeit"></label>
             <button class="btn-xl go" data-act="start">Starten</button>`}
      </div>
      ${st.running ? "" : `<div class="muted small" style="margin-top:.6rem">Schon früher angefangen? Uhrzeit ändern, dann „Starten“.</div>`}
    </div>
    <div class="grid">
      <div class="card stat"><div class="label">Sollzeit heute</div><div class="value">${t.target ? fmtMin(t.target) : "–"}</div></div>
      <div class="card stat"><div class="label">Noch offen heute</div><div class="value" id="remaining">–</div></div>
      <div class="card stat"><div class="label">Pausen heute</div><div class="value">${fmtMin(t.breaks)}</div></div>
      <div class="card stat"><div class="label">Überstundenkonto</div><div class="value" id="balance">–</div>
        <div class="muted small">einschließlich heute</div></div>
    </div>
    ${t.hints.map((h) => `<div class="hint">⚠ ${esc(h)}</div>`).join("")}
    <div class="card">
      <div class="row"><h2 style="margin:0">Heute erfasst</h2><span class="spacer"></span>
        <button data-act="add">+ Zeit nachtragen</button></div>
      ${t.entries.length ? `<table><tbody>${t.entries.map((e) => `
        <tr><td class="entry-chip">${esc(timeOf(e.start))} – ${e.running ? "läuft" : esc(timeOf(e.end))}</td>
            <td style="text-align:right"><button class="link" data-edit="${e.id}">Korrigieren</button></td></tr>`).join("")}
        </tbody></table>` : `<p class="muted">Heute noch keine Zeiten erfasst.</p>`}
      <p class="muted small">Haben Sie schon vor dem Rechnerstart gearbeitet oder vergessen zu stempeln?
        Über „Zeit nachtragen“ bzw. „Korrigieren“ können Sie das selbst eintragen.
        Jede Korrektur wird protokolliert.</p>
    </div>`;
  const startAt = $("#startAt");
  let startEdited = false;
  if (startAt) startAt.addEventListener("input", () => { startEdited = true; });
  const tick = () => {
    paint();
    if (startAt && !startEdited) {
      const d = new Date();
      startAt.value = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    }
  };
  paint();
  state.timer = setInterval(tick, 15000);
  $$("[data-act=start]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    const at = $("#startAt");
    const body = { source: "web" };
    if (at && at.value && startEdited) body.start = at.value;   // geänderter Beginn
    try {
      await api("POST", "/api/clock/start", body);
      toast(body.start ? `Arbeitszeit läuft seit ${body.start} Uhr.` : "Arbeitszeit läuft.");
    } catch (e) { toast(e.message); }
    viewClock();
  });
  $$("[data-act=stop]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    try { await api("POST", "/api/clock/stop"); toast(b.dataset.msg); } catch (e) { toast(e.message); }
    viewClock();
  });
  $("[data-act=add]").onclick = () => entryDialog({ date: todayIso(), userId: state.me.id, onDone: viewClock });
  $$("[data-edit]").forEach((b) => b.onclick = () => {
    const e = t.entries.find((x) => x.id === +b.dataset.edit);
    entryDialog({ entry: e, userId: state.me.id, onDone: viewClock });
  });
}

/* Dialog: Zeit nachtragen / korrigieren / löschen */
function entryDialog({ entry, date, userId, onDone }) {
  const isNew = !entry;
  const running = entry && entry.running;
  const d = entry ? entry.start.slice(0, 10) : date;
  const forOther = userId !== state.me.id;
  openDialog({
    title: isNew ? "Arbeitszeit nachtragen" : running ? "Beginn korrigieren" : "Arbeitszeit korrigieren",
    body: `
      ${forOther ? `<div class="info">Sie bearbeiten die Zeiten einer anderen Person (als Verwaltung).</div>` : ""}
      <div class="form-grid">
        <label>Datum<input type="date" name="date" value="${esc(d)}" required></label>
        <label>Von<input type="time" name="from" value="${esc(entry ? timeOf(entry.start) : "")}" required></label>
        ${running ? `<label>Bis<input value="läuft noch" disabled></label>`
                  : `<label>Bis${isNew ? " (leer = läuft weiter)" : ""}<input type="time" name="to" value="${esc(entry ? timeOf(entry.end) : "")}" ${isNew ? "" : "required"}></label>`}
      </div>
      ${isNew ? `<p class="muted small" data-suggest>Vorbelegt mit der üblichen Arbeitszeit – bitte bestätigen oder ändern.
        Für heute genügt der tatsächliche Beginn; „Bis“ leer lassen, dann läuft die Erfassung weiter.</p>` : ""}
      <label>Begründung (freiwillig)
        <input name="reason" maxlength="500" placeholder="z. B. Vor Rechnerstart Post bearbeitet"></label>
      <p class="muted small">Die Änderung wird mit altem und neuem Wert protokolliert und ist für die Partner sichtbar.</p>
      <p class="muted small">Liegt „Bis“ vor „Von“, wird das Ende am Folgetag angenommen.</p>
      ${!isNew ? `<p><button type="button" class="link danger" data-del>Diesen Abschnitt löschen …</button></p>` : ""}`,
    onSubmit: async (f) => {
      if (!f.date.value || !f.from.value) throw new Error("Bitte Datum und Beginn angeben.");
      if (!isNew && !running && !f.to.value) throw new Error("Bitte auch das Ende angeben.");
      const start = `${f.date.value}T${f.from.value}`;
      let end = null;
      if (!running && f.to.value) {
        const endDate = f.to.value <= f.from.value ? addDays(f.date.value, 1) : f.date.value;
        end = `${endDate}T${f.to.value}`;
      }
      const body = { start, end, reason: f.reason.value.trim(), note: entry ? entry.note : null };
      if (isNew) {
        if (forOther) body.user_id = userId;
        await api("POST", "/api/entries", body);
        toast(end ? "Zeit nachgetragen." : "Beginn erfasst – die Zeiterfassung läuft.");
      } else {
        await api("PUT", `/api/entries/${entry.id}`, body);
        toast("Korrektur gespeichert.");
      }
      onDone();
    },
  });
  if (isNew) {
    // Vorbelegung mit der üblichen Arbeitszeit des gewählten Tages
    const form = $("#dialog form");
    // Selbst eingetragene Zeiten werden nie vom Vorschlag überschrieben
    let touched = false;
    form.from.addEventListener("input", () => { touched = true; });
    form.to.addEventListener("input", () => { touched = true; });
    const suggest = async () => {
      try {
        const q = forOther ? `&user_id=${userId}` : "";
        const v = await api("GET", `/api/entries/vorschlag?datum=${form.date.value}${q}`);
        if (touched || !$("#dialog").open) return;
        form.from.value = timeOf(v.start);
        // Heute: nur den Beginn vorschlagen, das Ende ist noch offen
        form.to.value = form.date.value < todayIso() && v.end ? timeOf(v.end) : "";
      } catch { /* ohne Vorschlag weiter */ }
    };
    form.date.addEventListener("change", suggest);
    suggest();
  }
  const del = $("#dialog [data-del]");
  if (del) del.onclick = () => {
    $("#dialog").close();
    openDialog({
      title: "Abschnitt löschen",
      body: `<p>${esc(fmtDate(entry.start))}, ${esc(timeOf(entry.start))} – ${entry.running ? "läuft" : esc(timeOf(entry.end))}</p>
             <label>Begründung (freiwillig)<input name="reason" maxlength="500"></label>
             <p class="muted small">Das Löschen wird protokolliert.</p>`,
      submitLabel: "Löschen", danger: true,
      onSubmit: async (f) => {
        await api("DELETE", `/api/entries/${entry.id}`, { reason: f.reason.value.trim() });
        toast("Abschnitt gelöscht.");
        onDone();
      },
    });
  };
}

/* ------------------------------------------------------- Monatsübersicht */
async function loadUsers() {
  if (state.users) return state.users;
  if (state.me.role === "partner" || state.me.is_admin) {
    state.users = (await api("GET", "/api/partner/overview")).map((u) => ({ id: u.id, name: u.display_name }));
  } else state.users = [];
  return state.users;
}

async function viewMonth() {
  const q = query();
  const month = q.monat || todayIso().slice(0, 7);
  const uid = q.user ? +q.user : state.me.id;
  const [rep, users] = await Promise.all([
    api("GET", `/api/report/month?monat=${month}${uid !== state.me.id ? `&user_id=${uid}` : ""}`),
    loadUsers(),
  ]);
  const canEdit = (uid === state.me.id || state.me.is_admin) && !rep.locked;
  const today = todayIso();
  const link = (m, u = uid) => `#/zeiten?monat=${m}${u !== state.me.id ? `&user=${u}` : ""}`;
  const rows = rep.days.map((d) => {
    const off = !d.target && !d.worked;
    const label = d.holiday || d.special || (d.absence && d.absence.label) || "";
    return `<tr class="${off ? "off" : ""} ${d.date === today ? "today" : ""}">
      <td style="white-space:nowrap"><b>${d.weekday}</b> ${esc(fmtDate(d.date).slice(0, 6))}
        ${label ? `<div><span class="badge">${esc(label)}</span></div>` : ""}</td>
      <td><div class="entries">${d.entries.map((e) => canEdit
          ? `<button class="link entry-chip" data-entry='${esc(JSON.stringify(e))}'>${esc(timeOf(e.start))}–${e.running ? "läuft" : esc(timeOf(e.end))}</button>`
          : `<span class="entry-chip">${esc(timeOf(e.start))}–${e.running ? "läuft" : esc(timeOf(e.end))}</span>`).join("")}
        ${canEdit && d.date <= today ? `<button class="link small" data-add="${d.date}">+ nachtragen</button>` : ""}</div>
        ${d.hints.map((h) => `<span class="hint inline">⚠ ${esc(h)}</span>`).join("")}</td>
      <td class="num hide-sm">${d.breaks ? fmtMin(d.breaks) : ""}</td>
      <td class="num">${d.target ? fmtMin(d.target) : ""}</td>
      <td class="num">${d.worked || d.credited ? fmtMin(d.net + d.credited) : ""}</td>
      <td class="num ${signClass(d.diff)}">${d.date <= today && d.counts && (d.target || d.worked) ? fmtSigned(d.diff) : ""}</td>
    </tr>`;
  }).join("");
  app.innerHTML = `
    <div class="row">
      <h1 style="margin:0">${uid === state.me.id ? "Meine Zeiten" : `Zeiten: ${esc(rep.user.display_name)}`}</h1>
      <span class="spacer"></span>
      ${users.length ? `<select id="who" aria-label="Person">${users.map((u) =>
          `<option value="${u.id}" ${u.id === uid ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select>` : ""}
    </div>
    <div class="row" style="margin:.8rem 0">
      <a class="btn" href="${link(shiftMonth(month, -1))}" aria-label="Vormonat">‹</a>
      <b style="min-width:9rem;text-align:center">${monthLabel(month)}</b>
      <a class="btn" href="${link(shiftMonth(month, 1))}" aria-label="Folgemonat">›</a>
      <a class="btn" href="${link(today.slice(0, 7))}">Heute</a>
      <span class="spacer"></span>
      ${rep.locked ? `<span class="badge warn">Monat abgeschlossen</span>` : ""}
      <a class="btn" href="/api/report/month.pdf?monat=${month}${uid !== state.me.id ? `&user_id=${uid}` : ""}" download>PDF herunterladen</a>
    </div>
    <div class="grid">
      <div class="card stat"><div class="label">Soll bis heute</div><div class="value">${fmtMin(rep.totals.target)}</div>
        <div class="muted small">ganzer Monat: ${fmtMin(rep.totals.target_full_month)}</div></div>
      <div class="card stat"><div class="label">Ist bis heute</div><div class="value">${fmtMin(rep.totals.worked + rep.totals.credited)}</div>
        ${rep.totals.credited ? `<div class="muted small">davon Abwesenheit: ${fmtMin(rep.totals.credited)}</div>` : ""}</div>
      <div class="card stat"><div class="label">Differenz im Monat</div><div class="value ${signClass(rep.totals.diff)}">${fmtSigned(rep.totals.diff)}</div></div>
      <div class="card stat"><div class="label">Überstundenkonto</div>
        <div class="value ${signClass(rep.balance?.total)}">${rep.balance ? fmtSigned(rep.balance.total) : "–"}</div>
        <div class="muted small">${rep.balance ? `Stand ${fmtDate(rep.balance.until)}` : ""}</div></div>
    </div>
    <div class="card table-wrap">
      <table>
        <thead><tr><th>Tag</th><th>Zeiten</th><th class="num hide-sm">Pause</th><th class="num">Soll</th><th class="num">Ist</th><th class="num">±</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
  const who = $("#who");
  if (who) who.onchange = () => { location.hash = link(month, +who.value); };
  const reload = () => viewMonth();
  $$("[data-add]").forEach((b) => b.onclick = () => entryDialog({ date: b.dataset.add, userId: uid, onDone: reload }));
  $$("[data-entry]").forEach((b) => b.onclick = () => entryDialog({ entry: JSON.parse(b.dataset.entry), userId: uid, onDone: reload }));
}

/* ------------------------------------------------------------- Protokoll */
const ACTIONS = {
  nachgetragen: "nachgetragen", geaendert: "geändert", geloescht: "gelöscht", angelegt: "angelegt",
  gespeichert: "gespeichert", passwort_geaendert: "Passwort geändert",
  passwort_zurueckgesetzt: "Passwort zurückgesetzt",
};
const ENTITIES = {
  zeiteintrag: "Arbeitszeit", benutzer: "Person", sollzeit: "Sollzeit", ueberstundenbuchung: "Überstundenbuchung",
  sondertag: "Sondertag", einstellungen: "Einstellungen",
};
const FIELD_LABELS = {
  beginn: "Beginn", ende: "Ende", notiz: "Notiz", display_name: "Name", username: "Benutzername",
  email: "E-Mail", personnel_number: "Personalnummer", role: "Rolle", is_admin: "Verwaltung",
  active: "aktiv", entry_date: "Eintritt", exit_date: "Austritt", tracking_start: "Überstundenkonto ab",
  must_change_password: "Erstanmeldung offen", valid_from: "gültig ab", mon: "Mo", tue: "Di", wed: "Mi",
  thu: "Do", fri: "Fr", sat: "Sa", sun: "So", vacation_days_per_year: "Urlaubstage/Jahr", note: "Notiz",
  date: "Datum", minutes: "Stunden", kind: "Art", reason: "Begründung", name: "Bezeichnung",
  target_factor: "Sollzeit-Anteil", kanzlei_name: "Kanzleiname",
  pausen_automatisch_abziehen: "Pause automatisch abziehen", hinweis: "Hinweis",
};
const MINUTE_FIELDS = new Set(["mon", "tue", "wed", "thu", "fri", "sat", "sun", "minutes"]);
const HIDDEN_FIELDS = new Set(["id", "created_at", "created_by", "user_id", "password_hash"]);
function fmtVal(v, k) {
  if (MINUTE_FIELDS.has(k) && typeof v === "number") return fmtMin(v);
  if (k === "role") return v === "partner" ? "Partner" : "Mitarbeitende";
  if (v === null || v === undefined || v === "") return "–";
  if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(v)) return fmtDateTime(v);
  if (typeof v === "boolean") return v ? "ja" : "nein";
  return String(v);
}
function diffHtml(o, n) {
  if (!o && !n) return "";
  const keys = [...new Set([...Object.keys(o || {}), ...Object.keys(n || {})])];
  return keys.filter((k) => !HIDDEN_FIELDS.has(k))
    .filter((k) => !o || !n || JSON.stringify(o[k]) !== JSON.stringify(n[k])).map((k) => {
    const lab = FIELD_LABELS[k] || k;
    if (o && n) return `${esc(lab)}: <del>${esc(fmtVal(o[k], k))}</del> → <ins>${esc(fmtVal(n[k], k))}</ins>`;
    if (n) return `${esc(lab)}: <ins>${esc(fmtVal(n[k], k))}</ins>`;
    return `${esc(lab)}: <del>${esc(fmtVal(o[k], k))}</del>`;
  }).join("<br>");
}

async function viewAudit() {
  const q = query();
  const isBoss = state.me.role === "partner" || state.me.is_admin;
  const users = await loadUsers();
  const params = new URLSearchParams();
  if (q.user) params.set("user_id", q.user);
  if (q.von) params.set("von", q.von);
  if (q.bis) params.set("bis", q.bis);
  params.set("limit", "500");
  const rows = await api("GET", `/api/audit?${params}`);
  app.innerHTML = `
    <h1>Änderungsprotokoll</h1>
    <p class="muted">${isBoss
      ? "Alle nachträglichen Änderungen an Arbeitszeiten und Einstellungen – mit altem und neuem Wert, Zeitpunkt und Begründung. Einträge können nicht gelöscht werden."
      : "Ihre eigenen nachträglichen Änderungen. Dieses Protokoll ist für die Partner einsehbar."}</p>
    <form class="card row" id="filter">
      ${isBoss ? `<label style="margin:0">Person<select name="user"><option value="">alle</option>${users.map((u) =>
        `<option value="${u.id}" ${String(u.id) === q.user ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select></label>` : ""}
      <label style="margin:0">von<input type="date" name="von" value="${esc(q.von || "")}"></label>
      <label style="margin:0">bis<input type="date" name="bis" value="${esc(q.bis || "")}"></label>
      <button class="primary" style="align-self:flex-end">Filtern</button>
    </form>
    <div class="card table-wrap">
      ${rows.length ? `<table>
        <thead><tr><th>Zeitpunkt</th><th>Geändert von</th>${isBoss ? "<th>Betrifft</th>" : ""}<th>Was</th><th>Änderung</th><th>Begründung</th></tr></thead>
        <tbody>${rows.map((r) => `<tr>
          <td style="white-space:nowrap">${esc(fmtDateTime(r.created_at))}</td>
          <td>${esc(r.actor || "System")}${r.actor_id && r.actor_id !== r.target_user_id && r.target_user_id ? ` <span class="badge warn">fremd</span>` : ""}</td>
          ${isBoss ? `<td>${esc(r.target || "–")}</td>` : ""}
          <td>${esc(ENTITIES[r.entity] || r.entity)} ${esc(ACTIONS[r.action] || r.action)}</td>
          <td class="diff">${diffHtml(r.old, r.new)}</td>
          <td>${esc(r.reason || "")}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine Einträge im gewählten Zeitraum.</p>`}
    </div>`;
  $("#filter").onsubmit = (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const p = new URLSearchParams([...f].filter(([, v]) => v));
    location.hash = `#/protokoll?${p}`;
  };
}

/* --------------------------------------------------------- Partner-Übersicht */
async function viewPartner() {
  const list = await api("GET", "/api/partner/overview");
  state.users = list.map((u) => ({ id: u.id, name: u.display_name }));
  const month = todayIso().slice(0, 7);
  app.innerHTML = `
    <h1>Übersicht</h1>
    <div class="card table-wrap">
      <table>
        <thead><tr><th>Name</th><th>Jetzt</th><th class="num">Heute</th><th class="num hide-sm">Monat ±</th>
          <th class="num">Überstunden</th><th class="hide-sm">Hinweise (Monat)</th></tr></thead>
        <tbody>${list.map((u) => `
          <tr class="clickable" data-user="${u.id}">
            <td><b>${esc(u.display_name)}</b> ${u.role === "partner" ? `<span class="badge">Partner</span>` : ""}
              ${!u.has_schedule ? `<span class="badge warn" title="Ohne Sollzeit-Modell wird kein Soll gerechnet">keine Sollzeit</span>` : ""}</td>
            <td>${u.running ? `<span class="dot on"></span>seit ${esc(timeOf(u.running_since))}` : `<span class="dot"></span><span class="muted">–</span>`}</td>
            <td class="num">${fmtMin(u.today_worked)}${u.today_target ? ` <span class="muted small">/ ${fmtMin(u.today_target)}</span>` : ""}</td>
            <td class="num hide-sm ${signClass(u.month_diff)}">${fmtSigned(u.month_diff)}</td>
            <td class="num ${signClass(u.balance)}">${fmtSigned(u.balance)}</td>
            <td class="hide-sm">${u.open_hints ? `<span class="badge warn">${u.open_hints} ArbZG-Hinweis${u.open_hints > 1 ? "e" : ""}</span>` : ""}</td>
          </tr>`).join("")}</tbody>
      </table>
      <p class="muted small">Überstundenkonto: Stand Ende gestern. Klick auf eine Zeile öffnet die Monatsansicht.</p>
    </div>
    <p><a href="#/protokoll">→ Änderungsprotokoll aller Personen</a></p>`;
  $$("[data-user]").forEach((tr) => tr.onclick = () => {
    location.hash = `#/zeiten?monat=${month}&user=${tr.dataset.user}`;
  });
}

/* ------------------------------------------------------------- Mein Konto */
async function viewAccount() {
  app.innerHTML = `
    <h1>Mein Konto</h1>
    <div class="card" style="max-width:480px">
      <p><b>${esc(state.me.display_name)}</b><br><span class="muted">Benutzername: ${esc(state.me.username)}
        · ${state.me.role === "partner" ? "Partner" : "Mitarbeitende"}${state.me.is_admin ? " · Verwaltung" : ""}</span></p>
      <h2>Passwort ändern</h2>
      ${passwordForm("pw")}
    </div>
    <div class="card" style="max-width:480px">
      <h2 style="margin-top:0">Auf dem Handy nutzen</h2>
      <p class="muted small">Im Kanzlei-WLAN diese Adresse im Handy-Browser öffnen und über das Browser-Menü
        „Zum Startbildschirm hinzufügen“ wählen.</p>
      <p><code>${esc(location.origin)}</code></p>
    </div>
    <button id="logout">Abmelden</button>`;
  bindPasswordForm("pw", () => viewAccount());
  $("#logout").onclick = async () => {
    await api("POST", "/api/auth/logout").catch(() => {});
    state.me = null;
    state.users = null;
    location.hash = "#/";
    renderLogin();
  };
}

/* ------------------------------------------------------------- Verwaltung */
const DAYKEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAYNAMES = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
function weekInputs(values = {}) {
  return `<div class="week">${DAYKEYS.map((k, i) => `<label>${DAYNAMES[i]}<input name="${k}" inputmode="decimal"
    value="${values[k] ? esc(fmtMin(values[k])) : ""}" placeholder="0"></label>`).join("")}</div>
    <p class="muted small">Stunden je Wochentag, z. B. 8 oder 7:30 oder 7,5.</p>`;
}
function readWeek(f) {
  const out = {};
  DAYKEYS.forEach((k) => { out[k] = parseHours(f[k].value); });
  return out;
}
function adminTabs(active) {
  const t = [["#/verwaltung", "Personen", "personen"], ["#/verwaltung/sondertage", "Sondertage", "sondertage"],
    ["#/verwaltung/einstellungen", "Einstellungen", "einstellungen"]];
  return `<nav class="tabs">${t.map(([h, l, k]) => `<a href="${h}" class="${k === active ? "active" : ""}">${l}</a>`).join("")}</nav>`;
}
function showPassword(name, pw) {
  openDialog({
    title: "Vorläufiges Passwort",
    body: `<p>Bitte ${esc(name)} dieses Passwort persönlich mitteilen. Beim ersten Anmelden muss es geändert werden.
      Es wird nicht noch einmal angezeigt.</p><div class="password-box">${esc(pw)}</div>`,
    submitLabel: "Erledigt", cancelLabel: null,
  });
}

async function viewAdmin(parts) {
  if (!state.me.is_admin) { app.innerHTML = `<div class="error">Nur für die Verwaltung.</div>`; return; }
  if (parts[0] === "person") return viewAdminPerson(+parts[1]);
  if (parts[0] === "sondertage") return viewAdminSpecialDays();
  if (parts[0] === "einstellungen") return viewAdminSettings();
  const users = await api("GET", "/api/admin/users");
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("personen")}
    <div class="row" style="margin-bottom:.8rem"><span class="spacer"></span><button class="primary" id="new">+ Person anlegen</button></div>
    <div class="card table-wrap"><table>
      <thead><tr><th>Name</th><th>Benutzername</th><th>Rolle</th><th class="num">Std./Woche</th><th>Erfassung ab</th><th></th></tr></thead>
      <tbody>${users.map((u) => `<tr class="clickable ${u.active ? "" : "off"}" data-id="${u.id}">
        <td><b>${esc(u.display_name)}</b>${u.active ? "" : ` <span class="badge">inaktiv</span>`}</td>
        <td>${esc(u.username)}</td>
        <td>${u.role === "partner" ? "Partner" : "Mitarbeitende"}${u.is_admin ? ` <span class="badge">Verwaltung</span>` : ""}</td>
        <td class="num">${u.weekly_minutes !== null ? fmtMin(u.weekly_minutes) : `<span class="badge warn">fehlt</span>`}</td>
        <td>${esc(fmtDate(u.tracking_start))}</td>
        <td>${u.must_change_password ? `<span class="badge">Erstanmeldung offen</span>` : ""}</td></tr>`).join("")}</tbody>
    </table></div>`;
  $$("[data-id]").forEach((tr) => tr.onclick = () => { location.hash = `#/verwaltung/person/${tr.dataset.id}`; });
  $("#new").onclick = () => openDialog({
    title: "Person anlegen",
    body: `
      <div class="form-grid">
        <label>Name<input name="display_name" required placeholder="Vorname Nachname"></label>
        <label>Benutzername<input name="username" required pattern="[A-Za-z0-9._-]+" placeholder="z. B. m.muster"></label>
        <label>Rolle<select name="role"><option value="employee">Mitarbeitende</option><option value="partner">Partner</option></select></label>
        <label>Personalnummer (optional)<input name="personnel_number"></label>
        <label>Eintritt (optional)<input type="date" name="entry_date"></label>
        <label>Überstundenkonto ab<input type="date" name="tracking_start" value="${todayIso()}" required></label>
      </div>
      <label class="check"><input type="checkbox" name="is_admin"> darf Personen und Einstellungen verwalten</label>
      <h2>Sollzeit</h2>
      ${weekInputs({ mon: 480, tue: 480, wed: 480, thu: 480, fri: 480 })}
      <label>Urlaubstage pro Jahr (für Etappe 2)<input name="vacation" inputmode="decimal" value="30"></label>`,
    submitLabel: "Anlegen",
    onSubmit: async (f) => {
      const week = readWeek(f);
      const body = {
        username: f.username.value.trim(), display_name: f.display_name.value.trim(), role: f.role.value,
        is_admin: f.is_admin.checked, personnel_number: f.personnel_number.value.trim() || null,
        entry_date: f.entry_date.value || null, tracking_start: f.tracking_start.value,
        schedule: { valid_from: f.entry_date.value && f.entry_date.value < f.tracking_start.value ? f.entry_date.value : f.tracking_start.value,
          ...week, vacation_days_per_year: f.vacation.value ? parseFloat(f.vacation.value.replace(",", ".")) : null },
      };
      const r = await api("POST", "/api/admin/users", body);
      state.users = null;
      await viewAdmin([]);
      setTimeout(() => showPassword(r.user.display_name, r.initial_password), 0);
      return true;
    },
  });
}

async function viewAdminPerson(id) {
  const [users, schedules, bookings] = await Promise.all([
    api("GET", "/api/admin/users"), api("GET", `/api/admin/users/${id}/schedules`),
    api("GET", `/api/admin/users/${id}/bookings`)]);
  const u = users.find((x) => x.id === id);
  if (!u) throw new Error("Person nicht gefunden.");
  const KINDS = { startsaldo: "Startsaldo", auszahlung: "Auszahlung", verfall: "Verfall", korrektur: "Korrektur" };
  app.innerHTML = `
    <p><a href="#/verwaltung">← Personen</a></p>
    <h1>${esc(u.display_name)}</h1>
    <div class="card">
      <h2 style="margin-top:0">Stammdaten</h2>
      <form id="stamm">
        <div class="form-grid">
          <label>Name<input name="display_name" value="${esc(u.display_name)}" required></label>
          <label>Benutzername<input value="${esc(u.username)}" disabled></label>
          <label>Rolle<select name="role"><option value="employee" ${u.role === "employee" ? "selected" : ""}>Mitarbeitende</option>
            <option value="partner" ${u.role === "partner" ? "selected" : ""}>Partner</option></select></label>
          <label>E-Mail (für spätere Benachrichtigungen)<input type="email" name="email" value="${esc(u.email || "")}"></label>
          <label>Personalnummer<input name="personnel_number" value="${esc(u.personnel_number || "")}"></label>
          <label>Eintritt<input type="date" name="entry_date" value="${esc(u.entry_date || "")}"></label>
          <label>Austritt<input type="date" name="exit_date" value="${esc(u.exit_date || "")}"></label>
          <label>Überstundenkonto ab<input type="date" name="tracking_start" value="${esc(u.tracking_start)}" required></label>
        </div>
        <label class="check"><input type="checkbox" name="is_admin" ${u.is_admin ? "checked" : ""}> darf Personen und Einstellungen verwalten</label>
        <label class="check"><input type="checkbox" name="active" ${u.active ? "checked" : ""}> aktiv (darf sich anmelden)</label>
        <div class="error" hidden></div>
        <div class="row"><button class="primary">Speichern</button><span class="spacer"></span>
          <button type="button" id="reset">Passwort zurücksetzen …</button>
          <a class="btn" href="#/zeiten?user=${u.id}">Zeiten ansehen</a></div>
      </form>
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Sollzeit-Modelle</h2><span class="spacer"></span><button id="addsched">+ Neues Modell ab Datum</button></div>
      <p class="muted small">Bei Änderung der Arbeitszeit (z. B. Wechsel in Teilzeit) ein neues Modell mit Gültigkeitsdatum anlegen. Frühere Monate bleiben unverändert.</p>
      ${schedules.length ? `<div class="table-wrap"><table><thead><tr><th>gültig ab</th>${DAYNAMES.map((d) => `<th class="num">${d}</th>`).join("")}<th class="num">Woche</th><th class="num">Urlaub</th><th></th></tr></thead>
        <tbody>${schedules.map((s) => `<tr><td>${esc(fmtDate(s.valid_from))}</td>
          ${DAYKEYS.map((k) => `<td class="num">${s[k] ? fmtMin(s[k]) : "–"}</td>`).join("")}
          <td class="num"><b>${fmtMin(DAYKEYS.reduce((a, k) => a + s[k], 0))}</b></td>
          <td class="num">${s.vacation_days_per_year ?? "–"}</td>
          <td><button class="link danger" data-delsched="${s.id}">entfernen</button></td></tr>`).join("")}</tbody></table></div>`
        : `<div class="hint">Noch keine Sollzeit hinterlegt – es wird kein Soll berechnet.</div>`}
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Buchungen Überstundenkonto</h2><span class="spacer"></span><button id="addbook">+ Buchung</button></div>
      <p class="muted small">Für den Startsaldo bei Einführung, Auszahlungen oder Verfall. Die täglichen Plus-/Minusstunden werden automatisch gerechnet.</p>
      ${bookings.length ? `<table><thead><tr><th>Datum</th><th>Art</th><th class="num">Stunden</th><th>Begründung</th></tr></thead>
        <tbody>${bookings.map((b) => `<tr><td>${esc(fmtDate(b.date))}</td><td>${esc(KINDS[b.kind])}</td>
          <td class="num ${signClass(b.minutes)}">${fmtSigned(b.minutes)}</td><td>${esc(b.reason)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine Buchungen.</p>`}
    </div>`;
  const reload = () => viewAdminPerson(id);
  $("#stamm").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const err = $(".error", f);
    err.hidden = true;
    try {
      await api("PUT", `/api/admin/users/${id}`, {
        display_name: f.display_name.value.trim(), role: f.role.value, email: f.email.value.trim() || null,
        personnel_number: f.personnel_number.value.trim() || null, entry_date: f.entry_date.value || null,
        exit_date: f.exit_date.value || null, tracking_start: f.tracking_start.value,
        is_admin: f.is_admin.checked, active: f.active.checked,
      });
      state.users = null;
      toast("Gespeichert.");
      reload();
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
  };
  $("#reset").onclick = () => openDialog({
    title: "Passwort zurücksetzen",
    body: `<p>${esc(u.display_name)} erhält ein neues vorläufiges Passwort und wird überall abgemeldet (auch im Tray-Programm).</p>`,
    submitLabel: "Zurücksetzen", danger: true,
    onSubmit: async () => {
      const r = await api("POST", `/api/admin/users/${id}/password-reset`);
      setTimeout(() => showPassword(u.display_name, r.initial_password), 0);
    },
  });
  $("#addsched").onclick = () => openDialog({
    title: "Neues Sollzeit-Modell",
    body: `<label>gültig ab<input type="date" name="valid_from" value="${todayIso()}" required></label>
      ${weekInputs(schedules[0] || {})}
      <label>Urlaubstage pro Jahr<input name="vacation" inputmode="decimal" value="${esc(schedules[0]?.vacation_days_per_year ?? "")}"></label>
      <label>Notiz<input name="note" placeholder="z. B. Teilzeit ab Oktober"></label>`,
    onSubmit: async (f) => {
      await api("POST", `/api/admin/users/${id}/schedules`, {
        valid_from: f.valid_from.value, ...readWeek(f), note: f.note.value || null,
        vacation_days_per_year: f.vacation.value ? parseFloat(String(f.vacation.value).replace(",", ".")) : null,
      });
      reload();
    },
  });
  $$("[data-delsched]").forEach((b) => b.onclick = () => openDialog({
    title: "Sollzeit-Modell entfernen?", body: "<p>Die Sollzeit früherer Tage wird dann nach dem vorherigen Modell berechnet.</p>",
    submitLabel: "Entfernen", danger: true,
    onSubmit: async () => { await api("DELETE", `/api/admin/schedules/${b.dataset.delsched}`); reload(); },
  }));
  $("#addbook").onclick = () => openDialog({
    title: "Buchung auf das Überstundenkonto",
    body: `<div class="form-grid">
        <label>Datum<input type="date" name="date" value="${todayIso()}" required></label>
        <label>Art<select name="kind">${Object.entries(KINDS).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></label>
        <label>Stunden (minus = Abzug)<input name="hours" required placeholder="z. B. 12:30 oder -8"></label>
      </div>
      <label>Begründung<input name="reason" required minlength="3"></label>`,
    onSubmit: async (f) => {
      await api("POST", `/api/admin/users/${id}/bookings`, {
        date: f.date.value, kind: f.kind.value, minutes: parseHours(f.hours.value), reason: f.reason.value.trim(),
      });
      reload();
    },
  });
}

async function viewAdminSpecialDays() {
  const year = new Date().getFullYear();
  const [days, hol, hol2] = await Promise.all([api("GET", "/api/admin/special-days"),
    api("GET", `/api/holidays?jahr=${year}`), api("GET", `/api/holidays?jahr=${year + 1}`)]);
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("sondertage")}
    <div class="card">
      <div class="row"><h2 style="margin:0">Kanzleiweite Sondertage</h2><span class="spacer"></span><button id="add" class="primary">+ Sondertag</button></div>
      <p class="muted small">Zusätzlich zu den gesetzlichen Feiertagen, z. B. Heiligabend und Silvester als halbe Tage oder ein freier Brückentag.</p>
      ${days.length ? `<table><thead><tr><th>Datum</th><th>Bezeichnung</th><th>Sollzeit</th><th></th></tr></thead><tbody>
        ${days.map((d) => `<tr><td>${esc(fmtDate(d.date))}</td><td>${esc(d.name)}</td>
          <td>${d.target_factor === 0 ? "frei" : d.target_factor === 0.5 ? "halber Tag" : Math.round(d.target_factor * 100) + " %"}</td>
          <td><button class="link danger" data-del="${d.date}">entfernen</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine Sondertage eingetragen.</p>`}
    </div>
    <div class="grid">${[hol, hol2].map((h, i) => `<div class="card"><h2 style="margin-top:0">Feiertage NRW ${year + i}</h2>
      <table><tbody>${h.holidays.map((x) => `<tr><td>${WD[new Date(x.date + "T12:00").getDay()]} ${esc(fmtDate(x.date))}</td><td>${esc(x.name)}</td></tr>`).join("")}</tbody></table></div>`).join("")}</div>`;
  $("#add").onclick = () => openDialog({
    title: "Sondertag",
    body: `<div class="form-grid"><label>Datum<input type="date" name="date" required></label>
      <label>Bezeichnung<input name="name" required placeholder="z. B. Heiligabend"></label>
      <label>Sollzeit<select name="factor"><option value="0.5">halber Tag</option><option value="0">frei</option></select></label></div>`,
    onSubmit: async (f) => {
      await api("POST", "/api/admin/special-days", { date: f.date.value, name: f.name.value.trim(), target_factor: parseFloat(f.factor.value) });
      viewAdminSpecialDays();
    },
  });
  $$("[data-del]").forEach((b) => b.onclick = async () => {
    await api("DELETE", `/api/admin/special-days/${b.dataset.del}`);
    viewAdminSpecialDays();
  });
}

async function viewAdminSettings() {
  const s = await api("GET", "/api/admin/settings");
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("einstellungen")}
    <form class="card" id="set" style="max-width:640px">
      <label>Name der Kanzlei (Anzeige)<input name="kanzlei_name" value="${esc(s.kanzlei_name)}" required></label>
      <label>Üblicher Arbeitsbeginn (Vorbelegung beim Nachtragen)<input type="time" name="beginn" value="${esc(s.standard_arbeitsbeginn)}" required></label>
      <label class="check"><input type="checkbox" name="auto" ${s.pausen_automatisch_abziehen ? "checked" : ""}>
        Fehlende gesetzliche Pause automatisch von der Arbeitszeit abziehen</label>
      <p class="muted small">Aus: Es wird nur ein Hinweis angezeigt (Standard). Ein: Die fehlende Pause wird abgezogen,
        höchstens bis zur jeweiligen Schwelle von 6 bzw. 9 Stunden (§ 4 ArbZG).</p>
      <div class="error" hidden></div>
      <button class="primary">Speichern</button>
    </form>`;
  $("#set").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("PUT", "/api/admin/settings", { kanzlei_name: f.kanzlei_name.value.trim(), standard_arbeitsbeginn: f.beginn.value, pausen_automatisch_abziehen: f.auto.checked });
      state.kanzlei = f.kanzlei_name.value.trim();
      renderNav();
      toast("Gespeichert.");
    } catch (ex) { const err = $(".error", f); err.textContent = ex.message; err.hidden = false; }
  };
}

/* ------------------------------------------------------------------ Start */
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
boot();
