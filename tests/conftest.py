"""pytest 全局夹具：每个测试模块独占一个临时数据库。

各 f01 夹具与 test_smoke 都会在导入/夹具期设置 ROPEYARD_DB，
若共用进程内全局环境变量会互相串库（app 单例、种子数据污染）。
这里按模块维度分配独立临时库，并在模块间还原环境与 app 连接单例。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def isolated_ropeyard_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    prev = os.environ.get("ROPEYARD_DB")
    os.environ["ROPEYARD_DB"] = tmp.name
    # 复位 app 的进程内连接单例，使下一次 conn() 用新库重新 bootstrap
    try:
        import app as app_module

        app_module._conn = None
    except Exception:  # noqa: BLE001
        app_module = None
    yield Path(tmp.name)
    if app_module is not None:
        app_module._conn = None
    if prev is None:
        os.environ.pop("ROPEYARD_DB", None)
    else:
        os.environ["ROPEYARD_DB"] = prev
    try:
        os.unlink(tmp.name)
    except OSError:
        pass


# 自动作用于全部测试模块，保证库隔离先行
@pytest.fixture(scope="module", autouse=True)
def _auto_isolate(isolated_ropeyard_db):
    return isolated_ropeyard_db
