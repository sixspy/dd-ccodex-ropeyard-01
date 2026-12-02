"""ry_f01 测乙 · 捻绳机次页不得把未锁定配组映成“可开跑”假绿。

盯点：锁定戳与机次号分屏。前端不得只改页角标——
- 未锁批必须在机次页呈现为不可提交（开机次按钮禁用 + openRun 前置硬闸）；
- 未锁批上任何机次号都视作脏影，不得有引导开跑的文案/样式；
- 纱锭配组页的锁定戳是唯一锁定主键，工段长签（operator）不得顶替。
无浏览器环境，按源码口径断言（与 tests/test_smoke.py 的静态挂载断言同型）。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TWIST_VIEW = ROOT / "frontend" / "js" / "views" / "twist_board.js"
YARN_VIEW = ROOT / "frontend" / "js" / "views" / "yarn_desk.js"


def _view(path: Path) -> str:
    assert path.exists(), f"页面缺失: {path}"
    return path.read_text(encoding="utf-8")


def test_open_button_disabled_for_unlocked_lot():
    """未锁批选中时，开机次按钮必须禁用，禁止把未锁状态映成可开跑。"""
    src = _view(TWIST_VIEW)
    # 按钮需绑定 disabled：未选批或选中未锁批时不可点
    m = re.search(r"<button[^>]*@click=\"openRun\"[^>]*>", src)
    assert m, "开机次按钮缺失"
    btn = m.group(0)
    assert ":disabled" in btn, "开机次按钮未按配组锁定戳禁用 → 未锁批可开跑（假绿）"
    disabled_expr = re.search(r":disabled=\"([^\"]+)\"", btn).group(1)
    # 禁用条件可直接引用 locked，或落到同文件定义的 openAllowed 计算属性上
    if "locked" not in disabled_expr:
        assert "openAllowed" in disabled_expr, "禁用条件既未引用锁定戳也未走 openAllowed 闸"
        cm = re.search(r"openAllowed\(\)\s*\{([^}]*)\}", src, re.S)
        assert cm, "openAllowed 计算属性缺失"
        gate = cm.group(1)
        assert "locked" in gate, "openAllowed 未引用配组锁定戳 locked"
        assert "lot_id" in gate or "selectedLot" in gate, "openAllowed 未要求先选定配组"
    else:
        assert "lot_id" in disabled_expr, "禁用条件未要求先选定配组"


def test_open_run_method_has_locked_guard():
    """openRun 方法体内必须有未锁前置硬闸（双保险，绕过按钮也不得发请求）。"""
    src = _view(TWIST_VIEW)
    body = src[src.index("async openRun()") : src.index("async addReading()")]
    assert "locked" in body, "openRun 未校验配组锁定戳"
    # 硬闸必须在 RopeApi.openRun 网络写口之前 return
    guard = body.index("locked")
    write_call = body.index("RopeApi.openRun")
    assert guard < write_call, "锁定校验落在写口之后，未锁请求仍会打到后端"
    assert re.search(r"return", body[:write_call]), "未锁分支未中断，仍继续开跑"


def test_lot_options_expose_lock_stamp_not_operator_signature():
    """批号下拉必须展示锁定戳口径（已锁/未锁），锁定主键不得被工段长签顶替。"""
    src = _view(TWIST_VIEW)
    opt = re.search(r"<option v-for=\"l in lots\"[^>]*>(.*?)</option>", src, re.S)
    assert opt, "批号下拉缺失"
    label = opt.group(1)
    assert "locked" in label, "批号选项未呈现锁定戳"
    # operator 是机次执行人签名，不是锁定主键，禁止拿它当可开跑依据
    assert "operator" not in label, "下拉用工段长签顶替锁定戳"


def test_yarn_desk_lock_stamp_is_primary_key():
    """配组页：锁定戳独立成列（与机次号分屏），未锁批只给锁定动作不给开跑动作。"""
    src = _view(YARN_VIEW)
    assert re.search(r"<th>锁定</th>", src), "配组页缺独立锁定戳列"
    assert "l.locked?'已锁':'未锁'" in src, "锁定戳展示口径错误"
    # 配组页不得出现任何机次开跑入口，锁定戳与机次号严格分屏
    assert "openRun" not in src and "机次号" not in src, "配组页混入机次写口，分屏被破坏"
