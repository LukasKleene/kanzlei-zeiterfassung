"""Uhrzeiten innerhalb eines Tages: stundenweise Abwesenheit, Anwesenheit, Lücken.

Zeiträume sind Paare (von, bis) in Minuten seit Mitternacht, „bis“ ausschließlich.
Ein ganzer Tag ist DAY = (0, 1440).

Stundenweise Abwesenheit (seit 11.12.2026): Eine Abwesenheit kann am ersten Tag erst ab
einer Uhrzeit beginnen (absences.start_time) und am letzten Tag schon um eine Uhrzeit enden
(absences.end_time). Bei einem einzelnen Tag ergibt das „von–bis“. Ältere Einträge mit
„halber Tag“ (start_half/end_half) haben keine Uhrzeit: Sie zählen weiter als halber Tag,
für die Besetzungsprüfung aber als ganztägig abwesend (es ist nicht bekannt, welche Hälfte).
"""

from __future__ import annotations

from datetime import date

Window = tuple[int, int]
DAY: Window = (0, 24 * 60)
# Mittagspause der Kanzlei (Wunsch vom 23.12.2026): In dieser Zeit braucht niemand eine
# Vertretung, und es wird keine Unterbesetzung gemeldet.
LUNCH: Window = (12 * 60 + 30, 14 * 60)


def hm(s: str | None) -> int | None:
    """"08:30" -> 510; None/"" -> None"""
    if not s:
        return None
    return int(s[:2]) * 60 + int(s[3:5])


def fmt_hm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def _get(a, key: str):
    try:
        return a[key]
    except (KeyError, IndexError):
        return None


def absence_span(a, d: date) -> Window | None:
    """Zeitraum, in dem die Abwesenheit `a` am Tag d gilt; None = an dem Tag nicht abwesend.
    Ohne Uhrzeit (auch bei altem „halber Tag“) ist es der ganze Tag."""
    iso = d.isoformat()
    if not (str(a["start_date"]) <= iso <= str(a["end_date"])):
        return None
    s, e = DAY
    if iso == str(a["start_date"]) and _get(a, "start_time"):
        s = hm(_get(a, "start_time"))
    if iso == str(a["end_date"]) and _get(a, "end_time"):
        e = hm(_get(a, "end_time"))
    return (s, e) if e > s else None


def is_legacy_half(a, d: date) -> bool:
    iso = d.isoformat()
    return bool((_get(a, "start_half") and iso == str(a["start_date"]) and not _get(a, "start_time"))
                or (_get(a, "end_half") and iso == str(a["end_date"]) and not _get(a, "end_time")))


def overlaps(x: Window, y: Window) -> bool:
    return x[0] < y[1] and y[0] < x[1]


def intersect(x: Window, y: Window) -> Window | None:
    s, e = max(x[0], y[0]), min(x[1], y[1])
    return (s, e) if e > s else None


def subtract(parts: list[Window], cut: Window) -> list[Window]:
    """Zeiträume `parts` ohne `cut`."""
    out = []
    for s, e in parts:
        if not overlaps((s, e), cut):
            out.append((s, e))
            continue
        if s < cut[0]:
            out.append((s, cut[0]))
        if cut[1] < e:
            out.append((cut[1], e))
    return out


def merge(ws: list[Window]) -> list[Window]:
    """Sortiert und fasst überlappende bzw. angrenzende Zeiträume zusammen."""
    out: list[list[int]] = []
    for s, e in sorted(ws):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def trim_lunch(ws: list[Window]) -> list[Window]:
    """Mittagspause an den Rändern abschneiden (12:00–13:00 -> 12:00–12:30); Zeiträume, die
    ganz in ihr liegen, entfallen. Läuft ein Zeitraum über die Pause hinweg, bleibt er ein
    Zeitraum – die Pause selbst muss dann trotzdem nicht abgedeckt sein (siehe open_parts)."""
    out = []
    for s, e in ws:
        if LUNCH[0] <= s < LUNCH[1]:
            s = LUNCH[1]
        if LUNCH[0] < e <= LUNCH[1]:
            e = LUNCH[0]
        if e > s:
            out.append((s, e))
    return out


def open_parts(span: Window, covered: list[Window], work: Window) -> list[Window]:
    """Was ist von `span` noch nicht vertreten? Die Mittagspause zählt nicht. Beim ganzen Tag
    zählen nur Reste, die in die (angenommene) Arbeitszeit `work` fallen."""
    rest = [span]
    for c in covered:
        rest = subtract(rest, c)
    if rest == [span]:
        return trim_lunch(rest)
    rest = subtract(rest, LUNCH)
    return [r for r in rest if span != DAY or overlaps(r, work)]


def covers(parts: list[Window], span: Window) -> bool:
    return any(s <= span[0] and span[1] <= e for s, e in parts)


def coverage_gaps(span: Window, presences: list[list[Window]], need: int) -> list[Window]:
    """Zeiträume innerhalb von span, in denen weniger als `need` Personen da sind.
    presences: je Person die Zeiträume, in denen sie da ist."""
    a, b = span
    points = sorted({a, b} | {x for p in presences for w in p for x in w if a < x < b})
    gaps: list[list[int]] = []
    for s, e in zip(points, points[1:]):
        n = sum(1 for p in presences if covers(p, (s, e)))
        if n < need:
            if gaps and gaps[-1][1] == s:
                gaps[-1][1] = e
            else:
                gaps.append([s, e])
    return [(s, e) for s, e in gaps]


def fmt_span(w: Window | None) -> str:
    """(0, 1440) -> 'ganztägig', (720, 1440) -> 'ab 12:00 Uhr', (480, 720) -> '08:00–12:00 Uhr'"""
    if w is None or w == DAY:
        return "ganztägig"
    s, e = w
    if e >= DAY[1]:
        return f"ab {fmt_hm(s)} Uhr"
    if s <= 0:
        return f"bis {fmt_hm(e)} Uhr"
    return f"{fmt_hm(s)}–{fmt_hm(e)} Uhr"


def fmt_spans(ws: list[Window]) -> str:
    if not ws or any(w == DAY for w in ws):
        return "ganztägig"
    if len(ws) == 1:
        return fmt_span(ws[0])
    return ", ".join(fmt_span(w).removesuffix(" Uhr") for w in ws) + " Uhr"
