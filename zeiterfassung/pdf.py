"""Einseitiger Arbeitszeitnachweis als PDF – ohne Zusatzbibliotheken.

Erzeugt ein schlichtes A4-Hochformat-PDF mit den Standardschriften Helvetica /
Helvetica-Bold (in jedem PDF-Betrachter vorhanden, Umlaute über WinAnsiEncoding).
"""

from __future__ import annotations

from datetime import datetime

from .config import TZ

W, H = 595.28, 841.89          # A4 in Punkt
MARGIN = 40

# Zeichenbreiten der PDF-Standardschriften Helvetica / Helvetica-Bold (1/1000 em,
# aus den Adobe-Schriftmetriken). Unbekannte Zeichen werden geschätzt.
_CHARS = ' !"#$%&\'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~ÄÖÜäöüßéèáàç–—·…€§°„“”‘’'
_WIDTHS = dict(zip(_CHARS, (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667,
    667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722,
    667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500,
    556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278,
    556, 500, 722, 500, 500, 500, 334, 260, 334, 584, 667, 778, 722, 556, 556, 556, 611,
    556, 556, 556, 556, 500, 556, 1000, 278, 1000, 556, 556, 400, 333, 333, 333, 222, 222,
)))
_WIDTHS_BOLD = dict(zip(_CHARS, (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722,
    722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722,
    667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556,
    611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333,
    611, 556, 778, 556, 556, 500, 389, 280, 389, 584, 722, 778, 722, 556, 611, 611, 611,
    556, 556, 556, 556, 556, 556, 1000, 278, 1000, 556, 556, 400, 500, 500, 500, 278, 278,
)))


def text_width(s: str, size: float, bold: bool = False) -> float:
    widths = _WIDTHS_BOLD if bold else _WIDTHS
    return sum(widths.get(ch, 556 if ch.islower() else 722) for ch in s) * size / 1000


def fit(s: str, size: float, max_width: float, bold: bool = False) -> str:
    if text_width(s, size, bold) <= max_width:
        return s
    while s and text_width(s + "…", size, bold) > max_width:
        s = s[:-1]
    return s + "…"


def wrap(s: str, size: float, max_width: float, bold: bool = False) -> list[str]:
    """Bricht an Leerzeichen um; einzelne überlange Wörter werden gekürzt."""
    lines: list[str] = []
    for word in s.split():
        if lines and text_width(lines[-1] + " " + word, size, bold) <= max_width:
            lines[-1] += " " + word
        else:
            lines.append(fit(word, size, max_width, bold))
    return lines


def _esc(s: str) -> bytes:
    b = s.encode("cp1252", errors="replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class OnePagePdf:
    """Einfaches PDF mit Standardschriften; trotz des Namens auch mehrseitig/quer möglich."""

    def __init__(self, landscape: bool = False) -> None:
        self.w, self.h = (H, W) if landscape else (W, H)
        self.pages: list[list[bytes]] = [[]]

    @property
    def ops(self) -> list[bytes]:
        return self.pages[-1]

    def new_page(self) -> None:
        self.pages.append([])

    def text(self, x: float, y: float, s: str, size: float = 9, bold: bool = False,
             align: str = "left", gray: float = 0.0) -> None:
        if align == "right":
            x -= text_width(s, size, bold)
        elif align == "center":
            x -= text_width(s, size, bold) / 2
        font = b"/F2" if bold else b"/F1"
        self.ops.append(b"%.3f g BT " % gray + font + b" %.1f Tf %.2f %.2f Td (" % (size, x, y)
                        + _esc(s) + b") Tj ET 0 g")

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5,
             gray: float = 0.0) -> None:
        self.ops.append(b"%.3f G %.2f w %.2f %.2f m %.2f %.2f l S 0 G"
                        % (gray, width, x1, y1, x2, y2))

    def rect(self, x: float, y: float, w: float, h: float, gray: float,
             rgb: tuple[int, int, int] | None = None) -> None:
        fill = (b"%.3f %.3f %.3f rg" % tuple(c / 255 for c in rgb)) if rgb else b"%.3f g" % gray
        self.ops.append(fill + b" %.2f %.2f %.2f %.2f re f 0 g" % (x, y, w, h))

    def rect_stroke(self, x: float, y: float, w: float, h: float, rgb: tuple[int, int, int],
                    width: float = 0.8, dash: float = 0) -> None:
        d = b"[%.1f %.1f] 0 d " % (dash, dash) if dash else b""
        self.ops.append(b"%.3f %.3f %.3f RG " % tuple(c / 255 for c in rgb) + d
                        + b"%.2f w %.2f %.2f %.2f %.2f re S [] 0 d 0 G" % (width, x, y, w, h))

    def text_rgb(self, x: float, y: float, s: str, size: float, rgb: tuple[int, int, int],
                 bold: bool = False, align: str = "left") -> None:
        if align == "right":
            x -= text_width(s, size, bold)
        elif align == "center":
            x -= text_width(s, size, bold) / 2
        font = b"/F2" if bold else b"/F1"
        self.ops.append(b"%.3f %.3f %.3f rg BT " % tuple(c / 255 for c in rgb) + font
                        + b" %.1f Tf %.2f %.2f Td (" % (size, x, y) + _esc(s) + b") Tj ET 0 g")

    def render(self, title: str = "") -> bytes:
        n = len(self.pages)
        # 1 Katalog, 2 Seitenbaum, 3/4 Schriften, 5 Info, danach je Seite: Seite + Inhalt
        kids = b" ".join(b"%d 0 R" % (6 + 2 * i) for i in range(n))
        objs = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % n,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
            b"<< /Title (" + _esc(title) + b") /Producer (Kanzlei-Zeiterfassung) >>",
        ]
        for i, ops in enumerate(self.pages):
            content = b"\n".join(ops)
            objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] " % (self.w, self.h)
                        + b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
                        % (7 + 2 * i))
            objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, o in enumerate(objs, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for off in offsets:
            out += b"%010d 00000 n \n" % off
        out += (b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(objs) + 1, xref))
        return bytes(out)


