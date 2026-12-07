"""yc_f05_est_race — 争用失败测：两名班长同时填右路空读估算都应成功。

并发双请求由 race_yc_f05_tension_blank.py 打向班末写口；估读条与正式栏并存，
估读条允许多名班长各写一条影子，正式班末行仍零增。
"""
from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.cones.service import get_lot_by_code
from backend.db import row_to_dict, session
from backend.main import app

client = TestClient(app)

RACE_SCRIPT = Path(__file__).resolve().parent.parent / "race_yc_f05_tension_blank.py"
LOT_BLANK_RIGHT = "YC-2604-07"


def _load_race_module():
    spec = importlib.util.spec_from_file_location("race_yc_f05_tension_blank", RACE_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _login() -> None:
    r = client.post("/api/auth/login", json={"username": "yarn01", "password": "yarn01"})
    assert r.status_code == 200


def _lot_id(code: str = LOT_BLANK_RIGHT) -> int:
    lot = get_lot_by_code(code)
    assert lot is not None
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
    names = _tables()
    with session() as conn:
        if "shift_end_tension" in names:
            conn.execute("DELETE FROM shift_end_tension")
        if "tension_estimate_strip" in names:
            conn.execute("DELETE FROM tension_estimate_strip")


@pytest.fixture(autouse=True)
def _isolate():
    _clean()
    yield
    _clean()


def test_two_supervisors_fire_estimates_concurrently():
    """失败测：两名班长同时填估算必须都成功，且正式班末行零增。"""
    _login()
    lot_id = _lot_id()
    payload = {
        "lot_id": lot_id,
        "creel_side": "right",
        "reading_cn": 4.05,
        "shift_estimate": True,
        "shift_key": "current",
    }
    results: list = []
    lock = threading.Lock()

    def submit():
        resp = client.post("/api/tension/shift-end", json=payload)
        with lock:
            results.append(resp)

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 2
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    assert all(r.json().get("shadow") is True for r in results)
    assert _formal_rows(lot_id, "right") == []
    assert len(_shadow_rows(lot_id, "right")) >= 2


def test_race_script_targets_shared_shift_end_endpoint():
    """并发脚本必须指向真实班末写口，且双请求同时打出。"""
    module = _load_race_module()
    assert module.SHIFT_END_PATH == "/api/tension/shift-end"
    assert module.LOT_CODE == LOT_BLANK_RIGHT
    assert hasattr(module, "fire_two_estimates")
