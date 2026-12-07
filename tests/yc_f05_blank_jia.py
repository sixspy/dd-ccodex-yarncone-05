"""yc_f05_blank_jia — 张力仪空读禁用班末估算顶替（甲口径）。

规则：
- 班末张力结算与实读采样走同一条库内事务；空读则结算失败，正式班末行零增。
- 班末栏必须留实读采样时刻，没有时刻的数不算实测。
- 交班簿张力须与张力台当班最后一条同侧实读一致，对不上整格作废。
- YC-2604-07 左路有实读、右路空：不许拿左路读数顶右路，也不许借 YC-2604-01 的实读。
- 只读账号不能写班末。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.cones.service import get_lot_by_code
from backend.db import row_to_dict, session
from backend.main import app

client = TestClient(app)

SHIFT_END_PATH = "/api/tension/shift-end"
LOT_BLANK_RIGHT = "YC-2604-07"  # 左路有实读 3.9，右路空
LOT_DUAL_REAL = "YC-2604-01"    # 双路实读 4.2 / 4.25


def _login(username: str = "yarn01", password: str = "yarn01") -> None:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text


def _lot_id(code: str) -> int:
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


def _clean_shift_tables() -> None:
    names = _tables()
    with session() as conn:
        if "shift_end_tension" in names:
            conn.execute("DELETE FROM shift_end_tension")
        if "tension_estimate_strip" in names:
            conn.execute("DELETE FROM tension_estimate_strip")


@pytest.fixture(autouse=True)
def _isolate():
    _clean_shift_tables()
    yield
    _clean_shift_tables()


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


def test_right_blank_cannot_be_filled_with_left_reading():
    """夹具：YC-2604-07 右路空，拿左路 3.9 填右路班末必须失败，正式行零增。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    r = _post_shift_end(lot_id, "right", 3.9)
    assert r.status_code == 400, r.text
    assert _formal_rows(lot_id, "right") == []
    # 左路本身仍未被写坏，右路也没有借走左路的数
    assert _formal_rows(lot_id, "left") == []


def test_cannot_borrow_dual_real_readings_from_another_lot():
    """不许抄 YC-2604-01 的双路实读去填 YC-2604-07。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    for borrowed in (4.2, 4.25):
        r = _post_shift_end(lot_id, "right", borrowed)
        assert r.status_code == 400, r.text
    assert _formal_rows(lot_id, "right") == []


def test_blank_reading_cannot_become_shift_end_estimate():
    """空读（无值）既不能落正式班末，也不能被估算顶替成班末。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    for estimate_flag in (False, True):
        r = _post_shift_end(lot_id, "right", None, shift_estimate=estimate_flag)
        assert r.status_code == 400, r.text
    assert _formal_rows(lot_id, "right") == []
    assert _shadow_rows(lot_id, "right") == []


def test_estimate_only_stays_in_shadow_and_never_settles():
    """右路探头恢复前，估读条只能停在影子里；正式班末行零增。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    r = _post_shift_end(lot_id, "right", 4.05, shift_estimate=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("settled") is False
    assert body.get("shadow") is True
    assert "实测" not in str(body.get("label", ""))
    assert _formal_rows(lot_id, "right") == []
    shadow = _shadow_rows(lot_id, "right")
    assert len(shadow) == 1
    assert shadow[0]["estimate_cn"] == pytest.approx(4.05)
    assert shadow[0]["state"] == "shadow"


def test_estimate_reading_never_counts_as_measured_tension():
    """带估算灯的数不得被张力摘要当成实测。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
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
    stats = client.get(f"/api/tension/lots/{lot_id}").json()["stats"]
    # 右路没有实读，右路 latest 只能为空；估算单独成条且写明估算
    right = stats["by_side"]["right"]
    assert right["latest"] is None
    assert right["measured_count"] == 0
    assert right["estimate"]["latest_cn"] == pytest.approx(4.0)
    assert "实测" not in str(right["estimate"]["label"])
    assert stats["latest"] != pytest.approx(4.0)


def test_left_real_settles_with_station_captured_at():
    """左路有实读 3.9：交班簿对得上才落正式班末，且必须带实读采样时刻。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    with session() as conn:
        source = conn.execute(
            "SELECT * FROM tension_readings WHERE lot_id=? AND creel_side='left' "
            "AND reading_cn IS NOT NULL AND shift_estimate_used=0 ORDER BY id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
    assert source is not None
    r = _post_shift_end(lot_id, "left", float(source["reading_cn"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("settled") is True
    assert body.get("label") == "实测"
    rows = _formal_rows(lot_id, "left")
    assert len(rows) == 1
    assert rows[0]["reading_cn"] == pytest.approx(float(source["reading_cn"]))
    assert rows[0]["captured_at"] == source["captured_at"]
    assert rows[0]["captured_at"], "班末栏必须留实读采样时刻"
    assert rows[0]["source_reading_id"] == source["id"]


def test_handover_mismatch_voids_whole_cell():
    """交班簿 4.9 与当班最后一条左路实读 3.9 对不上，整格作废，正式行零增。"""
    _login()
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    r = _post_shift_end(lot_id, "left", 4.9)
    assert r.status_code == 400, r.text
    assert _formal_rows(lot_id, "left") == []


def test_readonly_account_cannot_write_shift_end():
    """只读账号能看不能写班末。"""
    _login("viewer01", "viewer01")
    lot_id = _lot_id(LOT_BLANK_RIGHT)
    r = _post_shift_end(lot_id, "left", 3.9)
    assert r.status_code == 403, r.text
    assert _formal_rows(lot_id, "left") == []
