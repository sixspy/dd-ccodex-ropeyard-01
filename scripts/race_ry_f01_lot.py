#!/usr/bin/env python3
"""race_ry_f01_lot · 并发双请求脚本：未锁定配组禁开捻绳机次（ropeyard-01）。

两条并发线同时打同一未锁/复核中的配组：
- A 路：POST /api/twist/runs 开正式机次（未锁戳）；
- B 路：POST /api/yarn/lots/{id}/lock 抢配组锁定（持 yarn-lot 锁）。
验收：正式机次区 twist_runs 对该批号零新增；机次侧只能收到业务拒绝（400），
不允许出现 200，也不允许靠 SQLite 写锁 OperationalError 冒充业务互斥。

用法：
  python scripts/race_ry_f01_lot.py
脚本自建独立临时库与 TestClient，不碰 data/ropeyard.db。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _login(client) -> dict:
    r = client.post("/api/login", json={"username": "foreman", "password": "rope-demo"})
    r.raise_for_status()
    return {"X-Token": r.json()["token"]}


def main() -> int:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    os.environ["ROPEYARD_DB"] = tmp.name

    from fastapi.testclient import TestClient

    import app as app_module
    from backend.db import bootstrap

    app_module._conn = None
    bootstrap()
    client = TestClient(app_module.app)
    headers = _login(client)

    # 建一个未锁批并加纱锭（夹具「未锁定批却开正式机次」）
    r = client.post(
        "/api/yarn/lots",
        headers=headers,
        json={"lot_code": "LOT-RACE-F01", "fiber": "PP", "denier": 960.0, "note": "并发争用批"},
    )
    r.raise_for_status()
    lot_id = r.json()["item"]["id"]
    r = client.post(
        "/api/yarn/spools",
        headers=headers,
        json={"lot_id": lot_id, "spool_code": "SP-RACE-F01", "residual_m": 2200.0, "rack_bay": "T-01"},
    )
    r.raise_for_status()
    spool_id = r.json()["item"]["id"]

    barrier = threading.Barrier(2)
    results: list[dict] = []

    def open_side() -> None:
        barrier.wait()
        resp = client.post(
            "/api/twist/runs",
            headers=headers,
            json={
                "run_code": "RUN-RACE-F01",
                "machine_id": 1,
                "lot_id": lot_id,
                "target_tpi": 12.0,
                "spool_ids": [spool_id],
            },
        )
        results.append({"side": "open", "status": resp.status_code, "body": resp.json()})

    def lock_side() -> None:
        barrier.wait()
        resp = client.post(f"/api/yarn/lots/{lot_id}/lock", headers=headers)
        results.append({"side": "lock", "status": resp.status_code, "body": resp.json()})

    t1 = threading.Thread(target=open_side)
    t2 = threading.Thread(target=lock_side)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    open_res = next(x for x in results if x["side"] == "open")
    lock_res = next(x for x in results if x["side"] == "lock")
    runs = client.get("/api/twist/runs", headers=headers).json()["items"]
    leaked = [x for x in runs if x["run_code"] == "RUN-RACE-F01"]
    lot = client.get("/api/yarn/lots", headers=headers).json()["items"]
    locked = next(x for x in lot if x["id"] == lot_id)["locked"]

    print("机次侧:", open_res["status"], open_res["body"].get("error", "OK"))
    print("锁定侧:", lock_res["status"], "locked =", locked)
    print("正式机次区泄漏行数:", len(leaked))

    ok = (
        open_res["status"] == 400
        and "未锁定" in str(open_res["body"].get("error", ""))
        and len(leaked) == 0
        and int(locked) == 1
    )
    print("RACE-F01 RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
