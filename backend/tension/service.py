"""张力采集、班末估算闸门、筒架双路争用预览。

落账唯一口径（正确性靠这一条）：班末张力只能由「班末结算 + 同侧实读采样」落账，
且结算与读回实读走同一库内事务；空读则结算失败、正式班末行零增。

估读条与正式栏并存：班长对空读的估算只写影子估读条（state=shadow），
在实读补上之前正式班末栏保持零改；实读到达时同事务把估读条原子升正。
"""
from __future__ import annotations

import re
from statistics import mean
from typing import Any

from backend.db import row_to_dict, session, utc_now
from backend.pending_cuts import dual_creel_route_contention
from backend.pending_cuts import tension_empty_blocks_shift_estimate

DEFAULT_SHIFT_KEY = "current"
ESTIMATE_LABEL = "估算（右路探针未恢复）"

# 这些账号只读，不能写班末；其余登录账号按班末操作员处理。
READONLY_USERS: frozenset[str] = frozenset({"viewer01", "readonly", "audit"})

_TS_RE = re.compile(
    r"^(?P<body>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)


def _ts_key(value: str | None) -> str:
    """把时刻压成秒级可比键；无时刻返回空串（无时刻的数不算实测）。"""
    if not value:
        return ""
    m = _TS_RE.match(value.strip())
    return m.group("body") if m else value.strip()


def can_write_shift_end(username: str | None) -> bool:
    return (username or "").strip() not in READONLY_USERS


def _normalize_side(side: str) -> str:
    if side not in {"left", "right"}:
        raise ValueError("筒架侧别只能是 left/right")
    return side


def record_reading(
    lot_id: int,
    creel_side: str,
    reading_cn: float | None,
    *,
    shift_estimate: bool = False,
    actor: str = "张力仪",
    shift_key: str = DEFAULT_SHIFT_KEY,
) -> dict[str, Any]:
    """写入一条张力采样。

    - 实读（reading_cn 有值，shift_estimate=False）进 tension_readings。
    - 估算（shift_estimate=True）只进影子估读条，绝不进实测表。
    - 空读（无值且非估算）直接失败。
    """
    creel_side = _normalize_side(creel_side)

    if reading_cn is None:
        tension_empty_blocks_shift_estimate.enforce({"mode": "estimate", "reading_cn": None})

    if shift_estimate:
        with session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            seq = conn.execute(
                "SELECT COALESCE(MAX(seq),0)+1 AS n FROM tension_estimate_strip "
                "WHERE lot_id=? AND creel_side=? AND shift_key=?",
                (lot_id, creel_side, shift_key),
            ).fetchone()
            conn.execute(
                "INSERT INTO tension_estimate_strip(lot_id,creel_side,shift_key,estimate_cn,"
                "state,label,created_by,created_at,seq) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    lot_id,
                    creel_side,
                    shift_key,
                    float(reading_cn),
                    "shadow",
                    ESTIMATE_LABEL,
                    actor,
                    utc_now(),
                    int(seq["n"]),
                ),
            )
            conn.commit()
        return {
            "ok": True,
            "lot_id": lot_id,
            "creel_side": creel_side,
            "reading_cn": reading_cn,
            "shift_estimate": True,
            "shadow": True,
            "settled": False,
            "label": ESTIMATE_LABEL,
        }

    with session() as conn:
        cursor = conn.execute(
            "INSERT INTO tension_readings(lot_id,creel_side,reading_cn,captured_at,shift_estimate_used) "
            "VALUES(?,?,?,?,?)",
            (lot_id, creel_side, float(reading_cn), utc_now(), 0),
        )
        reading_id = cursor.lastrowid
        captured_at = conn.execute(
            "SELECT captured_at FROM tension_readings WHERE id=?", (reading_id,)
        ).fetchone()["captured_at"]
        # 实读补上：同一事务里把该批该侧影子估读条原子升正。
        promoted = conn.execute(
            "SELECT id FROM tension_estimate_strip WHERE lot_id=? AND creel_side=? AND shift_key=? "
            "AND state='shadow'",
            (lot_id, creel_side, shift_key),
        ).fetchall()
        if promoted:
            conn.execute(
                "UPDATE tension_estimate_strip SET state='promoted', promoted_reading_id=?, "
                "promoted_at=? WHERE lot_id=? AND creel_side=? AND shift_key=? AND state='shadow'",
                (reading_id, captured_at, lot_id, creel_side, shift_key),
            )
    return {
        "ok": True,
        "lot_id": lot_id,
        "creel_side": creel_side,
        "reading_cn": reading_cn,
        "shift_estimate": False,
        "measured": True,
        "label": "实测",
        "reading_id": reading_id,
        "captured_at": captured_at,
        "promoted_estimate_count": len(promoted),
    }


