"""ry_f01 测丙 · 锁争用：配组锁定与捻绳开机次必须互斥。

事故口径：check-then-act 窗口里，锁定侧与开机次侧并发，第二路不得把
正式机次写进 twist_runs。当前 open_run 完全不参与 yard_locks 的
yarn-lot 互斥（探针已实证：他人持锁照样插入正式机次）。

注意：不能拿 SQLite 的写锁报错冒充业务互斥——那是数据库层 OperationalError，
不是 yard_locks 上的 RuleError，且会让本测假绿。这里用同一连接上的
持锁/插桩交错，确定性复现「锁定戳检查与机次插入之间无互斥」的争用窗口。
"""
from __future__ import annotations

import threading

import pytest

from backend import locks_svc, twist_svc, yarn_svc
from backend.db import bootstrap
from backend.rules import RuleError


@pytest.fixture()
def conn(isolated_ropeyard_db):
    # 库文件由 conftest 按模块隔离；conftest 已把 ROPEYARD_DB 指向该临时库
    c = bootstrap(isolated_ropeyard_db)
    yield c
    c.close()


def _new_locked_lot(c, code: str) -> tuple[int, int]:
    lot = yarn_svc.create_lot(c, f"LOT-F01C-{code}", "PP", 960.0, "争用批", "tester")
    sp = yarn_svc.add_spool(c, int(lot["id"]), f"SP-F01C-{code}", 2200.0, "T-01", "tester")
    c.commit()
    yarn_svc.lock_lot(c, int(lot["id"]), "tester")
    c.commit()
    return int(lot["id"]), int(sp["id"])


def _formal_runs(c, code_prefix: str) -> int:
    return c.execute(
        "SELECT COUNT(*) AS n FROM twist_runs WHERE run_code LIKE ?",
        (f"{code_prefix}%",),
    ).fetchone()["n"]


def test_open_run_business_mutex_not_sql_write_lock(conn, monkeypatch):
    """持锁连接不产生写事务时，open_run 仍须被 yard_locks 业务互斥拒绝。

    旧实现下该场景 open_run 直接插入成功（无 OperationalError 可借），
    证明拒绝只能来自业务锁，不能靠数据库写锁冒充。
    """
    lot_id, spool_id = _new_locked_lot(conn, "M1")
    key = locks_svc.lot_lock_key(lot_id)
    holder = locks_svc.acquire(conn, key, "lock-holder", "配组锁定进行中")
    conn.commit()  # 锁行已落库并提交，holder 不再持有写事务
    try:
        before = _formal_runs(conn, "RUN-F01C-M1")
        with pytest.raises(RuleError) as ei:
            twist_svc.open_run(conn, "RUN-F01C-M1-X", 1, lot_id, 12.0, [spool_id], "runner")
        assert "锁" in str(ei.value), f"拒绝必须来自 yard_locks 业务互斥，实际: {ei.value!r}"
        assert not isinstance(ei.value, OSError), "不得用 SQLite 写锁 OperationalError 冒充业务互斥"
        conn.rollback()
        assert _formal_runs(conn, "RUN-F01C-M1") == before, "锁争用下正式机次区被抬升"
    finally:
        locks_svc.release(conn, key, holder["holder"])
        conn.commit()


def test_check_then_act_window_blocked_by_lot_mutex(conn, monkeypatch):
    """确定性复现 TOCTOU 争用：锁定戳通过之后、正式插入之前，lot 锁被他人抢走。

    在 get_lot 与 INSERT 之间注入「他人取得 yarn-lot 锁」交错。
    正确实现把整段检查+插入收在同一把 lot 锁内，插桩抢锁必失败 → 开机次整笔拒；
    旧实现 open_run 根本不取 lot 锁，插桩抢锁成功，机次照开 → 红。
    """
    lot_id, spool_id = _new_locked_lot(conn, "RACE")
    key = locks_svc.lot_lock_key(lot_id)
    real_get_lot = yarn_svc.get_lot
    stolen = {"v": False}

    def _get_lot_then_steal(c, lid):
        lot = real_get_lot(c, lid)  # 此刻守卫读到 locked=1，绿灯
        # 模拟并发锁定侧在检查与插入之间抢到互斥锁
        if int(lid) == lot_id and not stolen["v"]:
            locks_svc.acquire(c, key, "interloper", "争用窗口抢锁")
            stolen["v"] = True
        return lot

    monkeypatch.setattr(twist_svc.yarn_svc, "get_lot", _get_lot_then_steal)
    before = _formal_runs(conn, "RUN-F01C-RACE")
    try:
        with pytest.raises(RuleError) as ei:
            twist_svc.open_run(conn, "RUN-F01C-RACE-X", 1, lot_id, 12.0, [spool_id], "runner")
        conn.rollback()
        assert "锁" in str(ei.value), f"争用窗口未被 lot 互斥拦截: {ei.value!r}"
    finally:
        if stolen["v"]:
            locks_svc.release(conn, key, "interloper")
            conn.commit()
    assert _formal_runs(conn, "RUN-F01C-RACE") == before, "争用窗口里正式机次仍开成功"


def test_concurrent_dual_open_requests_serialized_by_lot_mutex(conn, isolated_ropeyard_db):
    """并发双开机次请求撞上同一 lot 互斥：只许一路成功，第二路必须业务拒绝。

    已锁批上，锁定侧（占着 yarn-lot 锁模拟配组复核）与两个并发开机次请求争用。
    正确实现下 open_run 先抢 lot 锁，未抢到者收 RuleError，正式机次至多增一行；
    旧实现不取 lot 锁，两路都插 → 正式机次区被抬两行，本测确定性变红。
    """
    lot_id, spool_id = _new_locked_lot(conn, "DUAL")
    key = locks_svc.lot_lock_key(lot_id)
    db_file = isolated_ropeyard_db
    from backend.db import connect

    holder = locks_svc.acquire(conn, key, "review-holder", "锁定侧复核占锁")
    conn.commit()  # 锁行落库，holder 不占写事务，避免 SQLite 写锁噪声
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def open_side(suffix: str):
        c = connect(db_file)
        c.execute("PRAGMA busy_timeout=8000")
        try:
            barrier.wait()
            twist_svc.open_run(
                c, f"RUN-F01C-DUAL-{suffix}", 1, lot_id, 12.0, [spool_id], f"runner-{suffix}"
            )
            c.commit()
            outcomes.append(f"{suffix}-ok")
        except Exception as e:  # noqa: BLE001
            outcomes.append(f"{suffix}-fail:{type(e).__name__}")
            c.rollback()
        finally:
            c.close()

    t1 = threading.Thread(target=open_side, args=("A",))
    t2 = threading.Thread(target=open_side, args=("B",))
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)
    try:
        added = _formal_runs(conn, "RUN-F01C-DUAL")
        ok = [o for o in outcomes if o.endswith("-ok")]
        biz_rejects = [o for o in outcomes if "RuleError" in o]
    finally:
        locks_svc.release(conn, key, holder["holder"])
        conn.commit()

    assert added == 0, f"持锁期间两路开机次都不该写入，实际新增 {added} 行: {outcomes}"
    assert len(biz_rejects) == 2, f"两路都必须被 yard_locks 业务互斥拒绝: {outcomes}"
    assert ok == [], f"持锁期间不得有开机次成功: {outcomes}"
