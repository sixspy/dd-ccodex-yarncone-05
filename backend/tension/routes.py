"""张力仪 HTTP。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_user, require_write_user
from backend.tension import service as tension_svc

router = APIRouter(prefix="/api/tension", tags=["tension"])


class ReadingBody(BaseModel):
    lot_id: int
    creel_side: str = Field(pattern="^(left|right)$")
    reading_cn: float | None = None
    shift_estimate: bool = False
    shift_key: str = "current"


class ShiftEndBody(BaseModel):
    lot_id: int
    creel_side: str = Field(pattern="^(left|right)$")
    reading_cn: float | None = None
    shift_estimate: bool = False
    shift_key: str = "current"


class CreelBody(BaseModel):
    creel_id: str
    route_a: str
    route_b: str


@router.get("/lots/{lot_id}")
def lot_readings(lot_id: int, _user=Depends(require_user)):
    return {
        "readings": tension_svc.readings_for_lot(lot_id),
        "stats": tension_svc.tension_stats(lot_id),
    }


@router.post("/readings")
def post_reading(body: ReadingBody, user=Depends(require_user)):
    try:
        return tension_svc.record_reading(
            body.lot_id,
            body.creel_side,
            body.reading_cn,
            shift_estimate=body.shift_estimate,
            actor=user.get("display_name", "张力仪"),
            shift_key=body.shift_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/shift-end")
def post_shift_end(
    body: ShiftEndBody,
    user=Depends(require_write_user),
):
    """班末写口：估算进影子估读条，结算走唯一口径；只读账号禁写。"""
    actor = user.get("display_name", "班末")
    try:
        return tension_svc.submit_shift_end(
            body.lot_id,
            body.creel_side,
            body.reading_cn,
            shift_estimate=body.shift_estimate,
            shift_key=body.shift_key,
            actor=actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/shift-end")
def get_shift_end(shift_key: str = "current", _user=Depends(require_user)):
    return {"shift_key": shift_key, "items": tension_svc.shift_end_board(shift_key)}


@router.get("/shift-end/report")
def get_shift_end_report(lot_ids: str = "", _user=Depends(require_user)):
    ids = [int(x) for x in lot_ids.split(",") if x.strip().isdigit()]
    return {"items": tension_svc.shift_end_report(ids)}


@router.post("/creel-contention/preview")
def creel_preview(body: CreelBody, _user=Depends(require_user)):
    return tension_svc.creel_contention_preview(body.creel_id, body.route_a, body.route_b)
