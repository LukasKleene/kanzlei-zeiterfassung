"""PDF-Fassungen der Urlaubs-Übersichten (Jahresübersicht, Abwesenheitskalender, Antrag).

Liefert denselben Inhalt wie die Bildschirmansicht bzw. deren Druckfassung, im Layout des
Arbeitszeitnachweises (zeiterfassung/pdf.py), aber im Querformat und bei Bedarf mehrseitig.
"""

from __future__ import annotations

from datetime import datetime

from .config import TZ
from .pdf import BEIGE_LIGHT, MARGIN, MONTHS, MOSS, MUSTARD, OnePagePdf, fit, text_width, wrap
from .vacation import fmt_days

WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# Farben wie in der Oberfläche (style.css, helles Farbschema): (Hintergrund, Schrift)
CAL_COLORS = {
    "urlaub": ((221, 232, 225), (47, 74, 61)),
    "krank": ((251, 220, 217), (140, 29, 19)),
    "kind_krank": ((251, 220, 217), (140, 29, 19)),
    "sonderurlaub": ((231, 220, 247), (75, 42, 123)),
    "fortbildung": ((253, 240, 207), (122, 82, 0)),
    "ueberstundenabbau": ((217, 240, 227), (31, 96, 64)),
    "abwesend": ((235, 231, 223), (79, 73, 61)),
    "kanzlei": ((219, 231, 245), (31, 68, 112)),
    "vertretung": ((200, 236, 238), (13, 85, 96)),
}
CAL_SHORT = {"urlaub": "U", "krank": "K", "kind_krank": "KK", "sonderurlaub": "S",
             "fortbildung": "F", "ueberstundenabbau": "G", "abwesend": "A"}
RED = (180, 35, 24)


def _header(pdf: OnePagePdf, title: str, sub: str, kanzlei: str, page: int | None = None) -> float:
    """Kopf wie beim Arbeitszeitnachweis; liefert die y-Position unter dem Kopf."""
    top = pdf.h - MARGIN
    pdf.text_rgb(MARGIN, top - 14, title, 16, MOSS, bold=True)
    pdf.rect(MARGIN, top - 40, 60, 2, 0, rgb=MUSTARD)
    pdf.text(MARGIN, top - 30, sub, 10)
    name_w = min(300.0, pdf.w - 2 * MARGIN - text_width(title, 16, bold=True) - 24)
    for k_size, max_lines in ((9.5, 2), (8.5, 3), (7.5, 3)):
        k_lines = wrap(kanzlei, k_size, name_w)
        if len(k_lines) <= max_lines:
            break
    if len(k_lines) > max_lines:
        k_lines = k_lines[:max_lines - 1] + [fit(" ".join(k_lines[max_lines - 1:]), k_size, name_w)]
    k_y = top - 10
    for line in k_lines:
        pdf.text(pdf.w - MARGIN, k_y, line, k_size, align="right", gray=0.35)
        k_y -= k_size + 1.5
    if page:
        pdf.text(pdf.w - MARGIN, min(k_y - 1, top - 32), f"Seite {page}", 8, align="right",
                 gray=0.35)
    return top - 62


def _footer(pdf: OnePagePdf) -> None:
    pdf.text(pdf.w / 2, MARGIN - 14, f"Erstellt am {datetime.now(TZ):%d.%m.%Y %H:%M} · "
             "Kanzlei-Zeiterfassung", 6.5, align="center", gray=0.5)


def _notes(pdf: OnePagePdf, y: float, lines: list[str], size: float = 7.5) -> float:
    for line in lines:
        for part in wrap(line, size, pdf.w - 2 * MARGIN):
            pdf.text(MARGIN, y, part, size, gray=0.35)
            y -= size + 2.5
    return y


