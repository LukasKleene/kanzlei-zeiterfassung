"""Kanzleiweite Sondertage (z. B. Heiligabend halber Tag, Brückentag frei).

Pflege nur durch Partner (Menü „Urlaub“ › „Sondertage“). Für alle anderen erscheinen eingetragene
Sondertage nur als Anzeige im Urlaubskalender (siehe absences.calendar).
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import audit
from ..db import Database
from ..deps import CurrentUser, get_db, partner

router = APIRouter(prefix="/api/vacation/special-days", tags=["Sondertage"])


class SpecialDayIn(BaseModel):
    date: date
    name: str = Field(..., min_length=2, max_length=100)
    target_factor: float = Field(..., ge=0, le=1)


@router.get("")
def list_special_days(user: CurrentUser = Depends(partner), db: Database = Depends(get_db)):
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM special_days ORDER BY date DESC")]


@router.post("")
def add_special_day(data: SpecialDayIn, user: CurrentUser = Depends(partner),
                    db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM special_days WHERE date = ?",
                        (data.date.isoformat(),)).fetchone()
        c.execute("INSERT OR REPLACE INTO special_days (date, name, target_factor) VALUES (?, ?, ?)",
                  (data.date.isoformat(), data.name, data.target_factor))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="sondertag", entity_id=None,
                  action="gespeichert", old=dict(old) if old else None,
                  new=data.model_dump(mode="json"))
    return {"ok": True}


@router.delete("/{day}")
def delete_special_day(day: date, user: CurrentUser = Depends(partner),
                       db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM special_days WHERE date = ?", (day.isoformat(),)).fetchone()
        if old is None:
            raise HTTPException(404, "Nicht gefunden.")
        c.execute("DELETE FROM special_days WHERE date = ?", (day.isoformat(),))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="sondertag", entity_id=None,
                  action="geloescht", old=dict(old))
    return {"ok": True}
