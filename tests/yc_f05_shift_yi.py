"""yc_f05_shift_yi — 空读估算只进影子估读条、班末栏零改、实读补上后原子升正。

替责点：
- 估读条只写影子，正式班末栏在升正前保持零改。
- 班次页/摘要不得把亮着估算灯的数印成实测。
- 实读到达时插入采样并原子改写估读条状态；正式班末落账仍只走结算唯一口径。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.cones.service import get_lot_by_code
from backend.db import row_to_dict, session
from backend.main import app

client = TestClient(app)

SHIFT_END_PATH = "/api/tension/shift-end"
LOT_BLANK_RIGHT = "YC-2604-07"


def _login(username: str = "yarn01", password: str = "yarn01") -> None:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text


def _lot_id(code: str = LOT_BLANK_RIGHT) -> int:
    lot = get_lot_by_code(code)
    assert lot is not None, code
    return int(lot["id"])


def _tables() -> set[str]:
    with session() as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _formal_rows(lot_id: int, side: str, shift_key: str = "current") -> list[dict]:
    if "shift_end_tension" not in _tables():
        return []
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM shift_end_tension WHERE lot_id=? AND creel_side=? AND shift_key=?",
            (lot_id, side, shift_key),
        ).fetchall()
    return [row_to_dict(r) for r in rows]


def _shadow_rows(lot_id: int, side: str, shift_key: str = "current") -> list[dict]:
    if "tension_estimate_strip" not in _tables():
        return []
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM tension_estimate_strip WHERE lot_id=? AND creel_side=? AND shift_key=?",
            (lot_id, side, shift_key),
        ).fetchall()
    return [row_to_dict(r) for r in rows]


def _clean() -> None:
    lot_id = _lot_id()
    names = _tables()
    with session() as conn:
        if "shift_end_tension" in names:
            conn.execute("DELETE FROM shift_end_tension")
        if "tension_estimate_strip" in names:
            conn.execute("DELETE FROM tension_estimate_strip")
        # 清掉测试补进来的右路实读/估读，保留夹具里左路 3.9 的种子实读
        conn.execute(
            "DELETE FROM tension_readings WHERE lot_id=? AND creel_side='right'",
            (lot_id,),
        )


@pytest.fixture(autouse=True)
def _isolate():
    _clean()
    yield
    _clean()


def _post_shift_end(
    lot_id: int,
    side: str,
    reading_cn: float | None,
    *,
    shift_estimate: bool = False,
    shift_key: str = "current",
):
    return client.post(
        SHIFT_END_PATH,
        json={
            "lot_id": lot_id,
            "creel_side": side,
            "reading_cn": reading_cn,
            "shift_estimate": shift_estimate,
            "shift_key": shift_key,
        },
    )


def _board() -> dict:
    _login()
    return client.get("/api/shift-board").json()


def _shift_cell(board: dict, lot_id: int, side: str) -> dict:
    entry = next(e for e in board["shift_end"] if e["lot_id"] == lot_id)
    return entry["sides"][side]


def test_estimate_writes_shadow_and_formal_column_stays_zero():
    _login()
    lot_id = _lot_id()
    r = _post_shift_end(lot_id, "right", 4.05, shift_estimate=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("settled") is False
    assert body.get("shadow") is True
    assert _formal_rows(lot_id, "right") == []
    rows = _shadow_rows(lot_id, "right")
    assert len(rows) == 1
    assert rows[0]["state"] == "shadow"
    assert rows[0]["estimate_cn"] == pytest.approx(4.05)

    cell = _shift_cell(_board(), lot_id, "right")
    assert cell["formal"] is None
    assert cell["estimate"]["estimate_cn"] == pytest.approx(4.05)
    assert "实测" not in cell["estimate"]["label"]
    assert "估算" in cell["estimate"]["label"]


def test_shift_page_and_cone_summary_never_print_estimate_as_measured():
    _login()
    lot_id = _lot_id()
    r = client.post(
        "/api/tension/readings",
        json={
            "lot_id": lot_id,
            "creel_side": "right",
            "reading_cn": 4.0,
            "shift_estimate": True,
        },
    )
    assert r.status_code == 200, r.text

    board = _board()
    hotspot = next(h for h in board["hotspots"] if h["lot"]["id"] == lot_id)
    right = hotspot["tension"]["by_side"]["right"]
    assert right["latest"] is None
    assert right["estimate"]["latest_cn"] == pytest.approx(4.0)
    assert "实测" not in right["estimate"]["label"]
    assert "估算" in right["estimate"]["label"]

    detail = client.get(f"/api/cones/{lot_id}").json()
    right = detail["tension"]["by_side"]["right"]
    assert right["latest"] is None
    assert right["measured_count"] == 0


def test_real_reading_atomically_promotes_estimate_strip():
    _login()
    lot_id = _lot_id()
    assert _post_shift_end(lot_id, "right", 4.05, shift_estimate=True).status_code == 200

    r = client.post(
        "/api/tension/readings",
        json={"lot_id": lot_id, "creel_side": "right", "reading_cn": 4.1},
    )
    assert r.status_code == 200, r.text
    reading_id = r.json().get("reading_id")
    rows = _shadow_rows(lot_id, "right")
    assert len(rows) == 1
    assert rows[0]["state"] == "promoted"
    assert rows[0]["promoted_reading_id"] == reading_id
    # 升正只改估读条状态；正式班末仍等唯一结算口径
    assert _formal_rows(lot_id, "right") == []


def test_settlement_after_real_reading_is_single_ledger_and_atomic():
    _login()
    lot_id = _lot_id()
    assert _post_shift_end(lot_id, "right", 4.05, shift_estimate=True).status_code == 200
    real = client.post(
        "/api/tension/readings",
        json={"lot_id": lot_id, "creel_side": "right", "reading_cn": 4.1},
    )
    assert real.status_code == 200, real.text

    r = _post_shift_end(lot_id, "right", 4.1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("settled") is True
    assert body.get("label") == "实测"
    rows = _formal_rows(lot_id, "right")
    assert len(rows) == 1
    assert rows[0]["reading_cn"] == pytest.approx(4.1)
    assert rows[0]["captured_at"]
    assert rows[0]["captured_at"] != ""
    assert rows[0]["settled_at"]
    # 估读条与正式栏并存：估读条仍是估算，正式栏是实测，数值不得互换
    strip = _shadow_rows(lot_id, "right")
    assert strip[0]["estimate_cn"] == pytest.approx(4.05)
    assert rows[0]["reading_cn"] != strip[0]["estimate_cn"]

    cell = _shift_cell(_board(), lot_id, "right")
    assert cell["formal"]["label"] == "实测"
    assert cell["formal"]["reading_cn"] == pytest.approx(4.1)
    assert cell["formal"]["captured_at"]
    assert "估算" in cell["estimate"]["label"]
    assert "实测" not in cell["estimate"]["label"]


def test_estimate_alone_cannot_open_formal_shift_end_cell():
    _login()
    lot_id = _lot_id()
    assert _post_shift_end(lot_id, "right", 4.05, shift_estimate=True).status_code == 200
    r = _post_shift_end(lot_id, "right", 4.05)
    assert r.status_code == 400, r.text
    assert _formal_rows(lot_id, "right") == []
