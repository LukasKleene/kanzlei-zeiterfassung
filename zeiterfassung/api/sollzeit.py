"""Eigene Sollzeit ansehen (Wunsch Alexander 30.12.2026). Nur lesen, nur für sich selbst."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends

from ..ausbildung import DAYS as PLAN_DAYS, own_day
from ..calc import WEEKDAY_COLS, Calculator
from ..db import Database
from ..deps import CurrentUser, current_user, get_db
from ..timeutil import local_today

router = APIRouter(prefix="/api/sollzeit", tags=["Sollzeit"])


def _model_view(s) -> dict:
    """Sollzeit-Modell ohne die Notiz: sie ist nur für die Verwaltung gedacht."""
    fixed = json.loads(s["fixed_times"]) if s["fixed_times"] else None
    workdays = json.loads(s["workdays"]) if s["workdays"] else None
    return {
        "valid_from": s["valid_from"],
        "weekly_minutes": sum(int(s[k] or 0) for k in WEEKDAY_COLS),
        "days": {k: int(s[k] or 0) for k in WEEKDAY_COLS},
        "vacation_days_per_year": s["vacation_days_per_year"],
        "fixed_times": fixed or None,
        "workdays": workdays or None,
        # Stunden je Wochentag vorgegeben (sonst gelten nur die Wochenstunden)
        "per_day": not workdays and Calculator.has_fixed_days(s),
    }


def _plan_view(gp: dict, pp: dict) -> dict:
    """Allgemeine Woche laut Ausbildungsplan."""
    return {
        "valid_from": max(gp["valid_from"], pp["valid_from"]),
        "weekly_minutes": pp["weekly_minutes"] or gp["weekly_minutes"],
        "long_days": gp["long_days"], "long_until": gp["long"]["bis"],
        "days": {k: own_day(gp, pp, i, regular=pp["user_id"] in gp["long_days"].get(k, []))
                 for i, k in enumerate(PLAN_DAYS)},
    }


@router.get("")
def my_target_hours(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    today = local_today()
    with db.conn() as c:
        calc = Calculator(c, user.id)
    model = calc._model_for(today)
    # Der Ausbildungsplan ersetzt das Sollzeit-Modell, solange er gilt
    pair = calc.plans.pair(today) if calc.plan_day(today) is not None else None
    first = calc.plans.first()
    past, future = [], []
    for s in calc.schedules:
        if s["valid_from"] > today.isoformat() and (model is None or s["id"] != model["id"]):
            future.append(_model_view(s))
        elif model is not None and s["id"] == model["id"] and pair is None:
            continue
        elif pair is None or s["valid_from"] < first.isoformat():
            past.append(_model_view(s))
    return {
        "current": _model_view(model) if model is not None and pair is None else None,
        "plan": _plan_view(*pair) if pair else None,
        # Ein eingetragener Ausbildungsplan, der erst noch beginnt
        "plan_from": first.isoformat() if first and first > today else None,
        # Urlaubstage kommen auch während der Ausbildung aus dem Sollzeit-Modell
        "vacation_days_per_year": model["vacation_days_per_year"] if model is not None else None,
        "future": future,
        "past": past[::-1],
    }
