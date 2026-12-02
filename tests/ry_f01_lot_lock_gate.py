"""ry_f01 测甲 · 落库分岔甲路径：配组锁定闸与正式机次插入捆进同一数据库事务。

口径（钉死甲路径，禁止影子机次第三路）：
- 未锁定配组禁止开捻绳机次，夹具「未锁定批却开正式机次」整笔拒绝；
- open_run 自身必须收口事务：任一环节失败显式 rollback，
  正式机次区 twist_runs 一行都不增，links/机台/审计同步回滚，禁止半写；
- 失败后连接上不得残留挂起事务，否则下一次正常请求的 commit 会把脏影带进正式区；
- 写口 open_run 必须在 lot 互斥锁内完成检查与插入（白盒锁键契约，与测丙黑盒呼应）。
"""
from __future__ import annotations

import pytest

from backend import audit_svc, locks_svc, twist_svc, yarn_svc
from backend.db import bootstrap
from backend.rules import RuleError


@pytest.fixture()
def conn(isolated_ropeyard_db):
    # 库文件由 conftest 按模块隔离，这里每个用例取全新 bootstrap 连接
    c = bootstrap(isolated_ropeyard_db)
    yield c
    c.close()


def _new_lot_with_spool(c, code: str) -> tuple[int, int]:
    lot = yarn_svc.create_lot(c, f"LOT-F01A-{code}", "PP", 960.0, "测甲批", "tester")
    sp = yarn_svc.add_spool(c, int(lot["id"]), f"SP-F01A-{code}", 2200.0, "T-01", "tester")
    c.commit()
    return int(lot["id"]), int(sp["id"])


def _counts(c) -> dict:
    return {
        "runs": c.execute("SELECT COUNT(*) AS n FROM twist_runs").fetchone()["n"],
        "links": c.execute("SELECT COUNT(*) AS n FROM twist_spool_links").fetchone()["n"],
        "machines_busy": c.execute(
            "SELECT COUNT(*) AS n FROM machines WHERE status='运转'"
        ).fetchone()["n"],
        "audit": c.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"],
    }


def test_unlocked_lot_open_rejected_with_zero_formal_rows(conn):
    """夹具复现：未锁定批却开正式机次——拒绝且正式机次区零新增、无挂起脏事务。"""
    lot_id, spool_id = _new_lot_with_spool(conn, "U1")
    before = _counts(conn)
    with pytest.raises(RuleError) as ei:
        twist_svc.open_run(conn, "RUN-F01A-REJECT", 1, lot_id, 12.0, [spool_id], "tester")
    assert "未锁定" in str(ei.value)
    # 服务层拒绝后连接必须是干净的：无挂起事务，正式区零新增
    assert not conn.in_transaction, "拒绝后连接残留挂起事务，脏影可能被后续 commit 带走"
    assert _counts(conn) == before, "未锁定拒绝后正式机次区被抬升"
    dirty = conn.execute(
        "SELECT COUNT(*) AS n FROM twist_runs WHERE run_code='RUN-F01A-REJECT'"
    ).fetchone()["n"]
    assert dirty == 0, "未锁定正式机次号视作脏影，不得落正式区"


def test_failed_open_rolls_back_before_next_commit(conn, monkeypatch):
    """后段失败（审计写炸）时服务必须自行回滚；下次正常 commit 不得带出脏影。

    复刻 app.py 真实行为：服务抛错后路由不做 rollback，下一笔成功 API 直接 commit。
    若 open_run 不自己收口，INSERT 进 twist_runs 的脏行会被这次 commit 抬进正式区。
    """
    lot_id, spool_id = _new_lot_with_spool(conn, "U2")
    yarn_svc.lock_lot(conn, lot_id, "tester")
    conn.commit()
    before = _counts(conn)

    def _boom(*a, **kw):
        # 补丁在锁定之后才装，因此 open_run 内第一笔审计（写于 run/links 之后）即炸
        raise RuntimeError("审计通道故障，模拟同事务后段失败")

    monkeypatch.setattr(audit_svc, "write", _boom)
    monkeypatch.setattr(twist_svc.audit_svc, "write", _boom)
    with pytest.raises(RuntimeError):
        twist_svc.open_run(conn, "RUN-F01A-BOOM", 1, lot_id, 12.0, [spool_id], "tester")
    monkeypatch.undo()

    # 模拟下一笔正常业务请求成功后的提交（app.py 成功路径只 commit 不 rollback）
    conn.commit()
    assert not conn.in_transaction, "失败后事务未收口"
    after = _counts(conn)
    assert after == before, f"甲路径失败后半写混入正式区: before={before} after={after}"
    shadow = conn.execute(
        "SELECT COUNT(*) AS n FROM twist_runs WHERE run_code='RUN-F01A-BOOM'"
    ).fetchone()["n"]
    assert shadow == 0, "失败机次号作为脏影被后续 commit 抬进正式机次区"


def test_open_run_holds_lot_mutex_around_check_and_insert(conn, monkeypatch):
    """白盒契约：open_run 必须在 yarn-lot 互斥锁内完成锁定闸检查与正式插入。"""
    lot_id, spool_id = _new_lot_with_spool(conn, "U3")
    yarn_svc.lock_lot(conn, lot_id, "tester")
    conn.commit()
    wanted = locks_svc.lot_lock_key(lot_id)

    acquired: list[str] = []
    released: list[str] = []
    real_acquire = locks_svc.acquire
    real_release = locks_svc.release

    def _spy_acquire(c, key, holder, reason):
        acquired.append(key)
        return real_acquire(c, key, holder, reason)

    def _spy_release(c, key, holder):
        released.append(key)
        return real_release(c, key, holder)

    monkeypatch.setattr(locks_svc, "acquire", _spy_acquire)
    monkeypatch.setattr(locks_svc, "release", _spy_release)
    # twist_svc 以 from backend import locks_svc 方式引用，补丁打在模块属性上
    monkeypatch.setattr(twist_svc.locks_svc, "acquire", _spy_acquire)
    monkeypatch.setattr(twist_svc.locks_svc, "release", _spy_release)

    out = twist_svc.open_run(conn, "RUN-F01A-LOCKED", 1, lot_id, 12.0, [spool_id], "tester")
    conn.commit()
    assert wanted in acquired, f"open_run 未取得配组互斥锁 {wanted}，锁定闸与插入未同锁收口"
    assert wanted in released, "open_run 未释放配组互斥锁"
    assert int(out["closed"]) == 0 and out["run_code"] == "RUN-F01A-LOCKED"
