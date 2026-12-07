"""errfmt.summarize: 子进程原始输出 → UI 可读单行原因。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import errfmt


def test_login_expired_classified():
    out = "INFO: upload start\nERROR: please login again, SESSDATA invalid\n"
    assert errfmt.summarize(out).startswith("登录失效")


def test_risk_control_classified():
    assert "风控" in errfmt.summarize("检测到人机验证, captcha required")


def test_timeout_classified():
    assert "超时" in errfmt.summarize("TimeoutError: timed out after 30s")


def test_generic_uses_last_meaningful_line():
    out = ("Traceback (most recent call last):\n"
           "  File \"x.py\", line 1, in <m>\n"
           "ValueError: boom something broke")
    s = errfmt.summarize(out)
    assert "boom something broke" in s
    assert "Traceback" not in s


def test_empty_and_ansi():
    assert errfmt.summarize("") == "未知错误(无输出)"
    assert "\x1b" not in errfmt.summarize("\x1b[31mERR plain\x1b[0m")


def test_length_cap():
    s = errfmt.summarize("x" * 999, limit=100)
    assert len(s) <= 100


def test_is_upcoming_premiere():
    """首映未开播是独立类别: 不是网络问题(不进 transient 连击), 也不是永久失败。"""
    assert errfmt.is_upcoming_premiere("ERROR: [youtube] x: Premieres in 3 hours") is True
    assert errfmt.is_upcoming_premiere("premieres in 20 minutes") is True
    assert errfmt.is_upcoming_premiere("\x1b[31mPremieres in 3 hours\x1b[0m") is True   # ANSI 序列要先剥
    assert errfmt.is_upcoming_premiere("ERROR: [youtube] x: Private video") is False
    assert errfmt.is_upcoming_premiere("Read timed out.") is False
    assert errfmt.is_upcoming_premiere("") is False
    assert errfmt.is_upcoming_premiere(None) is False


def test_premiere_is_neither_transient_nor_permanent_dead():
    """首映不进 transient(否则 3 次就判死, 等不到数小时后的播出)。"""
    assert errfmt.is_transient("ERROR: [youtube] x: Premieres in 3 hours") is False
