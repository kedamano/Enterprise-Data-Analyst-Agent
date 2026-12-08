"""QUAR/01：Settings 开关泄漏的根治验证。

背景：测试常 ``get_settings().xxx = True`` 改行为开关；靠 ``cache_clear()`` 换新实例
只在"下一个测试不读旧实例"时有效——任何**持旧引用**的代码（如被 monkeypatch 捕获的
``s = get_settings()``）仍读到脏值，跨文件污染。conftest autouse fixture 现在在 setup
快照全部字段、teardown 逐个还原到当前实例，治本。

本测试：改开关 → 模拟"持旧引用"→ 下一个测试必须看到干净值。
"""
from __future__ import annotations

from app.config import get_settings


def test_leak_a_sets_flag():
    """模拟一个会改开关但可能漏恢复的测试（改 blind_review_enabled）。"""
    get_settings().blind_review_enabled = True
    assert get_settings().blind_review_enabled is True


def test_leak_b_next_test_sees_clean():
    """上一个测试把 blind_review_enabled 改成 True，本测试必须看到默认 False。"""
    assert get_settings().blind_review_enabled is False, (
        "上一个测试的开关改动泄漏到了本测试——autouse 快照恢复未生效")


def test_leak_c_another_flag_isolated():
    """再改另一个开关（acceptance_gate_enabled），同样不该泄漏给下一个测试。"""
    get_settings().acceptance_gate_enabled = True
    assert get_settings().acceptance_gate_enabled is True


def test_leak_d_sees_clean_after_c():
    """acceptance_gate_enabled 在 teardown 后必须回到默认 False。"""
    assert get_settings().acceptance_gate_enabled is False, (
        "test_leak_c 的开关改动泄漏到了本测试")