# ------------------------------------------------------------- Jahresübersicht
def vacation_overview_pdf(rows: list[dict], jahr: int, kanzlei: str,
                          type_labels: dict[str, str]) -> bytes:
    """rows: Ergebnis von /api/vacation/overview."""
    pdf = OnePagePdf(landscape=True)
    title = f"Urlaubsübersicht {jahr}"
    sub = "Urlaub & Abwesenheit aller Personen"
    x0, x1 = MARGIN, pdf.w - MARGIN
    # (Überschrift, Schlüssel, rechte Kante bzw. linke Kante bei „Name“/„Sonstiges“)
    cols = [("Name", "name", x0 + 4), ("Anspruch", "entitlement", x0 + 262),
            ("Übertrag", "carried_over", x0 + 312), ("genommen", "taken", x0 + 364),
            ("geplant", "planned", x0 + 408), ("beantragt", "pending", x0 + 458),
            ("Rest", "available", x0 + 498), ("Rest n. Anträgen", "available_after_pending", x0 + 572),
            ("Krank", "krank", x0 + 612), ("Sonstiges", "other", x0 + 624)]
    notes = ["Alle Angaben in Arbeitstagen der jeweiligen Person. „Genommen“ = genehmigt bis heute, "
             "„geplant“ = genehmigt ab morgen. Krankheitstage im Urlaub werden nicht als Urlaub gezählt."]
    bottom = MARGIN + 34
    # Zeilenhöhe so wählen, dass ~25 Personen samt Summe und Fußnote auf eine Seite passen
    other_w = pdf.w - MARGIN - cols[-1][2]

    def other_lines_of(u: dict) -> list[str]:
        other = [(k, v) for k, v in (u.get("other_days") or {}).items() if k != "krank"]
        return wrap(", ".join(f"{type_labels.get(k, k)}: {fmt_days(v)}" for k, v in other),
                    7, other_w) or [""]

    def extra_of(u: dict) -> int:
        return max(len(other_lines_of(u)) - 1, 1 if u.get("carryover_will_expire") else 0)

    avail = pdf.h - MARGIN - 62 - 16 - bottom - 30
    row_h = max(12.0, min(17.0, (avail - 8 * sum(extra_of(u) for u in rows)) / (len(rows) + 1)))
    size = 8.0 if row_h >= 14 else 7.5

    def table_head(y: float) -> float:
        pdf.rect(x0, y - 4, x1 - x0, 16, 0, rgb=BEIGE_LIGHT)
        for label, key, x in cols:
            pdf.text(x, y, label, 7.5, bold=True, align="left" if key in ("name", "other") else "right")
        return y - row_h

    page = 1
    y = table_head(_header(pdf, title, sub, kanzlei))
    for u in rows:
        other_lines = other_lines_of(u)
        expire = u.get("carryover_will_expire")
        h = row_h + extra_of(u) * 8
        if y - h < bottom:
            _footer(pdf)
            pdf.new_page()
            page += 1
            y = table_head(_header(pdf, title, sub, kanzlei, page))
        tags = []
        if u.get("role") == "partner":
            tags.append("Partner")
        if not u.get("has_vacation_days"):
            tags.append("kein Anspruch hinterlegt")
        if u.get("open_requests"):
            tags.append(f"{u['open_requests']} offen")
        name_w = cols[1][2] - 50 - cols[0][2]
        name = fit(u["display_name"], size, name_w, bold=True)
        pdf.text(cols[0][2], y, name, size, bold=True)
        if tags:
            tx = cols[0][2] + text_width(name, size, bold=True) + 6
            pdf.text(tx, y, fit(" · ".join(tags), 6.5, cols[0][2] + name_w - tx), 6.5, gray=0.4)
        for _, key, x in cols[1:-2]:
            v = u.get(key)
            if key == "pending" and not v:
                pdf.text(x, y, "–", size, align="right")
                continue
            bold = key == "available"
            if (key in ("available", "available_after_pending")) and v is not None and v < 0:
                pdf.text_rgb(x, y, fmt_days(v), size, RED, bold=bold, align="right")
            else:
                pdf.text(x, y, "–" if v is None else fmt_days(v), size, bold=bold, align="right")
        if expire:
            exp = u.get("carryover_expires") or ""
            pdf.text_rgb(cols[2][2], y - 8, f"{fmt_days(expire)} verf. {exp[8:10]}.{exp[5:7]}.", 6,
                         RED, align="right")
        krank = (u.get("other_days") or {}).get("krank")
        pdf.text(cols[-2][2], y, fmt_days(krank) if krank else "–", size, align="right")
        for i, line in enumerate(other_lines):
            pdf.text(cols[-1][2], y - i * 8, line, 7)
        line_y = y - h + row_h - row_h / 2 + 3
        pdf.line(x0, line_y, x1, line_y, 0.3, gray=0.8)
        y -= h

    # Summenzeile
    if y - row_h < bottom:
        _footer(pdf)
        pdf.new_page()
        page += 1
        y = table_head(_header(pdf, title, sub, kanzlei, page))
    pdf.line(x0, y + row_h / 2 + 2, x1, y + row_h / 2 + 2, 0.8)
    pdf.text(cols[0][2], y, "Summe", size, bold=True)
    for _, key, x in cols[1:7]:
        pdf.text(x, y, fmt_days(sum(u.get(key) or 0 for u in rows)), size, bold=True, align="right")
    y -= row_h + 2
    if y < MARGIN + 20:
        _footer(pdf)
        pdf.new_page()
        y = _header(pdf, title, sub, kanzlei, page + 1)
    _notes(pdf, y, notes)
    _footer(pdf)
    return pdf.render(title)