def settle_shift_end(
    lot_id: int,
    creel_side: str,
    reading_cn: float | None,
    *,
    shift_key: str = DEFAULT_SHIFT_KEY,
    actor: str = "班末",
) -> dict[str, Any]:
    """班末张力结算：唯一落账口径。空读/对不上/借数一律失败且正式行零增。"""
    creel_side = _normalize_side(creel_side)

    with session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        source = conn.execute(
            "SELECT id, reading_cn, captured_at FROM tension_readings "
            "WHERE lot_id=? AND creel_side=? AND shift_estimate_used=0 "
            "AND reading_cn IS NOT NULL AND captured_at IS NOT NULL "
            "ORDER BY captured_at DESC, id DESC LIMIT 1",
            (lot_id, creel_side),
        ).fetchone()

        # 空读：该侧没有任何带采样时刻的实读 —— 估读条不能顶替班末。
        tension_empty_blocks_shift_estimate.enforce(
            {
                "mode": "settle",
                "lot_id": lot_id,
                "creel_side": creel_side,
                "reading_cn": reading_cn,
                "has_measured_source": source is not None,
            }
        )
        if reading_cn is None:
            raise ValueError(tension_empty_blocks_shift_estimate.RULE_LABEL)

        # 交班簿的数必须与当班最后一条同侧实读一致；对不上整格作废。
        if abs(float(source["reading_cn"]) - float(reading_cn)) > 1e-6:
            raise ValueError("交班簿张力与张力台当班最后一条实读对不上，整格作废")
        # 班末栏必须留实读采样时刻；没有时刻的数不算实测。
        if not _ts_key(source["captured_at"]):
            raise ValueError("班末栏缺实读采样时刻，不算实测")

        existing = conn.execute(
            "SELECT id FROM shift_end_tension WHERE lot_id=? AND creel_side=? AND shift_key=?",
            (lot_id, creel_side, shift_key),
        ).fetchone()
        if existing:
            raise ValueError("班末正式行已存在，不得重复落账")

        settled_at = utc_now()
        cursor = conn.execute(
            "INSERT INTO shift_end_tension(lot_id,creel_side,shift_key,reading_cn,captured_at,"
            "source_reading_id,settled_by,settled_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                lot_id,
                creel_side,
                shift_key,
                float(source["reading_cn"]),
                source["captured_at"],
                int(source["id"]),
                actor,
                settled_at,
            ),
        )
        formal_id = cursor.lastrowid
        conn.commit()

    return {
        "ok": True,
        "settled": True,
        "shadow": False,
        "lot_id": lot_id,
        "creel_side": creel_side,
        "shift_key": shift_key,
        "reading_cn": float(source["reading_cn"]),
        "captured_at": source["captured_at"],
        "source_reading_id": int(source["id"]),
        "label": "实测",
        "formal_id": formal_id,
    }


def record_shift_estimate(
    lot_id: int,
    creel_side: str,
    reading_cn: float | None,
    *,
    shift_key: str = DEFAULT_SHIFT_KEY,
    actor: str = "班长",
) -> dict[str, Any]:
    """班长对空读填估算：先写影子估读条，正式班末栏零改。"""
    if reading_cn is None:
        raise ValueError(tension_empty_blocks_shift_estimate.RULE_LABEL)
    return record_reading(
        lot_id,
        creel_side,
        reading_cn,
        shift_estimate=True,
        actor=actor,
        shift_key=shift_key,
    )


def submit_shift_end(
    lot_id: int,
    creel_side: str,
    reading_cn: float | None,
    *,
    shift_estimate: bool = False,
    shift_key: str = DEFAULT_SHIFT_KEY,
    actor: str = "班末",
) -> dict[str, Any]:
    """班末写口：估算进影子，结算走唯一口径；两者不得混用。"""
    if shift_estimate:
        return record_shift_estimate(
            lot_id, creel_side, reading_cn, shift_key=shift_key, actor=actor
        )
    return settle_shift_end(
        lot_id, creel_side, reading_cn, shift_key=shift_key, actor=actor
    )


def readings_for_lot(lot_id: int) -> list[dict[str, Any]]:
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM tension_readings WHERE lot_id=? ORDER BY id DESC LIMIT 50",
            (lot_id,),
        ).fetchall()
    return [row_to_dict(r) for r in rows]  # type: ignore[misc]


def measured_side_stats(lot_id: int, creel_side: str) -> dict[str, Any]:
    with session() as conn:
        rows = conn.execute(
            "SELECT id, reading_cn, captured_at FROM tension_readings "
            "WHERE lot_id=? AND creel_side=? AND shift_estimate_used=0 "
            "AND reading_cn IS NOT NULL ORDER BY id DESC LIMIT 50",
            (lot_id, creel_side),
        ).fetchall()
    vals = [float(r["reading_cn"]) for r in rows]
    return {
        "latest": vals[0] if vals else None,
        "latest_captured_at": rows[0]["captured_at"] if rows else None,
        "measured_count": len(vals),
        "avg_cn": round(mean(vals), 2) if vals else None,
    }


