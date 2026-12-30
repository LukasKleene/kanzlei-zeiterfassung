"""Urlaub-Start: Urlaubsstände aller Personen bei Einführung des Programms auf einmal übernehmen.

Je Person werden eingetragen:
  Urlaubstage pro Jahr  – wird im Sollzeit-Modell hinterlegt und gilt damit auch in den
                          Folgejahren (kein neues Modell nötig).
  Übertrag Vorjahr      – Resturlaub aus dem Vorjahr (Buchung „startbestand“).
  Vor Start genommen    – im Einführungsjahr vor dem Programmstart genommene Tage
                          (Buchung „bereits_genommen“).
  Noch offen            – Stand laut bisheriger Liste, nur zur Kontrolle:
                          Übertrag + Anspruch − genommen = noch offen.

Beginnt das Sollzeit-Modell erst im Laufe des Jahres (z. B. am Programmstart 01.12.), würde
das Programm für das Einführungsjahr nur den Anspruch ab diesem Monat zählen. Diese Lücke wird
mit einer Korrektur „Jahresanspruch angeglichen“ geschlossen. Weicht „noch offen“ vom
rechnerischen Wert ab, kann die Abweichung als Korrektur gebucht werden – dann stimmt das Konto
mit der bisherigen Liste überein.

Erneutes Speichern ersetzt die früheren Buchungen dieser Seite (Spalte origin, Migration 9).
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date

from fastapi import HTTPException

from . import audit
from .timeutil import local_today, now_utc, to_db
from .vacation import Person, clean, fmt_days, max_two_decimals

ORIGIN_ANSPRUCH = "uebernahme_anspruch"
ORIGIN_ABGLEICH = "uebernahme_abgleich"
# Eingaben haben zwei Nachkommastellen, gerechnet wird genau: Kleineres ist keine Abweichung.
TOLERANCE = 0.005


def employed_months(p: Person, year: int) -> int:
    n = 0
    for m in range(1, 13):
        first = date(year, m, 1)
        last = date(year + (m == 12), m % 12 + 1, 1).toordinal() - 1
        if p.calc._employed(first) and p.calc._employed(date.fromordinal(last)):
            n += 1
    return n


def current_schedule(p: Person, today: date):
    """Das heute gültige Sollzeit-Modell, sonst das erste (beginnt erst später)."""
    return p.calc.schedule_for(today) or (p.calc.schedules[0] if p.calc.schedules else None)


def _adjustments(c: sqlite3.Connection, uid: int, year: int) -> dict[str, float]:
    out = {"startbestand": 0.0, "bereits_genommen": 0.0, ORIGIN_ANSPRUCH: 0.0,
           ORIGIN_ABGLEICH: 0.0, "sonstige": 0.0, "n": 0}
    for r in c.execute("SELECT kind, days, origin FROM vacation_adjustments WHERE user_id = ? "
                       "AND year = ?", (uid, year)):
        if r["origin"] in (ORIGIN_ANSPRUCH, ORIGIN_ABGLEICH):
            out[r["origin"]] += r["days"]
            out["n"] += 1
        elif r["kind"] in ("startbestand", "bereits_genommen"):
            out[r["kind"]] += r["days"]
            out["n"] += 1
        else:
            out["sonstige"] += r["days"]
    return out


def row_state(c: sqlite3.Connection, uid: int, year: int, today: date | None = None) -> dict:
    today = today or local_today()
    p = Person(c, uid)
    sched = current_schedule(p, today)
    adj = _adjustments(c, uid, year)
    acc = p.account(year, today=today)
    carry_from_program = p.tracking_year() < year
    bg = acc["already_taken_before"]
    # Stand zum Programmstart (ohne das, was seither im Programm erfasst wurde)
    at_start = acc["carried_over"] + acc["entitlement"] - bg
    return {
        "user_id": uid,
        "display_name": p.user["display_name"],
        "role": p.user["role"],
        "tracking_start": p.user["tracking_start"],
        "has_schedule": sched is not None,
        "days_per_year": sched["vacation_days_per_year"] if sched else None,
        "months": employed_months(p, year),
        "carry_from_program": carry_from_program,
        "carried_over": acc["carried_over"],
        "taken_before": bg,
        "other_adjustments": adj["sonstige"],
        "deviation_booked": adj[ORIGIN_ABGLEICH],
        "saved": adj["n"] > 0,
        "open_at_start": at_start,
        "entitlement": acc["entitlement"],
        "in_program": acc["taken"] - bg + acc["planned"],
        "available": acc["available"],
    }


def apply_row(c: sqlite3.Connection, *, uid: int, year: int, days_per_year: float,
              carry: float | None, taken: float, open_days: float | None,
              book_deviation: bool, reason: str | None, actor_id: int,
              today: date | None = None) -> bool:
    """Übernimmt den Stand einer Person. Gibt zurück, ob sich etwas geändert hat."""
    today = today or local_today()
    u = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if u is None or u["deleted_at"]:
        raise HTTPException(404, "Unbekannte Person.")
    name = u["display_name"]
    for label, v in (("Urlaubstage pro Jahr", days_per_year), ("Übertrag", carry),
                     ("Vor Start genommen", taken), ("Noch offen", open_days)):
        if v is not None and not max_two_decimals(v):
            raise HTTPException(400, f"{name}: {label} bitte mit höchstens zwei Nachkommastellen.")
    p = Person(c, uid)
    sched = current_schedule(p, today)
    if sched is None:
        raise HTTPException(400, f"{name}: Es gibt noch kein Sollzeit-Modell. Bitte zuerst unter "
                                 "Verwaltung › Personen die Sollzeit eintragen.")
    carry_from_program = p.tracking_year() < year
    if carry_from_program:
        carry = None          # Übertrag rechnet das Programm aus dem Vorjahr
    before = row_state(c, uid, year, today)
    adj_before = _adjustments(c, uid, year)
    reason = (reason or "").strip() or None

    # 1. Urlaubstage pro Jahr im Sollzeit-Modell – gilt damit auch für die Folgejahre.
    #    Geändert werden das am 01.01. gültige Modell und alle späteren bis heute; künftige
    #    Modelle nur, wenn sie noch keinen oder den bisherigen Wert haben.
    old_dpy = sched["vacation_days_per_year"]
    s0 = p.calc.schedule_for(date(year, 1, 1))
    start_vf = s0["valid_from"] if s0 else p.calc.schedules[0]["valid_from"]
    for s in p.calc.schedules:
        if s["valid_from"] < start_vf or s["vacation_days_per_year"] == days_per_year:
            continue
        if (s["valid_from"] > today.isoformat() and s["vacation_days_per_year"] is not None
                and s["vacation_days_per_year"] != old_dpy):
            continue
        c.execute("UPDATE work_schedules SET vacation_days_per_year = ? WHERE id = ?",
                  (days_per_year, s["id"]))
        audit.log(c, actor_id=actor_id, target_user_id=uid, entity="sollzeit", entity_id=s["id"],
                  action="geaendert", old={"vacation_days_per_year": s["vacation_days_per_year"]},
                  new={"vacation_days_per_year": days_per_year},
                  reason=reason or "Urlaub-Start: Urlaubstage pro Jahr übernommen")

    # 2. Frühere Übernahme-Buchungen dieses Jahres ersetzen
    c.execute(f"""DELETE FROM vacation_adjustments WHERE user_id = ? AND year = ?
                  AND (kind IN ('startbestand', 'bereits_genommen')
                       OR origin IN ('{ORIGIN_ANSPRUCH}', '{ORIGIN_ABGLEICH}'))""", (uid, year))
    now = to_db(now_utc())

    def add(kind: str, days: float, text: str, origin: str | None = None) -> None:
        c.execute("""INSERT INTO vacation_adjustments (user_id, year, kind, days, reason,
                         created_at, created_by, origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                  (uid, year, kind, days, text, now, actor_id, origin))

    note = f" – {reason}" if reason else ""
    if carry:
        add("startbestand", carry, f"Übertrag aus {year - 1} (Urlaub-Start){note}")
    if taken:
        add("bereits_genommen", taken, f"Vor Programmstart genommen (Urlaub-Start){note}")

    # 3. Jahresanspruch im Einführungsjahr angleichen, falls das Modell erst später beginnt
    months = employed_months(p, year)
    expected = clean(months * days_per_year / 12)
    base, _ = Person(c, uid).entitlement(year)
    if abs(expected - base) > 1e-9:
        add("korrektur", expected - base,
            f"Jahresanspruch {year} angeglichen: {fmt_days(days_per_year)} Tage/Jahr"
            + (f" für {months} Monate" if months < 12 else "")
            + f", Sollzeit-Modell zählt sonst nur {fmt_days(base)} (Urlaub-Start)", ORIGIN_ANSPRUCH)

    # 4. Abgleich mit „noch offen“ laut bisheriger Liste
    acc = Person(c, uid).account(year, today=today)
    at_start = acc["carried_over"] + acc["entitlement"] - acc["already_taken_before"]
    deviation = (open_days - at_start) if open_days is not None else 0.0
    if book_deviation and abs(deviation) >= TOLERANCE:
        add("korrektur", deviation,
            f"Abgleich mit bisherigem Stand: noch offen {fmt_days(open_days)} statt rechnerisch "
            f"{fmt_days(at_start)} (Urlaub-Start){note}", ORIGIN_ABGLEICH)

    after = row_state(c, uid, year, today)
    adj_after = _adjustments(c, uid, year)
    keys = ("startbestand", "bereits_genommen", ORIGIN_ANSPRUCH, ORIGIN_ABGLEICH)
    if (old_dpy == days_per_year and all(abs(adj_before[k] - adj_after[k]) < 1e-9 for k in keys)):
        return False

    def snap(st: dict, adj: dict, dpy) -> dict:
        return {"jahr": year, "urlaubstage_jahr": dpy, "uebertrag_vorjahr": st["carried_over"],
                "vor_start_genommen": st["taken_before"], "angleich_anspruch": adj[ORIGIN_ANSPRUCH],
                "abgleich_bisheriger_stand": adj[ORIGIN_ABGLEICH],
                "offen_bei_start": st["open_at_start"]}

    audit.log(c, actor_id=actor_id, target_user_id=uid, entity="urlaubskonto", entity_id=uid,
              action="uebernahme_gesetzt", old=snap(before, adj_before, old_dpy),
              new=snap(after, adj_after, days_per_year),
              reason=reason or "Urlaub-Start: Urlaubsstand bei Einführung übernommen")
    return True