# ------------------------------------------------------------- Kalender
def vacation_calendar_pdf(cal: dict, kanzlei: str, type_labels: dict[str, str]) -> bytes:
    """cal: Ergebnis von /api/vacation/calendar (mit den Rechten der anfragenden Person)."""
    pdf = OnePagePdf(landscape=True)
    y_m, m_m = (int(x) for x in cal["month"].split("-"))
    title = f"Abwesenheitskalender {MONTHS[m_m - 1]} {y_m}"
    sub = "Urlaub & Abwesenheit"
    days = cal["days"]
    x0, x1 = MARGIN, pdf.w - MARGIN
    name_w = 120.0
    cw = (x1 - x0 - name_w) / len(days)
    head_h = 24.0
    full = cal["full"]

    specials = [d for d in days if d.get("special") and not d.get("holiday")]
    legend_keys = (["urlaub", "krank", "sonderurlaub", "fortbildung", "ueberstundenabbau"]
                   if full else ["urlaub", "abwesend"])
    notes = []
    if specials:
        notes.append("* Sondertag der Kanzlei: " + ", ".join(
            f"{d['date'][8:10]}.{d['date'][5:7]}. {d['special']}{' (halber Tag)' if (d.get('special_factor') or 0) > 0 else ''}"
            for d in specials))
    notes.append("Alle Personen. Graue Felder: Wochenende, Feiertag oder kein Arbeitstag der Person."
                 if full else "Bei anderen Personen stehen nur genehmigte Abwesenheiten, "
                 "ohne Grund (Urlaub oder abwesend).")
    if cal["hidden_groups"]:
        notes.append(("Für Mitarbeitende ausgeblendet: " if full else "Hier nicht aufgeführt: ")
                     + ", ".join(cal["hidden_groups"]) + ".")
    if cal["substitutions"]:
        notes.append("Vertretungen in diesem Monat: " + " · ".join(
            f"{s['name']} für {s['absent_name']} {s['when']}"
            + (" (Urlaub noch nicht genehmigt)" if s["s"] == "beantragt" else "")
            for s in cal["substitutions"]) + ".")
    holidays = [d for d in days if d.get("holiday")]
    if holidays:
        notes.append("Feiertage: " + ", ".join(f"{d['date'][8:10]}.{d['date'][5:7]}. {d['holiday']}" for d in holidays))
    note_lines = sum(len(wrap(n, 7.5, pdf.w - 2 * MARGIN)) for n in notes)
    bottom = MARGIN + 26 + 22 + 10 * note_lines
    # Zeilenhöhe so wählen, dass möglichst alle Personen auf eine Seite passen
    avail = pdf.h - MARGIN - 62 - head_h - 2 - bottom
    n_rows = sum(len(g["user_ids"]) + 1 for g in cal["groups"])   # +1: Zeile mit Gruppenname
    row_h = max(10.0, min(15.0, avail / (n_rows + 1)))

    def cell(x: float, y: float, code: str, label: str, pending: bool = False,
             cw: float = cw) -> None:
        bg, fg = CAL_COLORS.get(code, CAL_COLORS["abwesend"])
        bw, bh = min(cw - (1 if cw < 13 else 3), 17), min(row_h - 3, 11)
        bx, by = x + (cw - bw) / 2, y - 2.5
        if pending:
            pdf.rect_stroke(bx, by, bw, bh, fg, width=0.9, dash=1.5)
        else:
            pdf.rect(bx, by, bw, bh, 0, rgb=bg)
        size = 5.5 if cw < 13 else 6.5 if len(label) > 2 else 7
        pdf.text_rgb(x + cw / 2, y, label, size, fg, bold=True, align="center")

    def table_head(y: float) -> float:
        pdf.rect(x0, y - head_h + 10, x1 - x0, head_h, 0, rgb=BEIGE_LIGHT)
        pdf.text(x0 + 4, y - 6, "Name", 7.5, bold=True)
        for i, d in enumerate(days):
            cx = x0 + name_w + i * cw + cw / 2
            off = d["weekday"] >= 5 or d.get("holiday")
            g = 0.45 if off else 0.0
            pdf.text(cx, y, WD[d["weekday"]], 6.5, align="center", gray=g)
            pdf.text(cx, y - 9, str(int(d["date"][8:])) + ("*" if d.get("special") and not d.get("holiday") else ""),
                     7, bold=True, align="center", gray=g)
        return y - head_h - 2

    def group_head(y: float, g: dict, continued: bool = False) -> float:
        top_y = y + row_h / 2 + 1
        pdf.rect(x0, top_y - row_h, x1 - x0, row_h, 0, rgb=BEIGE_LIGHT)
        label = g["name"] + (" (Fortsetzung)" if continued else "")
        pdf.text_rgb(x0 + 4, y, fit(label, 8, x1 - x0 - 8), 8, MOSS, bold=True)
        return y - row_h

    page = 1
    y = table_head(_header(pdf, title, sub, kanzlei))
    users = {u["id"]: u for u in cal["users"]}
    rows = [(g, i, users[uid]) for g in cal["groups"] for i, uid in enumerate(g["user_ids"])]
    for g, i_in_group, u in rows:
        # Gruppenname nie allein am Seitenende: Platz für ihn und die erste Person verlangen
        if y - row_h * (2 if i_in_group == 0 else 1) < bottom:
            _footer(pdf)
            pdf.new_page()
            page += 1
            y = table_head(_header(pdf, title, sub, kanzlei, page))
            y = group_head(y, g, continued=i_in_group > 0)
        elif i_in_group == 0:
            y = group_head(y, g)
        top_y = y + row_h / 2 + 1
        pdf.text(x0 + 4, y, fit(u["display_name"], 8, name_w - 8), 8)
        workdays = set(u.get("workdays") or [])
        for i, d in enumerate(days):
            x = x0 + name_w + i * cw
            c = (u.get("cells") or {}).get(d["date"])
            sp = (u.get("specials") or {}).get(d["date"])
            subs = u["subs"].get(d["date"])
            # Vertretung neben eigener (z. B. stundenweiser) Abwesenheit oder Sondertag:
            # beide Kürzel teilen sich das Feld
            w = cw / 2 if subs and (c or sp) else cw
            if subs:
                cell(x + cw - w, y, "vertretung", "V",
                     all(s["s"] == "beantragt" for s in subs), w)
            if c:
                cell(x, y, c["t"], CAL_SHORT.get(c["t"], "A") + ("½" if c.get("h") else ""),
                     c.get("s") == "beantragt", w)
            elif sp:
                cell(x, y, "kanzlei", "*" + ("½" if sp.get("h") else ""), cw=w)
            elif subs:
                pass
            elif d["date"] not in workdays:
                pdf.rect(x, top_y - row_h, cw, row_h, 0.93)
        pdf.line(x0, top_y - row_h, x1, top_y - row_h, 0.3, gray=0.8)
        y -= row_h

    # Legende
    y -= 8
    lx = x0
    for k in legend_keys:
        label = "abwesend" if k == "abwesend" else type_labels.get(k, k)
        bg, fg = CAL_COLORS[k]
        pdf.rect(lx, y - 2.5, 14, 11, 0, rgb=bg)
        pdf.text_rgb(lx + 7, y, CAL_SHORT[k], 7, fg, bold=True, align="center")
        pdf.text(lx + 18, y, label, 7.5)
        lx += 18 + text_width(label, 7.5) + 14
    if cal["substitutions"]:
        bg, fg = CAL_COLORS["vertretung"]
        pdf.rect(lx, y - 2.5, 14, 11, 0, rgb=bg)
        pdf.text_rgb(lx + 7, y, "V", 7, fg, bold=True, align="center")
        pdf.text(lx + 18, y, "vertritt jemanden", 7.5)
        lx += 18 + text_width("vertritt jemanden", 7.5) + 14
    if specials:
        bg, fg = CAL_COLORS["kanzlei"]
        pdf.rect(lx, y - 2.5, 14, 11, 0, rgb=bg)
        pdf.text_rgb(lx + 7, y, "*", 7, fg, bold=True, align="center")
        pdf.text(lx + 18, y, "Sondertag der Kanzlei", 7.5)
        lx += 18 + text_width("Sondertag der Kanzlei", 7.5) + 14
    if full:
        bg, fg = CAL_COLORS["urlaub"]
        pdf.rect_stroke(lx, y - 2.5, 14, 11, fg, width=0.9, dash=1.5)
        pdf.text_rgb(lx + 7, y, "U", 7, fg, bold=True, align="center")
        pdf.text(lx + 18, y, "beantragt (gestrichelt)", 7.5)
        lx += 18 + text_width("beantragt (gestrichelt)", 7.5) + 14
    pdf.text(lx, y, "½ = halber Tag", 7.5, gray=0.35)
    _notes(pdf, y - 14, notes)
    _footer(pdf)
    return pdf.render(title)


