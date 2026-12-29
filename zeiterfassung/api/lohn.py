"""Krankmeldungen an die Lohnbuchhaltung: Liste, vorgefertigte Mail, Versand, Einstellungen."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .. import audit, lohnvorlage
from ..db import Database, get_setting
from ..deps import CurrentUser, admin, get_db, partner_or_admin
from ..krankmail import lohn_ref
from ..lohnmail import SICK_TYPES, SendError, SmtpSettings, draft, last_report, record, \
    report_view, send, split_addresses, state_of, test_login
from ..notify import resolve
from ..timeutil import local_today
from ..vacation import Person

router = APIRouter(prefix="/api/lohn", tags=["Lohnbuchhaltung"])

ROW_SQL = """SELECT a.*, u.display_name AS user_name, u.personnel_number
             FROM absences a JOIN users u ON u.id = a.user_id"""


class LohnSettingsIn(BaseModel):
    empfaenger: str = Field("", max_length=1000)
    cc: str = Field("", max_length=1000)
    server: str = Field("", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(587, ge=1, le=65535)
    benutzer: str = Field("", max_length=200)
    passwort: str | None = Field(None, max_length=200)    # None = unverändert
    absender: str = Field("", max_length=200)


class SendIn(BaseModel):
    absence_id: int
    to: str = Field(..., min_length=3, max_length=1000)
    cc: str = Field("", max_length=1000)
    subject: str = Field(..., min_length=3, max_length=300)
    body: str = Field(..., min_length=3, max_length=20000)


class TemplateIn(BaseModel):
    """Leeres Feld = Standardtext."""
    betreff: str = Field("", max_length=200)
    text: str = Field("", max_length=10000)


class MarkIn(BaseModel):
    absence_id: int


def _settings(c) -> dict:
    return {r["key"]: r["value"] for r in c.execute(
        "SELECT * FROM settings WHERE key LIKE 'smtp_%' OR key LIKE 'lohn_%'")}


def _mail_domain(server: str) -> str:
    """„smtp.ionos.de“ und „imap.ionos.de“ gehören zum selben Anbieter; IP-Adressen nur zu sich."""
    server = server.lower().rstrip(".")
    return server if server.replace(".", "").isdigit() else ".".join(server.split(".")[-2:])


def _check_server(c, old: dict, new: dict) -> None:
    """Gespeicherte Passwörter gehen nur an den Server, für den sie eingegeben wurden."""
    server = new["smtp_server"]
    if not server:
        return
    if new["smtp_benutzer"]:
        if ("smtp_passwort" not in new and old.get("smtp_passwort")
                and server.lower() != old.get("smtp_server", "").lower()):
            raise HTTPException(400, "Bei einem anderen Mailserver bitte auch das Passwort neu "
                                     "eingeben.")
    elif server.lower() != old.get("smtp_server", "").lower() or old.get("smtp_benutzer"):
        # Ohne eigenen Benutzer wird der Zugang des Krankmeldungs-Postfachs verwendet
        imap = get_setting(c, "krankmail_server") or ""
        if get_setting(c, "krankmail_passwort") and _mail_domain(server) != _mail_domain(imap):
            raise HTTPException(400, f"Der Zugang des Krankmeldungs-Postfachs gilt nur für den "
                                     f"Anbieter {_mail_domain(imap)}. Für {server} bitte eigenen "
                                     "Benutzer und eigenes Passwort angeben.")


@router.get("/settings")
def get_settings(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = _settings(c)
        imap_user = c.execute("SELECT value FROM settings WHERE key = 'krankmail_benutzer'"
                              ).fetchone()
    return {"empfaenger": s.get("lohn_empfaenger", ""), "cc": s.get("lohn_cc", ""),
            "server": s.get("smtp_server", ""), "port": int(s.get("smtp_port") or 587),
            "benutzer": s.get("smtp_benutzer", ""),
            "passwort_gesetzt": bool(s.get("smtp_passwort")),
            "absender": s.get("smtp_absender", ""),
            "abruf_benutzer": imap_user[0] if imap_user else ""}


@router.put("/settings")
def put_settings(data: LohnSettingsIn, user: CurrentUser = Depends(admin),
                 db: Database = Depends(get_db)):
    try:
        to = split_addresses(data.empfaenger)
        cc = split_addresses(data.cc)
        sender = split_addresses(data.absender)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    if len(sender) > 1:
        raise HTTPException(400, "Bitte nur eine Absender-Adresse angeben.")
    new = {"lohn_empfaenger": ", ".join(to), "lohn_cc": ", ".join(cc),
           "smtp_server": data.server.strip(), "smtp_port": str(data.port),
           "smtp_benutzer": data.benutzer.strip(), "smtp_absender": sender[0] if sender else ""}
    if data.passwort is not None:
        new["smtp_passwort"] = data.passwort
    with db.tx() as c:
        old = _settings(c)
        _check_server(c, old, new)
        for k, v in new.items():
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
        mask = lambda k, v: "••••" if k == "smtp_passwort" and v else v   # noqa: E731
        changed = [k for k in new if old.get(k, "") != new[k]]
        if changed:
            audit.log(c, actor_id=user.id, target_user_id=None, entity="einstellungen",
                      entity_id=None, action="geaendert",
                      old={k: mask(k, old.get(k)) for k in changed},
                      new={k: mask(k, new[k]) for k in changed})
    return {"ok": True}


def _templates(c) -> dict:
    return {kind: lohnvorlage.load(c, kind) for kind in lohnvorlage.DEFAULTS}


@router.get("/vorlagen")
def get_templates(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        return {"vorlagen": _templates(c), "standard": lohnvorlage.DEFAULTS,
                "platzhalter": [{"name": k, "hinweis": hint, "beispiel": example}
                                for k, (hint, example) in lohnvorlage.PLACEHOLDERS.items()]}


@router.put("/vorlagen")
def put_templates(data: dict[Literal["meldung", "aenderung", "storno"], TemplateIn],
                  user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    """Vorlagen speichern; nicht mitgeschickte Arten bleiben unverändert."""
    new = {}
    for kind, tpl in data.items():
        parts = {"betreff": " ".join(tpl.betreff.split()),
                 "text": tpl.text.replace("\r\n", "\n").strip()}
        for part, value in parts.items():
            try:
                lohnvorlage.check(value)
            except ValueError as ex:
                raise HTTPException(400, str(ex))
            # Unveränderter Standardtext wird nicht gespeichert
            new[lohnvorlage.setting_key(kind, part)] = (
                "" if value == lohnvorlage.DEFAULTS[kind][part] else value)
    with db.tx() as c:
        old = _settings(c)
        changed = [k for k in new if old.get(k, "") != new[k]]
        for k in changed:
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, new[k]))
        if changed:
            audit.log(c, actor_id=user.id, target_user_id=None, entity="einstellungen",
                      entity_id=None, action="geaendert",
                      old={k: old.get(k) or "(Standardtext)" for k in changed},
                      new={k: new[k] or "(Standardtext)" for k in changed})
        return {"ok": True, "vorlagen": _templates(c)}


@router.post("/test")
def test(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = SmtpSettings.load(c)
    try:
        return {"ok": True, "message": test_login(s)}
    except SendError as ex:
        raise HTTPException(400, str(ex))


@router.get("/krankmeldungen")
def sick_list(jahr: int | None = Query(None, ge=2000, le=2100),
              user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    """Krankheit/Kind krank eines Jahres mit Meldestand. Stornierte nur, wenn sie gemeldet waren."""
    jahr = jahr or local_today().year
    with db.conn() as c:
        rows = c.execute(
            ROW_SQL + f""" WHERE a.type_code IN ({', '.join('?' * len(SICK_TYPES))})
                 AND a.status IN ('genehmigt', 'storniert')
                 AND a.start_date <= ? AND a.end_date >= ?
               ORDER BY a.start_date DESC, u.display_name""",
            (*SICK_TYPES, f"{jahr}-12-31", f"{jahr}-01-01")).fetchall()
        out = []
        for a in rows:
            rep = last_report(c, a["id"])
            if a["status"] == "storniert" and rep is None:
                continue
            out.append({"absence_id": a["id"], "user_id": a["user_id"], "user_name": a["user_name"],
                        "personnel_number": a["personnel_number"], "type_code": a["type_code"],
                        "start_date": a["start_date"], "end_date": a["end_date"],
                        "status": a["status"],
                        "days": sum(Person(c, a["user_id"]).days_of(a).values()),
                        "state": state_of(a, rep), "report": report_view(rep)})
    return out


def _absence(c, absence_id: int):
    a = c.execute(ROW_SQL + " WHERE a.id = ?", (absence_id,)).fetchone()
    if a is None or a["type_code"] not in SICK_TYPES:
        raise HTTPException(404, "Krankmeldung nicht gefunden.")
    return a


@router.get("/entwurf/{absence_id}")
def get_draft(absence_id: int, user: CurrentUser = Depends(partner_or_admin),
              db: Database = Depends(get_db)):
    with db.conn() as c:
        a = _absence(c, absence_id)
        d = draft(c, a, last_report(c, a["id"]), user.display_name)
    return d | {"to": ", ".join(d["to"]), "cc": ", ".join(d["cc"])}


@router.post("/senden")
def send_mail(data: SendIn, user: CurrentUser = Depends(partner_or_admin),
              db: Database = Depends(get_db)):
    try:
        to, cc = split_addresses(data.to), split_addresses(data.cc)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    if not to:
        raise HTTPException(400, "Bitte eine Empfänger-Adresse angeben.")
    with db.conn() as c:
        a = _absence(c, data.absence_id)
        kind = draft(c, a, last_report(c, a["id"]))["kind"]
        s = SmtpSettings.load(c)
    try:
        send(s, to, cc, data.subject.strip(), data.body)
    except SendError as ex:
        raise HTTPException(400, str(ex))
    with db.tx() as c:
        record(c, a, kind, to + cc, data.subject.strip(), data.body, user.id)
        audit.log(c, actor_id=user.id, target_user_id=a["user_id"], entity="abwesenheit",
                  entity_id=a["id"], action="an Lohnbuchhaltung gemeldet",
                  new={"art": kind, "an": ", ".join(to + cc), "von": a["start_date"],
                       "bis": a["end_date"]})
        resolve(c, lohn_ref(a["id"]))
    return {"ok": True, "message": f"Gesendet an {', '.join(to + cc)}."}


@router.post("/als-gemeldet")
def mark_reported(data: MarkIn, user: CurrentUser = Depends(partner_or_admin),
                  db: Database = Depends(get_db)):
    """Ohne Mail als gemeldet vermerken (z. B. telefonisch oder schon vor Einführung gemeldet)."""
    with db.tx() as c:
        a = _absence(c, data.absence_id)
        kind = draft(c, a, last_report(c, a["id"]))["kind"]
        record(c, a, kind, ["(ohne Mail vermerkt)"], "ohne Mail als gemeldet vermerkt", "", user.id)
        audit.log(c, actor_id=user.id, target_user_id=a["user_id"], entity="abwesenheit",
                  entity_id=a["id"], action="als gemeldet vermerkt",
                  new={"art": kind, "von": a["start_date"], "bis": a["end_date"]})
        resolve(c, lohn_ref(a["id"]))
    return {"ok": True}