def _old_rounding(x: float) -> float:
    """Aufrundung auf halbe Tage bis 0.2.78 (nur noch für die Umrechnung alter Buchungen)."""
    return math.ceil(round(x * 2, 4)) / 2


def remove_rounding(c: sqlite3.Connection, today: date | None = None) -> int:
    """Einmalig beim Update auf 0.2.79: gespeicherte Korrekturen an den Anspruch ohne Rundung
    anpassen. Gibt die Anzahl geänderter Korrekturen zurück.

    Bis 0.2.78 wurde der Anspruch auf halbe Tage aufgerundet, und die Korrekturen des
    Urlaub-Starts wurden gegen diesen gerundeten Wert gebucht. Ohne Anpassung ergäbe z. B.
    28 Tage/Jahr mit Modell ab 01.12. jetzt 27,83 statt 28 Tage. Der mit „noch offen“
    abgeglichene Stand bleibt unverändert.
    """
    today = today or local_today()
    changed = 0
    pairs = c.execute("SELECT DISTINCT user_id, year FROM vacation_adjustments "
                      "WHERE origin IN (?, ?)", (ORIGIN_ANSPRUCH, ORIGIN_ABGLEICH)).fetchall()
    for uid, year in [(r["user_id"], r["year"]) for r in pairs]:
        p = Person(c, uid)
        rows = {r["origin"]: r for r in c.execute(
            "SELECT * FROM vacation_adjustments WHERE user_id = ? AND year = ? "
            "AND origin IN (?, ?)", (uid, year, ORIGIN_ANSPRUCH, ORIGIN_ABGLEICH))}
        booked = rows[ORIGIN_ANSPRUCH]["days"] if ORIGIN_ANSPRUCH in rows else 0.0
        base, _ = p.entitlement(year)
        sched = current_schedule(p, today)
        exact = employed_months(p, year) * ((sched["vacation_days_per_year"] if sched else 0) or 0) / 12
        # Gebucht wurde gegen den gerundeten Anspruch – vor dem 11.12.2026 ohne, danach mit dem
        # Monat, in den nur die Startwoche des ersten Modells hineinreicht. Es gilt die Zählung,
        # die zu den Urlaubstagen pro Jahr passt. Passt keine (Modell seither geändert), bleibt
        # die bisher angezeigte Summe erhalten.
        shown = _old_rounding(p.entitlement(year, start_week=True)[0]) + booked
        totals = [shown, _old_rounding(base) + booked]
        old_total = next((t for t in totals if abs(t - _old_rounding(exact)) < 1e-6), None)
        target = exact if old_total is not None else shown
        old_total = shown if old_total is None else old_total
        new: dict[str, float] = {}
        if ORIGIN_ANSPRUCH in rows:
            new[ORIGIN_ANSPRUCH] = target - base
        else:
            target = base
        if ORIGIN_ABGLEICH in rows:
            new[ORIGIN_ABGLEICH] = old_total + rows[ORIGIN_ABGLEICH]["days"] - target
        for origin, days in new.items():
            r, days = rows[origin], clean(days)
            if abs(days - r["days"]) < 1e-6:
                continue
            c.execute("UPDATE vacation_adjustments SET days = ?, reason = ? WHERE id = ?",
                      (days, f"{r['reason']} – ohne Rundung neu berechnet", r["id"]))
            audit.log(c, actor_id=None, target_user_id=uid, entity="urlaubskonto",
                      entity_id=r["id"], action="geaendert", old={"days": r["days"]},
                      new={"days": days},
                      reason="Programm-Update: Urlaubsanspruch wird nicht mehr gerundet")
            changed += 1
    return changed