# ------------------------------------------------------------- Einzelner Antrag
STATUS_TEXT = {"beantragt": "beantragt – noch nicht entschieden", "genehmigt": "genehmigt",
               "abgelehnt": "abgelehnt", "storniert": "storniert"}
SUB_TEXT = {"offen": "angefragt, noch keine Antwort", "bestaetigt": "bestätigt",
            "abgelehnt": "abgelehnt"}


def period_text(a: dict) -> str:
    s, e = a["start_date"], a["end_date"]
    d = lambda x: f"{x[8:10]}.{x[5:7]}.{x[:4]}"  # noqa: E731
    st, et = a.get("start_time"), a.get("end_time")
    if s == e:
        if st and et:
            return f"{d(s)}, {st}–{et} Uhr"
        if st or et:
            return f"{d(s)}, {'ab ' + st if st else 'bis ' + et} Uhr"
        return d(s) + (" (halber Tag)" if a.get("start_half") or a.get("end_half") else "")
    return (f"{d(s)}{' ab ' + st + ' Uhr' if st else ' (ab Mittag)' if a.get('start_half') else ''} – "
            f"{d(e)}{' bis ' + et + ' Uhr' if et else ' (bis Mittag)' if a.get('end_half') else ''}")


def absence_request_pdf(a: dict) -> bytes:
    """a: Ergebnis von /api/absences/{id}/antrag. Hochformat, eine Seite zum Abheften."""
    pdf = OnePagePdf()
    title = "Urlaubsantrag" if a["type_code"] == "urlaub" else f"Antrag: {a['type_label']}"
    y = _header(pdf, title, a["user_name"], a["kanzlei"])
    x0, x1 = MARGIN, pdf.w - MARGIN
    lx = x0 + 120          # Spalte für die Werte
    vw = x1 - lx

    def section(y: float, label: str) -> float:
        y -= 8
        pdf.rect(x0, y - 4, x1 - x0, 16, 0, rgb=BEIGE_LIGHT)
        pdf.text(x0 + 4, y, label, 9, bold=True)
        return y - 20

    def field(y: float, label: str, value: str, bold: bool = False) -> float:
        lines = wrap(value or "–", 10, vw, bold=bold) or ["–"]
        pdf.text(x0 + 4, y, label, 9, gray=0.35)
        for line in lines:
            pdf.text(lx, y, line, 10, bold=bold)
            y -= 14
        return y - 2

    y = section(y, "Antrag")
    y = field(y, "Name", a["user_name"], bold=True)
    if a.get("groups"):
        y = field(y, "Gruppen", ", ".join(a["groups"]))
    y = field(y, "Art", a["type_label"])
    y = field(y, "Zeitraum", period_text(a), bold=True)
    y = field(y, "Arbeitstage", fmt_days(a["days"]))
    if a.get("overtime_minutes") is not None:
        m = a["overtime_minutes"]
        y = field(y, "Überstundenkonto", f"− {m // 60}:{m % 60:02d} Std. (kein Urlaubstag)")
    if a.get("comment"):
        y = field(y, "Bemerkung", a["comment"])
    created = a.get("created_at") or ""
    when = f"{created[8:10]}.{created[5:7]}.{created[:4]} {created[11:16]}".strip() if created else "–"
    if a.get("created_by_name") and a.get("created_by") != a["user_id"]:
        when += f", eingetragen von {a['created_by_name']}"
    y = field(y, "Beantragt am", when)
    sub = a.get("substitute")
    if sub and sub.get("slots"):
        # je Zeitbereich eine Zeile
        for i, sl in enumerate(sub["slots"]):
            who = sl.get("name") or (", ".join(sl.get("asked") or []) if sl.get("team") else "") \
                or ("niemand verfügbar" if not sl.get("status") else "–")
            st = SUB_TEXT.get(sl.get("status"), "nicht angefragt")
            if sl.get("set_by_name"):
                st = f"festgelegt von {sl['set_by_name']}"
            y = field(y, "Vertretung" if i == 0 else "", f"{sl['text']}: {who} – {st}")
    elif sub:
        who = "jemand aus der Gruppe" if sub.get("team") and not sub.get("name") else (sub.get("name") or "–")
        txt = f"{who} ({sub.get('group') or 'Gruppe'}) – {SUB_TEXT.get(sub['status'], sub['status'])}"
        if sub.get("days_text"):
            txt += f", für {sub['days_text']}"
        y = field(y, "Vertretung", txt)

    if a.get("accounts"):
        y = section(y, "Urlaubskonto")
        cols = [("Jahr", x0 + 4, "left"), ("Anspruch", x0 + 150, "right"),
                ("Übertrag", x0 + 220, "right"), ("Rest vorher", x0 + 300, "right"),
                ("dieser Antrag", x0 + 385, "right"), ("Rest danach", x0 + 470, "right")]
        for label, x, al in cols:
            pdf.text(x, y, label, 8, bold=True, align=al, gray=0.35)
        y -= 14
        for acc in a["accounts"]:
            vals = [str(acc["year"]), fmt_days(acc["entitlement"]), fmt_days(acc["carried_over"]),
                    fmt_days(acc["before"]), fmt_days(acc["days"]), fmt_days(acc["after"])]
            for (label, x, al), v in zip(cols, vals):
                if label == "Rest danach" and acc["after"] < 0:
                    pdf.text_rgb(x, y, v, 10, RED, bold=True, align=al)
                else:
                    pdf.text(x, y, v, 10, bold=label == "Rest danach", align=al)
            y -= 14
        if a["status"] == "beantragt":
            y = _notes(pdf, y - 2, ["„Rest danach“: Resturlaub, wenn dieser Antrag genehmigt wird."])

    probs = a.get("problems") or []
    if a["status"] == "beantragt" and probs:
        y = section(y, "Automatische Prüfung")
        for pr in probs:
            mark = "!" if pr.get("level") == "problem" else "i"
            lines = wrap(pr["text"], 9, x1 - x0 - 24)
            pdf.text(x0 + 6, y, mark, 9, bold=True)
            for line in lines:
                pdf.text(x0 + 20, y, line, 9)
                y -= 12
            y -= 3

    y = section(y, "Entscheidung")
    y = field(y, "Status", STATUS_TEXT.get(a["status"], a["status"]), bold=True)
    if a.get("decided_by_name"):
        dec = a.get("decided_at") or ""
        y = field(y, "Entschieden von", f"{a['decided_by_name']}, {dec[8:10]}.{dec[5:7]}.{dec[:4]} {dec[11:16]}")
    if a.get("decision_note"):
        y = field(y, "Kommentar", a["decision_note"])

    # Unterschriften (für die Papierakte)
    sy = max(MARGIN + 30, min(y - 50, MARGIN + 90))
    half = (x1 - x0 - 30) / 2
    for i, label in enumerate(["Datum, Unterschrift Mitarbeiter/in",
                               "Datum, Unterschrift Partner/in"]):
        lx0 = x0 + i * (half + 30)
        pdf.line(lx0, sy, lx0 + half, sy, 0.6)
        pdf.text(lx0, sy - 11, label, 8, gray=0.35)
    _footer(pdf)
    return pdf.render(title)