def _hm(m: int | None, signed: bool = False) -> str:
    if m is None:
        return ""
    sign = "-" if m < 0 else ("+" if signed and m > 0 else "")
    m = abs(m)
    return f"{sign}{m // 60}:{m % 60:02d}"


# Farben aus dem Corporate Design der Kanzlei
MOSS = (47, 74, 61)
MUSTARD = (236, 185, 0)
BEIGE_LIGHT = (233, 229, 220)   # Grau-Beige, aufgehellt

MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
          "Oktober", "November", "Dezember"]


def _week_row(pdf: OnePagePdf, d: dict, weeks: list, cols: dict, x0: float, y: float,
              row_h: float, size: float, last: bool, gap: float) -> float:
    """Zeichnet die Wochensumme zur Woche von Tag d; danach Abstand zur nächsten Woche."""
    w = next((w for w in weeks if w["start"] <= d["date"] <= w["end"]), None)
    if not w:
        return y
    pdf.rect(x0, y - row_h / 2 + 3, W - 2 * MARGIN, row_h, 0, rgb=BEIGE_LIGHT)
    if w.get("target_split"):
        # Wechsel des Modells mit festen Tagen: Soll vor und nach dem Wechsel getrennt
        soll = " + ".join(
            f"{_hm(p['target'])} " + (f"ab {p['from'][8:10]}.{p['from'][5:7]}." if i
                                      else f"bis {p['to'][8:10]}.{p['to'][5:7]}.")
            for i, p in enumerate(w["target_split"])) + f" (= {_hm(w['target'])})"
    else:
        soll = _hm(w["target"])
    txt = (f"Woche {w['start'][8:10]}.{w['start'][5:7]}.–{w['end'][8:10]}."
           f"{w['end'][5:7]}. · Soll {soll}")
    if w.get("account_begin"):
        txt += f" ab {w['account_begin'][8:10]}.{w['account_begin'][5:7]}. (Beginn Überstundenkonto)"
    if w["complete"]:
        pdf.rect(x0, y - row_h / 2 + 3 - row_h, W - 2 * MARGIN, row_h, 0, rgb=BEIGE_LIGHT)
    elif w["started"]:
        txt += f" · noch offen {_hm(w['open'])}"
    if w.get("account") == "nein":
        txt += " · vor Start Überstundenkonto"
    elif w.get("account") == "teilweise":
        txt += " · teilweise vor Start Überstundenkonto"
    t_size = size
    while t_size > 5.5 and text_width(txt, t_size, bold=True) > cols["ist"] - cols["tag"] - 28:
        t_size -= 0.25
    pdf.text(cols["tag"], y, txt, t_size, bold=True)
    if w["started"]:
        pdf.text(cols["ist"], y, _hm(w["worked"]), size, bold=True, align="right")
    if w["complete"]:
        # Zweite Zeile: Überstunden dieser Woche und Stand des Kontos nach Ende der Woche
        y -= row_h
        ot = f"Überstunden diese Woche: {_hm(w['diff'], signed=True)}"
        if w.get("account") == "teilweise":
            ot += f" (fürs Konto {_hm(w['account_diff'], signed=True)})"
        if w.get("account_reduced"):
            ot += f" · Überstundenabbau: {_hm(-w['account_reduced'], signed=True)}"
        if w.get("balance_after") is not None:
            ot += f" · Überstundenkonto nach Ende der Woche: {_hm(w['balance_after'], signed=True)}"
        while size > 5.5 and text_width(ot, size) > W - 2 * MARGIN - 8:
            size -= 0.25
        pdf.text(cols["tag"], y, ot, size)
    return y - row_h - (0 if last else gap)


