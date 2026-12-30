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
/** Tagesergebnis nach dem Feierabend: " Heute +0:20, diese Woche bisher +0:45." */
function dayResultText(d) {
  if (d.day_diff == null) return "";
  return ` Heute ${fmtSigned(d.day_diff)} Std. gegenüber dem Tagessoll${d.week_diff == null ? ""
    : `, diese Woche bisher ${fmtSigned(d.week_diff)}`}.`;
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
/** Ende eines Abschnitts als HTML: Uhrzeit, „läuft“ oder „Ende fehlt“ (Ausstempeln vergessen). */
function entryEnd(e) {
  if (e.missing_end) return `<span class="warn-text">Ende fehlt</span>`;
  return e.running ? "läuft" : esc(timeOf(e.end));
}
/** Gestempelte Pause, die direkt nach Abschnitt e beginnt (Pause … Weiterarbeiten). */
function pauseAfter(day, e) {
  return e.end ? (day.pauses || []).find((p) => p.von === e.end) : null;
}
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
/** Kurzmeldung unten; kind "error" für Fehler (rot). */
function toast(msg, kind = "") {
  const t = $("#toast");
  t.textContent = msg;
  t.className = kind;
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
/** options: headers = zusätzliche Kopfzeilen, blob = Antwort als Datei statt JSON. body darf eine Datei sein. */
async function api(method, url, body, { headers = {}, blob = false } = {}) {
  const opts = { method, headers: { "X-KZ": "1", ...headers }, credentials: "same-origin" };
  if (body instanceof Blob) {
    opts.headers["Content-Type"] = "application/octet-stream";
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let resp;
  try {
    resp = await fetch(url, opts);
  } catch {
    throw new ApiError(0, "Der Server ist nicht erreichbar. Sind Sie im Kanzleinetz?");
  }
  if (resp.ok && blob) return { blob: await resp.blob(), name: (resp.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] };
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

/** Rückfrage über einem evtl. offenen Dialog. Liefert true (ja), false (nein) oder null
    (zurück/Esc) – der Dialog darunter bleibt mit seinen Eingaben stehen. */
function askDialog({ title, body, yes, no, back = "Zurück" }) {
  return new Promise((resolve) => {
    const dlg = document.createElement("dialog");
    dlg.dataset.ask = "";
    dlg.innerHTML = `
      <div class="dlg-head">${esc(title)}</div>
      <div class="dlg-body">${body}</div>
      <div class="dlg-foot">
        ${back ? `<button type="button" data-a="back">${esc(back)}</button>` : ""}
        <button type="button" ${no ? "" : 'class="primary"'} data-a="yes">${esc(yes)}</button>
        ${no ? `<button type="button" class="primary" data-a="no">${esc(no)}</button>` : ""}
      </div>`;
    let answer = null;
    $$("[data-a]", dlg).forEach((b) => b.onclick = () => {
      answer = { yes: true, no: false, back: null }[b.dataset.a];
      dlg.close();
    });
    dlg.onclose = () => { dlg.remove(); resolve(answer); };
    document.body.append(dlg);
    dlg.showModal();
    ($("[data-a=no]", dlg) || $("[data-a=yes]", dlg)).focus();
  });
}

/* --------------------------------------------------------------- Rahmen */
function renderNav() {
  const me = state.me;
  $("#topbar").hidden = false;
  $("#kanzlei").textContent = state.kanzlei + " · Zeiterfassung";
  document.title = `Zeiterfassung – ${state.kanzlei}`;
  const items = [["#/", "Start"], ["#/zeiten", "Meine Zeiten"], ["#/urlaub", "Urlaub"]];
  if (me.role === "partner" || me.is_admin || me.ausbildungsplan) items.push(["#/ausbildung", "Ausbildung"]);
  if (me.role === "partner" || me.is_admin) items.push(["#/partner", "Übersicht"]);
  if (me.role === "partner") items.push(["#/anwesenheit", "Anwesenheit"]);
  if (me.role === "partner") items.push(["#/protokoll", "Protokoll"]);
  if (me.is_admin) items.push(["#/verwaltung", "Verwaltung"]);
  const cur = "#/" + (location.hash.slice(2).split("?")[0].split("/")[0] || "");
  $("#nav").innerHTML = items.map(([h, l]) =>
    `<a href="${h}" class="${cur === h ? "active" : ""}">${l}</a>`).join("");
  $("#whoami").textContent = me.display_name;
  if (!$("#bell")) {
    const a = document.createElement("a");
    a.href = "#/nachrichten";
    a.id = "bell";
    a.title = "Benachrichtigungen";
    a.setAttribute("aria-label", "Benachrichtigungen");
    a.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
      stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/>
      <path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg><span class="count" hidden></span>`;
    $("#whoami").before(a);
  }
  updateBell();
}

async function boot() {
  try {
    const data = await api("GET", "/api/me");
    state.me = data.user;
    state.kanzlei = data.kanzlei_name;
    state.version = data.version;
    route();
  } catch (e) {
    if (e.status !== 401) app.innerHTML = `<div class="error">${esc(e.message)}</div>`;
    else renderLogin();
  }
}

/* Genau ein Aktualisierungs-Takt für die gerade sichtbare Ansicht. Ein neuer Takt
   beendet immer den alten – sonst schreiben mehrere Takte mit unterschiedlichem
   Stand abwechselnd in dieselbe Anzeige (springende Zeit nach „Nachtragen“). */
function startTimer(fn, ms) {
  stopTimer();
  state.timer = setInterval(fn, ms);
}
function stopTimer() {
  clearInterval(state.timer);
  state.timer = null;
}

function route() {
  stopTimer();
  const dlg = $("#dialog");
  if (dlg && dlg.open) dlg.close();
  $$("dialog[data-ask]").forEach((d) => d.close());
  if (!state.me) return renderLogin();
  if (state.me.must_change_password) return renderForcePassword();
  renderNav();
  const path = location.hash.slice(1).split("?")[0] || "/";
  const parts = path.split("/").filter(Boolean);
  const views = {
    "": viewClock, zeiten: viewMonth, protokoll: viewAudit, partner: viewPartner,
    verwaltung: viewAdmin, konto: viewAccount, urlaub: viewVacation, nachrichten: viewNotifications,
    korrekturen: viewCorrections, anwesenheit: viewPresence, ausbildung: viewTraining,
    sollzeit: viewTarget,
  };
  const view = views[parts[0] || ""] || viewClock;
  view(parts.slice(1)).catch((e) => {
    app.innerHTML = `<div class="error">${esc(e.message)}</div>`;
  });
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------- Anmeldung */
function renderLogin() {
  stopTimer();
  $("#topbar").hidden = true;
  $("#nav").innerHTML = "";
  $("#whoami").textContent = "";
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
      const d = await api("POST", "/api/auth/login", { username: f.username.value.normalize("NFC"), password: f.password.value });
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
  stopTimer();   // alten Takt sofort beenden, auch wenn der Abruf dauert
  const st = await api("GET", "/api/clock/status");
  const t = st.today;
  const loadedAt = Date.now();
  const hadWorkToday = t.entries.length > 0;
  const _n = new Date();
  const nowHM = `${String(_n.getHours()).padStart(2, "0")}:${String(_n.getMinutes()).padStart(2, "0")}`;
  const paint = () => {
    if (!$("#worked")) return stopTimer();   // Ansicht inzwischen gewechselt
    const extra = st.running ? Math.floor((Date.now() - loadedAt) / 60000) : 0;
    const worked = t.net + extra;
    const weekWorked = st.week.worked + extra;
    $("#worked").textContent = fmtMin(worked);
    $("#weekWorked").textContent = fmtMin(weekWorked);
    const target = st.week.target;
    const saldo = weekWorked - target;
    $("#weekSaldo").innerHTML = !target ? "kein Wochensoll"
      : saldo >= 0 ? `Soll ${fmtMin(target)} erreicht · <span class="pos">${fmtSigned(saldo)}</span>`
      : `von ${fmtMin(target)} · noch <b>${fmtMin(-saldo)}</b> offen`;
    if (target && st.week.account_begin) $("#weekSaldo").innerHTML += ` <span class="muted">(Soll ab ${esc(fmtDate(st.week.account_begin).slice(0, 6))})</span>`;
    // Tagessoll: noch offen bzw. Überstunden heute; Wochenstand gegenüber dem Soll der Tage
    const dayDiff = t.day_diff == null ? null : t.day_diff + extra;
    const before = t.week_diff == null ? null : t.week_diff - t.day_diff;
    const signed = (m) => `<span class="${signClass(m)}">${fmtSigned(m)}</span>`;
    $("#daySaldo").innerHTML = dayDiff == null || (!t.due && !worked) ? ""
      : !t.due ? `Heute kein Soll · ${signed(dayDiff)} Überstunden`
      : dayDiff >= 0 ? `Tagessoll ${fmtMin(t.due)} erreicht · ${signed(dayDiff)} Überstunden heute`
      : `Tagessoll ${fmtMin(t.due)} · noch <b>${fmtMin(-dayDiff)}</b>`;
    const reached = dayDiff != null && dayDiff >= 0 && (t.due || worked);
    const monday = new Date(t.date + "T12:00").getDay() === 1;
    $("#weekSoFar").innerHTML = before == null || (monday && !reached) ? ""
      : `Überstunden bis ${reached ? "heute" : "gestern"}: ${signed(reached ? before + dayDiff : before)}`;
    $("#weekBar").style.width = target ? `${Math.min(100, Math.round(weekWorked / target * 100))}%` : "0";
  };
  let dayInfo = "";
  if (t.holiday) dayInfo = `<span class="badge">${esc(t.holiday)}</span>`;
  else if (t.special) dayInfo = `<span class="badge">${esc(t.special)}</span>`;
  else if (t.absence) dayInfo = `<span class="badge">${esc(t.absence.label)}</span>`;

  app.innerHTML = `
    <h1>Guten ${new Date().getHours() < 11 ? "Morgen" : new Date().getHours() < 17 ? "Tag" : "Abend"} ${esc(state.me.display_name.split(" ")[0])}</h1>
    <div class="card clock">
      <div class="state"><span class="dot ${st.running ? "on" : ""}"></span>
        ${st.running ? `Sie arbeiten seit <b>${esc(timeOf(st.running_since))} Uhr</b>`
                     : hadWorkToday ? "Pause oder Feierabend" : "Noch nicht begonnen"} ${dayInfo}</div>
      <div class="big" id="worked">0:00</div>
      <div class="muted small" style="margin:-.9rem 0 1rem">heute gearbeitet${t.school ? `, davon Berufsschule ${fmtMin(t.school)}` : ""}
        <div id="daySaldo"></div></div>
      <div class="buttons">
        ${st.running
          ? `<button class="btn-xl" data-act="stop" data-end="0" data-msg="Pause – gute Erholung!">Pause</button>
             <button class="btn-xl stop" data-act="stop" data-end="1" data-msg="Feierabend gebucht. Schönen Abend!">Feierabend</button>`
          : `<label class="start-at"><span class="muted small">${hadWorkToday ? "Weiter ab" : "Beginn"}</span>
               <input type="time" id="startAt" value="${nowHM}" aria-label="Startzeit"></label>
             <button class="btn-xl go" data-act="start">Starten</button>`}
      </div>
      ${st.running ? "" : `<div class="muted small" style="margin-top:.6rem">Schon früher angefangen? Uhrzeit ändern, dann „Starten“.</div>`}
    </div>
    ${t.hints.map((h) => `<div class="hint">⚠ ${esc(h)}</div>`).join("")}
    <div class="grid stats">
      <div class="card stat"><div class="label">Diese Woche</div><div class="value" id="weekWorked">–</div>
        <div class="bar" aria-hidden="true"><span id="weekBar"></span></div>
        <div class="muted small" id="weekSaldo"></div>
        <div class="muted small" id="weekSoFar" title="Summe der Tage seit Montag, jeweils gearbeitete Zeit gegen Tagessoll"></div>
        <a class="small" href="#/sollzeit">Meine Sollzeit</a></div>
      <div class="card stat"><div class="label">Überstundenkonto</div>
        <div class="value ${signClass(st.balance_until_last_week)}">${fmtSigned(st.balance_until_last_week)}</div>
        <div class="muted small">Stand Ende letzter Woche</div></div>
      <a class="card stat stat-link" href="#/urlaub" id="ovVacation"><div class="label">Resturlaub ${todayIso().slice(0, 4)}</div>
        <div class="value">…</div><div class="muted small">&nbsp;</div></a>
      <div class="card stat"><div class="label">Pausen heute</div><div class="value">${fmtMin(t.breaks)}</div>
        ${t.break_duration && t.breaks > t.break_duration ? `<div class="muted small">gestempelt ${fmtMin(t.breaks - t.break_duration)} · ohne Uhrzeit ${fmtMin(t.break_duration)}</div>`
          : t.break_duration ? `<div class="muted small">davon ohne Uhrzeit: ${fmtMin(t.break_duration)}</div>` : ""}
        <button class="link small" data-act="pause">${t.break_duration ? "Pause ändern" : "+ Pause eintragen"}</button></div>
    </div>
    <div class="grid overview" id="overview"></div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Heute erfasst</h2><span class="spacer"></span>
        <button data-act="add">+ Zeit nachtragen</button></div>
      ${t.entries.length ? `<table><tbody>${t.entries.map((e) => `
        <tr><td class="entry-chip">${e.start.slice(0, 10) !== t.date ? esc(fmtDate(e.start.slice(0, 10)).slice(0, 6)) + " " : ""}${esc(timeOf(e.start))} – ${entryEnd(e)}</td>
            <td style="text-align:right"><button class="link" data-edit="${e.id}">Korrigieren</button></td></tr>
        ${(() => { const p = pauseAfter(t, e); return p ? `<tr class="pause-row"><td class="entry-chip muted">Pause ${esc(timeOf(p.von))} – ${esc(timeOf(p.bis))}</td>
            <td class="muted" style="text-align:right">${p.minuten} Min.</td></tr>` : ""; })()}`).join("")}
        </tbody></table>` : `<p class="muted">Heute noch keine Zeiten erfasst.</p>`}
      <p class="muted small">Haben Sie schon vor dem Rechnerstart gearbeitet oder vergessen zu stempeln?
        Über „Zeit nachtragen“ bzw. „Korrigieren“ können Sie das selbst eintragen.
        Eine Pause können Sie entweder mit „Pause“ stempeln oder nachträglich als reine Dauer ohne Uhrzeit eintragen.
        Beim ersten Einstempeln des Tages und beim Feierabend rechnet das Programm automatisch die Zeit
        fürs Hoch- bzw. Herunterfahren des Rechners dazu.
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
  showForgotten(st);
  paint();
  loadOverview();
  let ticks = 0;
  startTimer(() => { tick(); if (++ticks % 8 === 0) loadOverview(); }, 15000);
  $$("[data-act=start]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    const at = $("#startAt");
    const body = { source: "web" };
    if (at && at.value && startEdited) body.start = at.value;   // geänderter Beginn
    try {
      const after = await api("POST", "/api/clock/start", body);
      const manual = after.today.break_duration;
      // Weiterarbeiten nach „Pause“: die Unterbrechung ist automatisch als Pause erfasst
      const p = (after.today.pauses || []).find((x) => x.bis === after.running_since);
      toast((body.start ? `Arbeitszeit läuft seit ${body.start} Uhr.` : "Arbeitszeit läuft.")
        + (p ? ` Pause ${p.minuten} Min. erfasst.` : ""));
      // Dieselbe Pause wurde evtl. schon von Hand eingetragen
      if (p && manual) await askManualBreak(after.today.date, p, manual);
    } catch (e) { toast(e.message, "error"); }
    viewClock();
  });
  $$("[data-act=stop]").forEach((b) => b.onclick = async () => {
    const feierabend = b.dataset.end === "1";
    // Feierabend ohne erfasste Pause: kurz nachfragen, leer lassen = keine Pause
    // (frisch abfragen: die Pause kann inzwischen über das Uhr-Symbol gestempelt worden sein)
    if (feierabend && st.pause_fehlt) {
      const cur = await api("GET", "/api/clock/status").catch(() => st);
      if (cur.pause_fehlt) return feierabendPauseDialog(b.dataset.msg);
    }
    b.disabled = true;
    try {
      const after = await api("POST", "/api/clock/stop", { feierabend });
      toast(b.dataset.msg + (feierabend ? dayResultText(after.today) : ""));
    } catch (e) { toast(e.message, "error"); }
    viewClock();
  });
  $("[data-act=add]").onclick = () => entryDialog({ date: todayIso(), userId: state.me.id, onDone: viewClock });
  $("[data-act=pause]").onclick = () => pauseDialog({ date: t.date, userId: state.me.id,
    minutes: t.break_duration, onDone: viewClock });
  $$("[data-edit]").forEach((b) => b.onclick = () => {
    const e = t.entries.find((x) => x.id === +b.dataset.edit);
    entryDialog({ entry: e, userId: state.me.id, onDone: viewClock,
      dayBreak: e.start.slice(0, 10) === t.date ? t.break_duration : undefined });
  });
}

/* Startseite „Auf einen Blick“: Resturlaub, eigene offene Anträge, Vertretungsanfragen und –
   nur für Partner – offene Entscheidungen und Anwesenheit. Jede Abfrage darf einzeln scheitern,
   die Stempeluhr bleibt davon unberührt. */
async function loadOverview() {
  const box = $("#overview");
  if (!box) return;
  const year = todayIso().slice(0, 4);
  const soft = (p) => p.catch(() => null);
  const partner = isPartner();
  const [acc, absences, approved, corr, subs, pending, pres] = await Promise.all([
    soft(api("GET", `/api/vacation/account?jahr=${year}`)),
    soft(api("GET", "/api/absences?status=beantragt")),
    soft(api("GET", "/api/absences?status=genehmigt")),
    soft(api("GET", "/api/korrekturantraege?status=beantragt")),
    soft(api("GET", "/api/substitutions")),
    partner ? soft(api("GET", "/api/absences/pending")) : null,
    partner ? soft(api("GET", "/api/partner/anwesenheit")) : null,
  ]);
  if (!$("#overview")) return;   // Ansicht inzwischen gewechselt

  const vac = $("#ovVacation");
  if (vac) {
    const ok = acc && acc.tracked && acc.has_vacation_days;
    $(".value", vac).innerHTML = ok ? `${fmtDays(acc.available)} <span class="unit">Tage</span>` : "–";
    $(".value", vac).classList.toggle("neg", !!ok && acc.available < 0);
    $(".small", vac).innerHTML = !ok ? "noch kein Urlaubskonto"
      : acc.carryover_will_expire ? `<span class="neg">${fmtDays(acc.carryover_will_expire)} Tage verfallen am ${esc(fmtDate(acc.carryover_expires))}</span>`
      : acc.pending ? `beantragt: ${fmtDays(acc.pending)} · danach ${fmtDays(acc.available_after_pending)}`
      : `geplant: ${fmtDays(acc.planned)} · genommen: ${fmtDays(acc.taken)}`;
  }

  const item = (href, main, sub = "", badge = "") =>
    `<li><a href="${href}"><span>${main}${sub ? `<span class="muted small">${sub}</span>` : ""}</span>${badge}</a></li>`;
  const cards = [];

  // Eigene offene Anträge (Urlaub/Abwesenheit und Korrekturen)
  const ownAbs = (absences || []).filter((a) => a.user_id === state.me.id);
  const ownCorr = (corr || []).filter((r) => r.user_id === state.me.id);
  const own = [
    ...ownAbs.map((a) => item(`#/urlaub?jahr=${a.start_date.slice(0, 4)}`, `${esc(a.type_label)}: ${esc(period(a))}`,
      a.waiting_substitute ? "wartet auf die Vertretung" : "liegt den Partnern vor", `<span class="badge warn">offen</span>`)),
    ...ownCorr.map((r) => item("#/korrekturen", `Korrektur ${esc(fmtDate(r.date))}`, esc(r.kind_label),
      `<span class="badge warn">offen</span>`)),
  ];
  cards.push(`<div class="card">
    <div class="card-head"><h2>Meine offenen Anträge</h2><a href="#/urlaub" class="small">Urlaub beantragen</a></div>
    ${own.length ? `<ul class="list">${own.join("")}</ul>` : `<p class="muted empty">Keine offenen Anträge.</p>`}
  </div>`);

  // Eigene genehmigte Abwesenheiten, die noch bevorstehen – direkt stornierbar
  const coming = (approved || []).filter((a) => a.user_id === state.me.id && a.start_date > todayIso() && canCancel(a)).reverse();
  if (coming.length) {
    cards.push(`<div class="card">
      <div class="card-head"><h2>Mein genehmigter Urlaub</h2><a href="#/urlaub" class="small">Alle anzeigen</a></div>
      <ul class="list">${coming.slice(0, 5).map((a) => `<li class="with-action">
        <a href="#/urlaub?jahr=${a.start_date.slice(0, 4)}"><span>${esc(period(a))}<span class="muted small">${esc(a.type_label)}</span></span></a>
        <button type="button" class="danger small" data-storno="${a.id}">Stornieren</button></li>`).join("")}
        ${coming.length > 5 ? item("#/urlaub", `… und ${coming.length - 5} weitere`) : ""}</ul>
    </div>`);
  }

  // Zu erledigen: Vertretungsanfragen an mich; Partner zusätzlich Entscheidungen
  const todo = [];
  for (const x of subs?.open || []) {
    todo.push(item("#/urlaub/vertretung", `Vertretung für ${esc(x.user_name || "Kollegin/Kollege")}`,
      `${esc(x.days_text || "")}${x.group ? ` · ${esc(x.group)}` : ""}`, `<span class="badge warn">bitte antworten</span>`));
  }
  if (partner) {
    const decide = (pending || []).filter((a) => a.can_decide && !a.waiting_substitute);
    const waiting = (pending || []).filter((a) => a.waiting_substitute).length;
    for (const a of decide.slice(0, 5)) {
      const n = (a.problems || []).filter((p) => p.level === "problem").length;
      todo.push(item("#/urlaub/antraege", `${esc(a.user_name)}: ${esc(a.type_label)}`, esc(period(a)),
        n ? `<span class="badge warn">${n} Problempunkt${n > 1 ? "e" : ""}</span>` : `<span class="badge ok">keine Probleme</span>`));
    }
    if (decide.length > 5) todo.push(item("#/urlaub/antraege", `… und ${decide.length - 5} weitere Anträge`));
    const corrDecide = (corr || []).filter((r) => r.can_decide).length;
    if (corrDecide) todo.push(item("#/korrekturen", corrDecide === 1 ? "1 Korrekturantrag" : `${corrDecide} Korrekturanträge`,
      "Zeiten außerhalb des Korrekturzeitraums", `<span class="badge warn">entscheiden</span>`));
    if (waiting) todo.push(`<li class="muted small note">${waiting === 1 ? "1 Antrag wartet" : `${waiting} Anträge warten`} noch auf die Vertretung. <a href="#/urlaub/antraege">Ansehen</a></li>`);
  }
  if (partner || todo.length) {
    cards.push(`<div class="card">
      <div class="card-head"><h2>Zu erledigen</h2>${partner ? `<a href="#/urlaub/antraege" class="small">Alle Anträge</a>` : ""}</div>
      ${todo.length ? `<ul class="list">${todo.join("")}</ul>` : `<p class="muted empty">Nichts zu entscheiden.</p>`}
    </div>`);
  }

  // Partner/Verwaltung: Abwesenheit für andere direkt von der Startseite eintragen
  if (isBoss()) {
    cards.push(`<div class="card">
      <div class="card-head"><h2>Für andere eintragen</h2><a href="#/urlaub/kalender" class="small">Kalender</a></div>
      <p class="muted small" style="margin-top:0">Urlaub, Krankheit oder Sonderurlaub einer Person eintragen – die Person wählen Sie im nächsten Schritt.</p>
      <div class="enter-abs">
        <button type="button" class="primary" data-enter-abs data-type="urlaub">Urlaub</button>
        <button type="button" data-enter-abs data-type="krank">Krankheit</button>
        <button type="button" data-enter-abs data-type="sonderurlaub">Sonderurlaub</button>
        <button type="button" data-enter-abs data-type="">Andere …</button>
      </div>
      ${partner ? `<p class="muted small" style="margin-bottom:0">Als Partner gilt Ihr Eintrag sofort als genehmigt.</p>` : ""}
    </div>`);
  }

  // Partner: Kurzblick Anwesenheit je Gruppe
  if (pres) {
    const groups = pres.groups.filter((g) => g.total);
    cards.push(`<div class="card">
      <div class="card-head"><h2>Anwesenheit jetzt</h2><a href="#/anwesenheit" class="small">Details</a></div>
      <p class="pres-total"><b>${pres.all.da}</b> ${pres.all.da === 1 ? "Person" : "Personen"} eingestempelt
        <span class="muted small">· Stand ${esc(pres.updated)} Uhr</span></p>
      <ul class="list">${groups.map((g) => {
        const a = g.ampel ? AMPEL[g.ampel] : null;
        return item("#/anwesenheit", esc(g.name), g.min_present !== null ? `mindestens ${g.min_present} nötig` : "",
          `<span class="pres-mini">${g.counts.da} von ${g.total}${a ? ` <span class="ampel ${g.ampel}" title="${esc(a[0])}" role="img" aria-label="${esc(a[0])}"></span>` : ""}</span>`);
      }).join("")}</ul>
    </div>`);
  }
  box.innerHTML = cards.join("");
  $$("[data-storno]", box).forEach((b) => b.onclick = () =>
    cancelDialog(coming.find((a) => a.id === +b.dataset.storno), loadOverview));
}

/* Dialog: Zeit nachtragen / korrigieren / löschen */
// Frühester Tag, den man selbst korrigieren darf (Partner/Verwaltung: unbegrenzt)
function korrekturAb(userId) {
  return userId === state.me.id ? state.me.korrektur_ab || null : null;
}
const isAntrag = (first, ...days) => !!first && days.some((d) => d && d < first);
function korrekturHinweis(first, day) {
  if (!first) return "";
  return `<div class="info" data-antrag ${isAntrag(first, day) ? "" : "hidden"}>Dieser Tag liegt mehr als
      ${state.me.korrektur_werktage} Werktage zurück. Ihre Änderung wird als <b>Korrekturantrag</b> den Partnern vorgelegt
      und erst nach Genehmigung übernommen.</div>
    <p class="muted small">Direkt korrigieren können Sie Tage ab dem ${fmtDate(first)}
      (${state.me.korrektur_werktage} Werktage zurück, Wochenenden und Feiertage zählen nicht).</p>`;
}
function antragReason(f) {
  const r = f.reason.value.trim();
  if (r.length < 3) throw new Error("Bitte für den Korrekturantrag kurz begründen.");
  return r;
}
async function stellAntrag(body) {
  await api("POST", "/api/korrekturantraege", body);
  toast("Korrekturantrag gestellt – die Partner werden benachrichtigt.");
}

/** Vor dem Eintragen einer Pausendauer: Ist an dem Tag schon eine Pause erfasst, nachfragen, ob
    die eingegebene zusätzlich gemacht wurde. true = eintragen, false = nicht eintragen,
    null = zurück zur Eingabe. von/bis/ohne: der gerade eingegebene Abschnitt, siehe Server.
    adds: die Dauer wird zu einer schon eingetragenen Dauer addiert (Zeit nachtragen). */
async function confirmExtraBreak({ date, userId, minutes, von, bis, ohne, adds = false }) {
  const q = new URLSearchParams();
  if (userId !== state.me.id) q.set("user_id", userId);
  if (von) q.set("von", von);
  if (von && bis) q.set("bis", bis);
  if (ohne) q.set("ohne", ohne);
  const r = await api("GET", `/api/days/${date}/pausen?${q}`);
  const known = r.pauses.map((p) => `<li>${esc(p.von)} – ${esc(p.bis)} Uhr (${p.minuten} Min.)</li>`);
  if (adds && r.break_duration) known.push(`<li>${r.break_duration} Min. ohne Uhrzeit</li>`);
  if (!known.length) return true;
  return askDialog({
    title: "Pause bereits eingetragen",
    body: `<p>Für den ${esc(fmtDate(date))} ist bereits eine Pause erfasst:</p>
      <ul>${known.join("")}</ul>
      <p>Wurden die von Hand eingegebenen <b>${minutes} Min.</b> zusätzlich dazu gemacht?</p>`,
    yes: "Ja, zusätzlich eintragen", no: "Nein, nicht eintragen",
  });
}

/** Umgekehrter Fall: Pause von Hand eingetragen und danach mit „Weiterarbeiten“ auch gestempelt. */
async function askManualBreak(date, p, manual) {
  const extra = await askDialog({
    title: "Pause bereits eingetragen",
    body: `<p>Ihre Pause von ${esc(timeOf(p.von))} bis ${esc(timeOf(p.bis))} Uhr (${p.minuten} Min.) wurde gerade automatisch erfasst.
        Für heute sind außerdem schon <b>${manual} Min.</b> Pause von Hand eingetragen.</p>
      <p>Wurden die von Hand eingetragenen ${manual} Min. zusätzlich gemacht?</p>`,
    yes: "Ja, beide zählen", no: "Nein, Eintrag von Hand entfernen", back: "",
  });
  if (extra !== false) return;
  await api("PUT", `/api/days/${date}/pause`, { minutes: 0, reason: "Pause war doppelt erfasst (bereits gestempelt)" });
  toast("Von Hand eingetragene Pause entfernt.");
}

function entryDialog({ entry, date, userId, onDone, dayBreak }) {
  const isNew = !entry;
  const running = entry && entry.running;
  const d = entry ? entry.start.slice(0, 10) : date;
  const forOther = userId !== state.me.id;
  const first = korrekturAb(userId);
  openDialog({
    title: isNew ? "Arbeitszeit nachtragen" : running ? "Beginn korrigieren" : entry.missing_end ? "Ende nachtragen" : "Arbeitszeit korrigieren",
    submitLabel: isAntrag(first, d) ? "Antrag stellen" : "Speichern",
    body: `
      ${forOther ? `<div class="info">Sie bearbeiten die Zeiten einer anderen Person (als Verwaltung).</div>` : ""}
      ${korrekturHinweis(first, d)}
      <div class="form-grid">
        <label>Datum<input type="date" name="date" value="${esc(d)}" max="${todayIso()}" required></label>
        <label>Von<input type="time" name="from" value="${esc(entry ? timeOf(entry.start) : "")}" required></label>
        ${running ? `<label>Bis<input value="läuft noch" disabled></label>`
                  : `<label>Bis${isNew ? " (leer = läuft weiter)" : ""}<input type="time" name="to" value="${esc(entry ? timeOf(entry.end) : "")}" ${isNew ? "" : "required"}></label>`}
        ${isNew ? `<label>Pause (Minuten, ohne Uhrzeit)<input type="number" name="pause" min="0" max="600" step="5" value="0" inputmode="numeric"></label>` : ""}
        ${!isNew && dayBreak !== undefined ? `<label>Pause an diesem Tag (Minuten, ohne Uhrzeit)<input type="number" name="daybreak" min="0" max="600" step="5" value="${dayBreak}" inputmode="numeric"></label>` : ""}
      </div>
      ${isNew || dayBreak !== undefined ? `<p class="muted small">Die Pause wird ohne Uhrzeit gespeichert und von der Arbeitszeit des Tages abgezogen.
        Alternativ zählt jede Unterbrechung zwischen zwei Abschnitten als Pause.</p>` : ""}
      ${isNew ? `<p class="muted small" data-suggest>Vorbelegt mit der üblichen Arbeitszeit – bitte bestätigen oder ändern.
        Für heute genügt der tatsächliche Beginn; „Bis“ leer lassen, dann läuft die Erfassung weiter.</p>` : ""}
      <label>Begründung (freiwillig, beim Korrekturantrag Pflicht)
        <input name="reason" maxlength="500" placeholder="z. B. Vor Rechnerstart Post bearbeitet"></label>
      <p class="muted small">Die Änderung wird mit altem und neuem Wert protokolliert und ist für die Partner sichtbar.</p>
      ${!isNew ? `<p><button type="button" class="link danger" data-del>Diesen Abschnitt löschen …</button></p>` : ""}`,
    onSubmit: async (f) => {
      if (!f.date.value || !f.from.value) throw new Error("Bitte Datum und Beginn angeben.");
      if (!isNew && !running && !f.to.value) throw new Error("Bitte auch das Ende angeben.");
      const start = `${f.date.value}T${f.from.value}`;
      let end = null;
      if (!running && f.to.value) {
        if (f.to.value <= f.from.value) throw new Error("„Bis“ muss nach „Von“ liegen. Ein Abschnitt kann nicht über Mitternacht gehen.");
        end = `${f.date.value}T${f.to.value}`;
      }
      const body = { start, end, reason: f.reason.value.trim(), note: entry ? entry.note : null };
      // Neue bzw. höhere Pausendauer, obwohl schon eine Pause erfasst ist? false = Rückfrage
      // mit „Zurück“ beantwortet, sonst die einzutragende Dauer
      const checkBreak = async (min) => {
        const old = isNew ? 0 : dayBreak;
        if (min <= old) return min;
        const sameDay = f.date.value === (isNew ? f.date.value : d);
        const extra = await confirmExtraBreak({ date: isNew ? f.date.value : d, userId, minutes: min - old,
          adds: isNew, ohne: isNew ? null : entry.id,
          ...(sameDay ? { von: f.from.value, bis: running ? null : f.to.value } : {}) });
        return extra === null ? false : extra ? min : old;
      };
      if (isAntrag(first, isNew ? f.date.value : d, f.date.value)) {
        const reason = antragReason(f);
        if (!end) throw new Error("Bitte für den Korrekturantrag auch das Ende angeben.");
        if (isNew) {
          let pause = parseInt(f.pause.value || "0", 10);
          if (Number.isNaN(pause) || pause < 0) throw new Error("Bitte die Pause in Minuten angeben.");
          pause = await checkBreak(pause);
          if (pause === false) return false;
          await stellAntrag({ kind: "nachtragen", start, end, minutes: pause, reason });
        } else {
          const startChanged = start !== entry.start || end !== entry.end;
          let db = f.daybreak ? parseInt(f.daybreak.value || "0", 10) : undefined;
          if (db !== undefined && (Number.isNaN(db) || db < 0 || db > 600))
            throw new Error("Bitte die Pause in Minuten angeben (0 bis 600).");
          if (!startChanged && (db === undefined || db === dayBreak)) throw new Error("Es wurde nichts geändert.");
          if (db !== undefined) db = await checkBreak(db);
          if (db === false) return false;
          if (!startChanged && db === dayBreak) { toast("Keine zusätzliche Pause eingetragen."); return; }
          if (startChanged) await stellAntrag({ kind: "aendern", entry_id: entry.id, start, end, note: entry.note, reason });
          if (db !== undefined && db !== dayBreak) await stellAntrag({ kind: "pause", datum: d, minutes: db, reason });
        }
        onDone();
        return;
      }
      if (isNew) {
        if (forOther) body.user_id = userId;
        let pause = parseInt(f.pause.value || "0", 10);
        if (Number.isNaN(pause) || pause < 0) throw new Error("Bitte die Pause in Minuten angeben.");
        pause = await checkBreak(pause);
        if (pause === false) return false;
        body.break_minutes = pause;
        await api("POST", "/api/entries", body);
        toast(end ? "Zeit nachgetragen." : "Beginn erfasst – die Zeiterfassung läuft.");
      } else {
        let dayBreakNew;
        if (f.daybreak) {
          dayBreakNew = parseInt(f.daybreak.value || "0", 10);
          if (Number.isNaN(dayBreakNew) || dayBreakNew < 0 || dayBreakNew > 600)
            throw new Error("Bitte die Pause in Minuten angeben (0 bis 600).");
          dayBreakNew = await checkBreak(dayBreakNew);
          if (dayBreakNew === false) return false;
        }
        await api("PUT", `/api/entries/${entry.id}`, body);
        if (dayBreakNew !== undefined && dayBreakNew !== dayBreak) {
          await api("PUT", `/api/days/${d}/pause`, { minutes: dayBreakNew, reason: body.reason,
            ...(forOther ? { user_id: userId } : {}) });
        }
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
    form.pause.addEventListener("input", () => { touched = true; });
    const suggest = async () => {
      try {
        const q = forOther ? `&user_id=${userId}` : "";
        const v = await api("GET", `/api/entries/vorschlag?datum=${form.date.value}${q}`);
        if (touched || !$("#dialog").open) return;
        form.from.value = timeOf(v.start);
        // Heute: nur den Beginn vorschlagen, das Ende ist noch offen
        const past = form.date.value < todayIso() && v.end;
        form.to.value = past ? timeOf(v.end) : "";
        form.pause.value = past ? String(v.pause || 0) : "0";
      } catch { /* ohne Vorschlag weiter */ }
    };
    form.date.addEventListener("change", suggest);
    const box = $("[data-antrag]", form);
    if (box) form.date.addEventListener("change", () => {
      box.hidden = !isAntrag(first, form.date.value);
      $("button[type=submit]", form).textContent = box.hidden ? "Speichern" : "Antrag stellen";
    });
    suggest();
  }
  const del = $("#dialog [data-del]");
  if (del) del.onclick = () => {
    $("#dialog").close();
    const antrag = isAntrag(first, d);
    openDialog({
      title: antrag ? "Löschen beantragen" : "Abschnitt löschen",
      body: `<p>${esc(fmtDate(entry.start))}, ${esc(timeOf(entry.start))} – ${entry.running ? "läuft" : esc(timeOf(entry.end))}</p>
             ${korrekturHinweis(first, d)}
             <label>Begründung ${antrag ? "(Pflicht)" : "(freiwillig)"}<input name="reason" maxlength="500"></label>
             <p class="muted small">Das Löschen wird protokolliert.</p>`,
      submitLabel: antrag ? "Antrag stellen" : "Löschen", danger: true,
      onSubmit: async (f) => {
        if (antrag) await stellAntrag({ kind: "loeschen", entry_id: entry.id, reason: antragReason(f) });
        else {
          await api("DELETE", `/api/entries/${entry.id}`, { reason: f.reason.value.trim() });
          toast("Abschnitt gelöscht.");
        }
        onDone();
      },
    });
  };
}

/* Dialog: Pause ohne Uhrzeit für einen Tag */
function pauseDialog({ date, userId, minutes, onDone }) {
  const forOther = userId !== state.me.id;
  const first = korrekturAb(userId);
  openDialog({
    title: `Pause am ${fmtDate(date)}`,
    body: `
      ${forOther ? `<div class="info">Sie bearbeiten die Zeiten einer anderen Person (als Verwaltung).</div>` : ""}
      ${korrekturHinweis(first, date)}
      <label>Pause (Minuten)<input type="number" name="minutes" min="0" max="600" step="5" value="${minutes || 0}" inputmode="numeric" required></label>
      <p class="muted small">Es muss keine Uhrzeit angegeben werden. Die Pause wird von der Arbeitszeit des Tages abgezogen
        und zählt für die Mindestpause mit. Gestempelte Unterbrechungen zählen zusätzlich. 0 = keine Pause ohne Uhrzeit.</p>
      <label>Begründung ${isAntrag(first, date) ? "(Pflicht für den Antrag)" : "(freiwillig)"}<input name="reason" maxlength="500"></label>
      <p class="muted small">Die Änderung wird protokolliert und ist für die Partner sichtbar.</p>`,
    submitLabel: isAntrag(first, date) ? "Antrag stellen" : "Speichern",
    onSubmit: async (f) => {
      const m = parseInt(f.minutes.value || "0", 10);
      if (Number.isNaN(m) || m < 0 || m > 600) throw new Error("Bitte die Pause in Minuten angeben (0 bis 600).");
      if (m > (minutes || 0)) {
        const extra = await confirmExtraBreak({ date, userId, minutes: m - (minutes || 0) });
        if (extra === null) return false;
        if (!extra) { toast("Keine zusätzliche Pause eingetragen."); return; }
      }
      if (isAntrag(first, date)) {
        if (m === (minutes || 0)) throw new Error("Es wurde nichts geändert.");
        await stellAntrag({ kind: "pause", datum: date, minutes: m, reason: antragReason(f) });
        onDone();
        return;
      }
      await api("PUT", `/api/days/${date}/pause`, { minutes: m, reason: f.reason.value.trim(),
        ...(forOther ? { user_id: userId } : {}) });
      toast(m ? "Pause gespeichert." : "Pause entfernt.");
      onDone();
    },
  });
}


/* ------------------------------------------------- Ausstempeln vergessen */
function clockBanner(id, html) {
  let el = $("#" + id);
  if (!html) { if (el) el.remove(); return null; }
  if (!el) {
    el = document.createElement("div");
    el.id = id;
    el.className = "hint";
    const h1 = $("h1", app);
    if (h1) h1.insertAdjacentElement("afterend", el); else app.prepend(el);
  }
  if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
  return el;
}

/** Fehlt bei einem früheren Tag das Ende (Ausstempeln vergessen): Hinweis und Abfrage des Endes. */
function showForgotten(st) {
  const v = st.vergessen;
  if (!v) return clockBanner("forgotHint", null);
  const el = clockBanner("forgotHint", `⚠ Am ${esc(WD[new Date(v.datum + "T12:00").getDay()])}, ${esc(fmtDate(v.datum))}
    wurde vergessen auszustempeln (Beginn ${esc(timeOf(v.beginn))} Uhr) – bitte noch das Ende angeben.
    <button class="link" data-forgot>Ende nachtragen</button>`);
  $("[data-forgot]", el).onclick = () => forgottenDialog(v, st.running);
  if (showForgotten.shown !== v.entry_id) {   // je Abschnitt nur einmal von selbst öffnen
    showForgotten.shown = v.entry_id;
    forgottenDialog(v, st.running);
  }
}

/** Pause in Minuten aus einem Eingabefeld lesen: leer = 0 (keine Pause). */
function pauseValue(input) {
  const raw = (input.value || "").trim();
  if (!raw) return 0;
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 0 || n > 600) throw new Error("Bitte die Pause in ganzen Minuten angeben (0 bis 600) oder das Feld leer lassen.");
  return n;
}

function feierabendPauseDialog(msg) {
  openDialog({
    title: "Feierabend",
    submitLabel: "Weiter zum Feierabend",
    cancelLabel: "Abbrechen",
    body: `
      <p>Für heute ist noch keine Pause erfasst. Wie viele Minuten Pause haben Sie heute gemacht?</p>
      <label>Pause heute (Minuten)<input type="number" name="pause" min="0" max="600" step="5" placeholder="keine" inputmode="numeric"></label>
      <p class="muted small">Keine Pause gemacht? Feld leer lassen und einfach weiterklicken.</p>`,
    onSubmit: async (f) => {
      const pause = pauseValue(f.pause);
      const after = await api("POST", "/api/clock/stop", { feierabend: true, pause });
      toast((pause ? `${msg} (Pause ${pause} Min. eingetragen)` : msg) + dayResultText(after.today));
      viewClock();
    },
  });
}

function forgottenDialog(v, runningToday) {
  const _n = new Date();
  const nowHM = `${String(_n.getHours()).padStart(2, "0")}:${String(_n.getMinutes()).padStart(2, "0")}`;
  const dayLabel = `${WD[new Date(v.datum + "T12:00").getDay()]}, ${fmtDate(v.datum)}`;
  openDialog({
    title: "Ausstempeln vergessen",
    submitLabel: "Speichern",
    cancelLabel: "Später",
    body: `
      <p>Am <b>${esc(dayLabel)}</b> wurde um ${esc(timeOf(v.beginn))} Uhr eingestempelt, aber nicht ausgestempelt.
        Wann haben Sie an dem Tag aufgehört? Vorgeschlagen ist das Ende nach Ihrer Sollzeit${v.bereits_erfasst ? ` (an dem Tag schon erfasst: ${fmtMin(v.bereits_erfasst)} h)` : ""}.</p>
      ${v.ausserhalb_frist ? `<div class="info">Der Tag liegt außerhalb der Korrekturfrist. Das Nachtragen ist trotzdem möglich,
        die Partner erhalten aber einen Hinweis.</div>` : ""}
      <div class="form-grid">
        <label>Ende am ${esc(fmtDate(v.datum))}<input type="time" name="ende" value="${esc(timeOf(v.ende_vorschlag))}" required></label>
        <label>${v.pause_bisher ? "Weitere Pause an dem Tag (Minuten)" : "Wie viele Minuten Pause haben Sie an dem Tag gemacht?"}<input type="number" name="pause" min="0" max="600" step="5" placeholder="keine" inputmode="numeric"></label>
      </div>
      <p class="muted small">${v.pause_bisher ? `An dem Tag ist bereits ${fmtMin(v.pause_bisher)} h Pause erfasst. ` : ""}Keine ${v.pause_bisher ? "weitere " : ""}Pause gemacht? Feld leer lassen.</p>
      ${runningToday ? `<p class="muted small">Heute läuft die Erfassung bereits – daran ändert sich nichts.</p>`
        : `<label class="check"><input type="checkbox" name="heute" checked> Heute gleich einstempeln ab
        <input type="time" name="beginn" value="${nowHM}" aria-label="Beginn heute"></label>`}
      <label>Begründung (freiwillig)<input name="reason" maxlength="500" placeholder="z. B. Feierabend-Stempeln vergessen"></label>
      <p class="muted small">Die Pause wird zur Pause des Tages addiert und von der Arbeitszeit abgezogen.
        Die Änderung wird protokolliert und ist für die Partner sichtbar.</p>`,
    onSubmit: async (f) => {
      if (!f.ende.value) throw new Error("Bitte das Ende angeben.");
      const pause = pauseValue(f.pause);
      const heute = !runningToday && f.heute && f.heute.checked && f.beginn.value ? f.beginn.value : null;
      const body = { entry_id: v.entry_id, ende: f.ende.value, pause, begruendung: f.reason.value.trim() || null,
                     beginn_heute: heute };
      await api("POST", "/api/clock/vergessen", body);
      toast(heute ? `Ende nachgetragen. Arbeitszeit läuft seit ${heute} Uhr.` : "Ende nachgetragen.");
      viewClock();
    },
  });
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
  const weekOf = (iso) => rep.weeks.find((w) => w.start <= iso && iso <= w.end);
  const weekRow = (w) => `<tr class="weekrow"><td colspan="2">Woche ${esc(fmtDate(w.start).slice(0, 6))}–${esc(fmtDate(w.end).slice(0, 6))}
      · Soll ${w.target_split ? w.target_split.map((p, i) => `${fmtMin(p.target)} ${i ? `ab ${esc(fmtDate(p.from).slice(0, 6))}` : `bis ${esc(fmtDate(p.to).slice(0, 6))}`}`).join(" + ") + ` (= ${fmtMin(w.target)})`
        : fmtMin(w.target)}${w.account_begin ? ` <span class="muted">ab ${esc(fmtDate(w.account_begin).slice(0, 6))} (Beginn Überstundenkonto)</span>` : ""}${w.complete ? "" : w.started ? ` · noch offen ${fmtMin(w.open)}` : ""}${w.account === "nein"
        ? ` · <span class="muted">vor Start Überstundenkonto</span>`
        : w.account === "teilweise" ? ` · <span class="muted">zählt erst teilweise fürs Überstundenkonto</span>` : ""}</td>
      <td class="hide-sm"></td><td class="hide-sm"></td><td class="num">${w.started ? fmtMin(w.worked) : ""}</td><td></td><td class="hide-sm"></td></tr>${w.complete ? overtimeRow(w) : ""}`;
  // Zweite Zeile je abgeschlossener Woche: Überstunden dieser Woche und Kontostand danach
  const overtimeRow = (w) => `<tr class="weekrow overtime"><td colspan="7">Überstunden diese Woche:
      <span class="${signClass(w.diff)}">${fmtSigned(w.diff)}</span>${w.account === "teilweise"
        ? ` <span class="muted">(fürs Konto ${fmtSigned(w.account_diff)})</span>` : ""}${w.account_reduced
        ? ` · Überstundenabbau: <span class="neg">${fmtSigned(-w.account_reduced)}</span>` : ""}${w.balance_after != null
        ? ` · Überstundenkonto nach Ende der Woche: <span class="${signClass(w.balance_after)}">${fmtSigned(w.balance_after)}</span>` : ""}</td></tr>`;
  const rows = rep.days.map((d, i) => {
    const off = !d.target && !d.net;
    const lastOfWeek = d.weekday === "So" || i === rep.days.length - 1;
    const label = d.holiday || d.special || (d.absence && d.absence.label) || "";
    const school = d.school ? `<div><span class="badge">Berufsschule ${fmtMin(d.school)}</span></div>` : "";
    // Überstunden des Tages; heute steht bis zum Erreichen des Tagessolls die offene Zeit da
    const rated = d.day_diff != null && (d.due || d.net);
    const openToday = rated && d.date === today && d.day_diff < 0;
    return `<tr class="${off ? "off" : ""} ${d.date === today ? "today" : ""}">
      <td style="white-space:nowrap"><b>${d.weekday}</b> ${esc(fmtDate(d.date).slice(0, 6))}
        ${label ? `<div><span class="badge">${esc(label)}</span></div>` : ""}${school}</td>
      <td><div class="entries">${d.entries.map((e) => canEdit
          ? `<button class="link entry-chip" data-entry='${esc(JSON.stringify(e))}'>${esc(timeOf(e.start))}–${entryEnd(e)}</button>`
          : `<span class="entry-chip">${esc(timeOf(e.start))}–${entryEnd(e)}</span>`).map((h, i) => {
            const p = pauseAfter(d, d.entries[i]);
            return p ? `${h}<span class="muted small pause-chip">Pause ${p.minuten} Min.</span>` : h;
          }).join("")}
        ${canEdit && d.date <= today ? `<button class="link small" data-add="${d.date}">+ nachtragen</button>
          <button class="link small" data-pause="${d.date}">${d.break_duration ? `Pause ${fmtMin(d.break_duration)} ändern` : "+ Pause"}</button>` : ""}</div>
        ${d.hints.map((h) => `<span class="hint inline">⚠ ${esc(h)}</span>`).join("")}</td>
      <td class="num hide-sm">${d.breaks ? fmtMin(d.breaks) : ""}</td>
      <td class="num hide-sm muted">${d.due ? fmtMin(d.due) : ""}</td>
      <td class="num">${d.net ? fmtMin(d.net) : ""}</td>
      <td class="num">${!rated ? "" : openToday ? `<span class="muted">noch ${fmtMin(-d.day_diff)}</span>`
        : `<span class="${signClass(d.day_diff)}">${fmtSigned(d.day_diff)}</span>`}</td>
      <td class="num hide-sm">${rated && !openToday && d.week_diff != null
        ? `<span class="${signClass(d.week_diff)}">${fmtSigned(d.week_diff)}</span>` : ""}</td>
    </tr>${lastOfWeek ? weekRow(weekOf(d.date)) : ""}`;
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
      ${uid === state.me.id ? `<a class="btn" href="#/sollzeit">Meine Sollzeit</a>` : ""}
      ${uid === state.me.id && (state.me.korrektur_ab || state.me.role === "partner") ? `<a class="btn" href="#/korrekturen">Korrekturanträge</a>` : ""}
      <a class="btn" href="/api/report/month.pdf?monat=${month}${uid !== state.me.id ? `&user_id=${uid}` : ""}" download>PDF herunterladen</a>
    </div>
    <div class="grid">
      <div class="card stat"><div class="label">Soll im Monat</div><div class="value">${fmtMin(rep.totals.target_full_month)}</div>
        ${rep.totals.credited_full_month ? `<div class="muted small">gemindert um Urlaub/Krankheit u. Ä.: ${fmtMin(rep.totals.credited_full_month)}</div>` : ""}
        ${rep.totals.reduced_full_month ? `<div class="muted small">gemindert um Überstundenabbau: ${fmtMin(rep.totals.reduced_full_month)}</div>` : ""}</div>
      <div class="card stat"><div class="label">Gearbeitet im Monat</div><div class="value">${fmtMin(rep.totals.worked)}</div></div>
      <div class="card stat"><div class="label">Überstundenkonto</div>
        <div class="value ${signClass(rep.balance?.total)}">${rep.balance ? fmtSigned(rep.balance.total) : "–"}</div>
        <div class="muted small">${rep.balance ? `Stand Ende der Woche bis ${fmtDate(rep.balance.until)}` : ""}</div></div>
    </div>
    <div class="card table-wrap">
      <table>
        <thead><tr><th>Tag</th><th style="width:50%">Zeiten</th><th class="num hide-sm">Pause</th><th class="num hide-sm">Soll</th><th class="num">Ist</th>
          <th class="num" title="Gearbeitete Zeit gegen das Soll des Tages">+/− Tag</th><th class="num hide-sm" title="Summe der Tage seit Montag">+/− Woche</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="muted small">+/− Tag: gearbeitete Zeit gegen das Soll des Tages; sind nur Wochenstunden hinterlegt, gegen den
        Tagesdurchschnitt. +/− Woche: Summe seit Montag. Abgerechnet wird das Überstundenkonto je Woche.</p>
    </div>`;
  const who = $("#who");
  if (who) who.onchange = () => { location.hash = link(month, +who.value); };
  const reload = () => viewMonth();
  $$("[data-add]").forEach((b) => b.onclick = () => entryDialog({ date: b.dataset.add, userId: uid, onDone: reload }));
  const dayOf = (iso) => rep.days.find((x) => x.date === iso);
  $$("[data-entry]").forEach((b) => b.onclick = () => {
    const entry = JSON.parse(b.dataset.entry);
    const day = dayOf(entry.start.slice(0, 10));
    entryDialog({ entry, userId: uid, onDone: reload, dayBreak: day ? day.break_duration : undefined });
  });
  $$("[data-pause]").forEach((b) => b.onclick = () => pauseDialog({ date: b.dataset.pause, userId: uid,
    minutes: dayOf(b.dataset.pause).break_duration, onDone: reload }));
}

/* ------------------------------------------------------- Meine Sollzeit */
/** Kurzfassung eines Sollzeit-Modells (Verteilung auf die Tage), leer = nur Wochenstunden. */
function targetText(m) {
  const out = [];
  if (m.workdays) out.push(`Arbeitstage ${workdaysText(m.workdays)}, Stunden frei verteilt`);
  else if (m.per_day) out.push(DAYKEYS.map((k, i) => m.days[k] ? `${DAYNAMES[i]} ${fmtMin(m.days[k])}` : "").filter(Boolean).join(" · "));
  if (m.fixed_times) out.push(`fest: ${fixedText(m.fixed_times)}`);
  return out.join(" · ");
}
/** Eigene Sollzeit, nur zum Ansehen (Wunsch Alexander 30.12.2026). */
async function viewTarget() {
  const r = await api("GET", "/api/sollzeit");
  const c = r.current, p = r.plan, now = c || p;
  const fixed = (c && c.fixed_times) || {};
  const dayRows = c && (c.per_day || c.fixed_times)
    ? DAYKEYS.map((k, i) => (i > 4 && !c.days[k] ? "" : `<tr><td><b>${DAYNAMES[i]}</b></td>
        <td>${fixed[k] ? `${esc(fixed[k].von)}–${esc(fixed[k].bis)} Uhr${fixed[k].pause ? `, ${fixed[k].pause} Min. Pause` : ""}`
          : c.days[k] ? `<span class="muted">keine feste Uhrzeit</span>` : `<span class="muted">frei</span>`}</td>
        <td class="num">${c.days[k] ? fmtMin(c.days[k]) : "–"}</td></tr>`)).join("") : "";
  const how = p ? "Ihre Arbeitszeit kommt aus dem Ausbildungsplan. Einzelne Tage können nach einem Tausch, in den Ferien oder an zusätzlichen Schultagen anders sein."
    : !c ? "" : c.workdays ? `Ihre Arbeitstage: <b>${esc(workdaysText(c.workdays))}</b>. Die Wochenstunden können Sie frei auf diese Tage verteilen.`
    : c.per_day ? "" : "Vorgegeben sind nur die Wochenstunden, keine festen Stunden je Tag.";
  const list = (models) => `<ul>${models.map((m) => `<li>ab <b>${esc(fmtDate(m.valid_from))}</b>: ${fmtMin(m.weekly_minutes)} Std. pro Woche${
      m.vacation_days_per_year != null ? `, ${fmtDays(m.vacation_days_per_year)} Urlaubstage im Jahr` : ""}${
      targetText(m) ? `<div class="muted small">${esc(targetText(m))}</div>` : ""}</li>`).join("")}</ul>`;
  const planned = r.future.length || r.plan_from;
  app.innerHTML = `
    <p><a href="#/zeiten">← Meine Zeiten</a></p>
    <h1>Meine Sollzeit</h1>
    ${now ? `<div class="grid">
      <div class="card stat"><div class="label">Stunden pro Woche</div><div class="value">${fmtMin(now.weekly_minutes)}</div>
        <div class="muted small">gilt ab ${esc(fmtDate(now.valid_from))}</div></div>
      <div class="card stat"><div class="label">Urlaubstage pro Jahr</div>
        <div class="value">${r.vacation_days_per_year != null ? fmtDays(r.vacation_days_per_year) : "–"}</div>
        <a class="small" href="#/urlaub">Mein Urlaub</a></div></div>
    <div class="card"><h2>Verteilung auf die Woche</h2>
      ${how ? `<p>${how}</p>` : ""}
      ${dayRows ? `<div class="table-wrap"><table><thead><tr><th>Tag</th><th>Arbeitszeit</th><th class="num">Stunden</th></tr></thead><tbody>${dayRows}</tbody></table></div>` : ""}
      ${p ? `<div class="table-wrap"><table><thead><tr>${WORKDAYS.map((k, i) => `<th>${DAYNAMES[i]}</th>`).join("")}</tr></thead><tbody><tr>
        ${WORKDAYS.map((k) => `<td class="small">${planDayCell(p.days[k], isLate(p, k, { user_id: state.me.id }), p.long_until)}</td>`).join("")}</tr></tbody></table></div>
        <p><a href="#/ausbildung">Zum Wochenplan</a></p>` : ""}
      <p class="muted small">Abgerechnet wird je Woche. Feiertage, Urlaub und Krankheit mindern das Soll der Woche.</p></div>`
    : `<div class="card"><p class="muted">Für Sie ist zurzeit keine Sollzeit eingetragen.${state.me.role === "partner" ? "" : " Bitte wenden Sie sich an die Verwaltung."}</p></div>`}
    ${planned ? `<div class="card"><h2>Künftige Änderungen</h2>
      ${r.plan_from ? `<p>Ab <b>${esc(fmtDate(r.plan_from))}</b> gilt Ihr Ausbildungsplan.</p>` : ""}${r.future.length ? list(r.future) : ""}</div>` : ""}
    ${r.past.length ? `<div class="card"><h2>Frühere Sollzeiten</h2>${list(r.past)}</div>` : ""}
    <p class="muted small">Stimmt etwas nicht? Ändern kann die Sollzeit nur die Verwaltung.</p>`;
}

/* ------------------------------------------------------------- Protokoll */
const ACTIONS = {
  nachgetragen: "nachgetragen", zusammengefuehrt: "zusammengeführt", geaendert: "geändert", geloescht: "gelöscht", angelegt: "angelegt",
  gespeichert: "gespeichert", passwort_geaendert: "Passwort geändert",
  passwort_zurueckgesetzt: "Passwort zurückgesetzt", beantragt: "beantragt", eingetragen: "eingetragen",
  genehmigt: "genehmigt", abgelehnt: "abgelehnt", storniert: "storniert", zurueckgezogen: "zurückgezogen",
  exportiert: "exportiert", importiert: "importiert",
  wiederhergestellt: "wiederhergestellt", startsaldo_gesetzt: "übernommen (Stichtag/Startsaldo)",
  uebernahme_gesetzt: "übernommen (Urlaub-Start)",
  getauscht: "getauscht", testdaten_geloescht: "Testdaten gelöscht", vertretung_festgelegt: "Vertretung festgelegt",
};
const ENTITIES = {
  zeiteintrag: "Arbeitszeit", benutzer: "Person", sollzeit: "Sollzeit", ueberstundenbuchung: "Überstundenbuchung",
  sondertag: "Sondertag", einstellungen: "Einstellungen", abwesenheit: "Abwesenheit", urlaubskonto: "Urlaubskonto",
  gruppe: "Gruppe", urlaubsvertretung: "Urlaubsvertretung", pruefregel: "Prüfregel", pause: "Pause (ohne Uhrzeit)", korrekturantrag: "Korrekturantrag",
  ausbildungsplan: "Ausbildungsplan", schulferien: "Schulferien", schultag: "Schultag für alle", langer_tag: "Langer Tag",
  datensicherung: "Datensicherung", ueberstundenkonto: "Überstundenkonto", datenbestand: "Datenbestand",
};
const FIELD_LABELS = {
  beginn: "Beginn", ende: "Ende", notiz: "Notiz", display_name: "Name", username: "Benutzername",
  email: "E-Mail", email_ereignisse: "E-Mail bei", email_sammelzeit: "Uhrzeit Sammelmail", email_mit_namen: "Namen in der E-Mail", personnel_number: "Personalnummer", role: "Rolle", is_admin: "Verwaltung",
  active: "aktiv", deleted_at: "gelöscht am", gruppen: "Gruppen", ab: "rechnet ab", startsaldo_minuten: "Startsaldo (Min.)",
  offene_antraege_zurueckgenommen: "offene Anträge zurückgenommen", ueberstundenkonto_ab: "Überstundenkonto ab",
  sicherung: "Sicherung vorher", benachrichtigungen: "Benachrichtigungen", korrekturantraege: "Korrekturanträge",
  abwesenheiten: "Abwesenheiten", pausen_ohne_uhrzeit: "Pausen (ohne Uhrzeit)", zeiteintraege: "Zeiteinträge",
  resturlaub_hinweise: "Resturlaub-Hinweise", exporte: "Exporte", monatsabschluesse: "Monatsabschlüsse",
  ueberstunden_buchungen: "Überstunden-Buchungen", urlaubskorrekturen: "Urlaubskorrekturen",
  protokolleintraege: "Protokolleinträge", entfernte_personen: "endgültig entfernte Personen", entry_date: "Eintritt", exit_date: "Austritt", tracking_start: "Überstundenkonto ab", tracking_auto: "Konto ab erster Zeiteintragung",
  must_change_password: "Erstanmeldung offen", valid_from: "gültig ab", mon: "Mo", tue: "Di", wed: "Mi",
  thu: "Do", fri: "Fr", sat: "Sa", sun: "So", vacation_days_per_year: "Urlaubstage/Jahr", note: "Notiz",
  jahr: "Jahr", urlaubstage_jahr: "Urlaubstage/Jahr", uebertrag_vorjahr: "Übertrag Vorjahr",
  vor_start_genommen: "vor Programmstart genommen", angleich_anspruch: "Angleich Jahresanspruch",
  abgleich_bisheriger_stand: "Abgleich bisheriger Stand", offen_bei_start: "offen bei Start",
  pause_min: "Pause (Min.)", date: "Datum", minutes: "Stunden", kind: "Art", reason: "Begründung", name: "Bezeichnung",
  target_factor: "Sollzeit-Anteil", kanzlei_name: "Kanzleiname",
  pausen_automatisch_abziehen: "Pause automatisch abziehen", rechner_minuten_start: "Zuschlag Hochfahren (Min.)",
  rechner_minuten_ende: "Zuschlag Herunterfahren (Min.)", hinweis: "Hinweis",
  art: "Art", von: "von", bis: "bis", halb_beginn: "erster Tag halb", halb_ende: "letzter Tag halb", status: "Status",
  kommentar: "Bemerkung", year: "Jahr", days: "Tage", mitglieder: "Mitglieder", max_absent: "höchstens abwesend",
  min_present: "mindestens anwesend", weekly_minutes: "Std./Woche", rule_type: "Regel", group_id: "Gruppe", text: "Text",
  urlaub_verfall_stichtag: "Verfall Resturlaub (MM-TT)", datum: "Datum", korrektur_werktage: "Korrektur rückwirkend (Werktage)",
  gruppe: "Gruppe", normaler_tag: "normaler Tag", langer_tag: "langer Tag", ferientag: "Schultage in den Ferien", lange_tage: "bleibt lange",
  tag_mon: "Mo", tag_tue: "Di", tag_wed: "Mi", tag_thu: "Do", tag_fri: "Fr", bleibt: "bleibt lange", tausch: "Tausch",
  tauschanfragen: "Tauschanfragen", umbesetzte_lange_tage: "umbesetzte lange Tage", gemeldete_luecken: "gemeldete Lücken",
  angrenzend: "angrenzender Abschnitt", vertretung_noetig: "Vertretung nötig", vertretungsberechtigt: "vertretungsberechtigt", fixed_times: "feste Zeiten", workdays: "feste Arbeitstage",
};
const MINUTE_FIELDS = new Set(["mon", "tue", "wed", "thu", "fri", "sat", "sun", "minutes", "weekly_minutes"]);
const HIDDEN_FIELDS = new Set(["id", "created_at", "created_by", "user_id", "password_hash"]);
function isoDateLike(v) { return typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v); }
function fmtVal(v, k) {
  if (MINUTE_FIELDS.has(k) && typeof v === "number") return fmtMin(v);
  if (k === "role") return v === "partner" ? "Partner" : "Mitarbeitende";
  if (k === "workdays") {
    const wd = typeof v === "string" ? (() => { try { return JSON.parse(v); } catch { return null; } })() : v;
    return wd && wd.length ? workdaysText(wd) : "–";
  }
  if (k === "fixed_times") {
    const ft = typeof v === "string" ? (() => { try { return JSON.parse(v); } catch { return null; } })() : v;
    return ft ? fixedText(ft) : "–";
  }
  if (v === null || v === undefined || v === "") return "–";
  if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(v)) return fmtDateTime(v);
  if (typeof v === "boolean") return v ? "ja" : "nein";
  if (isoDateLike(v)) return fmtDate(v);
  return String(v);
}
// Immer anzeigen, auch wenn unverändert (z. B. welcher Tag betroffen ist)
const CONTEXT_FIELDS = new Set(["datum", "gruppe"]);
function diffHtml(o, n) {
  if (!o && !n) return "";
  const keys = [...new Set([...Object.keys(o || {}), ...Object.keys(n || {})])];
  return keys.filter((k) => !HIDDEN_FIELDS.has(k))
    .filter((k) => !o || !n || CONTEXT_FIELDS.has(k) || JSON.stringify(o[k]) !== JSON.stringify(n[k])).map((k) => {
    const lab = FIELD_LABELS[k] || k;
    if (o && n && JSON.stringify(o[k]) === JSON.stringify(n[k])) return `${esc(lab)}: ${esc(fmtVal(n[k], k))}`;
    if (o && n) return `${esc(lab)}: <del>${esc(fmtVal(o[k], k))}</del> → <ins>${esc(fmtVal(n[k], k))}</ins>`;
    if (n) return `${esc(lab)}: <ins>${esc(fmtVal(n[k], k))}</ins>`;
    return `${esc(lab)}: <del>${esc(fmtVal(o[k], k))}</del>`;
  }).join("<br>");
}

async function viewAudit() {
  const q = query();
  if (state.me.role !== "partner") {
    app.innerHTML = `<div class="error">Das Änderungsprotokoll ist nur für Partner einsehbar.</div>`;
    return;
  }
  const isBoss = true;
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
      ? "Alle nachträglichen Änderungen an Arbeitszeiten, Abwesenheiten und Einstellungen – mit altem und neuem Wert, Zeitpunkt und Begründung. Einträge können nicht gelöscht werden."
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
/* Personen in Blöcke [Titel, Personen, Gruppenname] gliedern; leere Blöcke entfallen */
function groupBlocks(users, namesOf) {
  const staff = users.filter((u) => u.role !== "partner");
  const names = [...new Set(staff.flatMap(namesOf))].sort((a, b) => a.localeCompare(b, "de"));
  return [["Partner", users.filter((u) => u.role === "partner"), null],
    ...names.map((n) => [n, staff.filter((u) => namesOf(u).includes(n)), n]),
    ["Ohne Gruppe", staff.filter((u) => !namesOf(u).length), null]].filter(([, list]) => list.length);
}

/* Eine Seite für alles: Mitarbeitende nach Gruppe mit Anwesenheit, Monatsstunden und Überstunden.
   Partner stehen hier nicht; ihre Zeiten sind über die Personenauswahl in „Meine Zeiten“ erreichbar. */
const OVERVIEW_FILTERS = [
  ["", "Alle", () => true],
  ["plus", "Überstunden diesen Monat", (u) => u.has_schedule && u.month_diff > 0],
  ["minus", "Unterstunden diesen Monat", (u) => u.has_schedule && u.month_diff < 0],
];
async function viewPartner(parts = []) {
  if (parts[0]) { location.replace("#/partner"); return; }   // alter Link „Überstunden je Abteilung“
  const [list, corr] = await Promise.all([api("GET", "/api/partner/overview"),
    state.me.role === "partner" ? api("GET", "/api/korrekturantraege?status=beantragt") : Promise.resolve([])]);
  const openCorr = corr.filter((r) => r.can_decide).length;
  state.users = list.map((u) => ({ id: u.id, name: u.display_name }));
  const month = todayIso().slice(0, 7);
  const staff = list.filter((u) => u.role !== "partner");
  const [filter, , matches] = OVERVIEW_FILTERS.find(([k]) => k === (query().filter || "")) || OVERVIEW_FILTERS[0];
  const shown = staff.filter(matches);
  const signed = (min) => `<td class="num ${signClass(min)}">${fmtSigned(min)}</td>`;
  // Ohne Sollzeit wäre die ganze Arbeitszeit „Überstunden“: nicht anzeigen und nicht mitrechnen
  const sums = (members) => {
    const sum = (key, of) => of.reduce((n, u) => n + u[key], 0), rated = members.filter((u) => u.has_schedule);
    return `<td class="num">${fmtMin(sum("month_worked", members))}</td>${signed(sum("month_diff", rated))}${signed(sum("balance", rated))}`;
  };
  const row = (u, group) => {
    const others = u.groups.filter((n) => n !== group);
    return `<tr class="clickable" data-user="${u.id}">
      <td><b>${esc(u.display_name)}</b>
        ${!u.has_schedule ? `<span class="badge warn" title="Ohne Sollzeit-Modell werden keine Überstunden gerechnet">keine Sollzeit</span>` : ""}
        ${u.open_hints ? `<span class="badge warn" title="Hinweise in diesem Monat, z. B. fehlendes Ende">${u.open_hints} Hinweis${u.open_hints > 1 ? "e" : ""}</span>` : ""}
        ${others.length ? `<div class="muted small">${group ? "auch " : ""}${esc(others.join(", "))}</div>` : ""}</td>
      <td>${u.running ? `<span class="dot on"></span>seit ${esc(timeOf(u.running_since))}` : `<span class="dot"></span><span class="muted">nicht da</span>`}</td>
      <td class="num">${fmtMin(u.month_worked)}</td>
      ${u.has_schedule ? signed(u.month_diff) + signed(u.balance) : `<td class="num muted">–</td><td class="num muted">–</td>`}</tr>`;
  };
  app.innerHTML = `
    <h1>Übersicht</h1>
    ${openCorr ? `<div class="hint"><a href="#/korrekturen">${openCorr === 1 ? "1 offener Korrekturantrag" : `${openCorr} offene Korrekturanträge`} – ansehen und entscheiden →</a></div>` : ""}
    <div class="row" role="group" aria-label="Personen filtern" style="margin-bottom:.8rem">
      ${OVERVIEW_FILTERS.map(([k, label, test]) => `<a class="btn ${k === filter ? "primary" : ""}" ${k === filter ? `aria-current="true"` : ""}
        href="#/partner${k ? `?filter=${k}` : ""}">${label} (${staff.filter(test).length})</a>`).join("")}
    </div>
    <div class="card table-wrap">
      ${shown.length ? `<table>
        <thead><tr><th>Name</th><th>Anwesend</th><th class="num">Stunden<br>${monthLabel(month)}</th>
          <th class="num">Über-/Unterstunden<br>${monthLabel(month)}</th><th class="num">Überstundenkonto<br>aktuell</th></tr></thead>
        <tbody>${groupBlocks(shown, (u) => u.groups).map(([title, members, group]) => `
          <tr class="grouphead"><th colspan="2" scope="rowgroup">${esc(title)} <span class="muted small">(${members.length})</span></th>${sums(members)}</tr>
          ${members.map((u) => row(u, group)).join("")}`).join("")}
          <tr class="weekrow total"><td colspan="2">Gesamt (${shown.length})</td>${sums(shown)}</tr></tbody>
      </table>` : `<p class="muted">Keine Personen für diese Auswahl.</p>`}
      <p class="muted small">Stunden: gearbeitete Zeit bis jetzt. Über-/Unterstunden und Überstundenkonto: Stand gestern Abend, der
        heutige Tag zählt ab morgen mit. Summen gelten für die angezeigten Personen; wer in mehreren Gruppen ist, steht in jeder
        davon und zählt unter „Gesamt“ nur einmal. Klick auf eine Person öffnet die Monatsansicht.</p>
    </div>
    ${state.me.role === "partner" ? `<p><a href="#/protokoll">→ Änderungsprotokoll aller Personen</a></p>` : ""}`;
  $$("[data-user]").forEach((tr) => tr.onclick = () => {
    location.hash = `#/zeiten?monat=${month}&user=${tr.dataset.user}`;
  });
}

/* ------------------------------------------- Anwesenheit je Gruppe (Partner) */
const PRES = {
  da: ["da", "ok"], fehlt: ["nicht eingestempelt", "warn"], urlaub: ["Urlaub", ""],
  krank: ["krank", "bad"], abwesend: ["abwesend", ""], frei: ["heute frei", ""],
  vertritt: ["vertritt anderswo", ""],
};
const AMPEL = { gruen: ["Besetzung erreicht", "ok"], gelb: ["noch zu wenige eingestempelt", "warn"],
  rot: ["Mindestbesetzung unterschritten", "bad"] };
function presCounts(c) {
  return ["da", "fehlt", "urlaub", "krank", "abwesend", "vertritt", "frei"].filter((k) => c[k])
    .map((k) => `<span class="badge ${PRES[k][1]}">${c[k]} ${PRES[k][0]}</span>`).join(" ");
}
function presDetail(m) {
  if (m.status === "da") return `seit ${esc(timeOf(m.since))}${m.detail ? ` (${esc(m.detail)})` : ""}`;
  if (m.status === "fehlt") return `nicht eingestempelt${m.detail ? ` (${esc(m.detail)})` : ""}`;
  if (m.status === "frei") return `heute frei (${esc(m.detail)})`;
  if (m.status === "vertritt") return esc(m.detail);
  return esc(m.detail || PRES[m.status][0]);
}
const onPresence = () => (location.hash.slice(1).split("?")[0] || "") === "/anwesenheit";
async function viewPresence() {
  if (!isPartner()) { app.innerHTML = `<div class="error">Nur für Partner.</div>`; return; }
  const data = await api("GET", "/api/partner/anwesenheit");
  if (!onPresence()) return;
  const open = state.presOpen || (state.presOpen = new Set());
  app.innerHTML = `
    <h1>Anwesenheit</h1>
    <p class="muted small">Stand ${esc(data.updated)} Uhr · aktualisiert sich alle 30 Sekunden ·
      insgesamt ${data.all.da} ${data.all.da === 1 ? "Person" : "Personen"} da</p>
    ${data.groups.some((g) => g.id !== null) ? "" : `<div class="hint">Noch keine Gruppen angelegt (Urlaub › Gruppen).</div>`}
    <div class="grid">${data.groups.map((g) => {
      const key = String(g.id ?? "rest");
      const a = g.ampel ? AMPEL[g.ampel] : null;
      return `<div class="card pres-card ${a ? "pres-" + g.ampel : ""}">
        <div class="row"><b>${esc(g.name)}</b><span class="spacer"></span>
          ${a ? `<span class="ampel ${g.ampel}" title="${esc(a[0])}" role="img" aria-label="${esc(a[0])}"></span>` : ""}</div>
        <div class="pres-big"><b>${g.counts.da}</b> <span class="muted">von ${g.total} da</span></div>
        <div class="small">${g.min_present !== null ? `${a ? `<span class="badge ${a[1]}">${esc(a[0])}</span> ` : ""}mindestens ${g.min_present} nötig`
          : `<span class="muted">${g.id === null ? "Personen ohne Gruppe" : "keine Mindestbesetzung festgelegt"}</span>`}</div>
        <div class="small" style="margin-top:.4rem">${presCounts(g.counts)}</div>
        <details data-key="${esc(key)}" ${open.has(key) ? "open" : ""}><summary class="small">Personen</summary>
          <ul class="pres-list">${g.members.map((m) => `<li><span class="dot ${m.status === "da" ? "on" : ""}"></span>${esc(m.display_name)}${m.support ? ` <span class="badge" title="bestätigte Vertretung aus einer übergreifenden Gruppe, zählt heute hier mit">vertritt ${esc(m.for)}</span>` : ""}
            <span class="muted small">– ${presDetail(m)}</span></li>`).join("") || `<li class="muted">keine Mitglieder</li>`}</ul></details>
      </div>`;
    }).join("")}</div>
    <p class="muted small">„Da“ heißt: gerade eingestempelt. Die Ampel vergleicht das mit der Mindestbesetzung der Gruppe
      (einstellbar unter Urlaub › Gruppen): grün = erreicht, gelb = noch zu wenige eingestempelt, aber noch erreichbar,
      rot = wegen Urlaub, Krankheit oder anderer Abwesenheit nicht erreichbar. Personen aus übergreifenden Gruppen
      (z. B. Auszubildende) zählen bei einer anderen Gruppe nur an Tagen mit, an denen sie dort als bestätigte Vertretung
      eingesetzt sind. Nur für Partner sichtbar.</p>`;
  $$("details[data-key]").forEach((d) => d.ontoggle = () => {
    if (d.open) open.add(d.dataset.key); else open.delete(d.dataset.key);
  });
  startTimer(() => { if (!document.hidden && !$("#dialog")?.open && onPresence()) viewPresence().catch(() => {}); }, 30000);
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.me && !state.me.must_change_password && onPresence()) viewPresence().catch(() => {});
});

/* ------------------------------------------------------ Korrekturanträge */
const CORR_STATUS = { beantragt: ["offen", "warn"], genehmigt: ["genehmigt", "ok"], abgelehnt: ["abgelehnt", "bad"],
  zurueckgezogen: ["zurückgezogen", ""] };
function corrWhat(r) {
  const d = esc(fmtDate(r.date));
  const old = r.old || {};
  const span = (a, b) => esc(`${timeOf(a)}–${timeOf(b)}`);
  if (r.kind === "nachtragen") return `${d}: ${span(r.start, r.end)} nachtragen${r.minutes ? `, Pause ${r.minutes} Min.` : ""}`;
  if (r.kind === "aendern") return `${d}: <del>${span(old.beginn, old.ende)}</del> → <ins>${span(r.start, r.end)}</ins>`;
  if (r.kind === "loeschen") return `${d}: Abschnitt ${span(old.beginn, old.ende)} löschen`;
  return `${d}: Pause ohne Uhrzeit <del>${old.pause_min || 0} Min.</del> → <ins>${r.minutes} Min.</ins>`;
}
async function viewCorrections() {
  const list = await api("GET", "/api/korrekturantraege");
  const partner = state.me.role === "partner";
  const card = (r) => {
    const [label, cls] = CORR_STATUS[r.status];
    const ownOpen = partner && r.status === "beantragt" && r.user_id === state.me.id;
    return `<div class="card">
      <div class="row">${partner ? `<h2 style="margin:0">${esc(r.user_name)}</h2>` : ""}
        <b>${esc(r.kind_label)}</b><span class="badge ${cls}">${label}</span>
        <span class="spacer"></span><span class="muted small">beantragt ${esc(fmtDateTime(r.created_at))}</span></div>
      <p style="margin:.5rem 0">${corrWhat(r)}</p>
      <p class="muted">Begründung: „${esc(r.reason)}“</p>
      ${r.decided_by_name ? `<p class="small">${label} von ${esc(r.decided_by_name)} am ${esc(fmtDateTime(r.decided_at))}${r.decision_note ? `: „${esc(r.decision_note)}“` : ""}</p>` : ""}
      <div class="row" style="margin-top:.4rem">
        ${r.can_decide ? `<button class="go" data-approve="${r.id}">Genehmigen</button><button class="stop" data-reject="${r.id}">Ablehnen</button>` : ""}
        ${ownOpen ? `<span class="muted small">Eigener Antrag – entscheidet ein anderer Partner.</span>` : ""}
        ${r.can_withdraw ? `<button data-withdraw="${r.id}">Zurückziehen</button>` : ""}
        <span class="spacer"></span><a href="#/zeiten?monat=${r.date.slice(0, 7)}${r.user_id !== state.me.id ? `&user=${r.user_id}` : ""}">Monat ansehen</a>
      </div>
    </div>`;
  };
  const open = list.filter((r) => r.status === "beantragt");
  const done = list.filter((r) => r.status !== "beantragt");
  app.innerHTML = `
    <h1>Korrekturanträge</h1>
    <p class="muted">${partner
      ? "Anträge auf Korrektur von Zeiten, die außerhalb des direkten Korrekturzeitraums liegen. Erst mit der Genehmigung wird die Änderung übernommen und protokolliert."
      : `Zeiten vor dem ${state.me.korrektur_ab ? esc(fmtDate(state.me.korrektur_ab)) : "–"} können Sie nicht mehr direkt korrigieren.
         Öffnen Sie den Tag unter <a href="#/zeiten">Meine Zeiten</a> – Ihre Änderung wird dann als Antrag den Partnern vorgelegt.`}</p>
    <h2>Offen</h2>
    ${open.length ? open.map(card).join("") : `<div class="card"><p class="muted">Keine offenen Anträge.</p></div>`}
    ${done.length ? `<h2>Entschieden</h2>${done.map(card).join("")}` : ""}`;
  const decide = (id, approve) => {
    const r = list.find((x) => x.id === id);
    openDialog({
      title: approve ? "Korrektur genehmigen" : "Korrektur ablehnen",
      body: `<p>${esc(r.user_name)}: ${corrWhat(r)}</p><p class="muted">„${esc(r.reason)}“</p>
        ${approve ? `<p class="muted small">Die Änderung wird sofort übernommen und im Protokoll vermerkt.</p>` : ""}
        <label>Kommentar an ${esc(r.user_name)} ${approve ? "(optional)" : "(Pflicht bei Ablehnung)"}<textarea name="note" rows="3" maxlength="1000"></textarea></label>`,
      submitLabel: approve ? "Genehmigen" : "Ablehnen", danger: !approve,
      onSubmit: async (f) => {
        if (!approve && f.note.value.trim().length < 3) throw new Error("Bitte die Ablehnung kurz begründen.");
        await api("POST", `/api/korrekturantraege/${id}/entscheidung`, { approve, note: f.note.value.trim() || null });
        toast(approve ? "Genehmigt und übernommen – die Person wird benachrichtigt." : "Abgelehnt – die Person wird benachrichtigt.");
        viewCorrections();
      },
    });
  };
  $$("[data-approve]").forEach((b) => b.onclick = () => decide(+b.dataset.approve, true));
  $$("[data-reject]").forEach((b) => b.onclick = () => decide(+b.dataset.reject, false));
  $$("[data-withdraw]").forEach((b) => b.onclick = async () => {
    try { await api("POST", `/api/korrekturantraege/${b.dataset.withdraw}/zurueckziehen`); toast("Antrag zurückgezogen."); }
    catch (e) { toast(e.message, "error"); }
    viewCorrections();
  });
}

/* ------------------------------------------------------------- Mein Konto */
async function viewAccount() {
  app.innerHTML = `
    <div class="narrow-page">
    <h1>Mein Konto</h1>
    <div class="card">
      <p><b>${esc(state.me.display_name)}</b><br><span class="muted">Benutzername: ${esc(state.me.username)}
        · ${state.me.role === "partner" ? "Partner" : "Mitarbeitende"}${state.me.is_admin ? " · Verwaltung" : ""}</span></p>
      <h2>Passwort ändern</h2>
      ${passwordForm("pw")}
    </div>
    <div class="center"><button id="logout">Abmelden</button>
    <p class="muted small">Programmversion ${esc(state.version || "?")}</p></div>
    </div>`;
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
/** Gleichmäßige Verteilung Mo–Fr (so verteilt der Server, wenn keine Tage angegeben sind). */
function evenSplit(weekly) {
  const base = Math.floor(weekly / 5), rest = weekly % 5;
  return DAYKEYS.map((k, i) => (i < 5 ? base + (i < rest ? 1 : 0) : 0));
}
function hoursText(m) { return m ? fmtMin(m).replace(/:00$/, "") : ""; }
/** Eingabe der Sollzeit: Wochenstunden Pflicht, Verteilung auf Tage freiwillig. */
function hmMin(s) { return +s.slice(0, 2) * 60 + +s.slice(3, 5); }
function fixedMinutes(ft) { return hmMin(ft.bis) - hmMin(ft.von) - (ft.pause || 0); }
/** Feste Zeiten als Text, z. B. „Do 08:00–16:00 (30 Min. Pause)“. */
function fixedText(fixed) {
  if (!fixed) return "";
  return DAYKEYS.map((k, i) => fixed[k] ? `${DAYNAMES[i]} ${fixed[k].von}–${fixed[k].bis}${fixed[k].pause ? ` (${fixed[k].pause} Min. Pause)` : ""}` : "")
    .filter(Boolean).join(" · ");
}
/** Feste Arbeitstage als Text, z. B. „Mo · Di · Do“. */
function workdaysText(wd) { return DAYKEYS.map((k, i) => (wd || []).includes(k) ? DAYNAMES[i] : "").filter(Boolean).join(" · "); }
function weekInputs(values = {}) {
  const fixed = values.fixed_times || {};
  const wd = values.workdays || [];
  const days = DAYKEYS.map((k) => values[k] || 0);
  const weekly = days.reduce((a, v) => a + v, 0);
  const hasFixed = Object.keys(fixed).length > 0;
  // Bis 0.2.76 wurde der Rest der Wochenstunden von selbst auf die übrigen Tage verteilt
  // (rest_auto, vom Server erkannt). Das ist keine Eingabe und wird nicht übernommen.
  const auto = values.rest_auto || 0;
  const own = (k, i) => !auto && !wd.length && !fixed[k] && days[i] ? hoursText(days[i]) : "";
  const custom = hasFixed ? DAYKEYS.some((k, i) => own(k, i))
    : weekly > 0 && !wd.length && evenSplit(weekly).some((v, i) => v !== days[i]);
  return `${auto ? `<div class="hint">Bisher gelten ${fmtMin(weekly)} Std. pro Woche. Davon haben ${fmtMin(auto)} Std. keine feste Zeit und wurden
      automatisch auf ${esc(DAYKEYS.map((k, i) => !fixed[k] && days[i] ? DAYNAMES[i] : "").filter(Boolean).join(", "))} verteilt.
      Beim Speichern zählen nur noch die eingetragenen Tage: <b>${fmtMin(weekly - auto)} Std.</b>
      Arbeitet die Person auch an anderen Tagen, bitte deren Stunden unten unter „Auf Wochentage verteilen“ eintragen.</div>` : ""}
    <label>Wöchentliche Arbeitszeit (Stunden)<input name="weekly" inputmode="decimal" required
      value="${esc(hoursText(weekly))}" placeholder="z. B. 40 oder 38,5 oder 19:30"></label>
    <p class="muted small" data-weeknote aria-live="polite">Abgerechnet wird je Woche: gearbeitete Stunden gegen diese Wochenstunden – egal, an welchen Tagen.</p>
    <details class="days" ${wd.length ? "open" : ""}><summary>Feste Arbeitstage, Stunden frei verteilt (freiwillig)</summary>
      <p class="muted small">Für Personen, die nur an bestimmten Tagen kommen, ihre Wochenstunden aber frei auf diese Tage verteilen
        (z. B. Mo, Di und Do, zusammen 18 Std.). Abgerechnet wird weiter je Woche. Feiertage, Urlaub und Krankheit mindern das
        Wochensoll nur an diesen Tagen, jeweils um Wochenstunden geteilt durch die Zahl der Arbeitstage. An den anderen Tagen
        gilt die Person als nicht da. Leer lassen = keine festen Arbeitstage.
        Nicht zusammen mit Stunden je Tag oder festen Arbeitszeiten.</p>
      <div class="row workdays">${DAYKEYS.map((k, i) => `<label class="check"><input type="checkbox" name="wd_${k}" ${wd.includes(k) ? "checked" : ""}> ${DAYNAMES[i]}</label>`).join("")}</div>
    </details>
    <details class="days" ${custom ? "open" : ""}><summary>Auf Wochentage verteilen (freiwillig)</summary>
      <p class="muted small">Nur nötig, wenn jemand regelmäßig an bestimmten Tagen nicht arbeitet (z. B. nur Mo–Mi).
        Dann mindern Feiertage und Urlaub nur an diesen Tagen das Wochensoll. Die Wochenstunden oben ergeben sich dann
        aus der Summe der Tage. Leer lassen = gleichmäßig Mo–Fr.</p>
      <div class="form-grid days-grid">${DAYKEYS.map((k, i) => `<label>${DAYNAMES[i]}<input name="d_${k}" inputmode="decimal"
        value="${custom ? esc(own(k, i)) : ""}" placeholder="${fixed[k] ? "fest" : "–"}"></label>`).join("")}</div>
    </details>
    <details class="days" ${hasFixed ? "open" : ""}><summary>Feste Arbeitszeiten (freiwillig)</summary>
      <p class="muted small">Nur für Tage, an denen die Person immer zu bestimmten Zeiten arbeitet, z. B. donnerstags 8 bis 16 Uhr
        mit 30 Minuten Pause. Die Wochenstunden oben werden daraus berechnet; Tage ohne Eintrag zählen nicht mit. Arbeitet die Person
        an weiteren Tagen ohne feste Uhrzeit, deren Stunden bitte oben unter „Auf Wochentage verteilen“ eintragen. Die Vertretungsprüfung beim Urlaub achtet dann darauf,
        wer zu diesen Uhrzeiten da ist. Leer lassen = keine festen Zeiten.</p>
      <table class="fixed-times"><thead><tr><th></th><th>von</th><th>bis</th><th>Pause (Min.)</th></tr></thead><tbody>
      ${DAYKEYS.map((k, i) => `<tr><th scope="row">${DAYNAMES[i]}</th>
        <td><input type="time" name="fv_${k}" value="${esc(fixed[k]?.von || "")}" aria-label="${DAYNAMES[i]} von"></td>
        <td><input type="time" name="fb_${k}" value="${esc(fixed[k]?.bis || "")}" aria-label="${DAYNAMES[i]} bis"></td>
        <td><input type="number" name="fp_${k}" min="0" max="240" step="5" inputmode="numeric" value="${fixed[k] ? fixed[k].pause || 0 : ""}" placeholder="0" aria-label="${DAYNAMES[i]} Pause"></td></tr>`).join("")}
      </tbody></table>
    </details>`;
}
/** Stunden je Tag aus dem Formular: feste Zeiten (von/bis/Pause) und „Auf Wochentage verteilen“.
    Nachsichtig bei halb ausgefüllten Feldern; die genaue Meldung kommt beim Speichern. */
function dayMinutes(f) {
  const out = {};
  let hasFixed = false;
  DAYKEYS.forEach((k) => {
    const von = f["fv_" + k].value, bis = f["fb_" + k].value;
    if (von || bis) {
      hasFixed = true;
      const m = von && bis ? fixedMinutes({ von, bis, pause: parseInt(f["fp_" + k].value || "0", 10) || 0 }) : 0;
      if (m > 0) out[k] = m;
      return;
    }
    const v = f["d_" + k].value.trim();
    if (!v) return;
    try { const m = parseHours(v); if (m > 0) out[k] = m; } catch { /* Meldung beim Speichern */ }
  });
  const filled = hasFixed || DAYKEYS.some((k) => f["d_" + k].value.trim());
  return { days: out, hasFixed, filled, sum: Object.values(out).reduce((a, v) => a + v, 0) };
}
/** Nur eine Quelle für die Wochenstunden (Wunsch Alexander 30.12.2026): Sobald feste Zeiten oder
    Stunden je Tag eingetragen sind, ist das Feld oben deren Summe und gesperrt; sonst wird es
    von Hand ausgefüllt. */
function wireWeek(dlg) {
  const f = $("form", dlg), note = $("[data-weeknote]", dlg);
  const manualNote = note.innerHTML;
  let manual = f.weekly.readOnly ? "" : f.weekly.value;
  const update = (e) => {
    if (e && e.target === f.weekly) { manual = f.weekly.value; return; }
    const d = dayMinutes(f);
    f.weekly.readOnly = d.filled;
    f.weekly.value = d.filled ? fmtMin(d.sum) : manual;
    DAYKEYS.forEach((k) => {
      const fixed = !!(f["fv_" + k].value || f["fb_" + k].value);
      f["d_" + k].disabled = fixed;
      f["d_" + k].placeholder = fixed ? "fest" : "–";
      if (fixed) f["d_" + k].value = "";
      f["wd_" + k].disabled = d.filled;
      if (d.filled) f["wd_" + k].checked = false;
    });
    note.innerHTML = !d.filled ? manualNote
      : `Wird aus den eingetragenen Tagen berechnet: ${DAYKEYS.map((k, i) => d.days[k] ? `${DAYNAMES[i]} ${fmtMin(d.days[k])}` : "").filter(Boolean).join(" + ") || "noch keine vollständige Angabe"}.
        Zum Ändern bitte ${d.hasFixed ? "die festen Arbeitszeiten" : "die Stunden je Tag"} anpassen. Abgerechnet wird je Woche.`;
  };
  f.addEventListener("input", update);
  update();
}
function readFixed(f) {
  const fixed = {};
  DAYKEYS.forEach((k, i) => {
    const von = f["fv_" + k].value, bis = f["fb_" + k].value;
    if (!von && !bis) return;
    if (!von || !bis) throw new Error(`${DAYNAMES[i]}: Bitte bei festen Zeiten „von“ und „bis“ angeben.`);
    if (bis <= von) throw new Error(`${DAYNAMES[i]}: „bis“ muss nach „von“ liegen.`);
    const pause = parseInt(f["fp_" + k].value || "0", 10);
    if (Number.isNaN(pause) || pause < 0 || pause > 240) throw new Error(`${DAYNAMES[i]}: Bitte die Pause in Minuten angeben (0 bis 240).`);
    fixed[k] = { von, bis, pause };
    if (fixedMinutes(fixed[k]) <= 0) throw new Error(`${DAYNAMES[i]}: Die Pause ist länger als die feste Arbeitszeit.`);
  });
  return Object.keys(fixed).length ? fixed : null;
}
function readWeek(f) {
  const fixed = readFixed(f);
  if (fixed || DAYKEYS.some((k) => f["d_" + k].value.trim())) {
    const out = { fixed_times: fixed };      // Wochenstunden = Summe der Tage
    for (const k of DAYKEYS) {
      const v = fixed && fixed[k] ? fixedMinutes(fixed[k]) : parseHours(f["d_" + k].value);
      if (v < 0) throw new Error("Bitte die Stunden je Tag prüfen.");
      out[k] = v;
    }
    return { ...out, weekly_minutes: DAYKEYS.reduce((a, k) => a + out[k], 0) };
  }
  if (!f.weekly.value.trim()) throw new Error("Bitte die wöchentliche Arbeitszeit angeben.");
  const weekly = parseHours(f.weekly.value);
  if (weekly < 0) throw new Error("Die Wochenarbeitszeit kann nicht negativ sein.");
  const workdays = DAYKEYS.filter((k) => f["wd_" + k].checked);
  return { weekly_minutes: weekly, fixed_times: null, ...(workdays.length ? { workdays } : {}) };
}
function adminTabs(active) {
  const t = [["#/verwaltung", "Personen", "personen"], ["#/verwaltung/startsalden", "Überstunden-Start", "startsalden"],
    ["#/urlaub/start", "Urlaub-Start", "urlaubstart"],
    ["#/verwaltung/einstellungen", "Einstellungen", "einstellungen"],
    ["#/urlaub/krankmeldungen", "Krankmeldung per E-Mail", "krankmail"],
    ["#/verwaltung/partnermail", "E-Mail an Partner", "partnermail"],
    ["#/verwaltung/sicherung", "Datensicherung", "sicherung"]];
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
  if (parts[0] === "einstellungen") return viewAdminSettings();
  if (parts[0] === "partnermail") return viewAdminPartnerMail();
  if (parts[0] === "sicherung") return viewAdminBackups();
  if (parts[0] === "startsalden") return viewAdminStartsalden();
  if (parts[0] === "sondertage") { location.hash = "#/urlaub/sondertage"; return; }  // alter Link
  const all = await api("GET", "/api/admin/users");
  const users = all.filter((u) => !u.deleted_at), deleted = all.filter((u) => u.deleted_at);
  // Blöcke: Partner zuerst, dann je Gruppe (Team) alphabetisch, dann Personen ohne Gruppe.
  // Wer in mehreren Gruppen ist, steht in jeder davon.
  const blocks = groupBlocks(users, (u) => u.groups.map((g) => g.name));
  const row = (u, group) => {
    const others = u.groups.map((g) => g.name).filter((n) => n !== group);
    return `<tr class="clickable ${u.active ? "" : "off"}" data-id="${u.id}">
        <td><b>${esc(u.display_name)}</b>${u.active ? "" : ` <span class="badge">inaktiv</span>`}
          ${others.length ? `<div class="muted small">${group ? "auch " : ""}${esc(others.join(", "))}</div>` : ""}</td>
        <td>${esc(u.username)}</td>
        <td>${u.role === "partner" ? "Partner" : "Mitarbeitende"}${u.is_admin ? ` <span class="badge">Verwaltung</span>` : ""}</td>
        <td class="num">${u.weekly_minutes !== null ? fmtMin(u.weekly_minutes) : `<span class="badge warn">fehlt</span>`}${u.weekly_check ? ` <span class="badge warn" title="Feste Zeiten und Wochenstunden stimmen nicht überein">prüfen</span>` : ""}</td>
        <td>${esc(accountStartText(u))}</td>
        <td>${u.must_change_password ? `<span class="badge">Erstanmeldung offen</span>` : ""}</td></tr>`;
  };
  const head = `<thead><tr><th>Name</th><th>Benutzername</th><th>Rolle</th><th class="num">Std./Woche</th><th>Überstunden ab</th><th></th></tr></thead>`;
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("personen")}
    <div class="row" style="margin-bottom:.8rem"><span class="spacer"></span><button class="primary" id="new">+ Person anlegen</button></div>
    ${blocks.map(([title, list, group]) => `<div class="card">
      <h2>${esc(title)} <span class="muted small">(${list.filter((u) => u.active).length})</span></h2>
      <div class="table-wrap"><table>${head}<tbody>${list.map((u) => row(u, group)).join("")}</tbody></table></div></div>`).join("")}
    ${deleted.length ? `<details class="card"><summary><b>Gelöschte Personen</b> <span class="muted small">(${deleted.length})</span></summary>
      <p class="muted small">Gelöschte Personen erscheinen nirgends mehr und können sich nicht anmelden. Ihre Zeiten und
        Abwesenheiten bleiben wegen der Aufbewahrungspflichten gespeichert.</p>
      <div class="table-wrap"><table><thead><tr><th>Name</th><th>Benutzername</th><th>gelöscht am</th><th></th></tr></thead>
      <tbody>${deleted.map((u) => `<tr class="off"><td><b>${esc(u.display_name)}</b></td><td>${esc(u.username)}</td>
        <td>${esc(fmtDate(u.deleted_at.slice(0, 10)))}</td>
        <td><button class="link" data-restore="${u.id}">wiederherstellen</button></td></tr>`).join("")}</tbody></table></div></details>` : ""}`;
  $$("[data-id]").forEach((tr) => tr.onclick = () => { location.hash = `#/verwaltung/person/${tr.dataset.id}`; });
  $$("[data-restore]").forEach((b) => b.onclick = () => openDialog({
    title: "Person wiederherstellen?",
    body: `<p>Die Person erscheint wieder in der Verwaltung, bleibt aber <b>inaktiv</b>. Zum Anmelden bitte in den Stammdaten
      „aktiv“ ankreuzen und die Gruppe(n) neu zuordnen.</p>`,
    submitLabel: "Wiederherstellen",
    onSubmit: async () => { await api("POST", `/api/admin/users/${b.dataset.restore}/restore`); state.users = null; viewAdmin([]); },
  }));
  $("#new").onclick = async () => {
    const groups = await api("GET", "/api/org-groups");
    const dlg = openDialog({
    title: "Person anlegen",
    body: `
      <div class="form-grid">
        <label>Name<input name="display_name" required placeholder="Vorname Nachname"></label>
        <label>Benutzername<input name="username" required pattern="[A-Za-z0-9ÄÖÜäöüß._\-]+" title="Buchstaben (auch ä, ö, ü, ß), Ziffern, Punkt, Unterstrich oder Bindestrich" placeholder="z. B. m.müller"></label>
        <label>Rolle<select name="role"><option value="employee">Mitarbeitende</option><option value="partner">Partner</option></select></label>
        <label>Personalnummer (optional)<input name="personnel_number"></label>
        <label>Eintritt (optional)<input type="date" name="entry_date"></label>
        <label>Überstundenkonto ab<input type="date" name="tracking_start" value="${todayIso()}" required></label>
      </div>
      <label class="check"><input type="checkbox" name="tracking_auto" checked> Überstundenkonto automatisch ab der ersten Zeiteintragung</label>
      <label class="check"><input type="checkbox" name="is_admin"> darf Personen und Einstellungen verwalten</label>
      ${groups.length ? `<div class="label-like">Gruppe / Team <span id="grpreq">(Pflicht, mehrere möglich)</span></div>
        <div class="checklist">${groups.map((g) => `<label class="check"><input type="checkbox" name="grp" value="${g.id}"> ${esc(g.name)}</label>`).join("")}</div>`
        : `<p class="muted small">Noch keine Gruppen angelegt (Urlaub › Gruppen & Regeln).</p>`}
      <h2>Sollzeit</h2>
      ${weekInputs({ mon: 480, tue: 480, wed: 480, thu: 480, fri: 480 })}
      <label>Urlaubstage pro Jahr<input name="vacation" inputmode="decimal" value="30"></label>`,
    submitLabel: "Anlegen",
    onSubmit: async (f) => {
      const week = readWeek(f);
      const groupIds = $$("input[name=grp]:checked", f).map((x) => +x.value);
      if (groups.length && f.role.value !== "partner" && !groupIds.length) throw new Error("Bitte mindestens eine Gruppe (Team) auswählen.");
      const body = {
        group_ids: groupIds,
        username: f.username.value.trim().normalize("NFC"), display_name: f.display_name.value.trim(), role: f.role.value,
        is_admin: f.is_admin.checked, personnel_number: f.personnel_number.value.trim() || null,
        entry_date: f.entry_date.value || null, tracking_start: f.tracking_start.value, tracking_auto: f.tracking_auto.checked,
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
    const f = $("form", dlg);
    bindAutoStart(f.tracking_auto, f.tracking_start);
    wireWeek(dlg);
    const req = $("#grpreq", dlg);
    if (req) f.role.onchange = () => { req.textContent = f.role.value === "partner" ? "(optional, mehrere möglich)" : "(Pflicht, mehrere möglich)"; };
  };
}

// Beginn des Überstundenkontos: fester Stichtag oder automatisch mit der ersten Zeiteintragung
function accountStartText(u) {
  if (!u.tracking_auto) return fmtDate(u.tracking_start);
  return u.first_entry ? `${fmtDate(u.first_entry)} (automatisch)` : "automatisch, noch keine Zeiten";
}
// Kästchen „automatisch“ schaltet das Datumsfeld daneben ab
function bindAutoStart(box, dateInput) {
  const sync = () => { dateInput.disabled = box.checked; };
  box.addEventListener("change", sync);
  sync();
}

async function viewAdminPerson(id) {
  const [users, schedules, bookings, personSubs] = await Promise.all([
    api("GET", "/api/admin/users"), api("GET", `/api/admin/users/${id}/schedules`),
    api("GET", `/api/admin/users/${id}/bookings`), api("GET", "/api/person-substitutions")]);
  const u = users.find((x) => x.id === id);
  if (!u) throw new Error("Person nicht gefunden.");
  if (u.deleted_at) { app.innerHTML = `<p><a href="#/verwaltung">← Personen</a></p><div class="info">${esc(u.display_name)} ist gelöscht.
    Wiederherstellen unter Verwaltung › Personen › Gelöschte Personen.</div>`; return; }
  const KINDS = { startsaldo: "Startsaldo", auszahlung: "Auszahlung", verfall: "Verfall", korrektur: "Korrektur" };
  const psub = personSubs.find((s) => s.user_id === id) || null;
  app.innerHTML = `
    <p><a href="#/verwaltung">← Personen</a></p>
    <h1>${esc(u.display_name)}</h1>
    <div class="card">
      <h2>Stammdaten</h2>
      <form id="stamm">
        <div class="form-grid">
          <label>Name<input name="display_name" value="${esc(u.display_name)}" required></label>
          <label>Benutzername<input name="username" value="${esc(u.username)}" required minlength="2" maxlength="50" pattern="[A-Za-z0-9ÄÖÜäöüß._\-]+" title="Buchstaben (auch ä, ö, ü, ß), Ziffern, Punkt, Unterstrich oder Bindestrich"></label>
          <label>Rolle<select name="role"><option value="employee" ${u.role === "employee" ? "selected" : ""}>Mitarbeitende</option>
            <option value="partner" ${u.role === "partner" ? "selected" : ""}>Partner</option></select></label>
          <label>E-Mail (dienstlich)<input type="email" name="email" value="${esc(u.email || "")}"></label>
          <label>Weitere Absender (Krankmeldung)<input name="email_extra" value="${esc((u.email_extra || "").split("\n").join(", "))}"
            placeholder="z. B. privat@web.de" title="Weitere Adressen, von denen Krankmeldungen per E-Mail kommen dürfen; mehrere mit Komma trennen"></label>
          <label>Personalnummer<input name="personnel_number" value="${esc(u.personnel_number || "")}"></label>
          <label>Eintritt<input type="date" name="entry_date" value="${esc(u.entry_date || "")}"></label>
          <label>Austritt<input type="date" name="exit_date" value="${esc(u.exit_date || "")}"></label>
          <label ${u.tracking_auto ? "hidden" : ""}>Überstundenkonto ab<input type="date" name="tracking_start" value="${esc(u.tracking_start)}" required></label>
        </div>
        <label class="check"><input type="checkbox" name="is_admin" ${u.is_admin ? "checked" : ""}> darf Personen und Einstellungen verwalten</label>
        <label class="check"><input type="checkbox" name="active" ${u.active ? "checked" : ""}> aktiv (darf sich anmelden)</label>
        <div class="error" hidden></div>
        <div class="row"><button class="primary">Speichern</button><span class="spacer"></span>
          <button type="button" id="reset">Passwort zurücksetzen …</button>
          <a class="btn" href="#/zeiten?user=${u.id}">Zeiten ansehen</a>
          <a class="btn" href="#/urlaub/person/${u.id}">Urlaubskonto</a>
          <button type="button" data-enter-abs data-user="${u.id}" data-type="urlaub">Urlaub/Krankheit eintragen</button>
          ${u.id !== state.me.id ? `<button type="button" class="danger" id="delperson">Person löschen …</button>` : ""}</div>
      </form>
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Urlaubsvertretung</h2><span class="spacer"></span>
        <button id="psub">${psub ? "Ändern …" : "Vertretung eintragen …"}</button></div>
      ${psub ? `<p style="margin-bottom:0">Braucht bei jedem Antrag eine Vertretung. Vertreten dürfen: <b>${personSubText(psub)}</b></p>`
        : `<p class="muted" style="margin-bottom:0">Braucht keine eigene Vertretung. Es gelten nur die Einstellungen der Gruppen.</p>`}
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Sollzeit-Modelle</h2><span class="spacer"></span><button id="addsched">+ Neues Modell ab Datum</button></div>
      <p class="muted small">Bei Änderung der Arbeitszeit (z. B. Wechsel in Teilzeit) ein neues Modell mit Gültigkeitsdatum anlegen. Frühere Monate bleiben unverändert.</p>
      ${u.ausbildungsplan ? `<div class="info">Die Arbeitszeit kommt aus dem Plan unter <a href="#/ausbildung/arbeitszeiten">Ausbildung</a>. Von hier gelten weiterhin die Urlaubstage pro Jahr.</div>` : ""}
      ${schedules.length ? `<div class="table-wrap"><table><thead><tr><th>gültig ab</th><th class="num">Std./Woche</th><th class="num">Urlaubstage</th><th class="hide-sm">Notiz</th><th></th></tr></thead>
        <tbody>${schedules.map((s) => `<tr><td>${esc(fmtDate(s.valid_from))}</td>
          <td class="num"><b>${fmtMin(DAYKEYS.reduce((a, k) => a + s[k], 0))}</b>${(() => {
            const d = DAYKEYS.map((k) => s[k]), w = d.reduce((a, v) => a + v, 0);
            if (s.workdays) return `<div class="muted small">Arbeitstage ${esc(workdaysText(s.workdays))} · Stunden frei verteilt</div>`;
            return w && (s.fixed_times || evenSplit(w).some((v, i) => v !== d[i]))
              ? `<div class="muted small">${DAYKEYS.map((k, i) => d[i] ? `${DAYNAMES[i]} ${hoursText(d[i])}` : "").filter(Boolean).join(" · ")}</div>` : "";
          })()}${s.fixed_times ? `<div class="muted small">fest: ${esc(fixedText(s.fixed_times))}</div>${s.rest_auto ? `<div class="warn-text small">Bitte prüfen: ${fmtMin(s.rest_auto)} Std. davon haben keine feste Zeit</div>` : ""}` : ""}</td>
          <td class="num">${fmtDays(s.vacation_days_per_year)}</td>
          <td class="hide-sm muted small">${esc(s.note || "")}</td>
          <td style="white-space:nowrap"><button class="link" data-editsched="${s.id}">bearbeiten</button>
            <button class="link danger" data-delsched="${s.id}">entfernen</button></td></tr>`).join("")}</tbody></table></div>`
        : `<div class="hint">Noch keine Sollzeit hinterlegt – es wird kein Soll berechnet.</div>`}
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Überstundenkonto</h2><span class="spacer"></span>
        <button id="startsaldo">Beginn / Startsaldo ändern …</button><button id="addbook">+ Buchung</button></div>
      <p class="muted small">${u.tracking_auto
        ? u.first_entry ? `Das Programm rechnet automatisch ab der ersten Zeiteintragung am <b>${esc(fmtDate(u.first_entry))}</b>`
          : "Das Programm rechnet automatisch ab der ersten Zeiteintragung (<b>noch keine vorhanden</b>)"
        : `Das Programm rechnet ab <b>${esc(fmtDate(u.tracking_start))}</b>`}${u.startsaldo ? `, Startsaldo
        <b class="${signClass(u.startsaldo)}">${fmtSigned(u.startsaldo)}</b> Std.` : "."} Die täglichen Plus-/Minusstunden werden
        automatisch gerechnet; Auszahlungen, Verfall oder Korrekturen hier als Buchung eintragen.</p>
      ${bookings.length ? `<table><thead><tr><th>Datum</th><th>Art</th><th class="num">Stunden</th><th>Begründung</th></tr></thead>
        <tbody>${bookings.map((b) => `<tr><td>${u.tracking_auto && b.kind === "startsaldo" ? "Kontobeginn" : esc(fmtDate(b.date))}</td><td>${esc(KINDS[b.kind])}</td>
          <td class="num ${signClass(b.minutes)}">${fmtSigned(b.minutes)}</td><td>${esc(b.reason)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine Buchungen.</p>`}
    </div>`;
  const reload = () => viewAdminPerson(id);
  $("#psub").onclick = () => personSubDialog({ person: u, current: psub, people: users.filter((x) => !x.deleted_at), reload });
  $("#stamm").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const err = $(".error", f);
    err.hidden = true;
    try {
      await api("PUT", `/api/admin/users/${id}`, {
        username: f.username.value.trim().normalize("NFC"), display_name: f.display_name.value.trim(), role: f.role.value, email: f.email.value.trim() || null,
        email_extra: f.email_extra.value.trim() || null,
        personnel_number: f.personnel_number.value.trim() || null, entry_date: f.entry_date.value || null,
        exit_date: f.exit_date.value || null, tracking_start: f.tracking_start.value,
        is_admin: f.is_admin.checked, active: f.active.checked,
      });
      state.users = null;
      if (id === state.me.id) state.me.username = f.username.value.trim().normalize("NFC");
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
  // Neues Modell (edit = null, vorbelegt mit dem aktuellen) oder bestehendes Modell bearbeiten
  const schedDialog = (edit) => {
    const base = edit || schedules[0] || {};
    const past = edit && edit.valid_from < todayIso();
    const dlg = openDialog({
      title: edit ? `Sollzeit-Modell ab ${fmtDate(edit.valid_from)} bearbeiten` : "Neues Sollzeit-Modell",
      body: `${u.ausbildungsplan && !edit ? `<div class="hint">Für diese Person gilt der Plan unter „Ausbildung“. Ein neues Modell beendet ihn ab dem gewählten Datum.
          Nur die Urlaubstage ändern: bitte das bestehende Modell bearbeiten.</div>` : ""}${past ? `<div class="info">Die Änderung gilt für alle Tage ab „gültig ab“ bis zum nächsten Modell – auch rückwirkend.
          Überstundenkonto und Urlaubsanspruch werden neu berechnet. Arbeitet die Person erst ab einem späteren Tag anders,
          bitte stattdessen „+ Neues Modell ab Datum“ verwenden.</div>` : ""}
        <label>gültig ab<input type="date" name="valid_from" value="${esc(edit ? edit.valid_from : todayIso())}" required></label>
        ${weekInputs(base)}
        <label>Urlaubstage pro Jahr<input name="vacation" inputmode="decimal" value="${esc(String(base.vacation_days_per_year ?? "").replace(".", ","))}"></label>
        <label>Notiz<input name="note" value="${esc(edit ? edit.note || "" : "")}" placeholder="z. B. Teilzeit ab Oktober"></label>
        ${edit ? `<p class="muted small">Die Änderung wird mit altem und neuem Stand protokolliert.</p>` : ""}`,
      onSubmit: async (f) => {
        const body = {
          valid_from: f.valid_from.value, ...readWeek(f), note: f.note.value || null,
          vacation_days_per_year: f.vacation.value ? parseFloat(String(f.vacation.value).replace(",", ".")) : null,
        };
        if (edit) await api("PUT", `/api/admin/schedules/${edit.id}`, body);
        else await api("POST", `/api/admin/users/${id}/schedules`, body);
        toast("Gespeichert.");
        reload();
      },
    });
    wireWeek(dlg);
  };
  $("#addsched").onclick = () => schedDialog(null);
  $$("[data-editsched]").forEach((b) => b.onclick = () => schedDialog(schedules.find((s) => s.id === +b.dataset.editsched)));
  $$("[data-delsched]").forEach((b) => b.onclick = () => openDialog({
    title: "Sollzeit-Modell entfernen?", body: "<p>Die Sollzeit früherer Tage wird dann nach dem vorherigen Modell berechnet.</p>",
    submitLabel: "Entfernen", danger: true,
    onSubmit: async () => { await api("DELETE", `/api/admin/schedules/${b.dataset.delsched}`); reload(); },
  }));
  $("#startsaldo").onclick = () => {
    const dlg = openDialog({
    title: "Beginn des Überstundenkontos",
    body: `<p>Ab dem Beginn rechnet das Programm die Plus- und Minusstunden selbst. Der bisherige Stand
        (z. B. aus Ihrer Liste) wird als Startsaldo übernommen.</p>
      <label class="check"><input type="checkbox" name="auto" ${u.tracking_auto ? "checked" : ""}> automatisch ab der ersten Zeiteintragung
        (${u.first_entry ? esc(fmtDate(u.first_entry)) : "noch keine vorhanden"})</label>
      <p class="muted small">Automatisch: Es zählt genau ab diesem Tag, die Tage davor ergeben keine Minusstunden.
        Fester Stichtag: Liegt er mitten in der Woche, zählt diese Woche ab Montag mit.</p>
      <div class="form-grid">
        <label>Stichtag (rechnet ab diesem Tag)<input type="date" name="stichtag" value="${esc(u.tracking_start)}" required></label>
        <label>Stand vor dem Beginn (Std., minus = Minusstunden)<input name="hours" value="${u.startsaldo ? esc(fmtSigned(u.startsaldo)) : ""}" placeholder="z. B. 12:30 oder -4"></label>
      </div>
      <label>Begründung (optional)<input name="reason" placeholder="z. B. Übernahme aus Excel-Liste, Stand 30.11."></label>
      ${u.startsaldo != null ? `<p class="muted small">Ersetzt den bisherigen Startsaldo. Alter und neuer Stand werden protokolliert.</p>` : ""}`,
    onSubmit: async (f) => {
      const minutes = f.hours.value.trim() ? parseHours(f.hours.value) : 0;
      if (Number.isNaN(minutes)) throw new Error("Bitte die Stunden als Zahl angeben, z. B. 12:30 oder -4.");
      await api("PUT", `/api/admin/users/${id}/startsaldo`, { auto: f.auto.checked, stichtag: f.auto.checked ? null : f.stichtag.value, minutes, reason: f.reason.value.trim() || null });
      toast("Überstundenkonto gespeichert.");
      reload();
    },
    });
    const f = $("form", dlg);
    bindAutoStart(f.auto, f.stichtag);
  };
  const del = $("#delperson");
  if (del) del.onclick = () => openDialog({
    title: `${u.display_name} löschen?`,
    body: `<p>${esc(u.display_name)} verschwindet aus allen Listen, Gruppen und Auswertungen und kann sich nicht mehr anmelden
        (auch nicht im Tray-Programm). Offene Anträge werden zurückgenommen.</p>
      <p>Erfasste Zeiten, Abwesenheiten und das Änderungsprotokoll bleiben gespeichert – Arbeitszeit- und Lohnunterlagen
        müssen aufbewahrt werden. Eine versehentliche Löschung lässt sich unter „Gelöschte Personen“ rückgängig machen.</p>
      <p class="muted small">Für ausgeschiedene Personen genügt meist ein Austrittsdatum und „aktiv“ ausschalten.</p>
      <label>Zur Bestätigung <b>LÖSCHEN</b> eintippen<input name="confirm" autocomplete="off" required></label>`,
    submitLabel: "Löschen", danger: true,
    onSubmit: async (f) => {
      await api("POST", `/api/admin/users/${id}/delete`, { confirm: f.confirm.value });
      state.users = null;
      toast(`${u.display_name} wurde gelöscht.`);
      location.hash = "#/verwaltung";
    },
  });
  $("#addbook").onclick = () => openDialog({
    title: "Buchung auf das Überstundenkonto",
    body: `<div class="form-grid">
        <label>Datum<input type="date" name="date" value="${todayIso()}" required></label>
        <label>Art<select name="kind">${Object.entries(KINDS).filter(([k]) => k !== "startsaldo").map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></label>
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

async function viewAdminSettings() {
  const s = await api("GET", "/api/admin/settings");
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("einstellungen")}
    <form class="card" id="set" style="max-width:640px">
      <label>Name der Kanzlei (Anzeige)<input name="kanzlei_name" value="${esc(s.kanzlei_name)}" required></label>
      <label>Üblicher Arbeitsbeginn (Vorbelegung beim Nachtragen)<input type="time" name="beginn" value="${esc(s.standard_arbeitsbeginn)}" required></label>
      <div class="form-grid">
        <label>Zuschlag Hochfahren beim ersten Einstempeln (Min.)<input type="number" name="pcstart" min="0" max="15" value="${esc(s.rechner_minuten_start)}"></label>
        <label>Zuschlag Herunterfahren bei Feierabend (Min.)<input type="number" name="pcend" min="0" max="15" value="${esc(s.rechner_minuten_ende)}"></label>
      </div>
      <p class="muted small">Wird nur beim Stempeln mit der aktuellen Uhrzeit dazugerechnet, nicht bei Pausen und nicht bei von Hand eingetragenen Zeiten.</p>
      <label class="check"><input type="checkbox" name="auto" ${s.pausen_automatisch_abziehen ? "checked" : ""}>
        Fehlende Mindestpause automatisch von der Arbeitszeit abziehen</label>
      <p class="muted small">Mindestpause: 30 Min. ab 6 Stunden, 45 Min. ab 9 Stunden Arbeit. Aus: Es wird nichts abgezogen (Standard).
        Ein: Die fehlende Pause wird abgezogen, höchstens bis zur jeweiligen Schwelle von 6 bzw. 9 Stunden.</p>
      <label>Eigene Zeiten rückwirkend korrigierbar (Werktage, 0 = unbegrenzt)
        <input type="number" name="korrektur" min="0" max="60" value="${esc(s.korrektur_werktage)}" style="max-width:10rem"></label>
      <p class="muted small">Mitarbeitende können eigene Zeiten nur so viele Werktage zurück nachtragen, ändern oder löschen
        (Wochenenden und Feiertage zählen nicht). Partner und Verwaltung sind nicht eingeschränkt.</p>
      <label>Resturlaub aus dem Vorjahr verfällt am (TT.MM., leer = verfällt nicht)
        <input name="verfall" value="${esc(s.urlaub_verfall_stichtag ? s.urlaub_verfall_stichtag.split("-").reverse().join(".") + "." : "")}" placeholder="31.03." style="max-width:10rem"></label>
      <p class="muted small">Resturlaub verfällt nur bei Personen, die ein Partner rechtzeitig darauf hingewiesen hat
        (Urlaub › Resturlaub). Ohne Hinweis verfällt nichts (Rechtsprechung BAG).</p>
      <div class="error" hidden></div>
      <button class="primary">Speichern</button>
    </form>`;
  $("#set").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      let verfall = f.verfall.value.trim().replace(/\.$/, "");
      if (verfall) {
        const m = verfall.match(/^(\d{1,2})\.(\d{1,2})$/);
        if (!m) throw new Error("Bitte den Stichtag als TT.MM. angeben, z. B. 31.03.");
        verfall = `${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
      }
      await api("PUT", "/api/admin/settings", { kanzlei_name: f.kanzlei_name.value.trim(), standard_arbeitsbeginn: f.beginn.value,
        rechner_minuten_start: parseInt(f.pcstart.value || "0", 10), rechner_minuten_ende: parseInt(f.pcend.value || "0", 10),
        pausen_automatisch_abziehen: f.auto.checked,
        urlaub_verfall_stichtag: verfall, korrektur_werktage: parseInt(f.korrektur.value || "0", 10) });
      state.kanzlei = f.kanzlei_name.value.trim();
      renderNav();
      toast("Gespeichert.");
    } catch (ex) { const err = $(".error", f); err.textContent = ex.message; err.hidden = false; }
  };
}

function fmtSize(b) {
  if (b < 1024 * 1024) return `${Math.max(1, Math.round(b / 1024))} KB`;
  return `${(b / 1024 / 1024).toFixed(1).replace(".", ",")} MB`;
}
async function viewAdminStartsalden() {
  const users = (await api("GET", "/api/admin/users")).filter((u) => !u.deleted_at && u.active);
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("startsalden")}
    <div class="card">
      <h2>Beginn der Überstundenkonten</h2>
      <p>Je Person: ab wann das Programm rechnet und wie hoch das Überstundenkonto davor war, z. B. aus Ihrer bisherigen
        Liste. Minusstunden mit Minus eintragen (z. B. -4 oder -2:30).</p>
      <p><b>Automatisch:</b> Das Konto beginnt genau am Tag der ersten Zeiteintragung. Wer am Mittwoch angefangen hat, bekommt
        für Montag und Dienstag keine Minusstunden. War die erste Eintragung nur ein Test, bitte löschen oder einen
        festen Stichtag wählen. <b>Fester Stichtag:</b> Liegt er mitten in der Woche, zählt diese Woche ab Montag mit.</p>
      <form id="bulk">
        <div class="row" style="margin-bottom:.6rem"><button type="button" id="autoall">Alle automatisch</button>
          <span class="spacer"></span><label style="margin:0">Fester Stichtag für alle<input type="date" id="all" style="max-width:12rem"></label>
          <button type="button" id="applyall">für alle übernehmen</button></div>
        <div class="table-wrap"><table><thead><tr><th>Name</th><th>Automatisch ab erster Eintragung</th><th>Fester Stichtag</th><th>Stand davor (Std.)</th></tr></thead>
          <tbody>${users.map((u) => `<tr data-u="${u.id}"><td><b>${esc(u.display_name)}</b></td>
            <td><label class="check" style="margin:0"><input type="checkbox" name="a" ${u.tracking_auto ? "checked" : ""}>
              ${u.first_entry ? esc(fmtDate(u.first_entry)) : `<span class="muted">noch keine Zeiten</span>`}</label></td>
            <td><input type="date" name="d" value="${esc(u.tracking_start)}" required></td>
            <td><input name="h" value="${u.startsaldo ? esc(fmtSigned(u.startsaldo)) : ""}" placeholder="0:00" style="max-width:8rem"></td></tr>`).join("")}</tbody></table></div>
        <label>Begründung (für das Änderungsprotokoll, optional)<input name="reason" placeholder="z. B. Übernahme aus Excel-Liste, Stand 30.11."></label>
        <div class="error" hidden></div>
        <button class="primary">Speichern</button>
      </form>
      <p class="muted small">Gespeichert werden nur geänderte Zeilen; jede Änderung steht mit altem und neuem Stand im Änderungsprotokoll.
        Ein erneutes Speichern ersetzt den früheren Startsaldo.</p>
    </div>`;
  $$("tr[data-u]").forEach((tr) => bindAutoStart($("input[name=a]", tr), $("input[name=d]", tr)));
  const setAuto = (on) => $$("tr[data-u] input[name=a]").forEach((i) => { i.checked = on; i.dispatchEvent(new Event("change")); });
  $("#autoall").onclick = () => setAuto(true);
  $("#applyall").onclick = () => { const v = $("#all").value; if (v) { setAuto(false); $$("tr[data-u] input[name=d]").forEach((i) => { i.value = v; }); } };
  $("#bulk").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, err = $(".error", f);
    err.hidden = true;
    try {
      const reason = f.reason.value.trim() || null;
      const rows = $$("tr[data-u]", f).map((tr) => {
        const u = users.find((x) => x.id === +tr.dataset.u);
        let minutes;
        try { minutes = parseHours($("input[name=h]", tr).value); } catch (ex) { throw new Error(`${u.display_name}: ${ex.message}`); }
        const auto = $("input[name=a]", tr).checked;
        return { u, row: { user_id: u.id, auto, stichtag: auto ? null : $("input[name=d]", tr).value, minutes, reason } };
      }).filter(({ u, row }) => row.auto !== u.tracking_auto || (!row.auto && row.stichtag !== u.tracking_start) || row.minutes !== (u.startsaldo || 0)).map((x) => x.row);
      if (rows.some((r) => !r.auto && !r.stichtag)) throw new Error("Bitte bei jeder Person einen Stichtag eintragen.");
      if (!rows.length) { toast("Keine Änderungen."); return; }
      const r = await api("PUT", "/api/admin/startsalden", rows);
      toast(`Gespeichert (${r.changed} ${r.changed === 1 ? "Person" : "Personen"}).`);
      viewAdminStartsalden();
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
  };
}

/* E-Mail an Partner: je Partner und Ereignis aus / sofort / täglich gesammelt */
const MAIL_MODES = [["aus", "keine E-Mail"], ["sofort", "sofort"], ["taeglich", "täglich gesammelt"]];
async function viewAdminPartnerMail() {
  const d = await api("GET", "/api/admin/partnermail");
  const count = (p, m) => d.categories.filter((c) => p.modes[c.key] === m).length;
  const summary = (p) => [count(p, "sofort") ? `${count(p, "sofort")} sofort` : "",
    count(p, "taeglich") ? `${count(p, "taeglich")} täglich um ${esc(p.daily_time)} Uhr` : ""].filter(Boolean).join(", ");
  const status = d.smtp_ready
    ? `<p class="small">Versand über <b>${esc(d.smtp_server)}</b>, Absender <b>${esc(d.smtp_sender)}</b>.
        <a href="#/urlaub/lohn">Postausgang ändern</a></p>`
    : `<div class="error">Der Postausgang ist noch nicht eingerichtet. Bitte zuerst unter <a href="#/urlaub/lohn">Urlaub › Lohnbuchhaltung</a>
        SMTP-Server, Absender-Adresse, Benutzer und Passwort eintragen. Solange gehen keine E-Mails raus.</div>`;
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("partnermail")}
    <div class="card">
      <h2>E-Mail an Partner</h2>
      <p class="muted small">Alle Nachrichten stehen weiterhin im Programm (Glocke). Hier legen Sie je Partner fest, wozu es zusätzlich
        eine E-Mail gibt und ob sie sofort oder einmal am Tag gesammelt kommt.</p>
      ${status}
      ${d.last_error ? `<div class="error">Letzter Versand fehlgeschlagen (${esc(fmtDateTime(d.last_error_at))}): ${esc(d.last_error)}</div>` : ""}
      ${d.partners.length ? `<div class="table-wrap"><table><thead><tr><th>Partner</th><th>E-Mail-Adresse</th><th>E-Mail bei</th><th></th></tr></thead><tbody>
        ${d.partners.map((p) => `<tr><td><b>${esc(p.display_name)}</b></td>
          <td>${p.email ? esc(p.email) : `<span class="badge warn">fehlt</span>`}</td>
          <td>${summary(p) || `<span class="muted">keine E-Mails</span>`}</td>
          <td><button data-pm="${p.user_id}">Einstellen</button>
            <button data-pmtest="${p.user_id}" ${p.email && d.smtp_ready ? "" : "disabled"}>Test-Mail senden</button></td></tr>`).join("")}
        </tbody></table></div>` : `<p class="muted">Es gibt noch keine Partner.</p>`}
    </div>`;
  app.querySelectorAll("[data-pmtest]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    try { const r = await api("POST", `/api/admin/partnermail/${b.dataset.pmtest}/test`); toast(r.message); }
    catch (ex) { toast(ex.message, "error"); }
    b.disabled = false;
  });
  app.querySelectorAll("[data-pm]").forEach((b) => b.onclick = () => {
    const p = d.partners.find((x) => x.user_id === +b.dataset.pm);
    openDialog({
      title: `E-Mail an ${p.display_name}`,
      body: `<label>E-Mail-Adresse<input type="email" name="email" value="${esc(p.email || "")}"></label>
        <div class="row small"><span>Alle auf:</span>${MAIL_MODES.map(([k, l]) => `<button type="button" class="link" data-all="${k}">${l}</button>`).join("")}</div>
        <div class="table-wrap"><table><tbody>${d.categories.map((c) => `<tr><td><label for="pm_${c.key}">${esc(c.label)}</label></td>
          <td><select id="pm_${c.key}" name="m_${c.key}">${MAIL_MODES.map(([k, l]) =>
            `<option value="${k}" ${p.modes[c.key] === k ? "selected" : ""}>${l}</option>`).join("")}</select></td></tr>`).join("")}</tbody></table></div>
        <label>Uhrzeit für „täglich gesammelt“<input type="time" name="zeit" value="${esc(p.daily_time)}" required style="max-width:10rem"></label>
        <label class="check"><input type="checkbox" name="namen" ${p.with_names ? "checked" : ""}> Namen und Zeitraum in der E-Mail nennen</label>
        <p class="muted small">Ohne Häkchen steht in der E-Mail nur, dass etwas wartet. Bei Krankheit werden Name und Zeitraum nie genannt.</p>`,
      onSubmit: async (f) => {
        await api("PUT", `/api/admin/partnermail/${p.user_id}`, { email: f.email.value.trim(), daily_time: f.zeit.value,
          with_names: f.namen.checked, modes: Object.fromEntries(d.categories.map((c) => [c.key, f[`m_${c.key}`].value])) });
        toast("Gespeichert."); viewAdminPartnerMail();
      },
    });
    $("#dialog").querySelectorAll("[data-all]").forEach((x) => x.onclick = () =>
      $("#dialog").querySelectorAll("select").forEach((sel) => { sel.value = x.dataset.all; }));
  });
}

function moveCard(mv) {
  if (!mv.allowed) return `<div class="card" style="max-width:760px"><h2>Umzug auf einen anderen Rechner</h2>
    <p class="muted">Den gesamten Stand exportieren oder importieren kann nur ein Partner mit Verwaltungsrecht.</p></div>`;
  return `<div class="card" style="max-width:760px">
    <h2>Umzug auf einen anderen Rechner</h2>
    ${mv.fresh ? `<p><b>Dieses Programm ist noch leer.</b> Wenn Sie die Zeiterfassung bisher auf einem anderen Rechner
      genutzt haben, übernehmen Sie hier den kompletten Stand mit „Stand importieren“.</p>` : ""}
    <p>Der gesamte Stand kommt in eine Datei: Personen, Passwörter, Gruppen, Arbeitszeitmodelle, Zeiten, Urlaub,
      Überstunden, Änderungsprotokoll, Einstellungen und E-Mail-Zugangsdaten.</p>
    <ol class="small">
      <li>Auf dem <b>bisherigen</b> Rechner „Stand exportieren“ und ein Passwort für die Datei festlegen.</li>
      <li>Die Zeiterfassung auf dem bisherigen Rechner ausschalten. Was dort nach dem Export noch gestempelt wird, fehlt
        sonst auf dem neuen.</li>
      <li>Die Datei z. B. per USB-Stick auf den <b>neuen</b> Rechner bringen und dort „Stand importieren“.</li>
    </ol>
    <div class="row"><button ${mv.fresh ? "" : 'class="primary"'} id="mexport">Stand exportieren …</button>
      <button ${mv.fresh ? 'class="primary"' : ""} id="mimport">Stand importieren …</button></div>
  </div>`;
}
function bindMoveCard(mv) {
  if (!mv.allowed) return;
  $("#mexport").onclick = () => openDialog({
    title: "Stand exportieren",
    body: `<p>Die Datei wird mit diesem Passwort verschlüsselt. Beim Importieren wird es abgefragt.
        <b>Ohne das Passwort ist die Datei nicht lesbar</b>, es lässt sich auch nicht zurücksetzen.</p>
      <label>Passwort für die Datei (mindestens 10 Zeichen)<input type="password" name="pw" autocomplete="new-password" required></label>
      <label>Passwort wiederholen<input type="password" name="pw2" autocomplete="new-password" required></label>
      <p class="muted small">Was nach dem Export auf diesem Rechner erfasst wird, ist nicht in der Datei. Am besten
        exportieren, wenn gerade niemand arbeitet.</p>`,
    submitLabel: "Exportieren",
    onSubmit: async (f) => {
      if (f.pw.value !== f.pw2.value) throw new Error("Die beiden Passwörter stimmen nicht überein.");
      const r = await api("POST", "/api/admin/backups/export", { password: f.pw.value }, { blob: true });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(r.blob);
      a.download = r.name || "Zeiterfassung-Umzug.kzumzug";
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      toast("Exportiert. Die Datei liegt im Ordner „Downloads“.");
    },
  });
  $("#mimport").onclick = () => openDialog({
    title: "Stand importieren",
    body: `${mv.fresh ? "" : `<p><strong>Achtung:</strong> Der gesamte Datenbestand auf <b>diesem</b> Rechner wird durch den
        Inhalt der Datei ersetzt. Vorher wird automatisch eine Sicherung angelegt.</p>`}
      <label>Umzugsdatei (.kzumzug)<input type="file" name="file" accept=".kzumzug" required></label>
      <label>Passwort der Datei<input type="password" name="pw" autocomplete="off" required></label>
      ${mv.fresh ? "" : `<label>Zur Bestätigung bitte <strong>IMPORTIEREN</strong> eintippen<input name="confirm" autocomplete="off" required></label>`}
      <p class="muted small">Danach melden Sie sich mit Ihrem Benutzernamen und Passwort vom bisherigen Rechner an.</p>`,
    submitLabel: "Importieren", danger: !mv.fresh,
    onSubmit: async (f) => {
      const file = f.file.files[0];
      if (!file) throw new Error("Bitte die Umzugsdatei auswählen.");
      if (f.confirm && f.confirm.value.trim().toUpperCase() !== "IMPORTIEREN") throw new Error("Bitte IMPORTIEREN eintippen.");
      const r = await api("POST", "/api/admin/backups/import", file, { headers: {
        "X-KZ-Passwort": encodeURIComponent(f.pw.value), "X-KZ-Bestaetigung": f.confirm ? "IMPORTIEREN" : "" } });
      $("#dialog").close();
      await askDialog({ title: "Stand übernommen", yes: "Zur Anmeldung", back: "",
        body: `<p>Übernommen: <b>${r.persons} Personen</b>, ${r.entries} Zeiteinträge, ${r.absences} Abwesenheiten sowie alle
            Einstellungen und Zugangsdaten.</p>
          <p>Es gelten jetzt die Benutzernamen und Passwörter vom bisherigen Rechner.</p>
          <p><b>Bitte jetzt noch:</b> die Zeiterfassung auf dem bisherigen Rechner ausschalten, falls noch nicht geschehen, und nach der Anmeldung den
            Sicherungsordner unter „Einstellungen“ prüfen (er wird nicht übernommen).</p>` });
      location.hash = "";
      location.reload();
    },
  });
}

async function viewAdminBackups() {
  const [b, mv] = await Promise.all([api("GET", "/api/admin/backups"), api("GET", "/api/admin/backups/umzug")]);
  const newest = b.entries[0];
  const ageH = newest ? (Date.now() - new Date(newest.created).getTime()) / 3600e3 : Infinity;
  let status;
  if (b.last_error) {
    status = `<div class="error">Die letzte Sicherung ist fehlgeschlagen (${esc(fmtDateTime(b.last_error_at))}): ${esc(b.last_error)}</div>`;
  } else if (!b.folder_reachable) {
    status = `<div class="error">Der Sicherungsordner ist nicht erreichbar: ${esc(b.effective_folder)}</div>`;
  } else if (ageH > 48) {
    status = `<div class="error">${newest ? `Die letzte Sicherung ist vom ${esc(fmtDateTime(newest.created))} – älter als zwei Tage.` : "Es gibt noch keine Sicherung."}
      Läuft der Server dauerhaft? Mit „Jetzt sichern“ lässt sich sofort eine erstellen.</div>`;
  } else {
    status = `<p><span class="badge ok">in Ordnung</span> Letzte Sicherung: ${esc(fmtDateTime(newest.created))}</p>`;
  }
  app.innerHTML = `
    <h1>Verwaltung</h1>${adminTabs("sicherung")}
    <div class="card" style="max-width:760px">
      <h2>Stand</h2>
      ${status}
      <p class="muted small">Der Server sichert die Datenbank jeden Tag automatisch (die erste Sicherung des Tages entsteht
        kurz nach dem Start bzw. nach Mitternacht). Aufbewahrt werden die letzten ${esc(b.keep_days)} täglichen Sicherungen.</p>
      <button class="primary" id="now">Jetzt sichern</button>
    </div>
    ${moveCard(mv)}
    <form class="card" id="bset" style="max-width:760px">
      <h2>Einstellungen</h2>
      <label>Sicherungsordner (leer = Standard: ${esc(b.default_folder)})
        <input name="folder" value="${esc(b.folder)}" placeholder="z. B. D:\\Sicherung oder \\\\NAS\\Sicherung\\Zeiterfassung"></label>
      <p class="muted small">Am besten ein anderes Laufwerk oder ein Netzwerkordner (NAS), damit die Sicherung einen
        Festplattenschaden übersteht. Bei Netzwerkordnern den vollständigen Pfad \\\\Server\\Freigabe angeben, keinen
        Laufwerksbuchstaben. Beim Speichern prüft das Programm, ob es dort schreiben darf.</p>
      <label>Wie viele tägliche Sicherungen aufbewahren?
        <input type="number" name="keep" min="1" max="3650" value="${esc(b.keep_days)}" style="max-width:10rem"></label>
      <div class="error" hidden></div>
      <button class="primary">Speichern</button>
    </form>
    <div class="card table-wrap" style="max-width:760px">
      <h2>Vorhandene Sicherungen</h2>
      <p class="muted small">Ordner: ${esc(b.effective_folder)}</p>
      ${b.entries.length ? `<table><thead><tr><th>erstellt</th><th>Art</th><th class="num">Größe</th><th></th></tr></thead><tbody>
        ${b.entries.map((e) => `<tr><td>${esc(fmtDateTime(e.created))}</td><td>${esc(e.kind_label)}</td>
          <td class="num">${esc(fmtSize(e.size))}</td>
          <td class="num"><button data-restore="${esc(e.name)}" data-when="${esc(fmtDateTime(e.created))}">Wiederherstellen</button></td></tr>`).join("")}
        </tbody></table>` : `<p class="muted">Noch keine Sicherung vorhanden.</p>`}
    </div>
    ${isPartner() ? `<div class="card" style="max-width:760px">
      <h2>Testdaten löschen (frischer Start)</h2>
      <p>Nach der Testphase: Alle erfassten Zeiten, Pausen, Urlaubs- und Korrekturanträge, Benachrichtigungen und das
        Änderungsprotokoll werden gelöscht. <b>Bleiben:</b> Personen und Passwörter, Gruppen und Regeln, Sollzeiten,
        Sondertage und Einstellungen. Gelöschte Personen werden dabei endgültig entfernt.</p>
      <p class="muted small">Vorher wird automatisch eine Sicherung angelegt; damit lässt sich alles zurückholen. Nur für Partner.</p>
      <button class="danger" id="reset">Testdaten löschen …</button>
    </div>` : ""}`;
  bindMoveCard(mv);
  const resetBtn = $("#reset");
  if (resetBtn) resetBtn.onclick = () => openDialog({
    title: "Testdaten löschen",
    body: `<p><strong>Achtung:</strong> Alle Zeiten, Abwesenheiten, Anträge und das Änderungsprotokoll werden gelöscht.
        Personen, Gruppen, Sollzeiten und Einstellungen bleiben.</p>
      <label>Überstundenkonto rechnet ab<input type="date" name="start" value="${todayIso()}" required></label>
      <p class="muted small">Gilt für Personen mit festem Stichtag. Automatische Konten beginnen mit der nächsten ersten Zeiteintragung.</p>
      <label class="check"><input type="checkbox" name="startwerte" checked> auch Überstunden-Buchungen (z. B. Startsaldo) und
        Urlaubskorrekturen (z. B. Resturlaub) löschen</label>
      <p class="muted small">Bestehende Überstundenkonten danach unter Verwaltung › Überstunden-Start eintragen.</p>
      <label>Zur Bestätigung bitte <strong>TESTDATEN LÖSCHEN</strong> eintippen<input name="confirm" autocomplete="off" required></label>`,
    submitLabel: "Löschen", danger: true,
    onSubmit: async (f) => {
      if (f.confirm.value.trim().toUpperCase() !== "TESTDATEN LÖSCHEN") throw new Error("Bitte TESTDATEN LÖSCHEN eintippen.");
      const r = await api("POST", "/api/admin/testdaten-loeschen", { confirm: f.confirm.value, start: f.start.value, startwerte_loeschen: f.startwerte.checked });
      state.users = null;
      toast(`Testdaten gelöscht. Sicherung vorher: ${r.backup}`);
      viewAdminBackups();
    },
  });
  $("#now").onclick = async (e) => {
    e.target.disabled = true;
    try { await api("POST", "/api/admin/backups/now"); toast("Sicherung erstellt."); viewAdminBackups(); }
    catch (ex) { toast(ex.message, "error"); e.target.disabled = false; }
  };
  $("#bset").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("PUT", "/api/admin/backups/settings", { folder: f.folder.value.trim(), keep_days: parseInt(f.keep.value || "30", 10) });
      toast("Gespeichert.");
      viewAdminBackups();
    } catch (ex) { const err = $(".error", f); err.textContent = ex.message; err.hidden = false; }
  };
  app.querySelectorAll("[data-restore]").forEach((btn) => btn.onclick = () => openDialog({
    title: "Sicherung wiederherstellen",
    body: `<p><strong>Achtung:</strong> Der gesamte Datenbestand wird auf den Stand vom <strong>${esc(btn.dataset.when)}</strong>
      zurückgesetzt. Alles, was seitdem erfasst oder geändert wurde (Zeiten, Anträge, Personen …), ist danach nicht mehr da.</p>
      <p>Vorher wird automatisch eine Sicherung des jetzigen Stands angelegt – die Wiederherstellung lässt sich also
      rückgängig machen. Anmeldungen und Tray-Programme bleiben angemeldet.</p>
      <label>Zur Bestätigung bitte <strong>WIEDERHERSTELLEN</strong> eintippen<input name="confirm" autocomplete="off" required></label>`,
    submitLabel: "Wiederherstellen", danger: true,
    onSubmit: async (f) => {
      if (f.confirm.value.trim().toUpperCase() !== "WIEDERHERSTELLEN") throw new Error("Bitte WIEDERHERSTELLEN eintippen.");
      await api("POST", "/api/admin/backups/restore", { name: btn.dataset.restore, confirm: f.confirm.value });
      toast("Wiederhergestellt. Der vorherige Stand wurde zusätzlich gesichert.");
      viewAdminBackups();
    },
  }));
}

/* ------------------------------------------------------- Urlaub & Abwesenheit */
const isBoss = () => state.me.role === "partner" || state.me.is_admin;
const isPartner = () => state.me.role === "partner";
function fmtDays(x) {
  if (x === null || x === undefined) return "–";
  const v = Math.round(x * 100) / 100 || 0;     // bis zu 2 Nachkommastellen, nie „-0“
  return String(v).replace(".", ",");
}
function fmtHours(min) { return `${Math.floor(min / 60)}:${String(min % 60).padStart(2, "0")} Std.`; }
/* Überstundenabbau: kostet Stunden vom Überstundenkonto, keinen Urlaubstag */
function overtimeText(min) {
  return `Wird vom Überstundenkonto abgezogen: <b>${fmtHours(min || 0)}</b> – kein Urlaubstag.`;
}
const STATUS_BADGE = { beantragt: "warn", genehmigt: "ok", abgelehnt: "bad", storniert: "" };
function statusBadge(s) { return `<span class="badge ${STATUS_BADGE[s] || ""}">${esc(s)}</span>`; }
function period(a) {
  const st = a.start_time, et = a.end_time;
  if (a.start_date === a.end_date) {
    if (st && et) return `${fmtDate(a.start_date)}, ${st}–${et} Uhr`;
    if (st || et) return `${fmtDate(a.start_date)}, ${st ? "ab " + st : "bis " + et} Uhr`;
    return fmtDate(a.start_date) + (a.start_half || a.end_half ? " (½ Tag)" : "");
  }
  return `${fmtDate(a.start_date)}${st ? ` ab ${st} Uhr` : a.start_half ? " (ab Mittag)" : ""} – ${fmtDate(a.end_date)}${et ? ` bis ${et} Uhr` : a.end_half ? " (bis Mittag)" : ""}`;
}
function problemsHtml(list, { showInfo = true } = {}) {
  const items = (list || []).filter((p) => showInfo || p.level === "problem");
  if (!items.length) return "";
  return items.map((p) => p.level === "problem"
    ? `<div class="hint">⚠ ${esc(p.text)}</div>`
    : `<div class="info small">ℹ ${esc(p.text)}</div>`).join("");
}
function vacationTabs(active) {
  const t = [["#/urlaub", "Mein Urlaub", "mein"], ["#/urlaub/kalender", "Kalender", "kalender"]];
  if (isBoss()) {
    t.push(["#/urlaub/antraege", `Anträge${state.pendingCount ? ` (${state.pendingCount})` : ""}`, "antraege"],
      ["#/urlaub/uebersicht", "Jahresübersicht", "uebersicht"],
      ["#/urlaub/gruppen", "Gruppen & Regeln", "gruppen"]);
  }
  if (state.subCount || state.subConfirmed) t.splice(2, 0, ["#/urlaub/vertretung", `Vertretung${state.subCount ? ` (${state.subCount})` : ""}`, "vertretung"]);
  if (isPartner()) t.push(["#/urlaub/resturlaub", "Resturlaub", "resturlaub"], ["#/urlaub/sondertage", "Sondertage", "sondertage"]);
  if (isBoss()) t.push(["#/urlaub/start", "Urlaub-Start", "start"], ["#/urlaub/krankmeldungen", "Krank per E-Mail", "krankmail"],
    ["#/urlaub/lohn", "Lohnbuchhaltung", "lohn"]);
  return `<nav class="tabs">${t.map(([h, l, k]) => `<a href="${h}" class="${k === active ? "active" : ""}">${l}</a>`).join("")}
    ${isBoss() ? `<span class="spacer"></span><button type="button" class="primary small tabs-action" data-enter-abs>+ Für andere eintragen</button>` : ""}</nav>`;
}
async function refreshPendingCount() {
  try {
    const s = await api("GET", "/api/substitutions");
    state.subCount = s.open.length;
    state.subConfirmed = s.confirmed.length;
  } catch { /* egal */ }
  if (!isBoss()) return;
  try { state.pendingCount = (await api("GET", "/api/absences/pending")).filter((a) => !a.waiting_substitute).length; } catch { /* egal */ }
}

async function viewVacation(parts) {
  if (parts[0] === "kalender") return viewVacCalendar();
  if (parts[0] === "antraege") return viewVacPending();
  if (parts[0] === "uebersicht") return viewVacOverview();
  if (parts[0] === "gruppen") return viewVacGroups();
  if (parts[0] === "sondertage") return viewVacSpecialDays();
  if (parts[0] === "resturlaub") return viewVacExpiry();
  if (parts[0] === "start") return viewVacStart(parts[1] ? +parts[1] : null);
  if (parts[0] === "vertretung") return viewVacSubstitutions();
  if (parts[0] === "krankmeldungen") return viewSickMails();
  if (parts[0] === "lohn") return viewPayroll(parts[1] ? +parts[1] : null);
  if (parts[0] === "person") return viewVacPerson(+parts[1]);
  if (parts[0] === "antrag") return viewVacRequestPrint(+parts[1]);
  return viewVacPerson(state.me.id);
}

/* Einzelner Antrag zum Ausdrucken (eigene; Partner/Verwaltung alle) */
async function viewVacRequestPrint(id) {
  const a = await api("GET", `/api/absences/${id}/antrag`);
  const back = a.user_id === state.me.id ? `#/urlaub?jahr=${a.start_date.slice(0, 4)}`
    : a.status === "beantragt" && isBoss() ? "#/urlaub/antraege" : `#/urlaub/person/${a.user_id}?jahr=${a.start_date.slice(0, 4)}`;
  const SUB = { offen: "angefragt, noch keine Antwort", bestaetigt: "bestätigt", abgelehnt: "abgelehnt" };
  const field = (label, value) => `<tr><th style="width:11rem">${label}</th><td>${value}</td></tr>`;
  const sub = a.substitute;
  app.innerHTML = `
    <div class="row noprint" style="margin-bottom:.8rem"><a href="${back}">← zurück</a><span class="spacer"></span>
      <button id="print">Drucken</button>
      <a class="btn" href="/api/absences/${a.id}/antrag.pdf" download>PDF herunterladen</a></div>
    <div class="card antrag">
      <div class="row"><h1 style="margin:0">${a.type_code === "urlaub" ? "Urlaubsantrag" : `Antrag: ${esc(a.type_label)}`}</h1>
        <span class="spacer"></span><span class="muted small">${esc(a.kanzlei)}</span></div>
      <h2>Antrag</h2>
      <table><tbody>
        ${field("Name", `<b>${esc(a.user_name)}</b>`)}
        ${a.groups.length ? field("Gruppen", esc(a.groups.join(", "))) : ""}
        ${field("Art", esc(a.type_label))}
        ${field("Zeitraum", `<b>${esc(period(a))}</b>`)}
        ${field("Arbeitstage", fmtDays(a.days))}
        ${a.overtime_minutes != null ? field("Überstundenkonto", `− ${fmtHours(a.overtime_minutes)} (kein Urlaubstag)`) : ""}
        ${a.comment ? field("Bemerkung", esc(a.comment)) : ""}
        ${field("Beantragt am", `${esc(fmtDateTime(a.created_at))}${a.created_by !== a.user_id && a.created_by_name ? `, eingetragen von ${esc(a.created_by_name)}` : ""}`)}
        ${sub ? field("Vertretung", (sub.slots || []).map((sl) => `${esc(sl.text)}: ${esc(slotWho(sl))} – ${sl.set_by_name ? `festgelegt von ${esc(sl.set_by_name)}` : esc(SUB[sl.status] || "nicht angefragt")}`).join("<br>")) : ""}
      </tbody></table>
      ${a.accounts.length ? `<h2>Urlaubskonto</h2>
        <table><thead><tr><th>Jahr</th><th class="num">Anspruch</th><th class="num">Übertrag</th><th class="num">Rest vorher</th>
          <th class="num">dieser Antrag</th><th class="num">Rest danach</th></tr></thead><tbody>
          ${a.accounts.map((x) => `<tr><td>${x.year}</td><td class="num">${fmtDays(x.entitlement)}</td><td class="num">${fmtDays(x.carried_over)}</td>
            <td class="num">${fmtDays(x.before)}</td><td class="num">${fmtDays(x.days)}</td>
            <td class="num"><b class="${x.after < 0 ? "neg" : ""}">${fmtDays(x.after)}</b></td></tr>`).join("")}</tbody></table>
        ${a.status === "beantragt" ? `<p class="muted small">„Rest danach“: Resturlaub, wenn dieser Antrag genehmigt wird.</p>` : ""}` : ""}
      ${a.status === "beantragt" && a.problems.length ? `<h2>Automatische Prüfung</h2>${problemsHtml(a.problems)}` : ""}
      <h2>Entscheidung</h2>
      <table><tbody>
        ${field("Status", a.waiting_substitute ? `<span class="badge warn">wartet auf Vertretung</span>` : statusBadge(a.status))}
        ${a.decided_by_name ? field("Entschieden von", `${esc(a.decided_by_name)}, ${esc(fmtDateTime(a.decided_at))}`) : ""}
        ${a.decision_note ? field("Kommentar", esc(a.decision_note)) : ""}
      </tbody></table>
      <div class="signatures"><div>Datum, Unterschrift Mitarbeiter/in</div><div>Datum, Unterschrift Partner/in</div></div>
    </div>`;
  $("#print").onclick = () => window.print();
}

/* Zurückziehen/Stornieren: Mitarbeitende eigene Einträge, Genehmigtes nur vor Beginn
   (Krankheit immer); Partner/Verwaltung alles. Der Server prüft dieselben Regeln. */
function canCancel(a) {
  if (!["beantragt", "genehmigt"].includes(a.status)) return false;
  if (isBoss()) return true;
  if (a.user_id !== state.me.id) return false;
  return a.status === "beantragt" || a.type_code === "krank" || a.type_code === "kind_krank" || a.start_date > todayIso();
}
function cancelDialog(a, onDone) {
  const own = a.user_id === state.me.id;
  const open = a.status === "beantragt" && own;
  const notes = [];
  if (own && a.status === "genehmigt") {
    if (a.counts_vacation) notes.push("Die Urlaubstage werden Ihrem Konto wieder gutgeschrieben.");
    if (!["krank", "kind_krank"].includes(a.type_code)) notes.push("Die Partner werden benachrichtigt, eine Genehmigung ist nicht nötig.");
  }
  openDialog({
    title: open ? "Antrag zurückziehen" : a.type_code === "urlaub" ? "Urlaub stornieren" : "Abwesenheit stornieren",
    body: `<p><b>${esc(a.type_label)}, ${esc(period(a))}</b>${own ? "" : `<br>${esc(a.user_name)}`}</p>
      ${notes.length ? `<p class="muted small">${notes.join(" ")}</p>` : ""}
      <label>Begründung ${own ? "(freiwillig)" : "(wird protokolliert)"}<input name="reason" ${own ? "" : `required minlength="3"`} maxlength="500"></label>`,
    submitLabel: open ? "Zurückziehen" : "Stornieren", danger: true,
    onSubmit: async (f) => {
      const reason = f.reason.value.trim();
      if (!own && reason.length < 3) throw new Error("Bitte kurz begründen.");
      await api("POST", `/api/absences/${a.id}/cancel`, { reason: reason || null });
      toast(open ? "Antrag zurückgezogen." : "Storniert.");
      onDone();
    },
  });
}

/* Urlaubskonto + Abwesenheiten einer Person (eigene oder – für Partner – fremde) */
async function viewVacPerson(uid) {
  const q = query();
  const year = +(q.jahr || todayIso().slice(0, 4));
  const own = uid === state.me.id;
  const [acc, list] = await Promise.all([
    api("GET", `/api/vacation/account?jahr=${year}${own ? "" : `&user_id=${uid}`}`),
    api("GET", `/api/absences?jahr=${year}${own ? "" : `&user_id=${uid}`}`),
    refreshPendingCount(),
  ]);
  const base = own ? "#/urlaub" : `#/urlaub/person/${uid}`;
  const yl = (y) => `${base}?jahr=${y}`;
  const today = todayIso();
  const expiry = acc.carryover_expires;
  app.innerHTML = `
    <h1>${own ? "Urlaub & Abwesenheit" : `Urlaub: ${esc(acc.user.display_name)}`}</h1>
    ${own ? vacationTabs("mein") : `<p><a href="#/urlaub/uebersicht">← Jahresübersicht</a></p>`}
    <div class="row" style="margin:.4rem 0 .8rem">
      <a class="btn" href="${yl(year - 1)}" aria-label="Vorjahr">‹</a><b style="min-width:4rem;text-align:center">${year}</b>
      <a class="btn" href="${yl(year + 1)}" aria-label="Folgejahr">›</a>
      <span class="spacer"></span>
      ${own ? `<button class="primary" data-new="urlaub">Urlaub beantragen</button>
               <button data-new="krank">Krankheit melden</button>
               <button data-new="">Andere Abwesenheit</button>`
            : isBoss() ? `<button class="primary" data-enter-abs data-user="${uid}" data-type="urlaub">Urlaub eintragen</button>
               <button data-enter-abs data-user="${uid}" data-type="krank">Krankheit eintragen</button>
               <button data-enter-abs data-user="${uid}" data-type="">Andere Abwesenheit</button>` : ""}
    </div>
    ${!acc.tracked ? `<div class="info">Für ${year} wird noch kein Urlaubskonto geführt (Erfassung beginnt ${esc(String(year + 1))} oder später).</div>` : ""}
    ${acc.tracked && !acc.has_vacation_days ? `<div class="hint">Im Sollzeit-Modell sind keine Urlaubstage pro Jahr hinterlegt – bitte an die Verwaltung wenden.</div>` : ""}
    <div class="grid">
      <div class="card stat"><div class="label">Anspruch ${year}</div><div class="value">${fmtDays(acc.entitlement)}</div>
        ${Math.abs(acc.entitlement - acc.entitlement_base) > 1e-5 ? `<div class="muted small">davon laut Sollzeit ${fmtDays(acc.entitlement_base)}</div>` : ""}</div>
      <div class="card stat"><div class="label">Übertrag aus ${year - 1}</div><div class="value">${fmtDays(acc.carried_over)}</div>
        ${expiry ? `<div class="muted small">${acc.carryover_expired ? `${fmtDays(acc.carryover_expired)} Tage am ${fmtDate(expiry)} verfallen`
          : acc.carryover_will_expire ? `<span class="neg">${fmtDays(acc.carryover_will_expire)} Tage verfallen am ${fmtDate(expiry)}</span>, wenn nicht genommen`
          : `bis ${fmtDate(expiry)} zu nehmen`}</div>` : ""}</div>
      <div class="card stat"><div class="label">Genommen / geplant</div><div class="value">${fmtDays(acc.taken)} <span class="muted">/ ${fmtDays(acc.planned)}</span></div>
        <div class="muted small">geplant = genehmigt, noch nicht angetreten</div></div>
      <div class="card stat"><div class="label">Resturlaub</div><div class="value ${acc.available < 0 ? "neg" : ""}">${fmtDays(acc.available)}</div>
        <div class="muted small">${acc.pending ? `beantragt: ${fmtDays(acc.pending)} · danach ${fmtDays(acc.available_after_pending)}` : "keine offenen Anträge"}</div></div>
    </div>
    ${acc.groups.length ? `<p class="muted small">Gruppen: ${acc.groups.map(esc).join(", ")}</p>` : ""}
    <div class="card table-wrap">
      <h2>Abwesenheiten ${year}</h2>
      ${list.length ? `<table><thead><tr><th>Zeitraum</th><th>Art</th><th class="num">Tage</th><th>Status</th><th>Hinweise / Entscheidung</th><th></th></tr></thead>
        <tbody>${list.map((a) => `<tr class="${["abgelehnt", "storniert"].includes(a.status) ? "off" : ""}">
          <td style="white-space:nowrap">${esc(period(a))}</td>
          <td>${esc(a.type_label)}${a.comment ? `<div class="muted small">${esc(a.comment)}</div>` : ""}</td>
          <td class="num">${fmtDays(a.days)}${a.overtime_minutes != null ? `<div class="muted small" title="vom Überstundenkonto, kein Urlaubstag">− ${fmtHours(a.overtime_minutes)}</div>` : ""}</td>
          <td>${a.waiting_substitute ? `<span class="badge warn">wartet auf Vertretung</span>` : statusBadge(a.status)}${a.created_by !== a.user_id && a.created_by_name ? `<div class="muted small">eingetragen von ${esc(a.created_by_name)}</div>` : ""}
            ${substituteHtml(a)}</td>
          <td>${a.status === "beantragt" ? problemsHtml(a.problems) : ""}
            ${a.decided_by_name ? `<div class="small">${esc(a.status === "abgelehnt" ? "Abgelehnt" : "Entschieden")} von ${esc(a.decided_by_name)} am ${esc(fmtDateTime(a.decided_at))}${a.decision_note ? `: „${esc(a.decision_note)}“` : ""}</div>` : ""}</td>
          <td style="white-space:nowrap">${["beantragt", "genehmigt"].includes(a.status) ? `<a class="small" href="#/urlaub/kalender?monat=${a.start_date.slice(0, 7)}">im Kalender</a> ` : ""}
            <a class="small" href="#/urlaub/antrag/${a.id}">drucken</a>
            ${a.waiting_substitute && (own || isBoss()) ? `<button class="link" data-resub="${a.id}">${a.substitute.status === "abgelehnt" ? "neue Vertretung anfragen" : "Vertretung ändern"}</button> ` : ""}
            ${canCancel(a) ? `<button class="danger small" data-storno="${a.id}">${a.status === "beantragt" && own ? "Zurückziehen" : "Stornieren"}</button>`
              : own && a.status === "genehmigt" ? `<div class="muted small">${a.end_date < today ? "bereits vorbei" : "bereits begonnen"} – Stornieren<br>nur über Partner oder Verwaltung</div>` : ""}</td>
        </tr>`).join("")}</tbody></table>` : `<p class="muted">Keine Einträge.</p>`}
    </div>
    ${isBoss() ? `<div class="card">
      <div class="row"><h2 style="margin:0">Abweichungen am Urlaubskonto ${year}</h2><span class="spacer"></span><button id="addadj">+ Abweichung</button></div>
      <p class="muted small">Anspruch und Übertrag werden aus den Sollzeit-Modellen berechnet. Hier nur Abweichungen eintragen:
        Resturlaub bei Einführung des Programms, vor Einführung bereits genommene Tage, Zusatzurlaub (z. B. Schwerbehinderung) oder Korrekturen.</p>
      ${acc.adjustment_list.length ? `<table><thead><tr><th>Art</th><th class="num">Tage</th><th>Begründung</th><th>von</th><th></th></tr></thead><tbody>
        ${acc.adjustment_list.map((x) => `<tr><td>${esc(x.kind_label)}</td><td class="num">${fmtDays(x.days)}</td><td>${esc(x.reason)}</td>
          <td class="muted small">${esc(x.created_by_name || "")}</td><td><button class="link danger" data-deladj="${x.id}">entfernen</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine.</p>`}
    </div>` : ""}`;
  const reload = () => viewVacPerson(uid);
  $$("[data-resub]").forEach((b) => b.onclick = () => resubDialog(list.find((x) => x.id === +b.dataset.resub), reload));
  $$("[data-new]").forEach((b) => b.onclick = () => absenceDialog({ userId: uid, type: b.dataset.new, onDone: reload }));
  $$("[data-storno]").forEach((b) => b.onclick = () => cancelDialog(list.find((x) => x.id === +b.dataset.storno), reload));
  const addadj = $("#addadj");
  if (addadj) addadj.onclick = () => openDialog({
    title: `Abweichung am Urlaubskonto ${year}`,
    body: `<div class="form-grid">
        <label>Art<select name="kind">
          <option value="startbestand">Resturlaub bei Einführung (wie Übertrag)</option>
          <option value="bereits_genommen">Vor Einführung bereits genommen</option>
          <option value="zusatz">Zusatzurlaub</option>
          <option value="korrektur">Korrektur (minus = Abzug)</option></select></label>
        <label>Tage<input name="days" inputmode="decimal" required placeholder="z. B. 5 oder 2,33"></label></div>
      <label>Begründung<input name="reason" required minlength="3"></label>`,
    onSubmit: async (f) => {
      const days = parseFloat(f.days.value.replace(",", "."));
      if (Number.isNaN(days)) throw new Error("Bitte eine Zahl angeben.");
      await api("POST", "/api/vacation/adjustments", { user_id: uid, year, kind: f.kind.value, days, reason: f.reason.value.trim() });
      reload();
    },
  });
  $$("[data-deladj]").forEach((b) => b.onclick = () => openDialog({
    title: "Abweichung entfernen?",
    body: `<label>Begründung (wird protokolliert)<input name="reason" required minlength="3"></label>`,
    submitLabel: "Entfernen", danger: true,
    onSubmit: async (f) => {
      await api("DELETE", `/api/vacation/adjustments/${b.dataset.deladj}`, { reason: f.reason.value.trim() });
      reload();
    },
  }));
}

/* Vertretung: Stand je Zeitbereich für antragstellende Person und Partner */
const SUB_SLOT = { offen: "angefragt", bestaetigt: "bestätigt", abgelehnt: "abgelehnt" };
function slotWho(sl) {
  if (sl.status === "bestaetigt" || sl.status === "abgelehnt") return sl.name || "–";
  if (sl.team) return sl.asked && sl.asked.length ? sl.asked.join(" oder ") : "offene Anfrage";
  return sl.name || (sl.status ? "–" : "niemand verfügbar");
}
function substituteHtml(a) {
  const s = a.substitute;
  if (!s || ["abgelehnt", "storniert"].includes(a.status) && s.status !== "bestaetigt") return "";
  return (s.slots || []).map((sl) => {
    const cls = sl.status === "bestaetigt" ? "pos" : sl.status === "abgelehnt" || !sl.status ? "neg" : "muted";
    const icon = sl.status === "bestaetigt" ? "✓ " : "";
    const txt = sl.status === "abgelehnt" ? `${esc(slotWho(sl))} kann nicht${sl.note ? `: „${esc(sl.note)}“` : ""}`
      : sl.status ? `${esc(slotWho(sl))} – ${sl.set_by_name ? `festgelegt von ${esc(sl.set_by_name)}` : SUB_SLOT[sl.status]}` : "niemand verfügbar";
    return `<div class="small ${cls}">${icon}Vertretung ${esc(sl.text)}: ${txt}</div>`;
  }).join("");
}

/* Auswahl der Vertretung je Zeitbereich (im Antrag und beim erneuten Anfragen).
   choices: { [key]: { v, ids, parts } } – bleibt beim erneuten Prüfen erhalten.
     v:     "" | "keep" | "all" | "multi" | "<id>"
     parts: null = eine Vertretung für den ganzen Zeitbereich, sonst frei aufgeteilt:
            [{ von, bis, v, ids, status, name … }], leeres von/bis = ab Beginn / bis Ende. */
const toMin = (t) => +t.slice(0, 2) * 60 + +t.slice(3, 5);
const fromMin = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

/* Gleiche Regel wie fits() in checks.py: 0 bzw. 1440 = ab Arbeitsbeginn bzw. bis Arbeitsende */
function slotFits(windows, [s, e], regular = false) {
  return windows.some((w) =>
    (s > 0 ? w.von <= s : w.from_start && w.von <= Math.max(e - 60, 0))
    && ((e < 1440 ? w.bis >= e : w.to_end && w.bis >= Math.min(s + 60, 1440))
      || (!regular && w.feierabend !== null)));
}
/* Ist laut Arbeitszeit jemand den ganzen Zeitraum da? Sonst geht es auch ohne Vertretung. */
const someoneRegular = (sl, span) => sl.people.some((x) => slotFits(x.windows, span, true));
const slotSpan = (sl) => (sl.von ? [toMin(sl.von), toMin(sl.bis)] : [0, 1440]);
/* Zeitraum eines Teils ohne die Mittagspause am Rand; null = ungültig oder nur Mittagspause */
function partSpan(need, sl, p) {
  const [a, b] = slotSpan(sl), [l0, l1] = need.lunch.map(toMin);
  let s = Math.max(p.von ? toMin(p.von) : a, a), e = Math.min(p.bis ? toMin(p.bis) : b, b);
  if (s >= l0 && s < l1) s = l1;
  if (e > l0 && e <= l1) e = l0;
  return e > s ? [s, e] : null;
}
const partCands = (need, sl, p) => {
  const span = partSpan(need, sl, p);
  return span ? sl.people.filter((x) => slotFits(x.windows, span)) : [];
};
/* Vorschlag beim Aufteilen: vor und nach der Mittagspause, sonst in der Mitte */
function defaultParts(need, sl) {
  const [a, b] = slotSpan(sl), [l0, l1] = need.lunch.map(toMin);
  const blank = (von, bis) => ({ von, bis, v: "", ids: [] });
  if (a < l0 && b > l1) return [blank("", need.lunch[0]), blank(need.lunch[1], "")];
  const mid = fromMin(Math.round((a + b) / 60) * 30);
  return [blank("", mid), blank(mid, "")];
}
function slotChoice(need, sl, choices) {
  let c = choices[sl.key];
  if (!c) {
    c = choices[sl.key] = { v: sl.status === "offen" ? "keep" : "", ids: [], parts: null };
    if ((sl.parts || []).length) {
      c.parts = sl.parts.map((p) => ({ ...p, von: p.von || "", bis: p.bis || "", v: p.status === "offen" ? "keep" : "", ids: [] }));
    } else if (!sl.status && !sl.candidates.length && sl.people.length) c.parts = defaultParts(need, sl);
  }
  return c;
}
/* Auswahlliste für einen Zeitbereich oder einen Teil davon; o = Auswahl, at = data-Kennung */
function subPicker(o, cands, at, before, optional) {
  if (o.v === "none" && !optional) o.v = "";
  if (o.v && !["keep", "all", "multi", "none"].includes(o.v) && !cands.some((x) => String(x.id) === o.v)) o.v = "";
  if (o.v === "multi" && cands.length < 2) o.v = "";
  o.ids = o.ids.filter((id) => cands.some((x) => x.id === id));
  if (!cands.length && o.v !== "keep") return `<div class="small neg">niemand da, der vertreten könnte – geht mit Hinweis an die Partner</div>`;
  const opt = (v, label) => `<option value="${v}" ${o.v === v ? "selected" : ""}>${esc(label)}</option>`;
  return `<select data-pick="${esc(at)}" aria-label="Vertretung" style="width:100%;max-width:100%">
      ${before && before.status === "offen" ? opt("keep", `unverändert (angefragt: ${slotWho(before)})`) : `<option value="" ${o.v === "" ? "selected" : ""} disabled>– bitte wählen –</option>`}
      ${before && before.status === "offen" && o.v === "" ? `<option value="" selected disabled>– bitte wählen –</option>` : ""}
      <optgroup label="Eine Person anfragen">${cands.map((x) => opt(String(x.id), x.name)).join("")}</optgroup>
      ${cands.length > 1 ? opt("multi", "Mehrere Personen auswählen …") : ""}
      ${cands.length ? opt("all", `Alle, die infrage kommen (${cands.length}) – wer zuerst zusagt`) : ""}
      ${optional ? opt("none", "Keine Vertretung – geht mit Hinweis an die Partner") : ""}
    </select>
    <div class="checklist" data-multi="${esc(at)}" ${o.v === "multi" ? "" : "hidden"}>${cands.map((x) =>
      `<label class="check"><input type="checkbox" data-mpick="${esc(at)}" value="${x.id}" ${o.ids.includes(x.id) ? "checked" : ""}> ${esc(x.name)}</label>`).join("")}</div>`;
}
const declinedHtml = (x) => (x.status === "abgelehnt" ? `<div class="small neg">${esc(x.name || "")} kann nicht</div>` : "");

function substituteChoiceHtml(need, choices) {
  return need ? `<div data-subbox>${substituteBoxHtml(need, choices)}</div>` : "";
}
function substituteBoxHtml(need, choices) {
  const todo = need.slots.filter((sl) => sl.status !== "bestaetigt" && sl.people.length);
  if (!todo.length && !need.slots.some((sl) => sl.status || (sl.parts || []).length)) {
    return `<div class="hint" style="margin-top:.5rem">Für diesen Antrag ist eine Vertretung nötig (${esc(need.group)}), aber in den betroffenen
      Zeiten (${esc(need.days_text)}) ist niemand da, der vertreten könnte. Der Antrag geht mit diesem Hinweis direkt an die Partner.</div>`;
  }
  const rows = need.slots.map((sl, i) => {
    if (sl.status === "bestaetigt") return `<div class="sub-slot"><b>${esc(sl.text)}</b> <span class="small pos">✓ ${esc(sl.name)} hat bestätigt</span></div>`;
    const c = slotChoice(need, sl, choices);
    if (!c.parts) {
      return `<div class="sub-slot"><div class="row"><b>${esc(sl.text)}</b><span class="spacer"></span>
          ${sl.people.length ? `<button type="button" class="link" data-split="${i}">nach Uhrzeit aufteilen</button>` : ""}</div>
        ${declinedHtml(sl)}${subPicker(c, sl.candidates, String(i), sl, !someoneRegular(sl, slotSpan(sl)))}</div>`;
    }
    const locked = c.parts.some((p) => p.status === "bestaetigt");
    const same = need.slots.filter((x) => x !== sl && x.von === sl.von && x.bis === sl.bis && x.people.length
      && x.status !== "bestaetigt" && !(x.parts || []).length);
    return `<div class="sub-slot"><div class="row"><b>${esc(sl.text)}</b><span class="spacer"></span>
        ${locked ? "" : `<button type="button" class="link" data-whole="${i}">eine Vertretung für alles</button>`}</div>
      ${c.parts.map((p, k) => (p.status === "bestaetigt"
        ? `<div class="sub-part"><span class="small pos">✓ ${esc(p.text)}: ${esc(p.name)} hat bestätigt</span></div>`
        : `<div class="sub-part"><div class="sub-times">
            <label>von<input type="time" data-time="${i}:${k}:von" value="${esc(p.von)}"></label>
            <label>bis<input type="time" data-time="${i}:${k}:bis" value="${esc(p.bis)}"></label></div>
          <div class="sub-who">${declinedHtml(p)}${partSpan(need, sl, p) ? subPicker(p, partCands(need, sl, p), `${i}:${k}`, p, !someoneRegular(sl, partSpan(need, sl, p)))
            : `<div class="small neg">Bitte eine gültige Uhrzeit angeben (Mittagspause braucht keine Vertretung).</div>`}</div>
          ${c.parts.length > 1 ? `<button type="button" class="link danger" data-delpart="${i}:${k}" aria-label="Zeitraum entfernen" title="Zeitraum entfernen">✕</button>` : ""}</div>`)).join("")}
      <div class="row small"><button type="button" class="link" data-addpart="${i}">+ weiterer Zeitraum</button>
        ${same.length && !locked ? `<button type="button" class="link" data-copyparts="${i}">Aufteilung für alle Tage übernehmen</button>` : ""}</div></div>`;
  }).join("");
  const many = todo.length > 1;
  return `<div class="card" style="margin:.6rem 0 0;padding:.7rem">
    <b>Vertretung nötig</b>
    <p class="small" style="margin:.2rem 0 .5rem">Für „${esc(need.group)}“ muss eine Vertretung bestätigen, dass sie da ist: eine Person für die ganze Zeit
      oder nach Uhrzeit aufgeteilt, z. B. vormittags und nachmittags verschiedene. Leeres „von“ heißt ab Arbeitsbeginn, leeres „bis“ bis Arbeitsende.
      Für die Mittagspause (${esc(need.lunch.join("–"))} Uhr) ist keine Vertretung nötig.
      Der Antrag wird den Partnern gemeldet, sobald alle Angefragten bestätigt haben. Partner können auch vorher genehmigen; die Vertretung gilt dann verbindlich.</p>
    ${many ? `<label class="small">Für alle Zeitbereiche gleich<select data-allslots>
      <option value="">– je Zeitbereich einzeln wählen –</option>
      <option value="all">Alle, die infrage kommen (je Zeitbereich)</option>
      ${need.candidates.length ? `<optgroup label="Eine Person für alles">${need.candidates.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join("")}</optgroup>` : ""}
    </select></label>` : ""}
    <div class="sub-slots">${rows}</div></div>`;
}
function wireSubChoice(root, choices, need) {
  const box = $("[data-subbox]", root);
  if (!box || !need) return;
  const slot = (i) => need.slots[+i];
  const choice = (i) => slotChoice(need, slot(i), choices);
  const target = (at) => { const [i, k] = at.split(":"); return k === undefined ? choice(i) : choice(i).parts[+k]; };
  const redraw = (focus) => {
    box.innerHTML = substituteBoxHtml(need, choices);
    wireSubChoice(root, choices, need);
    const el = focus && $(focus, box);
    if (el) el.focus();
  };
  const on = (attr, fn) => $$(`[data-${attr}]`, box).forEach((b) => b.onclick = () => fn(b.getAttribute(`data-${attr}`)));
  $$("select[data-pick]", box).forEach((sel) => sel.onchange = () => {
    const o = target(sel.dataset.pick);
    o.v = sel.value;
    const list = $(`[data-multi="${sel.dataset.pick}"]`, box);
    if (list) list.hidden = o.v !== "multi";
  });
  $$("input[data-mpick]", box).forEach((cb) => cb.onchange = () => {
    target(cb.dataset.mpick).ids = $$(`input[data-mpick="${cb.dataset.mpick}"]:checked`, box).map((x) => +x.value);
  });
  // Erst beim Verlassen des Feldes neu zeichnen, sonst stört es beim Tippen der Uhrzeit.
  $$("input[data-time]", box).forEach((inp) => {
    const [i, k, f] = inp.dataset.time.split(":");
    const p = choice(i).parts[+k], was = p[f];
    inp.oninput = () => {
      p[f] = inp.value;
      if (p.v === "keep") p.v = "";      // andere Uhrzeit = neue Anfrage
    };
    inp.onblur = (e) => {
      if (p[f] === was) return;
      const to = e.relatedTarget;
      // Klick auf einen Knopf oder eine Liste erst zu Ende führen, dann neu zeichnen
      const next = to && to.dataset && to.dataset.time ? `[data-time="${to.dataset.time}"]`
        : to && to.dataset && to.dataset.pick ? `[data-pick="${to.dataset.pick}"]` : null;
      setTimeout(() => { if (box.isConnected) redraw(next); }, to && to.tagName === "BUTTON" ? 250 : 0);
    };
  });
  on("split", (i) => { choice(i).parts = defaultParts(need, slot(i)); redraw(`[data-time="${i}:0:von"]`); });
  on("whole", (i) => { const c = choice(i); c.parts = null; if (c.v === "keep" && slot(i).status !== "offen") c.v = ""; redraw(`[data-pick="${i}"]`); });
  on("addpart", (i) => {
    const c = choice(i), last = c.parts[c.parts.length - 1];
    c.parts.push({ von: last.bis || "", bis: "", v: "", ids: [] });
    redraw(`[data-time="${i}:${c.parts.length - 1}:von"]`);
  });
  on("delpart", (at) => { const [i, k] = at.split(":"); choice(i).parts.splice(+k, 1); redraw(); });
  on("copyparts", (i) => {
    const from = slot(i), parts = choice(i).parts;
    need.slots.forEach((x) => {
      if (x === from || x.von !== from.von || x.bis !== from.bis || !x.people.length || x.status === "bestaetigt" || (x.parts || []).length) return;
      slotChoice(need, x, choices).parts = parts.map((p) => ({ von: p.von, bis: p.bis, v: p.v === "keep" ? "" : p.v, ids: [...p.ids] }));
    });
    redraw();
    toast("Aufteilung übernommen. Wo jemand nicht da ist, bitte neu wählen.");
  });
  const all = $("select[data-allslots]", box);
  if (all) all.onchange = () => {
    const v = all.value;
    if (!v) return;
    need.slots.forEach((sl) => {
      if (sl.status === "bestaetigt" || (sl.parts || []).length || !sl.candidates.length) return;
      if (v !== "all" && !sl.candidates.some((x) => String(x.id) === v)) return;
      Object.assign(slotChoice(need, sl, choices), { v, parts: null });
    });
    redraw();
    $("select[data-allslots]", box).value = v;
  };
}
function readSub(need, choices) {
  if (!need) return {};
  const out = [];
  const add = (key, o, text, time) => {
    if (o.v === "keep") return;
    if (!o.v) throw new Error(`Bitte für ${text} eine Vertretung wählen.`);
    if (o.v === "multi" && !o.ids.length) throw new Error(`Bitte für ${text} mindestens eine Person ankreuzen.`);
    out.push({ key, ...time, ...(o.v === "all" ? { all: true } : { ids: o.v === "multi" ? o.ids : o.v === "none" ? [] : [+o.v] }) });
  };
  for (const sl of need.slots) {
    if (sl.status === "bestaetigt") continue;
    const c = slotChoice(need, sl, choices);
    if (!c.parts) {
      if (sl.candidates.length || c.v === "keep") add(sl.key, c, sl.text, {});
      continue;
    }
    for (const p of c.parts) {
      if (p.status === "bestaetigt") continue;
      const when = `${sl.text.split(",")[0]}, ${p.von || "Beginn"}–${p.bis || "Ende"}`;
      if (!partSpan(need, sl, p)) throw new Error(`${when}: Bitte eine gültige Uhrzeit angeben.`);
      if (!partCands(need, sl, p).length && p.v !== "keep") continue;   // Lücke geht als Hinweis an die Partner
      add(sl.key, p, when, { von: p.von || null, bis: p.bis || null });
    }
  }
  return { substitute_slots: out };
}

async function resubDialog(a, onDone) {
  const { substitution: need } = await api("GET", `/api/absences/${a.id}/substitute-options`);
  const choices = {};
  const dlg = openDialog({
    title: "Vertretung anfragen",
    body: `<p>${esc(a.type_label)}, ${esc(period(a))}</p>${need ? substituteChoiceHtml(need, choices)
      : `<div class="info">Eine Vertretung ist nicht mehr nötig. Der Antrag geht direkt an die Partner.</div>`}`,
    submitLabel: need && need.slots.some((sl) => sl.people.length && sl.status !== "bestaetigt") ? "Anfragen" : "Weiter",
    onSubmit: async () => {
      const res = await api("POST", `/api/absences/${a.id}/substitute`, readSub(need, choices));
      toast(res.waiting_substitute ? "Vertretung angefragt." : "Der Antrag liegt jetzt den Partnern vor.");
      onDone();
    },
  });
  wireSubChoice(dlg, choices, need);
}

/* Vertretungsanfragen an mich – je Antrag die Zeitbereiche, die an mich gehen */
async function viewVacSubstitutions() {
  const s = await api("GET", "/api/substitutions");
  state.subCount = s.open.length;
  state.subConfirmed = s.confirmed.length;
  await refreshPendingCount();
  const slotLine = (x, sl) => `<div class="row small" style="padding:.15rem 0">
      <span>${esc(sl.text)}${sl.team ? ` <span class="muted">· an mehrere, wer zuerst zusagt</span>` : ` <span class="muted">· an Sie persönlich</span>`}</span>
      ${x.slots.length > 1 ? `<span class="spacer"></span><button class="link" data-acc="${x.id}" data-sl="${sl.id}">übernehmen</button>
        <button class="link danger" data-dec="${x.id}" data-sl="${sl.id}">kann nicht</button>` : ""}</div>`;
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("vertretung")}
    <div class="card"><h2>Anfragen an Sie</h2>
      ${s.open.length ? s.open.map((x) => `<div style="border-bottom:1px solid var(--line, #ddd);padding:.5rem 0">
        <div class="row"><div><b>${esc(x.user_name)}</b>: ${esc(x.type_label)} ${esc(period(x))}
          <div class="small">Vertretung nötig (${esc(x.group)}):</div></div>
          <span class="spacer"></span>
          <button class="go" data-acc="${x.id}">${x.slots.length > 1 ? "Alle übernehmen" : x.team ? "Ich übernehme" : "Bestätigen"}</button>
          <button class="stop" data-dec="${x.id}">${x.slots.length > 1 ? "Alle ablehnen" : x.team ? "Kann nicht" : "Ablehnen"}</button></div>
        ${x.slots.map((sl) => slotLine(x, sl)).join("")}</div>`).join("")
        : `<p class="muted">Keine offenen Anfragen.</p>`}
    </div>
    <div class="card"><h2>Ihre Vertretungen</h2>
      ${s.confirmed.length ? `<table><thead><tr><th>für</th><th>Zeiten</th><th>Stand</th></tr></thead><tbody>
        ${s.confirmed.map((x) => `<tr><td>${esc(x.user_name)}</td><td>${x.slots.map((sl) => esc(sl.text) + (sl.set_by_name ? ` <span class="muted small">· festgelegt von ${esc(sl.set_by_name)}</span>` : "")).join("<br>")}</td>
          <td>${x.status === "genehmigt" ? `<span class="badge ok">steht fest</span>` : `<span class="badge warn">liegt den Partnern vor</span>`}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine.</p>`}
    </div>`;
  const pick = (b) => {
    const x = s.open.find((y) => y.id === +b.dataset.acc || y.id === +b.dataset.dec);
    const slots = b.dataset.sl ? x.slots.filter((sl) => sl.id === +b.dataset.sl) : x.slots;
    return { x, slots, ids: b.dataset.sl ? [+b.dataset.sl] : null };
  };
  $$("[data-acc]").forEach((b) => b.onclick = () => {
    const { x, slots, ids } = pick(b);
    openDialog({
      title: "Vertretung bestätigen",
      body: `<p>Sie vertreten <b>${esc(x.user_name)}</b>:</p><ul>${slots.map((sl) => `<li>${esc(sl.text)}</li>`).join("")}</ul>
        <p class="muted small">Sobald alle Zeiten zugesagt sind, geht der Antrag an die Partner. Sie werden benachrichtigt, wenn entschieden ist.</p>`,
      submitLabel: "Bestätigen",
      onSubmit: async () => {
        await api("POST", `/api/absences/${x.id}/substitution`, { accept: true, slot_ids: ids });
        toast("Danke – Vertretung bestätigt.");
        viewVacSubstitutions();
      },
    });
  });
  $$("[data-dec]").forEach((b) => b.onclick = () => {
    const { x, slots, ids } = pick(b);
    const team = slots.some((sl) => sl.team);
    openDialog({
      title: team ? "Kann nicht vertreten" : "Vertretung ablehnen",
      body: `<p>${esc(x.user_name)}: ${slots.map((sl) => esc(sl.text)).join("; ")}</p>
        <label>Kurze Nachricht an ${esc(x.user_name)} (optional)<input name="note" maxlength="500"></label>`,
      submitLabel: "Ablehnen", danger: true,
      onSubmit: async (f) => {
        await api("POST", `/api/absences/${x.id}/substitution`, { accept: false, note: f.note.value.trim() || null, slot_ids: ids });
        toast(team ? "Erledigt – die Anfrage wird Ihnen nicht mehr angezeigt." : `Abgelehnt – ${x.user_name} wird benachrichtigt.`);
        viewVacSubstitutions();
      },
    });
  });
}

/* Beginnt eine genehmigungspflichtige Abwesenheit vor heute, erst nachfragen (häufig falsches Jahr);
   Eintragen bleibt möglich. Krankheit wird üblicherweise nachträglich erfasst: keine Rückfrage. */
async function confirmPastAbsence(body, type) {
  const today = todayIso();
  if (!type?.needs_approval || body.start_date >= today) return true;
  const span = body.start_date === body.end_date ? `am ${fmtDate(body.start_date)}`
    : `vom ${fmtDate(body.start_date)} bis ${fmtDate(body.end_date)}`;
  return await askDialog({
    title: "Datum in der Vergangenheit",
    body: `<p><b>${esc(type.label)} ${esc(span)}</b></p>
      <p>${body.end_date < today ? "Dieser Zeitraum liegt" : "Der Beginn liegt"} in der Vergangenheit. Heute ist der ${esc(fmtDate(today))}. Stimmen Datum und Jahr?</p>`,
    yes: "Ja, trotzdem eintragen", no: "Nein, Datum ändern", back: null,
  }) === true;
}

/* Dialog: Urlaub beantragen / Krankheit melden / andere Abwesenheit – mit Live-Prüfung */
/* pick = true (nur Partner/Verwaltung): Person im Dialog wählbar; userId vorbelegt oder leer.
   date: vorbelegter Tag (z. B. Klick im Kalender). */
async function absenceDialog({ userId, type, onDone, pick = false, date = null }) {
  if (!state.absenceTypes) state.absenceTypes = await api("GET", "/api/absence-types");
  const types = state.absenceTypes;
  pick = pick && isBoss();
  const people = pick ? (await api("GET", "/api/people")).filter((p) => p.active || p.id === userId) : [];
  let uid = pick ? (userId || null) : userId;
  const forOther = () => uid !== null && uid !== state.me.id;
  const t0 = types.find((t) => t.code === type);
  const tl = (t0 ? t0.label : "Abwesenheit");
  const title = pick ? `${tl} eintragen` : forOther() ? "Abwesenheit eintragen" : type === "urlaub" ? "Urlaub beantragen"
    : type === "krank" ? "Krankheit melden" : "Abwesenheit";
  const otherInfo = () => forOther() ? `Sie tragen für eine andere Person ein. ${isPartner()
    ? "Als Partner gilt der Eintrag sofort als genehmigt." : "Genehmigungspflichtige Arten gehen den Partnern zur Entscheidung zu."}` : "";
  const day = date || todayIso();
  const dlg = openDialog({
    title,
    body: `
      ${pick ? `<label>Für wen?<select name="who" required><option value="">– Person wählen –</option>${people.map((p) =>
        `<option value="${p.id}" ${p.id === uid ? "selected" : ""}>${esc(p.display_name)}${p.id === state.me.id ? " (ich)" : ""}${p.active ? "" : " (inaktiv)"}</option>`).join("")}</select></label>` : ""}
      <div class="info" id="otherinfo" ${forOther() ? "" : "hidden"}>${otherInfo()}</div>
      <label>Art<select name="type">${types.map((t) => `<option value="${esc(t.code)}" ${t.code === (t0 ? t0.code : (type || "urlaub")) ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select></label>
      <div class="form-grid">
        <label>von<input type="date" name="start" value="${day}" required></label>
        <label>bis<input type="date" name="end" value="${day}" required></label>
      </div>
      <label class="check small" style="margin:0"><input type="checkbox" name="hourly"> nicht ganztägig (Uhrzeit angeben, z. B. halber Tag)</label>
      <div class="form-grid" id="hours" hidden>
        <label><span data-stlabel>von</span><input type="time" name="st" step="300"></label>
        <label><span data-etlabel>bis</span><input type="time" name="et" step="300"></label>
      </div>
      <p class="muted small" id="hourshint" hidden></p>
      <label style="margin-top:.7rem">Bemerkung (optional)<input name="comment" maxlength="1000"></label>
      <div id="preview" class="muted small">Zeitraum wählen …</div>`,
    submitLabel: pick ? "Eintragen" : "Absenden",
    onSubmit: async (f) => {
      if (pick && !uid) throw new Error("Bitte zuerst die Person wählen.");
      const body = { ...readAbs(f), ...readSub(need, subChoices) };
      if (body._incomplete) throw new Error("Bitte bei „nicht ganztägig“ die Uhrzeiten von und bis angeben.");
      delete body._incomplete;
      if (!await confirmPastAbsence(body, types.find((t) => t.code === body.type_code))) { f.start.focus(); return false; }
      const r = await api("POST", "/api/absences", body);
      toast(r.waiting_substitute ? "Antrag gestellt – zuerst muss die Vertretung bestätigen, danach geht er an die Partner."
        : r.status === "beantragt" ? "Antrag gestellt – die Partner werden benachrichtigt."
        : forOther() ? `Eingetragen für ${r.user_name}.` : "Eingetragen.");
      state.pendingCount = undefined;
      onDone();
    },
  });
  const f = $("form", dlg);
  const readAbs = (form) => {
    const hourly = form.hourly.checked;
    const single = form.start.value === form.end.value;
    return {
      type_code: form.type.value, start_date: form.start.value, end_date: form.end.value,
      // ein Tag: von–bis; mehrere Tage: erster Tag erst ab, letzter Tag nur bis
      start_time: hourly && form.st.value ? form.st.value : null,
      end_time: hourly && form.et.value ? form.et.value : null,
      comment: form.comment.value.trim() || null, ...(forOther() ? { user_id: uid } : {}),
      ...(single && hourly && (!form.st.value || !form.et.value) ? { _incomplete: true } : {}),
    };
  };
  const syncHours = () => {
    const single = f.start.value === f.end.value;
    $("#hours", dlg).hidden = !f.hourly.checked;
    $("[data-stlabel]", dlg).textContent = single ? "von (Uhrzeit)" : "erster Tag erst ab (optional)";
    $("[data-etlabel]", dlg).textContent = single ? "bis (Uhrzeit)" : "letzter Tag nur bis (optional)";
    const hint = $("#hourshint", dlg);
    hint.hidden = !f.hourly.checked;
    hint.textContent = single ? "Die Stunden werden anteilig berechnet: z. B. 4 von 8 Sollstunden = 0,5 Tage."
      : "Leer lassen, wenn der erste bzw. letzte Tag ganz frei ist.";
  };
  const preview = $("#preview", dlg);
  let seq = 0;
  let need = null;          // Vertretung nötig? (aus der Prüfung)
  const subChoices = {};    // gewählte Vertretungen je Zeitbereich bleiben beim erneuten Prüfen erhalten
  const check = async () => {
    if (pick && !uid) { preview.className = "muted small"; preview.textContent = "Bitte die Person wählen …"; need = null; return; }
    if (!f.start.value || !f.end.value) return;
    if (f.end.value < f.start.value) f.end.value = f.start.value;
    syncHours();
    const body = readAbs(f);
    if (body._incomplete) { preview.className = "muted small"; preview.textContent = "Bitte „von“ und „bis“ angeben …"; need = null; return; }
    const my = ++seq;
    try {
      const r = await api("POST", "/api/absences/check", body);
      if (my !== seq) return;
      const t = types.find((x) => x.code === f.type.value);
      const partial = Math.abs(r.days - Math.round(r.days)) > 1e-9;
      let html = `<p><b>${fmtDays(r.days)} Arbeitstag${r.days === 1 ? "" : "e"}</b>${partial && r.minutes ? ` (${fmtHours(r.minutes)})` : ""}${t && !t.needs_approval ? " · wird ohne Genehmigung erfasst" : t ? " · braucht Genehmigung durch einen Partner" : ""}</p>`;
      if (r.errors.length) html += r.errors.map((e) => `<div class="error">${esc(e)}</div>`).join("");
      else {
        if (t && !t.credits_target) html += `<div class="small">${overtimeText(r.minutes)}</div>`;
        if (t && t.counts_vacation) {
          html += Object.entries(r.after || {}).map(([y, a]) =>
            `<div class="small">Resturlaub ${esc(y)} nach diesem Antrag: <b class="${a.available < 0 ? "neg" : ""}">${fmtDays(a.available)}</b> Tage${a.will_expire
              ? ` (davon ${fmtDays(a.will_expire)} aus dem Vorjahr, verfallen am ${esc(fmtDate(a.expires))})` : ""}</div>`).join("");
        }
        html += r.problems.length ? `<div style="margin-top:.4rem"><b>Automatische Prüfung:</b></div>${problemsHtml(r.problems)}`
          : `<div class="small pos" style="margin-top:.4rem">✓ Keine Problempunkte gefunden.</div>`;
      }
      need = r.errors.length ? null : r.substitution || null;
      html += substituteChoiceHtml(need, subChoices);
      preview.className = "";
      preview.innerHTML = html;
      wireSubChoice(preview, subChoices, need);
    } catch (e) { if (my === seq) { preview.className = "error"; preview.textContent = e.message; } }
  };
  ["type", "start", "end", "hourly", "st", "et"].forEach((n) => f[n].addEventListener("change", check));
  if (pick) {
    f.who.addEventListener("change", () => {
      uid = f.who.value ? +f.who.value : null;
      const box = $("#otherinfo", dlg);
      box.hidden = !forOther();
      box.textContent = otherInfo();
      Object.keys(subChoices).forEach((k) => delete subChoices[k]);   // Vertretung hängt an der Person
      check();
    });
    if (!uid) f.who.focus();
    else f.type.focus();
  }
  check();
}

/* Partner/Verwaltung: Knöpfe mit data-enter-abs öffnen überall den Eintragen-Dialog mit Personenauswahl.
   data-user, data-type, data-date belegen vor. */
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-enter-abs]");
  if (!b || !state.me || !isBoss()) return;
  e.preventDefault();
  absenceDialog({ pick: true, userId: b.dataset.user ? +b.dataset.user : null, type: b.dataset.type || "",
    date: b.dataset.date || null, onDone: () => route() });
});

/* Partner: offene Anträge entscheiden */
async function viewVacPending() {
  const all = await api("GET", "/api/absences/pending");
  const list = all.filter((a) => !a.waiting_substitute);
  const waiting = all.filter((a) => a.waiting_substitute);
  state.pendingCount = list.length;
  const declined = (a) => (a.substitute?.slots || []).some((sl) => sl.status === "abgelehnt");
  const card = (a) => {
    const accs = Object.entries(a.after || {});
    const nProb = a.problems.filter((p) => p.level === "problem").length;
    return `<div class="card">
      <div class="row"><h2 style="margin:0">${esc(a.user_name)}: ${esc(a.type_label)}</h2>
        <span class="badge ${nProb ? "warn" : "ok"}">${nProb ? `${nProb} Problempunkt${nProb > 1 ? "e" : ""}` : "keine Problempunkte"}</span>
        <span class="spacer"></span><span class="muted small">beantragt ${esc(fmtDateTime(a.created_at))}</span></div>
      <p style="margin:.5rem 0"><b>${esc(period(a))}</b> · ${fmtDays(a.days)} Arbeitstag${a.days === 1 ? "" : "e"}
        ${a.overtime_minutes != null ? ` · ${overtimeText(a.overtime_minutes)}` : ""}
        ${accs.map(([y, x]) => ` · Resturlaub ${esc(y)} nach Genehmigung: <b class="${x.available < 0 ? "neg" : ""}">${fmtDays(x.available)}</b>${x.will_expire
          ? ` <span class="muted small">(davon ${fmtDays(x.will_expire)} aus dem Vorjahr, verfallen am ${esc(fmtDate(x.expires))})</span>` : ""}`).join("")}</p>
      ${a.comment ? `<p class="muted">„${esc(a.comment)}“</p>` : ""}
      ${a.errors.length ? a.errors.map((e) => `<div class="error">${esc(e)}</div>`).join("") : ""}
      ${problemsHtml(a.problems)}
      ${declined(a) ? substituteHtml(a) : ""}
      <div class="row" style="margin-top:.6rem">
        ${a.can_decide ? `${a.can_approve ? `<button class="go" data-approve="${a.id}">Genehmigen</button>` : ""}<button class="stop" data-reject="${a.id}">Ablehnen</button>`
          : `<span class="muted small">${a.user_id === state.me.id ? "Eigener Antrag – entscheidet ein anderer Partner." : "Entscheidung nur durch Partner."}</span>`}
        ${a.waiting_substitute ? `<button data-resub="${a.id}">${declined(a) ? "Neue Vertretung anfragen" : "Vertretung ändern"}</button>` : ""}
        <span class="spacer"></span><a href="#/urlaub/antrag/${a.id}">Drucken / PDF</a>
        <a href="#/urlaub/kalender?monat=${a.start_date.slice(0, 7)}">Kalender ansehen</a>
        <a href="#/urlaub/person/${a.user_id}?jahr=${a.start_date.slice(0, 4)}">Urlaubskonto</a>
      </div></div>`;
  };
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("antraege")}
    ${list.length ? list.map(card).join("") : `<div class="card"><p class="muted">Keine Anträge, bei denen nur noch Ihre Entscheidung fehlt.</p></div>`}
    ${waiting.length ? `<h2>Warten noch auf die Vertretung (${waiting.length})</h2>
      <p class="muted small">Diese Anträge können Partner schon jetzt genehmigen. Die angefragte Vertretung gilt dann verbindlich, als hätte sie selbst zugesagt. Hat die Vertretung abgelehnt, bitte zuerst eine andere anfragen.</p>
      ${waiting.map(card).join("")}` : ""}`;
  const decide = (id, approve) => {
    const a = all.find((x) => x.id === id);
    const open = approve ? a.open_substitutes : [];
    const dlg = openDialog({
      title: approve ? "Antrag genehmigen" : "Antrag ablehnen",
      body: `<p>${esc(a.user_name)}: ${esc(a.type_label)}, ${esc(period(a))}</p>
        ${approve && a.problems.some((p) => p.level === "problem") ? `<div class="hint">Es bestehen Problempunkte – bitte bewusst entscheiden.</div>` : ""}
        ${open.length ? `<div class="info">Die Vertretung hat noch nicht geantwortet. Mit der Genehmigung gilt sie verbindlich, als hätte sie selbst zugesagt.</div>
          ${open.map((o) => `<label>Vertretung ${esc(o.text)}${o.people.length ? `<select name="sub" data-slot="${o.slot_id}">
            ${o.people.length > 1 ? `<option value="">– bitte wählen –</option>` : ""}
            ${o.people.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join("")}</select>`
            : `<div class="error">${esc(o.asked.join(" / "))} ist selbst nicht da. Bitte zuerst eine andere Vertretung anfragen.</div>`}</label>`).join("")}` : ""}
        <label>Kommentar an ${esc(a.user_name)} ${approve ? "(optional)" : "(Pflicht bei Ablehnung)"}<textarea name="note" rows="3" maxlength="1000"></textarea></label>`,
      submitLabel: approve ? "Genehmigen" : "Ablehnen", danger: !approve,
      onSubmit: async (f) => {
        if (!approve && f.note.value.trim().length < 3) throw new Error("Bitte die Ablehnung kurz begründen.");
        const picks = $$("select[data-slot]", f);
        if (picks.some((s) => !s.value)) throw new Error("Bitte für jede Zeit auswählen, wer die Vertretung übernimmt.");
        const substitutes = picks.map((s) => ({ slot_id: +s.dataset.slot, user_id: +s.value }));
        await api("POST", `/api/absences/${id}/decision`, { approve, note: f.note.value.trim() || null, substitutes });
        if (approve) state.calMonth = a.start_date.slice(0, 7);   // „Kalender“ zeigt dann diesen Monat
        toast(approve ? "Genehmigt – im Kalender eingetragen, die Person wird benachrichtigt."
          : "Abgelehnt – die Person wird benachrichtigt.");
        viewVacPending();
      },
    });
    // Mehrere Zeiten: Eine Auswahl wird für die noch leeren übernommen, soweit die Person dort auch kann.
    const picks = $$("select[data-slot]", dlg);
    picks.forEach((s) => s.onchange = () => picks.forEach((o) => {
      if (!o.value && [...o.options].some((x) => x.value === s.value)) o.value = s.value;
    }));
  };
  $$("[data-approve]").forEach((b) => b.onclick = () => decide(+b.dataset.approve, true));
  $$("[data-reject]").forEach((b) => b.onclick = () => decide(+b.dataset.reject, false));
  $$("[data-resub]").forEach((b) => b.onclick = () => resubDialog(all.find((x) => x.id === +b.dataset.resub), viewVacPending));
}

/* Partner: Jahresübersicht aller Personen */
async function viewVacOverview() {
  const year = +(query().jahr || todayIso().slice(0, 4));
  const [list] = await Promise.all([api("GET", `/api/vacation/overview?jahr=${year}`), refreshPendingCount()]);
  const sum = (k) => list.reduce((a, u) => a + (u[k] || 0), 0);
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("uebersicht")}
    <div class="row" style="margin-bottom:.8rem">
      <a class="btn" href="#/urlaub/uebersicht?jahr=${year - 1}">‹</a><b style="min-width:4rem;text-align:center">${year}</b>
      <a class="btn" href="#/urlaub/uebersicht?jahr=${year + 1}">›</a><span class="spacer"></span><button id="print">Drucken</button>
      <a class="btn" href="/api/vacation/overview.pdf?jahr=${year}" download>PDF herunterladen</a></div>
    <div class="card table-wrap"><table>
      <thead><tr><th>Name</th><th class="num">Anspruch</th><th class="num">Übertrag</th><th class="num">genommen</th>
        <th class="num">geplant</th><th class="num">beantragt</th><th class="num">Rest</th><th class="num hide-sm">Rest nach Anträgen</th>
        <th class="num hide-sm">Krank</th><th class="hide-sm">Sonstiges</th></tr></thead>
      <tbody>${list.map((u) => `<tr class="clickable" data-user="${u.id}">
        <td><b>${esc(u.display_name)}</b>${u.role === "partner" ? ` <span class="badge">Partner</span>` : ""}
          ${!u.has_vacation_days ? ` <span class="badge warn" title="Im Sollzeit-Modell fehlen die Urlaubstage">kein Anspruch hinterlegt</span>` : ""}
          ${u.open_requests ? ` <span class="badge warn">${u.open_requests} offen</span>` : ""}</td>
        <td class="num">${fmtDays(u.entitlement)}</td>
        <td class="num">${fmtDays(u.carried_over)}${u.carryover_will_expire ? `<div class="small neg" title="verfällt am ${esc(fmtDate(u.carryover_expires))}">${fmtDays(u.carryover_will_expire)} verf. ${esc(fmtDate(u.carryover_expires).slice(0, 6))}</div>` : ""}</td>
        <td class="num">${fmtDays(u.taken)}</td>
        <td class="num">${fmtDays(u.planned)}</td>
        <td class="num">${u.pending ? fmtDays(u.pending) : "–"}</td>
        <td class="num"><b class="${u.available < 0 ? "neg" : ""}">${fmtDays(u.available)}</b></td>
        <td class="num hide-sm ${u.available_after_pending < 0 ? "neg" : ""}">${fmtDays(u.available_after_pending)}</td>
        <td class="num hide-sm">${u.other_days.krank ? fmtDays(u.other_days.krank) : "–"}</td>
        <td class="hide-sm small">${Object.entries(u.other_days).filter(([k]) => k !== "krank").map(([k, v]) =>
          `${esc((state.absenceTypes || []).find((t) => t.code === k)?.label || k)}: ${fmtDays(v)}`).join("<br>")}</td>
      </tr>`).join("")}</tbody>
      <tfoot><tr><th>Summe</th><th class="num">${fmtDays(sum("entitlement"))}</th><th class="num">${fmtDays(sum("carried_over"))}</th>
        <th class="num">${fmtDays(sum("taken"))}</th><th class="num">${fmtDays(sum("planned"))}</th><th class="num">${fmtDays(sum("pending"))}</th>
        <th class="num">${fmtDays(sum("available"))}</th><th class="hide-sm"></th><th class="hide-sm"></th><th class="hide-sm"></th></tr></tfoot>
    </table>
    <p class="muted small">Alle Angaben in Arbeitstagen der jeweiligen Person. „Genommen“ = genehmigt bis heute, „geplant“ = genehmigt ab morgen.
      Krankheitstage im Urlaub werden nicht als Urlaub gezählt. Klick auf eine Zeile öffnet das Urlaubskonto.</p></div>`;
  if (!state.absenceTypes) api("GET", "/api/absence-types").then((t) => { state.absenceTypes = t; }).catch(() => {});
  $("#print").onclick = () => window.print();
  $$("[data-user]").forEach((tr) => tr.onclick = () => { location.hash = `#/urlaub/person/${tr.dataset.user}?jahr=${year}`; });
}

/* Resturlaub: Hinweis auf den Verfall (nur Partner) */
async function viewVacExpiry() {
  if (!isPartner()) { app.innerHTML = `<div class="error">Nur für Partner.</div>`; return; }
  const year = +(query().jahr || todayIso().slice(0, 4));
  const [r] = await Promise.all([api("GET", `/api/vacation/expiry?jahr=${year}`), refreshPendingCount()]);
  const exp = r.expiry ? fmtDate(r.expiry) : null;
  const locked = !exp || r.deadline_passed;
  const open = r.items.filter((x) => !x.decision && x.open > 0);
  const status = (x) => x.decision === "hinweisen"
    ? `<span class="badge ok">hingewiesen</span><div class="muted small">am ${esc(fmtDateTime(x.notified_at))} von ${esc(x.decided_by_name || "?")}</div>`
    : x.decision === "nicht_melden"
      ? `<span class="badge">nicht melden</span><div class="muted small">verfällt nicht · ${esc(fmtDateTime(x.decided_at))} ${esc(x.decided_by_name || "")}</div>`
      : x.open > 0 ? `<span class="badge warn">offen</span>` : `<span class="muted small">nichts offen</span>`;
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("resturlaub")}
    <div class="row" style="margin-bottom:.8rem">
      <a class="btn" href="#/urlaub/resturlaub?jahr=${year - 1}">‹</a><b style="min-width:4rem;text-align:center">${year}</b>
      <a class="btn" href="#/urlaub/resturlaub?jahr=${year + 1}">›</a></div>
    <div class="card">
      <h2>Resturlaub aus ${year - 1}</h2>
      <p class="muted small">${exp ? `Resturlaub verfällt am <b>${esc(exp)}</b> nur bei Personen, die Sie hier darauf hinweisen.
        „Hinweisen“ schickt der Person sofort eine Meldung im Programm; der Zeitpunkt wird gespeichert.
        Bei „nicht melden“ verfällt der Resturlaub nicht. Ein Hinweis lässt sich nicht zurücknehmen.`
        : `In den Einstellungen ist kein Verfall-Stichtag eingetragen – Resturlaub verfällt nicht.`}</p>
      ${r.deadline_passed ? `<div class="hint">Der Stichtag ist vorbei. Hinweise sind für ${year} nicht mehr möglich; ohne Hinweis ist nichts verfallen.</div>` : ""}
      ${!locked && open.length ? `<div class="row" style="margin:.6rem 0">
        <button class="primary" id="allnotify">Alle benachrichtigen (${open.length})</button>
        <button id="allskip">Alle nicht melden (${open.length})</button></div>` : ""}
      ${r.items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>Name</th><th class="num">Übertrag</th><th class="num">davon genommen/verplant</th>
          <th class="num">offen</th><th>Stand</th><th></th></tr></thead>
        <tbody>${r.items.map((x) => `<tr>
          <td><a href="#/urlaub/person/${x.user_id}?jahr=${year}"><b>${esc(x.display_name)}</b></a></td>
          <td class="num">${fmtDays(x.carried_over)}</td>
          <td class="num">${fmtDays(x.carryover_used)}</td>
          <td class="num"><b>${fmtDays(x.open)}</b></td>
          <td>${status(x)}</td>
          <td style="white-space:nowrap">${!locked && x.decision !== "hinweisen" && x.open > 0
            ? `<button class="small" data-dec="hinweisen" data-uid="${x.user_id}">Hinweisen</button>
               ${x.decision !== "nicht_melden" ? `<button class="small" data-dec="nicht_melden" data-uid="${x.user_id}">Nicht melden</button>` : ""}` : ""}</td>
        </tr>`).join("")}</tbody></table></div>`
        : `<p class="muted">Niemand hat Resturlaub aus ${year - 1}.</p>`}
    </div>`;
  const send = async (items, msg) => {
    await api("POST", "/api/vacation/expiry", { year, items });
    toast(msg); viewVacExpiry();
  };
  const ask = (decision, list) => openDialog({
    title: decision === "hinweisen" ? "Alle benachrichtigen?" : "Alle nicht melden?",
    body: `<p>${decision === "hinweisen"
      ? `${list.length} Person(en) bekommen jetzt eine Meldung, dass ihr Resturlaub am ${esc(exp)} verfällt.`
      : `Bei ${list.length} Person(en) verfällt der Resturlaub nicht. Sie können später noch einzeln hinweisen (bis ${esc(exp)}).`}</p>
      <p class="muted small">${list.map((x) => esc(x.display_name)).join(", ")}</p>`,
    submitLabel: decision === "hinweisen" ? "Benachrichtigen" : "Nicht melden",
    onSubmit: () => send(list.map((x) => ({ user_id: x.user_id, decision })),
      decision === "hinweisen" ? "Hinweise verschickt." : "Gespeichert – kein Verfall."),
  });
  const an = $("#allnotify"); if (an) an.onclick = () => ask("hinweisen", open);
  const as = $("#allskip"); if (as) as.onclick = () => ask("nicht_melden", open);
  $$("[data-dec]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    try {
      await send([{ user_id: +b.dataset.uid, decision: b.dataset.dec }],
        b.dataset.dec === "hinweisen" ? "Hinweis verschickt." : "Gespeichert – kein Verfall.");
    } catch (e) { toast(e.message, "error"); b.disabled = false; }
  });
}

/* Abwesenheitskalender (Monat) */
const CAL_CLASS = { urlaub: "c-urlaub", krank: "c-krank", kind_krank: "c-krank", sonderurlaub: "c-sonder",
  fortbildung: "c-fortb", ueberstundenabbau: "c-gleit", abwesend: "c-abw" };
const CAL_SHORT = { urlaub: "U", krank: "K", kind_krank: "KK", sonderurlaub: "S", fortbildung: "F", ueberstundenabbau: "G", abwesend: "A" };
/* Kürzel „V“: Die Person vertritt an diesem Tag jemanden (gestrichelt, solange der Urlaub nicht genehmigt ist). */
const calSub = (subs) => !subs ? "" : `<span class="cal-cell c-vertr ${subs.every((s) => s.s === "beantragt") ? "pending" : ""}"
  title="${esc(subs.map((s) => `vertritt ${s.name}${s.z ? `, ${s.z}` : ""}${s.s === "beantragt" ? " (Urlaub noch nicht genehmigt)" : ""}`).join("; "))}">V</span>`;
async function viewVacCalendar() {
  // ohne Monatsangabe: zuletzt angesehener Monat bzw. Monat der letzten Genehmigung
  const month = query().monat || state.calMonth || todayIso().slice(0, 7);
  state.calMonth = month;
  const boss = isBoss();
  const [cal] = await Promise.all([api("GET", `/api/vacation/calendar?monat=${month}`), refreshPendingCount()]);
  const today = todayIso();
  const link = (m) => `#/urlaub/kalender?monat=${m}`;
  const byId = new Map(cal.users.map((u) => [u.id, u]));
  const legend = (cal.full ? ["urlaub", "krank", "sonderurlaub", "fortbildung", "ueberstundenabbau"] : ["urlaub", "abwesend"])
    .map((k) => `<span class="cal-cell ${CAL_CLASS[k]}">${CAL_SHORT[k]}</span> ${k === "abwesend" ? "abwesend" : esc((state.absenceTypes || []).find((t) => t.code === k)?.label || k)}`).join(" &nbsp; ");
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("kalender")}
    <div class="row" style="margin-bottom:.8rem">
      <a class="btn" href="${link(shiftMonth(month, -1))}">‹</a><b style="min-width:9rem;text-align:center">${monthLabel(month)}</b>
      <a class="btn" href="${link(shiftMonth(month, 1))}">›</a><a class="btn" href="${link(today.slice(0, 7))}">Heute</a>
      <span class="spacer"></span><button id="print">Drucken</button>
      <a class="btn" href="/api/vacation/calendar.pdf?monat=${month}" download>PDF herunterladen</a></div>
    <div class="card table-wrap"><table class="cal">
      <thead><tr><th>Name</th>${cal.days.map((d) => `<th class="${d.weekday >= 5 || d.holiday ? "we" : ""} ${d.date === today ? "today" : ""}"
        title="${esc(d.holiday || d.special || "")}">${WD[(d.weekday + 1) % 7].slice(0, 2)}<br>${+d.date.slice(8)}${d.special && !d.holiday ? `<br><span class="cal-cell c-kanzlei" style="min-width:0">★</span>` : ""}</th>`).join("")}</tr></thead>
      ${cal.groups.map((g) => `<tbody class="${g.own ? "own-group" : ""}">
      <tr class="group"><th colspan="${cal.days.length + 1}" scope="rowgroup"><span>${esc(g.name)}${g.own ? ` <span class="badge">eigene Gruppe</span>` : ""}</span></th></tr>
      ${g.user_ids.map((id) => byId.get(id)).map((u) => `<tr><td class="name">${boss ? `<a href="#/urlaub/person/${u.id}?jahr=${month.slice(0, 4)}">${esc(u.display_name)}</a>` : esc(u.display_name)}</td>${cal.days.map((d) => {
        const c = u.cells[d.date];
        const work = u.workdays.includes(d.date);
        const sp = (u.specials || {})[d.date];
        const v = calSub(u.subs[d.date]);
        if (!c && sp) return `<td class="${d.date === today ? "today" : ""}"><span class="cal-cell c-kanzlei"
          title="${esc(sp.l)}${sp.h ? " – halber Tag" : " – frei"}">★${sp.h ? "½" : ""}</span>${v}</td>`;
        if (!c) return work && boss
          ? `<td class="add ${d.date === today ? "today" : ""}" data-enter-abs data-user="${u.id}" data-date="${d.date}" data-type="urlaub"
              title="${esc(u.display_name)}, ${esc(fmtDate(d.date))}: Abwesenheit eintragen">${v}</td>`
          : `<td class="${work || v ? "" : "we"} ${d.date === today ? "today" : ""}">${v}</td>`;
        return `<td class="${d.date === today ? "today" : ""} ${c.id ? "own" : ""}" ${c.id ? `data-own-abs="${c.id}"` : ""}><span class="cal-cell ${CAL_CLASS[c.t] || "c-abw"} ${c.s === "beantragt" ? "pending" : ""}"
          title="${esc(c.l)}${c.s === "beantragt" ? " (beantragt)" : ""}${c.z ? ` – ${esc(c.z)}` : c.h ? " – halber Tag" : ""}${c.v ? ` – Vertretung: ${esc(c.v)}` : ""}${c.id ? " – anklicken zum Stornieren" : ""}">${CAL_SHORT[c.t] || "A"}${c.h ? "½" : ""}</span>${v}</td>`;
      }).join("")}</tr>`).join("")}</tbody>`).join("")}</table>
    <p class="small">${legend} &nbsp; <span class="cal-cell c-vertr">V</span> vertritt jemanden${cal.days.some((d) => d.special && !d.holiday) ? ` &nbsp; <span class="cal-cell c-kanzlei">★</span> Sondertag der Kanzlei (${cal.days.filter((d) => d.special && !d.holiday).map((d) => `${+d.date.slice(8)}. ${esc(d.special)}${d.special_factor > 0 ? " ½" : ""}`).join(", ")})` : ""} &nbsp; ${cal.full ? `<span class="cal-cell c-urlaub pending">U</span> beantragt (gestrichelt)` : ""}</p>
    ${cal.substitutions.length ? `<h3>Vertretungen in diesem Monat</h3>
    <ul class="cal-subs">${cal.substitutions.map((s) => `<li><b>${esc(s.name)}</b> vertritt ${esc(s.absent_name)}: ${esc(s.when)}${s.s === "beantragt" ? ` <span class="badge">Urlaub noch nicht genehmigt</span>` : ""}</li>`).join("")}</ul>` : ""}
    <p class="muted small">Nach Gruppen gegliedert, die eigene zuerst. Wer in mehreren Gruppen ist, steht in jeder davon.
      Eigenen Urlaub stornieren: auf den Eintrag klicken. ${cal.full ? `Alle Personen. Graue Felder: Wochenende, Feiertag oder kein Arbeitstag der Person.${boss
      ? " Klick auf ein leeres Feld trägt für diese Person an diesem Tag Urlaub, Krankheit o. Ä. ein; Klick auf den Namen öffnet das Urlaubskonto." : ""}`
      : "Alle Personen. Bei anderen stehen nur genehmigte Abwesenheiten, ohne Grund (Urlaub oder abwesend). Graue Felder: Wochenende, Feiertag oder kein Arbeitstag der Person."}
      ${cal.hidden_groups.length ? `<br><b>${cal.full ? "Für Mitarbeitende ausgeblendet" : "Hier nicht aufgeführt"}:</b> ${cal.hidden_groups.map(esc).join(", ")}.` : ""}</p></div>`;
  if (!state.absenceTypes) api("GET", "/api/absence-types").then((t) => { state.absenceTypes = t; }).catch(() => {});
  $("#print").onclick = () => window.print();
  $$("[data-own-abs]").forEach((td) => td.onclick = async () => {
    try {
      const a = (await api("GET", "/api/absences")).find((x) => x.id === +td.dataset.ownAbs);
      if (a && canCancel(a)) cancelDialog(a, refreshVacCalendar);
      else toast("Bereits begonnen – Stornieren ist nur über Partner oder Verwaltung möglich.");
    } catch (ex) { toast(ex.message); }
  });
  // Entscheidungen aus einem anderen Fenster (z. B. Partner genehmigt) ohne Neuladen übernehmen
  startTimer(() => { if (!document.hidden && !$("#dialog")?.open) refreshVacCalendar(); }, 60000);
}
function refreshVacCalendar() {
  if (state.me && !state.me.must_change_password && (location.hash.slice(1).split("?")[0] || "") === "/urlaub/kalender") viewVacCalendar().catch(() => {});
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshVacCalendar(); });

/* Nur Partner: kanzleiweite Sondertage pflegen */
/* Urlaub-Start: Urlaubsstände aller Personen bei Einführung auf einmal übernehmen. */
function parseDaysInput(v, label) {
  const t = String(v || "").trim().replace(",", ".");
  if (!t) return null;
  const x = Number(t);
  if (!Number.isFinite(x)) throw new Error(`${label}: „${v}“ ist keine Zahl.`);
  if (Math.abs(Math.round(x * 100) / 100 - x) > 1e-9) throw new Error(`${label}: bitte höchstens zwei Nachkommastellen (z. B. 2,33).`);
  return x;
}
// Eingaben haben zwei Nachkommastellen, gerechnet wird genau: Kleineres ist keine Abweichung.
const sameDays = (a, b) => Math.abs(a - b) < 0.005;
async function viewVacStart(jahr) {
  const thisYear = new Date().getFullYear();
  const year = jahr || thisYear;
  const data = await api("GET", `/api/vacation/start?jahr=${year}`);
  const rows = data.rows;
  const dv = (x) => (x === null || x === undefined || x === 0 ? "" : fmtDays(x));
  const val = (r) => ({
    dpy: r.days_per_year === null ? "" : fmtDays(r.days_per_year),
    carry: dv(r.carried_over), taken: dv(r.taken_before), open: r.saved ? fmtDays(r.open_at_start) : "",
  });
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("start")}
    <div class="card">
      <h2>Urlaubsstände bei Einführung übernehmen</h2>
      <p>Je Person die Werte aus Ihrer bisherigen Liste eintragen. Die <b>Urlaubstage pro Jahr</b> werden im Sollzeit-Modell
        hinterlegt und gelten damit automatisch auch ab dem 01.01.${year + 1} – ein neues Modell ist nicht nötig.
        Das Programm prüft: Übertrag + Anspruch ${year} − genommen = noch offen.</p>
      <div class="row" style="margin-bottom:.6rem">
        <label style="margin:0">Jahr<select id="year">${[thisYear - 1, thisYear].map((y) => `<option ${y === year ? "selected" : ""}>${y}</option>`).join("")}</select></label>
        <label style="margin:0">Urlaubstage pro Jahr für alle<input id="all" inputmode="decimal" style="max-width:7rem" placeholder="z. B. 30"></label>
        <button type="button" id="applyall">für alle übernehmen</button>
      </div>
      <form id="bulk">
        <div class="table-wrap"><table><thead><tr><th>Name</th><th>Urlaubstage pro Jahr<br><span class="muted small">gilt auch ab ${year + 1}</span></th>
          <th>Übertrag aus ${year - 1}</th><th>${year} vor Programmstart genommen</th><th>Noch offen ${year}<br><span class="muted small">laut bisheriger Liste</span></th>
          <th>Prüfung</th><th>Jetzt verfügbar<br><span class="muted small">inkl. im Programm erfasst</span></th></tr></thead>
          <tbody>${rows.map((r) => {
            const v = val(r), dis = r.has_schedule ? "" : "disabled";
            return `<tr data-u="${r.user_id}"><td><b>${esc(r.display_name)}</b>${r.role === "partner" ? ` <span class="muted small">Partner</span>` : ""}
                ${r.months < 12 ? `<div class="muted small">${r.months} von 12 Monaten beschäftigt – Anspruch ${year} anteilig</div>` : ""}
                ${r.has_schedule ? "" : `<div class="error small">Noch kein Sollzeit-Modell – bitte zuerst unter Verwaltung › Personen eintragen.</div>`}</td>
              <td><input name="dpy" inputmode="decimal" value="${esc(v.dpy)}" style="max-width:6rem" ${dis}></td>
              <td>${r.carry_from_program ? `<span class="num">${fmtDays(r.carried_over)}</span><div class="muted small">aus dem Programm</div>`
                : `<input name="carry" inputmode="decimal" value="${esc(v.carry)}" placeholder="0" style="max-width:6rem" ${dis}>`}</td>
              <td><input name="taken" inputmode="decimal" value="${esc(v.taken)}" placeholder="0" style="max-width:6rem" ${dis}>
                <div class="muted small">bis ${esc(fmtDate(isoMinusDay(r.tracking_start)))}</div></td>
              <td><input name="open" inputmode="decimal" value="${esc(v.open)}" placeholder="optional" style="max-width:6rem" ${dis}></td>
              <td class="pruefung small"></td>
              <td class="num">${r.has_schedule ? fmtDays(r.available) : "–"}${r.in_program ? `<div class="muted small">seit Start ${fmtDays(r.in_program)} erfasst</div>` : ""}</td></tr>`;
          }).join("")}</tbody></table></div>
        <label>Begründung (für das Änderungsprotokoll, optional)<input name="reason" placeholder="z. B. Übernahme aus Excel-Liste, Stand 30.11."></label>
        <div class="error" hidden></div>
        <button class="primary">Speichern</button>
      </form>
      <p class="muted small">Gespeichert werden nur geänderte Zeilen; jede Änderung steht mit altem und neuem Stand im Änderungsprotokoll.
        Erneutes Speichern ersetzt die früheren Werte dieser Seite. Der Übertrag wird wie Resturlaub behandelt: Er verfällt zum Stichtag
        nur, wenn ein Partner die Person unter „Resturlaub“ darauf hingewiesen hat.</p>
    </div>`;
  const byId = Object.fromEntries(rows.map((r) => [r.user_id, r]));
  const read = (tr) => {
    const r = byId[tr.dataset.u], n = r.display_name, g = (k) => $(`input[name=${k}]`, tr);
    return {
      dpy: parseDaysInput(g("dpy").value, `${n}, Urlaubstage pro Jahr`),
      carry: r.carry_from_program ? r.carried_over : (parseDaysInput(g("carry").value, `${n}, Übertrag`) || 0),
      taken: parseDaysInput(g("taken").value, `${n}, genommen`) || 0,
      open: parseDaysInput(g("open").value, `${n}, noch offen`),
    };
  };
  // rechnerisch offen = Übertrag + Anspruch (anteilig) + sonstige Korrekturen − genommen
  const expected = (r, x) => x.carry + r.months * (x.dpy || 0) / 12 + r.other_adjustments - x.taken;
  const check = (tr) => {
    const r = byId[tr.dataset.u], cell = $(".pruefung", tr);
    if (!r.has_schedule) { cell.innerHTML = ""; return null; }
    let x;
    try { x = read(tr); } catch (ex) { cell.innerHTML = `<span class="badge bad">Eingabe prüfen</span>`; return null; }
    if (x.dpy === null) { cell.innerHTML = `<span class="muted">Urlaubstage fehlen</span>`; return null; }
    const e = expected(r, x);
    const extra = r.other_adjustments ? `<div class="muted">inkl. sonstige Korrekturen ${fmtDays(r.other_adjustments)}</div>` : "";
    if (x.open === null) cell.innerHTML = `rechnerisch offen: <b>${fmtDays(e)}</b>${extra}`;
    else if (sameDays(x.open, e)) cell.innerHTML = `<span class="badge ok">stimmt</span>${extra}`;
    else {
      const d = x.open - e, booked = r.deviation_booked !== 0 && sameDays(d, r.deviation_booked);
      cell.innerHTML = `<span class="badge ${booked ? "ok" : "warn"}">Abweichung ${d > 0 ? "+" : "−"}${fmtDays(Math.abs(d))}</span>
        <div class="muted">rechnerisch ${fmtDays(e)}${booked ? " – als Korrektur gebucht" : ""}</div>${extra}`;
    }
    return { x, e };
  };
  $$("tr[data-u]").forEach((tr) => { check(tr); $$("input", tr).forEach((i) => { i.oninput = () => check(tr); }); });
  $("#year").onchange = (e) => { location.hash = `#/urlaub/start/${e.target.value}`; };
  $("#applyall").onclick = () => {
    const v = $("#all").value.trim();
    if (!v) return;
    $$("tr[data-u] input[name=dpy]:not([disabled])").forEach((i) => { i.value = v; });
    $$("tr[data-u]").forEach(check);
  };
  $("#bulk").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, err = $(".error", f);
    err.hidden = true;
    try {
      const reason = f.reason.value.trim() || null;
      const send = [], deviations = [];
      for (const tr of $$("tr[data-u]", f)) {
        const r = byId[tr.dataset.u];
        if (!r.has_schedule) continue;
        const now = { dpy: $("input[name=dpy]", tr).value.trim(), carry: r.carry_from_program ? "" : $("input[name=carry]", tr).value.trim(),
          taken: $("input[name=taken]", tr).value.trim(), open: $("input[name=open]", tr).value.trim() };
        const was = val(r);
        if (now.dpy === was.dpy && (r.carry_from_program || now.carry === was.carry) && now.taken === was.taken && now.open === was.open) continue;
        const x = read(tr);
        if (x.dpy === null) throw new Error(`${r.display_name}: Bitte die Urlaubstage pro Jahr eintragen.`);
        const ex = expected(r, x);
        if (x.open !== null && !sameDays(x.open, ex)) deviations.push({ r, x, e: ex });
        send.push({ user_id: r.user_id, days_per_year: x.dpy, carry: r.carry_from_program ? null : x.carry, taken: x.taken, open_days: x.open });
      }
      if (!send.length) { toast("Keine Änderungen."); return; }
      const save = async (book) => {
        const res = await api("PUT", "/api/vacation/start", { year, rows: send, book_deviation: book, reason });
        toast(`Gespeichert (${res.changed} ${res.changed === 1 ? "Person" : "Personen"}).`);
        viewVacStart(year);
      };
      if (!deviations.length) { await save(false); return; }
      openDialog({
        title: "Abweichungen bei „noch offen“",
        body: `<p>Bei ${deviations.length === 1 ? "einer Person" : `${deviations.length} Personen`} ergibt Übertrag + Anspruch − genommen nicht den eingetragenen Stand:</p>
          <ul>${deviations.map((d) => `<li><b>${esc(d.r.display_name)}</b>: eingetragen ${fmtDays(d.x.open)}, rechnerisch ${fmtDays(d.e)}
            (${d.x.open > d.e ? "+" : "−"}${fmtDays(Math.abs(d.x.open - d.e))})</li>`).join("")}</ul>
          <label class="check"><input type="checkbox" name="book" checked> Abweichung als Korrektur buchen – das Urlaubskonto entspricht dann Ihrer bisherigen Liste</label>
          <p class="muted small">Ohne Haken rechnet das Programm mit dem rechnerischen Wert. Zum Nachbessern der Eingaben „Zurück“ wählen.</p>`,
        submitLabel: "Speichern", cancelLabel: "Zurück",
        onSubmit: async (df) => { await save(df.book.checked); },
      });
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
  };
}
function isoMinusDay(iso) {
  const d = new Date(iso + "T12:00:00");
  d.setDate(d.getDate() - 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/* Lohnbuchhaltung: Krankmeldungen per Mail melden (Partner/Verwaltung), Versand-Zugang (Verwaltung) */
async function viewPayroll(jahr) {
  if (!isBoss()) { app.innerHTML = `<div class="error">Nur für Partner und Verwaltung.</div>`; return; }
  jahr = jahr || +todayIso().slice(0, 4);
  const [list, s] = await Promise.all([api("GET", `/api/lohn/krankmeldungen?jahr=${jahr}`),
    state.me.is_admin ? api("GET", "/api/lohn/settings") : Promise.resolve(null)]);
  const ST = { offen: ["warn", "noch nicht gemeldet"], gemeldet: ["ok", "gemeldet"], geaendert: ["warn", "geändert seit Meldung"],
    storniert: ["bad", "storniert – Storno melden"], erledigt: ["", "Storno gemeldet"] };
  const todo = list.filter((x) => ["offen", "geaendert", "storniert"].includes(x.state));
  const row = (x) => {
    const [cls, label] = ST[x.state];
    const rep = x.report ? `<div class="muted small">${x.report.kind === "storno" ? "Storno" : "Meldung"} am ${esc(fmtDateTime(x.report.sent_at))}
      von ${esc(x.report.sent_by_name || "–")} an ${esc(x.report.recipients)}</div>` : "";
    const btn = ["offen", "geaendert", "storniert"].includes(x.state)
      ? `<button class="primary" data-lohn="${x.absence_id}">${x.state === "offen" ? "Mail vorbereiten" : x.state === "storniert" ? "Storno vorbereiten" : "Änderung vorbereiten"}</button>`
      : `<button class="link" data-lohn="${x.absence_id}">erneut senden</button>`;
    return `<tr class="${x.status === "storniert" ? "off" : ""}"><td><b>${esc(x.user_name)}</b>${x.personnel_number ? `<div class="muted small">Pers.-Nr. ${esc(x.personnel_number)}</div>` : ""}</td>
      <td>${x.type_code === "kind_krank" ? "Kind krank" : "Krankheit"}</td>
      <td>${esc(period(x))}</td><td class="num">${fmtDays(x.days)}</td>
      <td><span class="badge ${cls}">${label}</span>${rep}</td><td>${btn}</td></tr>`;
  };
  const settings = s ? `<form class="card" id="lohnset" style="max-width:720px">
      <h2>Versand an die Lohnbuchhaltung</h2>
      <p class="muted small">Der Postausgang gilt auch für die <a href="#/verwaltung/partnermail">E-Mails an Partner</a>.</p>
      <div class="form-grid">
        <label>E-Mail der Lohnbuchhaltung<input name="empfaenger" value="${esc(s.empfaenger)}" placeholder="lohn@steuerbuero.de"></label>
        <label>Kopie an (optional)<input name="cc" value="${esc(s.cc)}"></label>
      </div>
      <p class="muted small">Versand über den Postausgangsserver (SMTP) eures Mailanbieters. Bleiben Benutzer und Passwort leer,
        wird der Zugang des Krankmeldungs-Postfachs verwendet${s.abruf_benutzer ? ` (${esc(s.abruf_benutzer)})` : ""}.</p>
      <div class="form-grid">
        <label>SMTP-Server<input name="server" value="${esc(s.server)}" placeholder="z. B. smtp.ionos.de"></label>
        <label>Port (587 = STARTTLS, 465 = SSL)<input type="number" name="port" min="1" max="65535" value="${esc(s.port)}"></label>
        <label>Absender-Adresse<input name="absender" value="${esc(s.absender)}" placeholder="${esc(s.abruf_benutzer || "krank@kanzlei.de")}"></label>
        <label>Benutzer (leer = wie Abruf)<input name="benutzer" value="${esc(s.benutzer)}" autocomplete="off"></label>
        <label>Passwort<input type="password" name="passwort" autocomplete="new-password"
          placeholder="${s.passwort_gesetzt ? "gespeichert – leer lassen = unverändert" : "leer = wie Abruf"}"></label>
      </div>
      <div class="error" hidden></div>
      <div class="row"><button class="primary">Speichern</button><button type="button" id="lohntest">Anmeldung testen</button></div>
    </form>` : "";
  app.innerHTML = `
    <h1>Urlaub &amp; Abwesenheit</h1>${vacationTabs("lohn")}
    <div class="card">
      <div class="row"><h2 style="margin:0">Krankmeldungen an die Lohnbuchhaltung</h2><span class="spacer"></span>
        <button id="lohntpl">E-Mail-Vorlage ändern</button>
        <button data-y="${jahr - 1}">← ${jahr - 1}</button><b style="padding:0 .6rem">${jahr}</b><button data-y="${jahr + 1}">${jahr + 1} →</button></div>
      <p class="muted small">Alle eingetragenen Krankheitstage (auch von Hand eingetragene). „Mail vorbereiten“ öffnet eine fertige Mail mit Name,
        Personalnummer, Art, Zeitraum und Arbeitstagen, die vor dem Senden angepasst werden kann. Ändert sich eine gemeldete Krankmeldung
        oder wird sie zurückgenommen, erscheint sie hier wieder. ${todo.length ? `<b>${todo.length} offen.</b>` : "Alles gemeldet."}</p>
      ${list.length ? `<div class="table-wrap"><table><thead><tr><th>Person</th><th>Art</th><th>Zeitraum</th><th class="num">Tage</th><th>Stand</th><th></th></tr></thead>
        <tbody>${list.map(row).join("")}</tbody></table></div>` : `<p class="muted">Keine Krankmeldungen in ${jahr}.</p>`}
    </div>${settings}`;
  app.querySelectorAll("[data-y]").forEach((b) => b.onclick = () => { location.hash = `#/urlaub/lohn/${b.dataset.y}`; });
  $("#lohntpl").onclick = () => editPayrollTemplates();
  app.querySelectorAll("[data-lohn]").forEach((b) => b.onclick = async () => {
    const id = +b.dataset.lohn;
    const d = await api("GET", `/api/lohn/entwurf/${id}`);
    openDialog({
      title: d.kind === "storno" ? "Stornierung an die Lohnbuchhaltung" : d.kind === "aenderung" ? "Änderung an die Lohnbuchhaltung" : "Krankmeldung an die Lohnbuchhaltung",
      body: `<label>An<input name="to" value="${esc(d.to)}" required placeholder="Adresse unter Einstellungen hinterlegen"></label>
        <label>Kopie an<input name="cc" value="${esc(d.cc)}"></label>
        <label>Betreff<input name="subject" value="${esc(d.subject)}" required></label>
        <label>Text<textarea name="body" rows="14" style="font-family:inherit">${esc(d.body)}</textarea></label>
        <p class="small"><button type="button" class="link" data-mark>ohne Mail als gemeldet vermerken</button></p>`,
      submitLabel: "Senden",
      onSubmit: async (f) => {
        const r = await api("POST", "/api/lohn/senden", { absence_id: id, to: f.to.value, cc: f.cc.value, subject: f.subject.value, body: f.body.value });
        toast(r.message); viewPayroll(jahr);
      },
    });
    $("#dialog [data-mark]").onclick = async () => {
      try { await api("POST", "/api/lohn/als-gemeldet", { absence_id: id }); $("#dialog").close(); toast("Als gemeldet vermerkt."); viewPayroll(jahr); }
      catch (ex) { toast(ex.message, "error"); }
    };
  });
  if (!s) return;
  const f = $("#lohnset");
  const save = () => api("PUT", "/api/lohn/settings", { empfaenger: f.empfaenger.value, cc: f.cc.value, server: f.server.value.trim(),
    port: parseInt(f.port.value || "587", 10), benutzer: f.benutzer.value.trim(), passwort: f.passwort.value ? f.passwort.value : null,
    absender: f.absender.value.trim() });
  f.onsubmit = async (e) => {
    e.preventDefault();
    try { await save(); toast("Gespeichert."); viewPayroll(jahr); }
    catch (ex) { const err = $(".error", f); err.textContent = ex.message; err.hidden = false; }
  };
  $("#lohntest").onclick = async () => {
    const err = $(".error", f); err.hidden = true;
    try { await save(); const r = await api("POST", "/api/lohn/test"); toast(r.message); }
    catch (ex) { err.textContent = ex.message; err.hidden = false; }
  };
}

/* Vorlagen der Mail an die Lohnbuchhaltung: je Anlass Betreff und Text mit Platzhaltern und Vorschau */
async function editPayrollTemplates() {
  const { vorlagen, standard, platzhalter } = await api("GET", "/api/lohn/vorlagen");
  const KINDS = { meldung: "Krankmeldung", aenderung: "Änderung", storno: "Stornierung" };
  let kind = "meldung", target = null;
  const dlg = openDialog({
    title: "E-Mail-Vorlage für die Lohnbuchhaltung",
    body: `<label>Vorlage für<select name="kind">${Object.entries(KINDS).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></label>
      <label>Betreff<input name="betreff" maxlength="200"></label>
      <label>Text<textarea name="text" rows="13" maxlength="10000" style="font-family:inherit"></textarea></label>
      <p class="muted small" style="margin-bottom:.3rem">Platzhalter werden beim Vorbereiten der Mail automatisch ausgefüllt. Anklicken fügt sie an der Schreibmarke ein:</p>
      <div class="row" style="gap:.35rem;flex-wrap:wrap">${platzhalter.map((p) => `<button type="button" class="small" data-ph="${esc(p.name)}" title="${esc(p.hinweis)}">{${esc(p.name)}}</button>`).join("")}</div>
      <p class="small"><button type="button" class="link" data-std>Standardtext wiederherstellen</button></p>
      <details open><summary>Vorschau mit Beispieldaten</summary>
        <div class="small" style="border:1px solid var(--line);border-radius:6px;padding:.6rem .8rem;margin-top:.4rem;overflow-wrap:anywhere">
          <b data-pv-betreff></b><div data-pv-text style="white-space:pre-wrap;margin-top:.5rem"></div></div></details>`,
    onSubmit: async () => {
      await api("PUT", "/api/lohn/vorlagen", vorlagen);
      toast("Vorlage gespeichert.");
    },
  });
  const f = $("form", dlg);
  const values = Object.fromEntries(platzhalter.map((p) => [p.name.toLowerCase(), p.beispiel]));
  const fill = (t) => t.replace(/\{([^{}\n]*)\}/g, (all, n) => values[n.trim().replace(/\s+/g, " ").toLowerCase()] ?? all);
  const preview = () => {
    $("[data-pv-betreff]", dlg).textContent = fill(f.betreff.value || standard[kind].betreff);
    $("[data-pv-text]", dlg).textContent = fill(f.text.value || standard[kind].text);
  };
  const show = () => { f.betreff.value = vorlagen[kind].betreff; f.text.value = vorlagen[kind].text; preview(); };
  const keep = () => { vorlagen[kind] = { betreff: f.betreff.value, text: f.text.value }; preview(); };
  target = f.text;
  for (const el of [f.betreff, f.text]) { el.oninput = keep; el.onfocus = () => { target = el; }; }
  f.kind.onchange = () => { kind = f.kind.value; show(); };
  dlg.querySelectorAll("[data-ph]").forEach((b) => b.onclick = () => {
    target.setRangeText(`{${b.dataset.ph}}`, target.selectionStart, target.selectionEnd, "end");
    target.focus(); keep();
  });
  $("[data-std]", dlg).onclick = () => { vorlagen[kind] = { ...standard[kind] }; show(); };
  show();
}

/* Krankmeldung per E-Mail: eingegangene Mails (Partner/Verwaltung), Postfach-Zugang (Verwaltung) */
async function viewSickMails() {
  if (!isBoss()) { app.innerHTML = `<div class="error">Nur für Partner und Verwaltung.</div>`; return; }
  const [mails, s] = await Promise.all([api("GET", "/api/krankmail/mails"),
    state.me.is_admin ? api("GET", "/api/krankmail/settings") : Promise.resolve(null)]);
  const ST = { eingetragen: ["ok", "eingetragen"], verlaengert: ["ok", "verlängert"], unklar: ["warn", "bitte prüfen"],
    unbekannt: ["bad", "unbekannter Absender"], ignoriert: ["", "keine Krankmeldung"] };
  const rows = mails.map((m) => {
    const [cls, label] = m.offen ? ["warn", "bitte bestätigen"] : ST[m.status] || ["", m.status];
    const who = m.user_name ? `<b>${esc(m.user_name)}</b><div class="muted small">${esc(m.sender)}</div>`
      : m.suggested_name && m.status === "unklar" ? `<b>${esc(m.suggested_name)}?</b><div class="muted small">${esc(m.sender)}</div>`
      : esc(m.sender || "–");
    const kind = m.type_code === "kind_krank" ? "Kind krank" : "krank";
    const actions = m.offen && isPartner()
      ? `<div class="row" style="margin-top:.4rem;gap:.5rem;flex-wrap:wrap">
          <button class="primary" data-km-ok="${m.id}">${esc(m.suggested_name)} ${kind} eintragen: ${esc(period({ start_date: m.period_start, end_date: m.period_end }))}</button>
          <label class="check small" style="margin:0"><input type="checkbox" data-km-merken="${m.id}" checked> Absender merken</label>
          <button class="link" data-km-no="${m.id}">verwerfen</button></div>`
      : (m.status === "unklar" || m.status === "unbekannt") && m.note
        ? `<div style="margin-top:.3rem"><button class="link" data-km-no="${m.id}">erledigt</button></div>` : "";
    const active = m.absence_id && m.absence_status === "genehmigt";
    const more = active
      ? `<div class="row" style="margin-top:.3rem;gap:.8rem"><button class="link" data-km-edit="${m.id}">bearbeiten</button>
          <button class="link" data-km-back="${m.id}">zurücknehmen</button></div>`
      : isPartner() ? `<div style="margin-top:.3rem"><button class="link" data-km-edit="${m.id}">von Hand eintragen …</button></div>` : "";
    return `<tr><td>${esc(fmtDateTime(m.received_at))}</td>
      <td>${who}</td>
      <td><span class="badge ${cls}">${label}</span><div class="small">${esc(m.note || "")}</div>${actions}${more}</td>
      <td><details><summary>${esc(m.subject || "(ohne Betreff)")}</summary><div class="small" style="white-space:pre-wrap">${esc(m.body || "")}</div></details></td></tr>`;
  }).join("");
  const settings = s ? `<form class="card" id="kmset" style="max-width:720px">
      <h2>Postfach für Krankmeldungen</h2>
      <p class="muted small">Ein eigenes Postfach beim Mailanbieter, z. B. krank@kanzlei.de. Der Server holt die Mails im
        eingestellten Abstand ab (nur lesen, nichts wird gelöscht oder als gelesen markiert). Er baut dazu nur selbst eine
        Verbindung zum Mailserver auf; von außen bleibt er unerreichbar. Mails, die vor dem Einschalten eingegangen sind,
        werden nicht verarbeitet.</p>
      <label class="check"><input type="checkbox" name="aktiv" ${s.aktiv ? "checked" : ""}> Abruf eingeschaltet</label>
      <div class="form-grid">
        <label>IMAP-Server<input name="server" value="${esc(s.server)}" placeholder="z. B. imap.ionos.de"></label>
        <label>Port (993 = SSL, 143 = STARTTLS)<input type="number" name="port" min="1" max="65535" value="${esc(s.port)}"></label>
        <label>Benutzer (meist die Adresse)<input name="benutzer" value="${esc(s.benutzer)}" autocomplete="off"></label>
        <label>Passwort<input type="password" name="passwort" autocomplete="new-password"
          placeholder="${s.passwort_gesetzt ? "gespeichert – leer lassen = unverändert" : ""}"></label>
        <label>Ordner<input name="ordner" value="${esc(s.ordner)}"></label>
        <label>Abruf alle … Minuten<input type="number" name="minuten" min="1" max="60" value="${esc(s.minuten)}"></label>
      </div>
      <p class="muted small">Letzter Abruf: ${s.letzter_abruf ? esc(fmtDateTime(s.letzter_abruf)) : "noch keiner"}
        ${s.letzter_fehler ? `<br><span class="neg">Letzter Fehler: ${esc(s.letzter_fehler)}</span>` : ""}</p>
      <div class="error" hidden></div>
      <div class="row"><button class="primary">Speichern</button><button type="button" id="kmtest">Verbindung testen</button></div>
    </form>` : "";
  app.innerHTML = `
    <h1>Urlaub &amp; Abwesenheit</h1>${vacationTabs("krankmail")}
    <div class="card">
      <h2>Krankmeldungen per E-Mail</h2>
      <p class="muted small">Wer eine Mail an das Krankmeldungs-Postfach schreibt (z. B. „Ich bin bis Freitag krank“), wird
        automatisch als krank eingetragen; Partner und die Person bekommen eine Benachrichtigung. Automatisch eingetragen wird nur
        bei Absendern, die bei der Person hinterlegt sind (Verwaltung › Person: E-Mail und weitere Absender). Kommt die Mail von
        einer unbekannten Adresse, nennt die Signatur aber eine Person, legt das Programm sie den Partnern hier zur Bestätigung vor
        („Absender merken“ hinterlegt die Adresse für das nächste Mal). Ist der Zeitraum unklar, wird nichts eingetragen.</p>
      <div class="row" style="margin-bottom:.6rem"><span class="spacer"></span><button id="kmfetch">Jetzt abrufen</button></div>
      ${mails.length ? `<div class="table-wrap"><table><thead><tr><th>Eingang</th><th>Von</th><th>Ergebnis</th><th>Mail</th></tr></thead>
        <tbody>${rows}</tbody></table></div>` : `<p class="muted">Noch keine Mails eingegangen.</p>`}
    </div>${settings}`;
  app.querySelectorAll("[data-km-ok]").forEach((b) => b.onclick = async () => {
    const id = b.dataset.kmOk;
    try {
      const r = await api("POST", `/api/krankmail/mails/${id}/bestaetigen`,
        { merken: app.querySelector(`[data-km-merken="${id}"]`).checked });
      toast(r.note || "Eingetragen."); viewSickMails();
    } catch (ex) { toast(ex.message, "error"); }
  });
  const byId = Object.fromEntries(mails.map((m) => [String(m.id), m]));
  app.querySelectorAll("[data-km-edit]").forEach((b) => b.onclick = async () => {
    const m = byId[b.dataset.kmEdit];
    const users = await loadUsers();
    const active = m.absence_id && m.absence_status === "genehmigt";
    const uid = m.user_id || m.suggested_user_id;
    const von = (active && m.start_date) || m.period_start || m.received_at.slice(0, 10);
    const bis = (active && m.end_date) || m.period_end || von;
    const type = (active && m.absence_type) || m.type_code || "krank";
    openDialog({
      title: active ? "Krankmeldung bearbeiten" : "Krankmeldung von Hand eintragen",
      body: `<p class="muted small">Mail von ${esc(m.sender || "unbekannt")} vom ${esc(fmtDateTime(m.received_at))}.
          ${active ? "Änderungen gehen ins Änderungsprotokoll; die betroffene Person wird benachrichtigt." : ""}</p>
        <label>Person<select name="user_id" required><option value="">– bitte wählen –</option>
          ${users.map((u) => `<option value="${u.id}" ${u.id === uid ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select></label>
        <label>Art<select name="type_code"><option value="krank" ${type === "krank" ? "selected" : ""}>Krankheit</option>
          <option value="kind_krank" ${type === "kind_krank" ? "selected" : ""}>Kind krank</option></select></label>
        <div class="form-grid"><label>von<input type="date" name="von" value="${esc(von)}" required></label>
          <label>bis<input type="date" name="bis" value="${esc(bis)}" required></label></div>
        ${m.sender ? `<label class="check"><input type="checkbox" name="merken" ${active ? "" : "checked"}> Absender ${esc(m.sender)} bei der Person hinterlegen</label>` : ""}`,
      submitLabel: active ? "Speichern" : "Eintragen",
      onSubmit: async (f) => {
        if (!f.user_id.value) throw new Error("Bitte eine Person wählen.");
        const r = await api("POST", `/api/krankmail/mails/${m.id}/bearbeiten`, { user_id: +f.user_id.value,
          type_code: f.type_code.value, start_date: f.von.value, end_date: f.bis.value, merken: !!(f.merken && f.merken.checked) });
        toast(r.note || "Gespeichert."); viewSickMails();
      },
    });
  });
  app.querySelectorAll("[data-km-back]").forEach((b) => b.onclick = () => {
    const m = byId[b.dataset.kmBack];
    openDialog({
      title: "Krankmeldung zurücknehmen?",
      body: `<p>Die eingetragene Krankheit von <b>${esc(m.user_name || "")}</b> (${esc(period({ start_date: m.start_date, end_date: m.end_date }))})
        wird storniert. Die Person wird benachrichtigt. War sie schon an die Lohnbuchhaltung gemeldet, erscheint dort eine Stornierung zum Versenden.</p>`,
      submitLabel: "Zurücknehmen", danger: true,
      onSubmit: async () => { const r = await api("POST", `/api/krankmail/mails/${m.id}/zuruecknehmen`); toast(r.note); viewSickMails(); },
    });
  });
  app.querySelectorAll("[data-km-no]").forEach((b) => b.onclick = async () => {
    try { await api("POST", `/api/krankmail/mails/${b.dataset.kmNo}/erledigt`); viewSickMails(); }
    catch (ex) { toast(ex.message, "error"); }
  });
  $("#kmfetch").onclick = async () => {
    try { const r = await api("POST", "/api/krankmail/abrufen"); toast(r.neu ? `${r.neu} neue Mail(s) verarbeitet.` : "Keine neuen Mails."); viewSickMails(); }
    catch (ex) { toast(ex.message, "error"); }
  };
  if (!s) return;
  const f = $("#kmset");
  const save = async () => {
    await api("PUT", "/api/krankmail/settings", { aktiv: f.aktiv.checked, server: f.server.value.trim(),
      port: parseInt(f.port.value || "993", 10), benutzer: f.benutzer.value.trim(),
      passwort: f.passwort.value ? f.passwort.value : null, ordner: f.ordner.value.trim() || "INBOX",
      minuten: parseInt(f.minuten.value || "5", 10) });
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    try { await save(); toast("Gespeichert."); viewSickMails(); }
    catch (ex) { const err = $(".error", f); err.textContent = ex.message; err.hidden = false; }
  };
  $("#kmtest").onclick = async () => {
    const err = $(".error", f); err.hidden = true;
    try { await save(); const r = await api("POST", "/api/krankmail/test"); toast(r.message); }
    catch (ex) { err.textContent = ex.message; err.hidden = false; }
  };
}

async function viewVacSpecialDays() {
  if (!isPartner()) { app.innerHTML = `<div class="error">Nur für Partner.</div>`; return; }
  const year = new Date().getFullYear();
  const [days, hol, hol2] = await Promise.all([api("GET", "/api/vacation/special-days"),
    api("GET", `/api/holidays?jahr=${year}`), api("GET", `/api/holidays?jahr=${year + 1}`)]);
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("sondertage")}
    <div class="card">
      <div class="row"><h2 style="margin:0">Kanzleiweite Sondertage</h2><span class="spacer"></span><button id="add" class="primary">+ Sondertag</button></div>
      <p class="muted small">Zusätzlich zu den gesetzlichen Feiertagen, z. B. Heiligabend und Silvester als halbe Tage oder ein freier Brückentag.
        Eingetragene Sondertage erscheinen bei allen im Urlaubskalender und mindern die Sollzeit.</p>
      ${days.length ? `<table><thead><tr><th>Datum</th><th>Bezeichnung</th><th>Sollzeit</th><th></th></tr></thead><tbody>
        ${days.map((d) => `<tr><td>${esc(fmtDate(d.date))}</td><td>${esc(d.name)}</td>
          <td>${d.target_factor === 0 ? "frei" : d.target_factor === 0.5 ? "halber Tag" : Math.round(d.target_factor * 100) + " %"}</td>
          <td><button class="link danger" data-del="${d.date}">entfernen</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine Sondertage eingetragen.</p>`}
    </div>
    <div class="grid">${[hol, hol2].map((h, i) => `<div class="card"><h2>Feiertage NRW ${year + i}</h2>
      <table><tbody>${h.holidays.map((x) => `<tr><td>${WD[new Date(x.date + "T12:00").getDay()]} ${esc(fmtDate(x.date))}</td><td>${esc(x.name)}</td></tr>`).join("")}</tbody></table></div>`).join("")}</div>`;
  $("#add").onclick = () => openDialog({
    title: "Sondertag",
    body: `<div class="form-grid"><label>Datum<input type="date" name="date" required></label>
      <label>Bezeichnung<input name="name" required placeholder="z. B. Heiligabend"></label>
      <label>Sollzeit<select name="factor"><option value="0.5">halber Tag</option><option value="0">frei</option></select></label></div>`,
    onSubmit: async (f) => {
      await api("POST", "/api/vacation/special-days", { date: f.date.value, name: f.name.value.trim(), target_factor: parseFloat(f.factor.value) });
      viewVacSpecialDays();
    },
  });
  $$("[data-del]").forEach((b) => b.onclick = async () => {
    await api("DELETE", `/api/vacation/special-days/${b.dataset.del}`);
    viewVacSpecialDays();
  });
}

/* Urlaubsvertretung direkt bei der Person (Personenseite und Gruppen & Regeln).
   current: Eintrag aus /api/person-substitutions oder null; person fest oder (null) auszuwählen. */
function personSubDialog({ person, current, people, taken = [], reload }) {
  const active = people.filter((p) => p.active);
  const on = new Set((current?.substitutes || []).map((s) => s.id));
  const shown = people.filter((p) => p.active || on.has(p.id));
  const dlg = openDialog({
    title: person ? `Urlaubsvertretung: ${person.display_name}` : "Urlaubsvertretung für eine Person",
    body: `${person ? "" : `<label>Person<select name="person" required><option value="">– bitte wählen –</option>
        ${active.filter((p) => !taken.includes(p.id)).map((p) => `<option value="${p.id}">${esc(p.display_name)}</option>`).join("")}</select></label>`}
      <p class="muted small" style="margin-top:0">Bei jedem genehmigungspflichtigen Antrag dieser Person (z. B. Urlaub) muss eine der hier
        angekreuzten Personen die Vertretung selbst bestätigen. Dann geht der Antrag an die Partner; diese können auch schon vorher genehmigen, die Vertretung gilt dann verbindlich. Die Gruppen spielen dafür keine Rolle.</p>
      <div class="label-like">Wer darf vertreten?</div>
      <div class="checklist">${shown.map((p) => `<label class="check" data-psub="${p.id}" ${person?.id === p.id ? "hidden" : ""}><input type="checkbox" name="ps" value="${p.id}"
        ${on.has(p.id) ? "checked" : ""}> ${esc(p.display_name)}${p.active ? "" : " (inaktiv)"}</label>`).join("")}</div>
      ${current?.required ? `<p><button type="button" class="link danger" data-nosub>Keine Vertretung mehr nötig</button></p>` : ""}`,
    onSubmit: async (f) => {
      const uid = person ? person.id : +f.person.value;
      if (!uid) throw new Error("Bitte eine Person auswählen.");
      const ids = $$("input[name=ps]:checked", f).map((x) => +x.value).filter((x) => x !== uid);
      await api("PUT", `/api/person-substitutions/${uid}`, { required: true, substitute_ids: ids });
      toast("Gespeichert.");
      reload();
    },
  });
  const sel = $("select[name=person]", dlg);
  if (sel) sel.onchange = () => $$("[data-psub]", dlg).forEach((l) => { l.hidden = l.dataset.psub === sel.value; });
  const off = $("[data-nosub]", dlg);
  if (off) off.onclick = async () => {
    try {
      await api("PUT", `/api/person-substitutions/${person.id}`, { required: false });
      dlg.close(); toast("Gespeichert."); reload();
    } catch (ex) { const err = $(".error", dlg); err.textContent = ex.message; err.hidden = false; }
  };
}
const personSubText = (s) => {
  const act = s.substitutes.filter((x) => x.active);
  return act.length ? act.map((x) => esc(x.display_name)).join(", ")
    : `<span class="badge warn">niemand – Anträge gehen ohne Vertretung an die Partner</span>`;
};

/* Partner/Verwaltung: Gruppen und Prüfregeln */
const SUB_MODE_LABEL = { keine: "nein", knapp: "nur wenn sonst zu wenige aus der Gruppe da sind", immer: "bei jedem Antrag" };
async function viewVacGroups() {
  const [groups, rules, types, people, partners, personSubs] = await Promise.all([api("GET", "/api/org-groups"), api("GET", "/api/check-rules"),
    api("GET", "/api/check-rules/types"), api("GET", "/api/people"), api("GET", "/api/partner-calendar"),
    api("GET", "/api/person-substitutions"), refreshPendingCount()]);
  const calState = (x) => x.hide_in_calendar ? `<span class="badge">ausgeblendet</span>` : `<span class="muted">sichtbar</span>`;
  const hideField = (x) => `<div class="label-like">Kalender</div>
      <label class="check"><input type="checkbox" name="hide_in_calendar" ${x?.hide_in_calendar ? "checked" : ""}> Urlaub dieser Gruppe nicht im Kalender anzeigen</label>
      <p class="muted small" style="margin-top:0">Mitarbeitende sehen dann keine Abwesenheiten der Mitglieder, auch nicht über eine andere Gruppe oder im PDF.
        Die eigenen sieht jede Person weiterhin; Partner und Verwaltung sehen alles.</p>`;
  const active = people.filter((p) => p.active);
  app.innerHTML = `
    <h1>Urlaub & Abwesenheit</h1>${vacationTabs("gruppen")}
    <div class="card">
      <div class="row"><h2 style="margin:0">Gruppen</h2><span class="spacer"></span><button class="primary" id="addgroup">+ Gruppe</button></div>
      <p class="muted small">Bei jedem Antrag wird geprüft, ob gleichzeitig andere Personen derselben Gruppe abwesend sind.
        Ohne Grenze gilt jede Überschneidung als Problempunkt. Mit „höchstens … gleichzeitig abwesend“ (einschließlich der antragstellenden Person)
        oder „mindestens … anwesend“ erst, wenn die Grenze überschritten wird. Eine Person kann mehreren Gruppen angehören.</p>
      <table><thead><tr><th>Name</th><th>Mitglieder</th><th>Grenze</th><th>Im Kalender</th><th></th></tr></thead><tbody>
        <tr><td><b>Partner</b><div class="muted small">ergibt sich aus der Rolle</div></td>
          <td>${partners.members.map((m) => esc(m.display_name)).join(", ") || `<span class="muted">–</span>`}</td>
          <td class="small"><span class="muted">–</span></td><td class="small">${calState(partners)}</td>
          <td style="white-space:nowrap"><button class="link" id="editpartners">bearbeiten</button></td></tr>
        ${groups.map((g) => `<tr><td><b>${esc(g.name)}</b>${g.note ? `<div class="muted small">${esc(g.note)}</div>` : ""}</td>
          <td>${g.members.map((m) => esc(m.display_name)).join(", ") || `<span class="muted">–</span>`}</td>
          <td class="small">${g.max_absent !== null ? `höchstens ${g.max_absent} gleichzeitig abwesend<br>` : ""}${g.min_present !== null ? `mindestens ${g.min_present} anwesend` : ""}
            ${g.max_absent === null && g.min_present === null ? `<span class="muted">jede Überschneidung</span>` : ""}
            ${g.substitute_mode !== "keine" ? `<br><b>Vertretung: ${esc(SUB_MODE_LABEL[g.substitute_mode])}</b>` : ""}
            ${g.support_groups.length ? `<br>übergreifend: ${g.support_groups.map((x) => esc(x.name)).join(", ")}` : ""}
            ${(g.support_users || []).length ? `<br>vertretungsberechtigt: ${g.support_users.map((x) => esc(x.display_name)).join(", ")}` : ""}</td>
          <td class="small">${calState(g)}</td>
          <td style="white-space:nowrap"><button class="link" data-editgroup="${g.id}">bearbeiten</button></td></tr>`).join("")}</tbody></table>
      ${groups.length ? "" : `<p class="muted">Noch keine Gruppen angelegt.</p>`}
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Urlaubsvertretung für einzelne Personen</h2><span class="spacer"></span><button id="addpsub">+ Person</button></div>
      <p class="muted small">Diese Personen brauchen bei jedem Antrag eine Vertretung, unabhängig von ihren Gruppen. Eine eigene Gruppe ist dafür nicht nötig.</p>
      ${personSubs.length ? `<table><thead><tr><th>Person</th><th>darf vertreten</th><th></th></tr></thead><tbody>
        ${personSubs.map((s) => `<tr><td><b>${esc(s.display_name)}</b></td><td>${personSubText(s)}</td>
          <td style="white-space:nowrap"><button class="link" data-editpsub="${s.user_id}">bearbeiten</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Niemand eingetragen.</p>`}
    </div>
    <div class="card">
      <div class="row"><h2 style="margin:0">Weitere Prüfregeln</h2><span class="spacer"></span><button id="addrule">+ Regel</button></div>
      <p class="muted small">Zusätzliche Problempunkte, kanzleiweit, für eine Gruppe oder für eine einzelne Person – z. B. Sperrzeiten.
        Regeln verhindern keinen Antrag; sie werden den Partnern bei der Entscheidung angezeigt.</p>
      ${rules.length ? `<table><thead><tr><th>Regel</th><th>gilt für</th><th>Einstellungen</th><th></th></tr></thead><tbody>
        ${rules.map((r) => `<tr><td>${esc(r.type_label)}</td><td>${r.user_name ? esc(r.user_name) : r.group_name ? `Gruppe ${esc(r.group_name)}` : "alle"}</td>
          <td class="small">${Object.entries(r.params_shown || {}).map(([k, v]) => `${esc(k)}: ${esc(/^\d{4}-\d{2}-\d{2}$/.test(v) ? fmtDate(v) : v)}`).join("<br>")}</td>
          <td><button class="link danger" data-delrule="${r.id}">entfernen</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Keine weiteren Regeln eingetragen.</p>`}
    </div>`;
  const groupDialog = (g) => openDialog({
    title: g ? "Gruppe bearbeiten" : "Gruppe anlegen",
    body: `<div class="form-grid">
        <label>Name<input name="name" required value="${esc(g?.name || "")}" placeholder="z. B. Empfang oder Sekretariat RA Müller"></label>
        <label>höchstens gleichzeitig abwesend<input name="max_absent" type="number" min="0" value="${g?.max_absent ?? ""}" placeholder="leer = keine Grenze"></label>
        <label>mindestens anwesend<input name="min_present" type="number" min="0" value="${g?.min_present ?? ""}" placeholder="leer = keine Grenze"></label></div>
      <label>Vertretung muss bestätigen<select name="substitute_mode">${Object.entries(SUB_MODE_LABEL).map(([k, l]) =>
        `<option value="${k}" ${(g?.substitute_mode || "keine") === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>
      <p class="muted small" style="margin-top:0">Für Gruppen wie den Empfang: Die Person wählt beim Antrag eine Vertretung aus dieser Gruppe
        (oder einer übergreifenden Gruppe) oder fragt alle offen an. Hat die Vertretung selbst bestätigt, geht der Antrag an die Partner. Partner können auch schon vorher genehmigen; die Vertretung gilt dann verbindlich.
        „Nur wenn sonst zu wenige da sind“: nur an Tagen, an denen ohne die Person weniger als „mindestens anwesend“ (ohne Angabe: niemand) aus der Gruppe da wären.</p>
      ${groups.filter((x) => !g || x.id !== g.id).length ? `<div class="label-like">Übergreifend einsetzbar (z. B. Auszubildende)</div>
      <p class="muted small" style="margin-top:0">Mitglieder dieser Gruppen können hier ebenfalls vertreten und zählen für „mindestens anwesend“ mit.</p>
      <div class="checklist">${groups.filter((x) => !g || x.id !== g.id).map((x) => `<label class="check"><input type="checkbox" name="sg" value="${x.id}"
        ${g && g.support_groups.some((s) => s.id === x.id) ? "checked" : ""}> ${esc(x.name)}</label>`).join("")}</div>` : ""}
      <div class="label-like">Einzelne Personen vertretungsberechtigt</div>
      <p class="muted small" style="margin-top:0">Personen aus anderen Gruppen, die hier vertreten dürfen, ohne dass ihre ganze Gruppe übergreifend
        einsetzbar ist. Sie gehören nicht zur Gruppe und zählen – wie übergreifende Gruppen – erst mit, wenn sie als Vertretung zugesagt haben.</p>
      <div class="checklist">${active.map((p) => `<label class="check"><input type="checkbox" name="su" value="${p.id}"
        ${g && (g.support_users || []).some((m) => m.id === p.id) ? "checked" : ""}> ${esc(p.display_name)}</label>`).join("")}</div>
      ${hideField(g)}
      <label>Notiz<input name="note" value="${esc(g?.note || "")}"></label>
      <div class="label-like">Mitglieder</div>
      <div class="checklist">${active.map((p) => `<label class="check"><input type="checkbox" name="m" value="${p.id}"
        ${g && g.members.some((m) => m.id === p.id) ? "checked" : ""}> ${esc(p.display_name)}</label>`).join("")}</div>
      ${g ? `<p><button type="button" class="link danger" data-delgroup>Gruppe löschen …</button></p>` : ""}`,
    onSubmit: async (f) => {
      const num = (v) => (v === "" ? null : parseInt(v, 10));
      const body = { name: f.name.value.trim(), max_absent: num(f.max_absent.value),
        min_present: num(f.min_present.value), note: f.note.value.trim() || null, substitute_mode: f.substitute_mode.value,
        hide_in_calendar: f.hide_in_calendar.checked,
        member_ids: $$("input[name=m]:checked", f).map((x) => +x.value),
        support_group_ids: $$("input[name=sg]:checked", f).map((x) => +x.value),
        support_user_ids: $$("input[name=su]:checked", f).map((x) => +x.value) };
      if (g) await api("PUT", `/api/org-groups/${g.id}`, body);
      else await api("POST", "/api/org-groups", body);
      viewVacGroups();
    },
  });
  $("#addgroup").onclick = () => groupDialog(null);
  $("#addpsub").onclick = () => personSubDialog({ people, taken: personSubs.map((s) => s.user_id), reload: viewVacGroups });
  $$("[data-editpsub]").forEach((b) => b.onclick = () => {
    const s = personSubs.find((x) => x.user_id === +b.dataset.editpsub);
    personSubDialog({ person: { id: s.user_id, display_name: s.display_name }, current: s, people, reload: viewVacGroups });
  });
  $("#editpartners").onclick = () => openDialog({
    title: "Partner im Kalender",
    body: hideField(partners),
    onSubmit: async (f) => {
      await api("PUT", "/api/partner-calendar", { hide_in_calendar: f.hide_in_calendar.checked });
      viewVacGroups();
    },
  });
  $$("[data-editgroup]").forEach((b) => b.onclick = () => {
    const g = groups.find((x) => x.id === +b.dataset.editgroup);
    groupDialog(g);
    const del = $("#dialog [data-delgroup]");
    if (del) del.onclick = () => {
      $("#dialog").close();
      openDialog({ title: `Gruppe „${g.name}“ löschen?`, body: "<p>Regeln, die nur für diese Gruppe gelten, werden ebenfalls entfernt.</p>",
        submitLabel: "Löschen", danger: true,
        onSubmit: async () => { await api("DELETE", `/api/org-groups/${g.id}`); viewVacGroups(); } });
    };
  });
  $("#addrule").onclick = () => {
    const scopeHtml = (t) => `${t.needs_group ? "" : `<option value="">alle</option>`}
      <optgroup label="Gruppe">${groups.map((g) => `<option value="g${g.id}">${esc(g.name)}</option>`).join("")}</optgroup>
      ${t.needs_group ? "" : `<optgroup label="Person">${active.map((p) => `<option value="u${p.id}">${esc(p.display_name)}</option>`).join("")}</optgroup>`}`;
    const paramHtml = (t) => `${t.help ? `<p class="muted small">${esc(t.help)}</p>` : ""}<div class="form-grid">${Object.entries(t.params).map(([k, l]) => {
      const kind = (t.param_kinds || {})[k];
      return `<label>${esc(l)}<input name="p_${esc(k)}" ${kind === "date" ? `type="date" required` : ""}></label>`;
    }).join("")}</div>`;
    const dlg = openDialog({
      title: "Prüfregel anlegen",
      body: `<label>Regel<select name="rule_type">${types.map((x) => `<option value="${esc(x.code)}">${esc(x.label)}</option>`).join("")}</select></label>
        <label>gilt für<select name="scope">${scopeHtml(types[0])}</select></label>
        <div id="ruleparams">${paramHtml(types[0])}</div>`,
      onSubmit: async (f) => {
        const t = types.find((x) => x.code === f.rule_type.value);
        const scope = f.scope.value;
        if (t.needs_group && !scope.startsWith("g")) throw new Error("Bitte eine Gruppe wählen.");
        const params = {};
        Object.keys(t.params).forEach((k) => { params[k] = f["p_" + k].value; });
        await api("POST", "/api/check-rules", { rule_type: f.rule_type.value, params,
          user_id: scope.startsWith("u") ? +scope.slice(1) : null, group_id: scope.startsWith("g") ? +scope.slice(1) : null });
        viewVacGroups();
      },
    });
    const f = $("form", dlg);
    f.rule_type.onchange = () => {
      const t = types.find((x) => x.code === f.rule_type.value);
      f.scope.innerHTML = scopeHtml(t);
      $("#ruleparams", dlg).innerHTML = paramHtml(t);
    };
  };
  $$("[data-delrule]").forEach((b) => b.onclick = async () => {
    await api("DELETE", `/api/check-rules/${b.dataset.delrule}`);
    viewVacGroups();
  });
}

/* ------------------------------------------------------------ Ausbildung */
/* Wochenplan der Auszubildenden (Schule, Kanzlei, langer Tag, Tausch); Partner und Verwaltung
   tragen zusätzlich Arbeitszeiten der Gruppe, Pläne je Person und Schulferien ein. */
const WORKDAYS = DAYKEYS.slice(0, 5);
const PLAN_KINDS = { kanzlei: "Kanzlei", schule: "ganzer Schultag", beides: "Schule und Kanzlei", frei: "frei" };
const GAP_TEXT = { abwesend: "ist abwesend", Berufsschule: "hat ganztags Schule", frei: "hat an dem Tag frei", "nicht im Plan": "steht nicht mehr im Plan" };
const dayShort = (iso) => `${WD[new Date(iso + "T12:00").getDay()]} ${fmtDate(iso).slice(0, 6)}`;
const dayLong = (iso) => `${WD[new Date(iso + "T12:00").getDay()]} ${fmtDate(iso)}`;

function trainingTabs(active) {
  const t = isBoss()
    ? [["#/ausbildung", "Wochenplan", "woche"], ["#/ausbildung/arbeitszeiten", "Arbeitszeiten", "zeiten"], ["#/ausbildung/ferien", "Ferien und Schultage", "ferien"]]
    : [["#/ausbildung", "Einzelne Woche", "woche"], ["#/ausbildung/plan", "Allgemeiner Wochenplan", "plan"]];
  return `<nav class="tabs">${t.map(([h, l, k]) => `<a href="${h}" class="${k === active ? "active" : ""}">${l}</a>`).join("")}</nav>`;
}
async function viewTraining(parts) {
  if (isBoss() && parts[0] === "arbeitszeiten") return viewTrainingSetup();
  if (isBoss() && parts[0] === "ferien") return viewTrainingHolidays();
  if (parts[0] === "plan") return viewTrainingPlan();
  return viewTrainingWeek();
}

/* Allgemeiner Wochenplan je Person, nur zum Lesen: für alle in der Gruppe */
async function viewTrainingPlan() {
  const { groups, ferien } = await api("GET", "/api/ausbildung/plan");
  const me = state.me.id, span = (x) => (x.start_date === x.end_date ? fmtDate(x.start_date) : `${fmtDate(x.start_date)} – ${fmtDate(x.end_date)}`);
  app.innerHTML = `
    <h1>Ausbildung</h1>${trainingTabs("plan")}
    ${groups.map((g) => `<div class="card"><h2>${esc(g.name)}</h2>
      <p class="muted small">So sieht die Woche im Allgemeinen aus. Einzelne Tage können nach einem Tausch, bei Ersatz oder Abwesenheit anders sein; das steht unter „Einzelne Woche“.</p>
      <div class="table-wrap"><table><thead><tr><th>Person</th>${WORKDAYS.map((k, i) => `<th>${DAYNAMES[i]}</th>`).join("")}</tr></thead><tbody>
        ${g.persons.map((p) => (p.plans.length ? p.plans.map((x) => `<tr><td><span class="${p.user_id === me ? "tp-me" : ""}">${esc(p.display_name)}</span>${x.future ? `<div class="small muted">ab ${esc(fmtDate(x.valid_from))}</div>` : ""}</td>
          ${WORKDAYS.map((k) => `<td class="small">${planDayCell(x.days[k], isLate(g, k, p), g.long_until)}</td>`).join("")}</tr>`).join("")
          : `<tr><td><span class="${p.user_id === me ? "tp-me" : ""}">${esc(p.display_name)}</span></td><td colspan="5" class="muted">noch kein Plan eingetragen</td></tr>`)).join("")}</tbody></table></div>
      ${g.school_days.length ? `<h2>Weitere Schultage für alle</h2><ul>${g.school_days.map((x) => `<li><b>${esc(dayLong(x.day))}</b>, ${esc(x.von)}–${esc(x.bis)} Uhr${x.name ? `: ${esc(x.name)}` : ""}</li>`).join("")}</ul>` : ""}</div>`).join("")
      || `<div class="card"><p class="muted">Noch kein Plan eingetragen.</p></div>`}
    ${ferien.length ? `<div class="card"><h2>Nächste Schulferien</h2><ul>${ferien.map((x) => `<li>${esc(x.name)}: ${esc(span(x))}</li>`).join("")}</ul></div>` : ""}`;
}

async function viewTrainingWeek() {
  const w = await api("GET", `/api/ausbildung/woche${query().woche ? `?woche=${encodeURIComponent(query().woche)}` : ""}`);
  const today = todayIso(), me = state.me.id;
  const asked = w.swaps.filter((s) => s.partner_id === me);
  const mySwaps = w.swaps.filter((s) => s.requester_id === me);
  const others = w.swaps.filter((s) => s.partner_id !== me && s.requester_id !== me);
  const swapText = (s) => `<b>${esc(dayLong(s.give_day))}</b>: ${esc(s.partner)} statt ${esc(s.requester)}${s.take_day
    ? `, dafür <b>${esc(dayLong(s.take_day))}</b>: ${esc(s.requester)} statt ${esc(s.partner)}` : ` <span class="muted">(ohne Gegentag)</span>`}`;
  const cell = (c, g) => {
    if (!c) return `<td class="muted">–</td>`;
    const t = c.times ? `<div class="tp-time">${esc(c.times.von)}–${esc(c.times.bis)}</div>` : "";
    const st = c.school_times, school = `<div class="tp-school"><span class="badge">Schule</span>${st ? ` <span class="small tp-time">${esc(st.von)}–${esc(st.bis)}</span>` : ""}</div>`;
    const officeFirst = st && c.times && c.times.von < st.von;
    const body = c.kind === "frei" ? `<span class="muted">frei</span>`
      : c.kind === "kanzlei" ? t : officeFirst ? t + school : school + t;
    return `<td class="${c.long ? "tp-long" : ""} ${c.away ? "tp-away" : ""}">${body}
      ${c.long ? `<div class="small"><b>langer Tag</b></div>` : ""}${c.away ? `<div class="small neg">${esc(c.away)}</div>` : ""}</td>`;
  };
  const longCell = (g, l, i) => {
    if (!l) return `<td class="muted">–</td>`;
    const day = w.days[i].date;
    const who = l.gap === "niemand eingeteilt" ? `<span class="badge bad">niemand eingeteilt</span>`
      : (l.gap ? `<span class="badge bad">nicht besetzt</span>` : "") + l.people.map((p) => (p.why
        ? `<div class="small">${esc(p.name || "Die eingeteilte Person")} ${esc(GAP_TEXT[p.why] || `ist ${p.why}`)}</div>` : `<div><b>${esc(p.name)}</b></div>`)).join("");
    return `<td>${who}${l.changed ? `<div class="small muted">geändert</div>` : ""}
      ${w.can_edit && day >= today ? `<div><button type="button" class="link small" style="padding-left:0" data-assign="${g.id}|${i}">${l.gap ? "Ersatz bestimmen" : "ändern"}</button></div>` : ""}</td>`;
  };
  app.innerHTML = `
    <h1>Ausbildung</h1>${trainingTabs("woche")}
    ${asked.length ? `<div class="card"><h2>Tauschanfragen an Sie</h2>${asked.map((s) => `<div class="row tp-swap"><div>${swapText(s)}
        ${s.note ? `<div class="small muted">„${esc(s.note)}“</div>` : ""}</div><span class="spacer"></span>
        <button class="go" data-yes="${s.id}">Bestätigen</button><button class="stop" data-no="${s.id}">Ablehnen</button></div>`).join("")}</div>` : ""}
    ${w.mine.length || mySwaps.length ? `<div class="card"><h2>Ihre nächsten langen Tage</h2>
      <ul class="list">${w.mine.map((m) => {
        const s = mySwaps.find((x) => x.give_day === m.day);
        return `<li class="with-action tp-mine"><span>${esc(dayLong(m.day))}${s ? `<span class="muted small"> · Anfrage an ${esc(s.partner)} läuft${s.take_day ? `, gegen ${esc(dayLong(s.take_day))}` : ""}</span>` : ""}</span>
          ${s ? `<button type="button" class="small" data-withdraw="${s.id}">Zurückziehen</button>` : `<button type="button" class="small" data-swap="${m.group_id}|${m.day}">Tauschen …</button>`}</li>`;
      }).join("")}</ul></div>` : ""}
    <div class="row" style="margin-bottom:.8rem">
      <a class="btn" href="#/ausbildung?woche=${addDays(w.monday, -7)}" aria-label="Vorige Woche">‹</a>
      <b style="min-width:12rem;text-align:center">${esc(fmtDate(w.monday).slice(0, 6))} – ${esc(fmtDate(w.days[4].date))}</b>
      <a class="btn" href="#/ausbildung?woche=${addDays(w.monday, 7)}" aria-label="Nächste Woche">›</a>
      <a class="btn" href="#/ausbildung">Heute</a></div>
    ${w.groups.length ? w.groups.map((g) => `<div class="card"><h2>${esc(g.name)}</h2><div class="table-wrap"><table class="tplan">
      <thead><tr><th></th>${w.days.map((d, i) => `<th class="${d.date === today ? "today" : ""}">${esc(dayShort(d.date))}
        ${d.holiday || d.special ? `<div>${esc(d.holiday || d.special)}</div>` : g.school_days[i] ? `<div>${esc(g.school_days[i])}</div>` : d.ferien ? `<div>${esc(d.ferien)}</div>` : ""}</th>`).join("")}</tr></thead>
      <tbody>${g.rows.map((r) => `<tr><td class="${r.user_id === me ? "tp-me" : ""}">${esc(r.name)}</td>${r.cells.map((c) => cell(c, g)).join("")}</tr>`).join("")
        || `<tr><td colspan="6" class="muted">In dieser Woche gilt noch kein Plan.</td></tr>`}</tbody>
      ${g.long_until ? `<tfoot><tr><td><b>Langer Tag</b><div class="muted small">bis ${esc(g.long_until)} Uhr</div></td>${g.long.map((l, i) => longCell(g, l, i)).join("")}</tr></tfoot>` : ""}
      </table></div>${g.no_plan ? `<p class="muted small">Für Sie sind noch keine eigenen Zeiten eingetragen.</p>` : ""}</div>`).join("")
      : `<div class="card"><p class="muted">Noch kein Plan eingetragen.${isBoss() ? ` <a href="#/ausbildung/arbeitszeiten">Arbeitszeiten eintragen</a>` : ""}</p></div>`}
    ${others.length ? `<div class="card"><h2>Offene Tauschanfragen</h2><ul>${others.map((s) => `<li>${swapText(s)} <span class="muted small">· ${esc(s.partner)} hat noch nicht geantwortet</span></li>`).join("")}</ul></div>` : ""}`;
  const again = () => { updateBell(); return viewTrainingWeek(); };
  $$("[data-yes]").forEach((b) => b.onclick = () => {
    const s = asked.find((x) => x.id === +b.dataset.yes);
    openDialog({ title: "Tausch bestätigen", body: `<p>${swapText(s)}</p><p class="muted small">Der Tausch gilt sofort. Die Partner werden informiert.</p>`,
      submitLabel: "Bestätigen", onSubmit: async () => { await api("POST", `/api/ausbildung/tausch/${s.id}/antwort`, { accept: true }); toast("Tausch bestätigt."); again(); } });
  });
  $$("[data-no]").forEach((b) => b.onclick = () => {
    const s = asked.find((x) => x.id === +b.dataset.no);
    openDialog({ title: "Tausch ablehnen", body: `<p>${swapText(s)}</p><label>Kurze Nachricht an ${esc(s.requester)} (optional)<input name="note" maxlength="500"></label>`,
      submitLabel: "Ablehnen", danger: true, onSubmit: async (f) => {
        await api("POST", `/api/ausbildung/tausch/${s.id}/antwort`, { accept: false, note: f.note.value.trim() || null }); toast("Abgelehnt."); again(); } });
  });
  $$("[data-withdraw]").forEach((b) => b.onclick = async () => {
    try { await api("POST", `/api/ausbildung/tausch/${b.dataset.withdraw}/zurueckziehen`); toast("Anfrage zurückgezogen."); } catch (e) { toast(e.message, "error"); }
    again();
  });
  $$("[data-swap]").forEach((b) => b.onclick = () => {
    const [gid, day] = b.dataset.swap.split("|");
    swapDialog(+gid, day, again).catch((e) => toast(e.message, "error"));
  });
  $$("[data-assign]").forEach((b) => b.onclick = () => {
    const [gid, i] = b.dataset.assign.split("|").map(Number);
    const g = w.groups.find((x) => x.id === gid), l = g.long[i], day = w.days[i].date;
    const people = g.rows.filter((r) => l.able.includes(r.user_id));
    const now = l.people.filter((p) => !p.why).map((p) => p.user_id);
    openDialog({
      title: `Langer Tag am ${dayLong(day)}`,
      body: `<label>Wer bleibt bis ${esc(g.long_until)} Uhr?<select name="who">
          ${people.map((r) => `<option value="${r.user_id}" ${r.user_id === now[0] ? "selected" : ""}>${esc(r.name)}</option>`).join("")}
          ${l.changed || !people.length ? `<option value="">wieder nach Wochenplan</option>` : ""}</select></label>
        ${people.length > 1 ? `<label>Zweite Person (optional)<select name="who2"><option value="">keine</option>
          ${people.map((r) => `<option value="${r.user_id}" ${r.user_id === now[1] ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label>` : ""}
        <p class="muted small">Gilt nur für diesen Tag. Zur Auswahl steht, wer dann in der Kanzlei sein kann. Wer dazukommt oder wegfällt, wird benachrichtigt.</p>`,
      onSubmit: async (f) => {
        await api("PUT", "/api/ausbildung/langer-tag", { group_id: gid, day,
          user_ids: f.who.value ? [f.who.value, f.who2?.value].filter(Boolean).map(Number) : [] });
        toast("Gespeichert."); again();
      },
    });
  });
}

async function swapDialog(gid, day, onDone) {
  const opts = await api("GET", `/api/ausbildung/tausch/moeglich?group_id=${gid}&give_day=${day}`);
  if (!opts.length) return void openDialog({ title: "Tausch nicht möglich", submitLabel: "", cancelLabel: "Schließen",
    body: `<p>Am ${esc(dayLong(day))} ist nachmittags sonst niemand aus der Gruppe in der Kanzlei.</p>` });
  const dlg = openDialog({
    title: `Langen Tag am ${dayLong(day)} tauschen`,
    body: `<label>Wer soll übernehmen?<select name="who">${opts.map((o) => `<option value="${o.user_id}">${esc(o.name)}</option>`).join("")}</select></label>
      <label>Welchen langen Tag übernehmen Sie dafür?<select name="take"></select></label>
      <label>Nachricht (optional)<input name="note" maxlength="500"></label>
      <p class="muted small">Der Tausch gilt, sobald die andere Person bestätigt.</p>`,
    submitLabel: "Anfragen",
    onSubmit: async (f) => {
      await api("POST", "/api/ausbildung/tausch", { group_id: gid, give_day: day, partner_id: +f.who.value, take_day: f.take.value || null, note: f.note.value.trim() || null });
      toast("Anfrage gesendet."); onDone();
    },
  });
  const f = $("form", dlg);
  const fill = () => {
    const o = opts.find((x) => x.user_id === +f.who.value);
    f.take.innerHTML = o.days.map((d) => `<option value="${d}">${esc(dayLong(d))}</option>`).join("") + `<option value="">keinen (Übernahme ohne Gegentag)</option>`;
  };
  f.who.onchange = fill;
  fill();
}

/* Arbeitszeiten eintragen (Partner/Verwaltung) */
const timesFields = (p, label, t, hint = "") => `<div class="label-like tp-label">${label}</div>${hint ? `<p class="muted small" style="margin:0 0 .3rem">${hint}</p>` : ""}
  <div class="tp-times"><label>von<input type="time" name="${p}_von" value="${esc(t?.von || "")}"></label>
  <label>bis<input type="time" name="${p}_bis" value="${esc(t?.bis || "")}"></label>
  <label>Pause (Min.)<input type="number" min="0" max="240" name="${p}_pause" value="${esc(t?.pause ?? "")}"></label></div>`;
function readTimes(f, p, label, optional = false) {
  const von = f[`${p}_von`].value, bis = f[`${p}_bis`].value, pause = f[`${p}_pause`].value;
  if (optional && !von && !bis && !pause) return null;
  if (!von || !bis) throw new Error(`${label}: Bitte „von“ und „bis“ eintragen.`);
  const t = { von, bis, pause: pause ? +pause : 0 };
  if (fixedMinutes(t) <= 0) throw new Error(`${label}: „bis“ muss nach „von“ liegen.`);
  return t;
}
const timesText = (t) => (t ? `${t.von}–${t.bis}${t.pause ? `, ${t.pause} Min. Pause` : ""} (${fmtMin(fixedMinutes(t))} Std.)` : "wie an einem normalen Tag");
/* Bleibt die Person laut Einteilung an diesem Wochentag lange? */
const isLate = (plan, k, p) => (plan.long_days[k] || []).includes(p.user_id);
/* Ein Wochentag im Plan einer Person: jede Uhrzeit ausgeschrieben, in zeitlicher Reihenfolge */
function planDayCell(d, late, until) {
  if (d.kind === "frei") return `<span class="muted">frei</span>`;
  const line = (label, von, bis) => `<div><span class="muted">${label}</span> <span class="tp-time">${esc(von)}–${esc(bis)}</span></div>`;
  const school = d.kind === "kanzlei" ? "" : d.school_von ? line("Schule", d.school_von, d.school_bis) : `<div class="muted">Schule</div>`;
  const office = d.kind === "schule" ? "" : line("Kanzlei", d.von, d.bis);
  return `${d.school_von && d.von < d.school_von ? office + school : school + office}
    ${d.ferien ? `<div class="muted">in den Ferien <span class="tp-time">${esc(d.ferien.von)}–${esc(d.ferien.bis)}</span></div>` : ""}
    ${!late ? "" : d.kind === "schule" ? `<div class="neg">langer Tag, aber ganztags Schule</div>`
      : d.bis < until ? `<div class="neg">langer Tag, aber nur bis ${esc(d.bis)}</div>` : `<div><b>langer Tag</b></div>`}`;
}

async function viewTrainingSetup() {
  const s = await api("GET", "/api/ausbildung/setup");
  const withPlan = s.groups.filter((g) => g.plans.length), rest = s.groups.filter((g) => !g.plans.length);
  const nameOf = (g, uid) => g.persons.find((p) => p.user_id === uid)?.display_name || "–";
  const sum = (m, soll) => `<span class="${m === soll ? "pos" : "warn-text"}">${fmtMin(m)}</span>`;
  app.innerHTML = `
    <h1>Ausbildung</h1>${trainingTabs("zeiten")}
    ${withPlan.map((g) => { const c = g.current; return `<div class="card">
      <div class="row"><h2 style="margin:0">${esc(g.name)}</h2><span class="spacer"></span><button class="primary" data-gplan="${g.id}">Arbeitszeit der Gruppe ändern …</button></div>
      <table class="tp-facts"><tbody>
        <tr><td>Wochenstunden</td><td><b>${fmtMin(c.weekly_minutes)}</b></td></tr>
        <tr><td>Vorgabe normaler Tag</td><td>${esc(timesText(c.normal))}</td></tr>
        <tr><td>Vorgabe langer Tag</td><td>${esc(timesText(c.long))}</td></tr>
        <tr><td>Vorgabe Schultage in den Ferien</td><td>${esc(timesText(c.ferien))}</td></tr>
        <tr><td>Wer bleibt lange?</td><td>${WORKDAYS.map((k, i) => `${DAYNAMES[i]}: ${c.long_days[k]?.length ? `<b>${esc(c.long_days[k].map((u) => nameOf(g, u)).join(" und "))}</b>` : `<span class="neg">niemand</span>`}`).join(" · ")}</td></tr>
      </tbody></table>
      ${g.plans.length > 1 || c.valid_from > todayIso() ? `<p class="muted small">Stände: ${g.plans.map((p) => `ab ${esc(fmtDate(p.valid_from))}${p.id === c.id ? " (angezeigt)" : ""} <button class="link small" data-gplan="${g.id}" data-pid="${p.id}">bearbeiten</button>${g.plans.length > 1 ? `<button class="link danger small" data-delg="${p.id}">entfernen</button>` : ""}`).join(" · ")}</p>`
        : `<p class="muted small">Gilt ab ${esc(fmtDate(c.valid_from))}. <button class="link danger small" data-delg="${c.id}">entfernen</button></p>`}
      <h2>Wochenplan je Person</h2>
      <p class="muted small">Hier steht für jede Person, wann sie in der Schule und wann sie in der Kanzlei ist. Diese Zeiten gelten, auch am langen Tag.</p>
      <div class="table-wrap"><table><thead><tr><th>Person</th>${WORKDAYS.map((k, i) => `<th>${DAYNAMES[i]}</th>`).join("")}<th class="num">Woche laut Plan</th><th></th></tr></thead><tbody>
        ${g.persons.map((p) => p.current ? `<tr><td><b>${esc(p.display_name)}</b>${p.current.weekly_minutes ? `<div class="muted small">${fmtMin(p.current.weekly_minutes)} Std./Woche</div>` : ""}
            ${p.plans.length > 1 ? `<div class="muted small">${p.plans.length} Stände</div>` : ""}
            ${p.current.from_group.length ? `<div class="small warn-text">noch Vorgaben der Gruppe</div>` : ""}
            ${p.ended ? `<div class="small neg">Plan endet: Sollzeit-Modell ab ${esc(fmtDate(p.ended))}</div>` : ""}${p.member ? "" : `<div class="small muted">nicht mehr in der Gruppe</div>`}</td>
          ${WORKDAYS.map((k) => `<td class="small">${planDayCell(p.current.days[k], isLate(c, k, p), c.long.bis)}</td>`).join("")}
          <td class="num small">Schulzeit ${sum(p.planned_school, p.weekly_minutes)}<br>Ferien ${sum(p.planned_ferien, p.weekly_minutes)}<br><span class="muted">von ${fmtMin(p.weekly_minutes)}</span></td>
          <td><button class="link" data-pplan="${g.id}|${p.user_id}">bearbeiten</button></td></tr>`
          : `<tr><td><b>${esc(p.display_name)}</b></td><td colspan="6" class="muted">noch kein Plan</td><td><button class="link" data-pplan="${g.id}|${p.user_id}">eintragen</button></td></tr>`).join("")}</tbody></table></div>
      <p class="muted small">Überstunden rechnet das Programm wie bisher je Woche: gestempelte Zeit plus angerechnete Schulstunden gegen die Wochenstunden.
        Weicht „Woche laut Plan“ davon ab, entstehen jede Woche planmäßig Plus- oder Minusstunden.</p></div>`; }).join("")}
    <div class="card"><h2>${withPlan.length ? "Weitere Gruppe" : "Arbeitszeit für eine Gruppe eintragen"}</h2>
      ${rest.length ? `<p class="muted small">Wählen Sie die Gruppe der Auszubildenden. Sie tragen Wochenstunden, Vorgaben und lange Tage einmal für alle ein und danach für jede Person einen eigenen Wochenplan mit Schul- und Kanzleizeiten.</p>
        <div class="row"><select id="newgroup" aria-label="Gruppe">${rest.map((g) => `<option value="${g.id}">${esc(g.name)}</option>`).join("")}</select>
        <button class="${withPlan.length ? "" : "primary"}" id="addplan">Arbeitszeit eintragen …</button></div>`
        : `<p class="muted">${withPlan.length ? "Alle Gruppen haben schon einen Plan." : `Es gibt noch keine Gruppe. <a href="#/urlaub/gruppen">Gruppe anlegen</a>`}</p>`}</div>`;
  const reload = () => viewTrainingSetup();
  const groupDialog = (g, plan) => {
    if (!g.persons.length) return toast("Die Gruppe hat noch keine Mitglieder.", "error");
    const base = plan || g.current;
    openDialog({
      title: `Arbeitszeit: ${g.name}`,
      body: `<div class="form-grid"><label>gültig ab<input type="date" name="valid_from" required value="${esc(plan ? plan.valid_from : base ? todayIso() : todayIso())}"></label>
          <label>Wochenstunden<input name="weekly" required inputmode="decimal" placeholder="z. B. 40 oder 38,5" value="${base ? esc(fmtMin(base.weekly_minutes)) : ""}"></label></div>
        ${plan ? `<p class="muted small">Mit demselben Datum ändern Sie diesen Stand, mit einem anderen Datum legen Sie einen neuen an.</p>` : base ? `<p class="muted small">Bis zum Tag davor gilt weiter der bisherige Stand.</p>` : ""}
        <p class="muted small">Die Uhrzeiten sind Vorgaben: Sie gelten, bis Sie für eine Person eigene Zeiten eintragen, und an Tagen, an denen nach einem Tausch oder Ersatz jemand anderes lange bleibt.</p>
        ${timesFields("normal", "Normaler Tag", base?.normal)}
        ${timesFields("long", "Langer Tag", base?.long || { bis: "18:00" })}
        ${timesFields("ferien", "Schultage in den Ferien", base?.ferien, "Leer = wie an einem normalen Tag.")}
        <div class="label-like tp-label">Wer bleibt an welchem Tag lange?</div>
        <p class="muted small" style="margin:0 0 .4rem">Eine Person genügt. Eine zweite können Sie zusätzlich eintragen; gewarnt wird erst, wenn keine von beiden da ist.</p>
        ${WORKDAYS.map((k, i) => `<div class="tp-line"><span>${DAYNAMES[i]}</span>${[0, 1].map((n) => `<select name="long${n}_${k}" aria-label="${DAYNAMES[i]}, ${n ? "zweite" : "erste"} Person"><option value="">${n ? "keine zweite Person" : "niemand"}</option>
          ${g.persons.map((p) => `<option value="${p.user_id}" ${base?.long_days[k]?.[n] === p.user_id ? "selected" : ""}>${esc(p.display_name)}</option>`).join("")}</select>`).join("")}</div>`).join("")}
        <p class="muted small">Die Einteilung gilt auch in den Ferien.</p>`,
      onSubmit: async (f) => {
        const weekly = parseHours(f.weekly.value);
        if (!weekly || weekly < 0) throw new Error("Bitte die Wochenstunden eintragen.");
        if (!f.valid_from.value) throw new Error("Bitte „gültig ab“ eintragen.");
        await api("PUT", `/api/ausbildung/groups/${g.id}/plan`, {
          valid_from: f.valid_from.value, weekly_minutes: weekly, normal: readTimes(f, "normal", "Normaler Tag"),
          long: readTimes(f, "long", "Langer Tag"), ferien: readTimes(f, "ferien", "Schultage in den Ferien", true),
          long_days: Object.fromEntries(WORKDAYS.map((k) => [k, [f[`long0_${k}`].value, f[`long1_${k}`].value].filter(Boolean).map(Number)])),
        });
        toast("Gespeichert."); reload();
      },
    });
  };
  const personDialog = (g, p, plan) => {
    const base = plan || p.current;
    const dayOf = (k) => base?.days[k] || { kind: "kanzlei" };
    const std = (k) => (isLate(g.current, k, p) ? g.current.long : g.current.normal);
    const holidayStd = (k) => (isLate(g.current, k, p) ? g.current.long : g.current.ferien || g.current.normal);
    const timeInputs = (n, von, bis) => `<label>von<input type="time" name="${n}_von" value="${esc(von || "")}"></label><label>bis<input type="time" name="${n}_bis" value="${esc(bis || "")}"></label>`;
    const pauseInput = (n, v) => `<label>Pause (Min.)<input type="number" min="0" max="240" name="${n}_pause" value="${esc(v ?? 0)}"></label>`;
    const spanMinutes = (von, bis) => (von && bis ? fixedMinutes({ von, bis, pause: 0 }) : 0);
    const dlg = openDialog({
      title: `Wochenplan: ${p.display_name}`,
      body: `${p.plans.length > 1 ? `<label>Stand<select name="version">${p.plans.map((x) => `<option value="${x.id}" ${x.id === base.id ? "selected" : ""}>ab ${esc(fmtDate(x.valid_from))}</option>`).join("")}</select></label>` : ""}
        <div class="form-grid"><label>gültig ab<input type="date" name="valid_from" required value="${esc(base ? base.valid_from : g.current.valid_from)}"></label>
          <label>Wochenstunden, falls abweichend<input name="weekly" inputmode="decimal" placeholder="wie die Gruppe (${esc(fmtMin(g.current.weekly_minutes))})" value="${base?.weekly_minutes ? esc(fmtMin(base.weekly_minutes)) : ""}"></label></div>
        ${base ? `<p class="muted small">Mit demselben Datum ändern Sie diesen Stand, auch rückwirkend. Ein anderes Datum legt einen neuen Stand an, z. B. zum neuen Schulhalbjahr.</p>` : ""}
        ${WORKDAYS.map((k, i) => { const d = dayOf(k), late = isLate(g.current, k, p); return `<div class="tp-day" data-day="${k}">
          <label class="tp-line"><span>${DAYNAMES[i]}</span><select name="kind_${k}">${Object.entries(PLAN_KINDS).map(([v, l]) => `<option value="${v}" ${v === d.kind ? "selected" : ""}>${l}</option>`).join("")}</select>
            <span class="tp-sum muted small" data-sum></span></label>
          ${late ? `<p class="small" style="margin:0 0 .3rem"><b>Langer Tag:</b> Bitte bis ${esc(g.current.long.bis)} Uhr eintragen.</p>` : ""}
          <div class="tp-row" data-f="school"><b>Schule</b>${timeInputs(`school_${k}`, d.school_von, d.school_bis)}
            <label>zählt (Std.)<input name="school_${k}" inputmode="decimal" placeholder="ganze Zeit" value="${d.school && d.school !== spanMinutes(d.school_von, d.school_bis) ? esc(fmtMin(d.school)) : ""}"></label></div>
          <div class="tp-row" data-f="office"><b>Kanzlei</b>${timeInputs(`k_${k}`, d.von || std(k).von, d.bis || std(k).bis)}${pauseInput(`k_${k}`, d.von ? d.pause : std(k).pause)}</div>
          <div class="tp-row" data-f="school"><b>Kanzlei in den Ferien</b>${timeInputs(`f_${k}`, (d.ferien || holidayStd(k)).von, (d.ferien || holidayStd(k)).bis)}${pauseInput(`f_${k}`, (d.ferien || holidayStd(k)).pause)}</div></div>`; }).join("")}
        <p class="tp-day" data-week></p>
        <p class="muted small">„zählt (Std.)“ sind die Stunden, die der Schultag als Arbeitszeit zählt. Leer heißt: die ganze Schulzeit.</p>
        ${plan || p.plans.length > 1 ? `<button type="button" class="link danger" data-delplan>Diesen Stand entfernen</button>` : ""}`,
      onSubmit: async (f) => {
        if (!f.valid_from.value) throw new Error("Bitte „gültig ab“ eintragen.");
        const days = {};
        WORKDAYS.forEach((k, i) => {
          const kind = f[`kind_${k}`].value, office = kind === "kanzlei" || kind === "beides", school = kind === "schule" || kind === "beides";
          const d = days[k] = { kind };
          if (office) Object.assign(d, readTimes(f, `k_${k}`, `${DAYNAMES[i]}, Kanzlei`));
          if (school) {
            d.school_von = f[`school_${k}_von`].value; d.school_bis = f[`school_${k}_bis`].value;
            if (!d.school_von || !d.school_bis) throw new Error(`${DAYNAMES[i]}, Schule: Bitte „von“ und „bis“ eintragen.`);
            d.school = f[`school_${k}`].value.trim() ? parseHours(f[`school_${k}`].value) : null;
            d.ferien = readTimes(f, `f_${k}`, `${DAYNAMES[i]}, Kanzlei in den Ferien`);
          }
        });
        await api("PUT", `/api/ausbildung/persons/${p.user_id}/plan`, { group_id: g.id, valid_from: f.valid_from.value,
          weekly_minutes: f.weekly.value.trim() ? parseHours(f.weekly.value) : null, days });
        toast("Gespeichert."); reload();
      },
    });
    const f = $("form", dlg);
    const show = () => {
      let total = 0, ferien = 0;
      WORKDAYS.forEach((k) => {
        const kind = f[`kind_${k}`].value, box = $(`[data-day=${k}]`, f);
        const office = kind === "kanzlei" || kind === "beides", school = kind === "schule" || kind === "beides";
        $$("[data-f=office]", box).forEach((x) => { x.hidden = !office; });
        $$("[data-f=school]", box).forEach((x) => { x.hidden = !school; });
        const mins = (n) => Math.max(0, spanMinutes(f[`${n}_von`].value, f[`${n}_bis`].value) - (+f[`${n}_pause`].value || 0));
        const own = f[`school_${k}`].value.trim();
        const day = (office ? mins(`k_${k}`) : 0) + (!school ? 0 : own ? parseHours(own) || 0 : Math.max(0, spanMinutes(f[`school_${k}_von`].value, f[`school_${k}_bis`].value)));
        $("[data-sum]", box).textContent = kind === "frei" ? "" : `${fmtMin(day)} Std.`;
        total += day; ferien += school ? mins(`f_${k}`) : day;
      });
      $("[data-week]", f).innerHTML = `<b>Woche: ${fmtMin(total)} Std.</b>, in den Ferien ${fmtMin(ferien)} Std. <span class="muted">(Wochenstunden: ${fmtMin((f.weekly.value.trim() && parseHours(f.weekly.value)) || g.current.weekly_minutes)})</span>`;
    };
    f.addEventListener("input", show);
    show();
    if (f.version) f.version.onchange = () => { const x = p.plans.find((y) => y.id === +f.version.value); dlg.close(); personDialog(g, p, x); };
    const del = $("[data-delplan]", f);
    if (del) del.onclick = async () => {
      try { await api("DELETE", `/api/ausbildung/persons/plan/${base.id}`); dlg.close(); toast("Entfernt."); reload(); } catch (e) { toast(e.message, "error"); }
    };
  };
  $$("[data-gplan]").forEach((b) => b.onclick = () => {
    const g = s.groups.find((x) => x.id === +b.dataset.gplan);
    groupDialog(g, b.dataset.pid ? g.plans.find((p) => p.id === +b.dataset.pid) : null);
  });
  $$("[data-pplan]").forEach((b) => b.onclick = () => {
    const [gid, uid] = b.dataset.pplan.split("|").map(Number), g = s.groups.find((x) => x.id === gid);
    personDialog(g, g.persons.find((p) => p.user_id === uid));
  });
  $$("[data-delg]").forEach((b) => b.onclick = () => openDialog({
    title: "Arbeitszeit der Gruppe entfernen?", submitLabel: "Entfernen", danger: true,
    body: `<p>Für diese Zeit gilt dann der vorherige Stand oder, wenn es keinen gibt, das Sollzeit-Modell der Person.</p>`,
    onSubmit: async () => { await api("DELETE", `/api/ausbildung/groups/plan/${b.dataset.delg}`); reload(); },
  }));
  const add = $("#addplan");
  if (add) add.onclick = () => groupDialog(s.groups.find((x) => x.id === +$("#newgroup").value), null);
}

async function viewTrainingHolidays() {
  const { ferien, groups, school_days: extra, ferien_bis } = await api("GET", "/api/ausbildung/setup");
  const withPlan = groups.filter((g) => g.plans.length);
  app.innerHTML = `
    <h1>Ausbildung</h1>${trainingTabs("ferien")}
    <div class="card"><div class="row"><h2 style="margin:0">Schulferien</h2><span class="spacer"></span><button class="primary" id="add">+ Ferien</button></div>
      <p class="muted small">In diesen Zeiten sind die Auszubildenden auch an ihren Schultagen in der Kanzlei. Fällt die Schule an einem einzelnen Tag
        für alle aus, tragen Sie ihn hier ebenfalls ein. Die Ferien in Nordrhein-Westfalen sind bis zum ${esc(fmtDate(ferien_bis))} schon eingetragen.
        Bewegliche Ferientage legt jede Schule selbst fest, sie fehlen deshalb.</p>
      ${ferien.length ? `<table><thead><tr><th>Bezeichnung</th><th>von</th><th>bis</th><th></th></tr></thead><tbody>${ferien.map((x) => `<tr>
        <td><b>${esc(x.name)}</b>${x.source === "nrw" ? ` <span class="badge">NRW</span>` : ""}</td><td>${esc(dayLong(x.start_date))}</td><td>${esc(dayLong(x.end_date))}</td>
        <td style="white-space:nowrap"><button class="link" data-edit="${x.id}">bearbeiten</button><button class="link danger" data-del="${x.id}">entfernen</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">Noch keine Ferien eingetragen.</p>`}</div>
    <div class="card"><div class="row"><h2 style="margin:0">Weitere Schultage für alle</h2><span class="spacer"></span>${withPlan.length ? `<button class="primary" id="addday">+ Schultag</button>` : ""}</div>
      <p class="muted small">An diesen Tagen ist die ganze Gruppe in der Schule, zusätzlich zu den Schultagen im Wochenplan und auch in den Ferien. Einen langen Tag gibt es dann nicht.</p>
      ${extra.length ? `<table><thead><tr><th>Tag</th><th>Uhrzeit</th><th>zählt</th><th>Bezeichnung</th>${withPlan.length > 1 ? "<th>Gruppe</th>" : ""}<th></th></tr></thead><tbody>${extra.map((x) => `<tr>
        <td><b>${esc(dayLong(x.day))}</b></td><td>${esc(x.von)}–${esc(x.bis)}</td><td>${fmtMin(x.minutes)} Std.</td><td>${esc(x.name || "")}</td>${withPlan.length > 1 ? `<td>${esc(x.group_name)}</td>` : ""}
        <td><button class="link danger" data-delday="${x.id}">entfernen</button></td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">${withPlan.length ? "Keine weiteren Schultage eingetragen." : "Bitte zuerst unter „Arbeitszeiten“ eine Gruppe einrichten."}</p>`}</div>`;
  if ($("#addday")) $("#addday").onclick = () => openDialog({
    title: "Schultag für alle eintragen",
    body: `${withPlan.length > 1 ? `<label>Gruppe<select name="group">${withPlan.map((g) => `<option value="${g.id}">${esc(g.name)}</option>`).join("")}</select></label>` : ""}
      <label>Datum<input type="date" name="day" required></label>
      <label>Bezeichnung (optional)<input name="name" maxlength="100" placeholder="z. B. Prüfungsvorbereitung"></label>
      <div class="tp-times" style="grid-template-columns:repeat(3,minmax(0,1fr))"><label>von<input type="time" name="von" required></label><label>bis<input type="time" name="bis" required></label>
        <label>zählt (Std.)<input name="mins" inputmode="decimal" placeholder="ganze Zeit"></label></div>
      <p class="muted small">„zählt (Std.)“ sind die Stunden, die der Tag als Arbeitszeit zählt. Alle in der Gruppe werden benachrichtigt.</p>`,
    onSubmit: async (f) => {
      if (!f.day.value || !f.von.value || !f.bis.value) throw new Error("Bitte Datum, „von“ und „bis“ eintragen.");
      await api("POST", "/api/ausbildung/schultage", { group_id: f.group ? +f.group.value : withPlan[0].id, day: f.day.value, name: f.name.value.trim() || null,
        von: f.von.value, bis: f.bis.value, minutes: f.mins.value.trim() ? parseHours(f.mins.value) : null });
      toast("Gespeichert."); viewTrainingHolidays();
    },
  });
  $$("[data-delday]").forEach((b) => b.onclick = async () => {
    try { await api("DELETE", `/api/ausbildung/schultage/${b.dataset.delday}`); toast("Entfernt."); } catch (e) { toast(e.message, "error"); }
    viewTrainingHolidays();
  });
  const dialog = (x) => openDialog({
    title: x ? "Ferien bearbeiten" : "Ferien eintragen",
    body: `<label>Bezeichnung<input name="name" required value="${esc(x?.name || "")}" placeholder="z. B. Osterferien 2027"></label>
      <div class="form-grid"><label>erster Ferientag<input type="date" name="s" required value="${esc(x?.start_date || "")}"></label>
      <label>letzter Ferientag<input type="date" name="e" required value="${esc(x?.end_date || "")}"></label></div>`,
    onSubmit: async (f) => {
      if (!f.name.value.trim() || !f.s.value || !f.e.value) throw new Error("Bitte Bezeichnung und beide Tage eintragen.");
      await api(x ? "PUT" : "POST", `/api/ausbildung/ferien${x ? `/${x.id}` : ""}`, { name: f.name.value.trim(), start_date: f.s.value, end_date: f.e.value });
      viewTrainingHolidays();
    },
  });
  $("#add").onclick = () => dialog(null);
  $$("[data-edit]").forEach((b) => b.onclick = () => dialog(ferien.find((x) => x.id === +b.dataset.edit)));
  $$("[data-del]").forEach((b) => b.onclick = async () => {
    try { await api("DELETE", `/api/ausbildung/ferien/${b.dataset.del}`); } catch (e) { toast(e.message, "error"); }
    viewTrainingHolidays();
  });
}

/* Benachrichtigungen */
async function updateBell() {
  try {
    const n = await api("GET", "/api/notifications");
    state.notifications = n;
    const c = $("#bell .count");
    if (c) { c.textContent = n.unread || ""; c.hidden = !n.unread; }
  } catch { /* egal */ }
}
async function viewNotifications() {
  const n = await api("GET", "/api/notifications");
  app.innerHTML = `
    <div class="row"><h1 style="margin:0">Benachrichtigungen</h1><span class="spacer"></span>
      ${n.unread ? `<button id="readall">Alle als gelesen markieren</button>` : ""}</div>
    <div class="card" style="margin-top:.8rem">
      ${n.items.length ? n.items.map((x) => `<div class="notif ${x.read_at ? "" : "unread"}" data-id="${x.id}" data-link="${esc(x.link || "")}">
        <div><b>${esc(x.title)}</b></div>${x.body ? `<div>${esc(x.body)}</div>` : ""}
        <div class="muted small">${esc(fmtDateTime(x.created_at))}</div></div>`).join("")
        : `<p class="muted">Keine Benachrichtigungen.</p>`}
    </div>`;
  const ra = $("#readall");
  if (ra) ra.onclick = async () => { await api("POST", "/api/notifications/read-all"); updateBell(); viewNotifications(); };
  $$(".notif").forEach((el) => el.onclick = async () => {
    if (el.classList.contains("unread")) await api("POST", `/api/notifications/${el.dataset.id}/read`).catch(() => {});
    updateBell();
    if (el.dataset.link) location.hash = el.dataset.link;
  });
}

/* ------------------------------------------------------------------ Start */
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
boot();