def estimate_side_stats(lot_id: int, creel_side: str) -> dict[str, Any]:
    with session() as conn:
        rows = conn.execute(
            "SELECT estimate_cn, state, label FROM tension_estimate_strip "
            "WHERE lot_id=? AND creel_side=? ORDER BY id DESC LIMIT 10",
            (lot_id, creel_side),
        ).fetchall()
    if not rows:
        return {"estimate_cn": None, "state": None, "label": None, "latest_cn": None}
    latest = rows[0]
    return {
        "estimate_cn": float(latest["estimate_cn"]),
        "state": latest["state"],
        "label": latest["label"],
        "latest_cn": float(latest["estimate_cn"]),
        "count": len(rows),
    }


def tension_stats(lot_id: int) -> dict[str, Any]:
    """张力摘要：实测与估算严格分开，估算永不并入实测的 latest/avg/spread。"""
    by_side: dict[str, dict[str, Any]] = {}
    for side in ("left", "right"):
        measured = measured_side_stats(lot_id, side)
        estimate = estimate_side_stats(lot_id, side)
        by_side[side] = {**measured, "estimate": estimate}

    all_measured = [
        s["latest"] for s in by_side.values() if s["latest"] is not None
    ]
    latest = None
    for side in ("left", "right"):
        if by_side[side]["latest"] is not None:
            latest = by_side[side]["latest"]
            break
    measured_count = sum(int(s["measured_count"]) for s in by_side.values())
    estimate = {side: by_side[side]["estimate"] for side in ("left", "right")}
    if not all_measured:
        return {
            "count": 0,
            "measured_count": 0,
            "latest": None,
            "latest_captured_at": None,
            "avg_cn": None,
            "spread": None,
            "by_side": by_side,
            "estimate": estimate,
        }
    return {
        "count": measured_count,
        "measured_count": measured_count,
        "latest": latest,
        "latest_captured_at": by_side["left"]["latest_captured_at"]
        or by_side["right"]["latest_captured_at"],
        "avg_cn": round(mean(all_measured), 2),
        "spread": round(max(all_measured) - min(all_measured), 3) if len(all_measured) > 1 else 0.0,
        "by_side": by_side,
        "estimate": estimate,
    }


def shift_end_board(shift_key: str = DEFAULT_SHIFT_KEY) -> list[dict[str, Any]]:
    """班末看板行：正式栏与估读条并存，各自带明确标签。"""
    with session() as conn:
        lots = conn.execute(
            "SELECT DISTINCT lot_id FROM shift_end_tension WHERE shift_key=? "
            "UNION SELECT DISTINCT lot_id FROM tension_estimate_strip WHERE shift_key=?",
            (shift_key, shift_key),
        ).fetchall()
        lot_ids = [int(r["lot_id"]) for r in lots]
        formal_rows = conn.execute(
            "SELECT * FROM shift_end_tension WHERE shift_key=?", (shift_key,)
        ).fetchall()
        shadow_rows = conn.execute(
            "SELECT * FROM tension_estimate_strip WHERE shift_key=?", (shift_key,)
        ).fetchall()

    formal: dict[tuple[int, str], dict[str, Any]] = {}
    for r in formal_rows:
        formal[(int(r["lot_id"]), r["creel_side"])] = {
            "label": "实测",
            "reading_cn": float(r["reading_cn"]),
            "captured_at": r["captured_at"],
            "source_reading_id": r["source_reading_id"],
            "settled_at": r["settled_at"],
            "settled_by": r["settled_by"],
        }
    shadow: dict[tuple[int, str], dict[str, Any]] = {}
    for r in shadow_rows:
        shadow[(int(r["lot_id"]), r["creel_side"])] = {
            "label": r["label"],
            "estimate_cn": float(r["estimate_cn"]),
            "state": r["state"],
            "created_by": r["created_by"],
            "created_at": r["created_at"],
            "promoted_reading_id": r["promoted_reading_id"],
        }

    out: list[dict[str, Any]] = []
    for lot_id in lot_ids:
        sides: dict[str, dict[str, Any]] = {}
        for side in ("left", "right"):
            sides[side] = {
                "formal": formal.get((lot_id, side)),
                "estimate": shadow.get((lot_id, side)),
            }
        out.append({"lot_id": lot_id, "shift_key": shift_key, "sides": sides})
    return out


def creel_contention_preview(creel_id: str, route_a: str, route_b: str) -> dict[str, Any]:
    return dual_creel_route_contention.check(
        {"creel_id": creel_id, "route_a": route_a, "route_b": route_b}
    )


def shift_end_report(lot_ids: list[int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for lid in lot_ids:
        stats = tension_stats(lid)
        out.append({"lot_id": lid, **stats})
    return out