def month_report_pdf(rep: dict, kanzlei: str) -> bytes:
    """rep: Ergebnis von /api/report/month."""
    pdf = OnePagePdf()
    y_m, m_m = (int(x) for x in rep["month"].split("-"))
    title = f"Arbeitszeitnachweis {MONTHS[m_m - 1]} {y_m}"
    top = H - MARGIN
    pdf.text_rgb(MARGIN, top - 14, title, 16, MOSS, bold=True)
    pdf.rect(MARGIN, top - 40, 60, 2, 0, rgb=MUSTARD)
    pdf.text(MARGIN, top - 30, rep["user"]["display_name"], 11)
    # Kanzleiname rechts neben dem Titel, bei Bedarf umgebrochen und verkleinert
    name_w = min(240.0, W - 2 * MARGIN - text_width(title, 16, bold=True) - 24)
    for k_size, max_lines in ((9.5, 2), (8.5, 3), (7.5, 3)):
        k_lines = wrap(kanzlei, k_size, name_w)
        if len(k_lines) <= max_lines:
            break
    if len(k_lines) > max_lines:
        k_lines = k_lines[:max_lines - 1] + [fit(" ".join(k_lines[max_lines - 1:]), k_size, name_w)]
    k_y = top - 10
    for line in k_lines:
        pdf.text(W - MARGIN, k_y, line, k_size, align="right", gray=0.35)
        k_y -= k_size + 1.5
    if rep.get("locked"):
        pdf.text(W - MARGIN, min(k_y - 1, top - 32), "Monat abgeschlossen", 8, align="right",
                 gray=0.35)

    # Spalten: (Überschrift, rechte/linke Kante, Ausrichtung)
    x0 = MARGIN
    cols = {"tag": x0 + 4, "zeiten": x0 + 62, "pause": x0 + 296, "soll": x0 + 332,
            "ist": x0 + 368, "diff": x0 + 408, "woche": x0 + 452, "info": x0 + 460}
    y = top - 62
    pdf.rect(x0, y - 4, W - 2 * MARGIN, 16, 0, rgb=BEIGE_LIGHT)
    for label, key, align in [("Tag", "tag", "left"), ("Zeiten", "zeiten", "left"),
                              ("Pause", "pause", "right"), ("Soll", "soll", "right"),
                              ("Ist", "ist", "right"), ("+/- Tag", "diff", "right"),
                              ("+/- Woche", "woche", "right"),
                              ("Hinweis", "info", "left")]:
        pdf.text(cols[key], y, label, 8, bold=True, align=align)

    heute = datetime.now(TZ).date().isoformat()
    days = rep["days"]
    weeks = rep.get("weeks") or []
    # Samstag/Sonntag nur zeigen, wenn dort etwas erfasst ist (damit keine Arbeitszeit fehlt)
    def shown(d: dict) -> bool:
        return d["weekday"] not in ("Sa", "So") or bool(
            d["entries"] or d["worked"] or d["credited"] or d.get("school") or d["hints"])
    n_shown = sum(1 for d in days if shown(d))
    week_gap = 10.0                     # Abstand zwischen den Wochen
    n_rows = n_shown + len(weeks) + sum(1 for w in weeks if w["complete"])
    row_h = min(18.0, (y - MARGIN - 110 - week_gap * max(len(weeks) - 1, 0)) / max(n_rows, 1))
    size = 8 if row_h >= 15 else 7.5
    hint_days = []
    y -= row_h
    for i, d in enumerate(days):
        week_end = d["weekday"] == "So" or i == len(days) - 1
        if not shown(d):
            if week_end:
                y = _week_row(pdf, d, weeks, cols, x0, y, row_h, size, last=i == len(days) - 1,
                              gap=week_gap)
            continue
        off = not d["target"] and not d["net"]
        if off:
            pdf.rect(x0, y - row_h / 2 + 3, W - 2 * MARGIN, row_h, 0.965)
        g = 0.45 if off else 0.0
        pdf.text(cols["tag"], y, f"{d['weekday']} {d['date'][8:10]}.{d['date'][5:7]}.", size, gray=g)
        spans = ", ".join(f"{e['start'][11:16]}–{e['end'][11:16] if e['end'] else 'läuft'}"
                          for e in d["entries"])
        if not spans:
            spans = d["holiday"] or d["special"] or (d["absence"] or {}).get("label") \
                or (f"Berufsschule ({_hm(d['school'])} Std.)" if d.get("school") else "")
        pdf.text(cols["zeiten"], y, fit(spans, size, cols["pause"] - cols["zeiten"] - 24), size,
                 gray=g)
        if d["breaks"]:
            pdf.text(cols["pause"], y, _hm(d["breaks"]), size, align="right")
        if d["net"]:
            pdf.text(cols["ist"], y, _hm(d["net"]), size, align="right")
        # Überstunden des Tages und seit Montag; der heutige Tag erst, wenn das Soll erreicht ist
        due, diff = d.get("due"), d.get("day_diff")
        if due:
            pdf.text(cols["soll"], y, _hm(due), size, align="right")
        if diff is not None and (due or d["net"]) and (diff >= 0 or d["date"] != heute):
            pdf.text(cols["diff"], y, _hm(diff, signed=True), size, align="right")
            pdf.text(cols["woche"], y, _hm(d["week_diff"], signed=True), size, align="right",
                     gray=0.3)
        info = []
        if d["entries"] and (d["holiday"] or d["special"]):
            info.append(d["holiday"] or d["special"])
        if d["entries"] and d.get("school"):
            info.append(f"Berufsschule {_hm(d['school'])}")
        if d["hints"]:
            hint_days.append(d)
            info.append(f"Hinweis ({len(hint_days)})")
        if info:
            pdf.text(cols["info"], y, fit(", ".join(info), 7, W - MARGIN - cols["info"]), 7,
                     gray=0.3)
        pdf.line(x0, y - row_h / 2 + 3, W - MARGIN, y - row_h / 2 + 3, 0.3, gray=0.8)
        y -= row_h
        # Wochensumme nach jedem Sonntag und am Monatsende
        if week_end:
            y = _week_row(pdf, d, weeks, cols, x0, y, row_h, size, last=i == len(days) - 1,
                          gap=week_gap)

    # Summen
    t = rep["totals"]
    y -= 4
    pdf.line(x0, y + row_h / 2 + 1, W - MARGIN, y + row_h / 2 + 1, 0.8)
    minder = (f" (gemindert um Urlaub/Krankheit {_hm(t['credited_full_month'])})"
              if t.get("credited_full_month") else "")
    abbau = t.get("reduced_full_month")
    if abbau:       # beide Minderungen passen nicht neben das Ist: eigene Zeile darunter
        minder = ""
    pdf.text(cols["tag"], y, f"Monat: Soll {_hm(t['target_full_month'])}{minder} · gearbeitet (bis heute)",
             8.5, bold=True)
    pdf.text(cols["ist"], y, _hm(t["worked"]), 8.5, bold=True, align="right")
    if abbau:
        y -= 11
        teile = ([f"Urlaub/Krankheit {_hm(t['credited_full_month'])}"]
                 if t.get("credited_full_month") else []) + [f"Überstundenabbau {_hm(abbau)}"]
        pdf.text(cols["tag"], y, "Soll gemindert um " + " · ".join(teile), 8, gray=0.3)
    y -= 16
    if rep.get("balance"):
        b = rep["balance"]
        d = b["until"]
        pdf.text(cols["tag"], y, f"Überstundenkonto, Stand {d[8:10]}.{d[5:7]}.{d[0:4]}: "
                 f"{_hm(b['total'], signed=True)} h", 8.5, bold=True)
        y -= 14

    # Hinweise (z. B. Ende fehlt) kurz aufführen (höchstens so viele, wie auf die Seite passen)
    if hint_days:
        y -= 4
        pdf.text(cols["tag"], y, "Hinweise:", 7.5, bold=True)
        y -= 10
        for i, d in enumerate(hint_days, start=1):
            if y < MARGIN + 60:
                pdf.text(cols["tag"], y, f"… und {len(hint_days) - i + 1} weitere Tage", 7, gray=0.3)
                y -= 9
                break
            line = f"({i}) {d['date'][8:10]}.{d['date'][5:7]}.: " + " ".join(d["hints"])
            pdf.text(cols["tag"], y, fit(line, 7, W - 2 * MARGIN - 8), 7, gray=0.3)
            y -= 9

    # Fußzeile
    pdf.text(W / 2, MARGIN - 14, f"Erstellt am {datetime.now(TZ):%d.%m.%Y %H:%M} · "
             "Kanzlei-Zeiterfassung", 6.5, align="center", gray=0.5)
    return pdf.render(f"{title} – {rep['user']['display_name']}")
