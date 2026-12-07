"""race_yc_f05_tension_blank — 双班长同时填右路空读估算，打向班末写口。

用途：并发双请求压测脚本；也作为 pytest 争用用例被 tests/yc_f05_est_race.py 复用。
用法：
    python race_yc_f05_tension_blank.py --url http://127.0.0.1:13611
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from typing import Any


LOT_CODE = "YC-2604-07"
SHIFT_END_PATH = "/api/tension/shift-end"


class _Session:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.logged_in = False

    def request(self, path: str, *, method: str = "GET", body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8") or "null"
            try:
                parsed = json.loads(payload)
            except json.JSONDecodeError:
                parsed = payload
            return exc.code, parsed

    def login(self, user: str = "yarn01", password: str = "yarn01"):
        status, body = self.request(
            "/api/auth/login", method="POST", body={"username": user, "password": password}
        )
        self.logged_in = status == 200
        return status, body


def fire_two_estimates(
    base_url: str,
    lot_id: int,
    *,
    estimate_cn: float = 4.05,
) -> dict[str, Any]:
    """两名班长各开一条会话，同时向班末写口提交右路空读估算。"""
    s1 = _Session(base_url)
    s2 = _Session(base_url)
    s1.login()
    s2.login()
    payload = {
        "lot_id": lot_id,
        "creel_side": "right",
        "reading_cn": estimate_cn,
        "shift_estimate": True,
        "shift_key": "current",
    }

    def submit(sess: _Session):
        return sess.request(SHIFT_END_PATH, method="POST", body=payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(submit, s1)
        f2 = pool.submit(submit, s2)
        r1, r2 = f1.result(), f2.result()
    return {"a": r1, "b": r2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:13611")
    parser.add_argument("--lot-code", default=LOT_CODE)
    parser.add_argument("--estimate-cn", type=float, default=4.05)
    args = parser.parse_args(argv)

    probe = _Session(args.url)
    probe.login()
    status, cones = probe.request("/api/cones")
    if status != 200:
        print("无法读取纱批列表", status, cones)
        return 2
    lot = next(l for l in cones["items"] if l["lot_code"] == args.lot_code)
    lot_id = int(lot["id"])

    result = fire_two_estimates(args.url, lot_id, estimate_cn=args.estimate_cn)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    both_ok = result["a"][0] == 200 and result["b"][0] == 200
    print("两名班长都成功" if both_ok else "有请求被拒（争用失败测应见红）")
    return 0 if both_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
