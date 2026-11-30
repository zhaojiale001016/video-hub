"""vendor/sau/utils/cover_guard: 封面设置重试/标记/严格模式(假 page, 不起浏览器)。"""
import asyncio
import importlib.util
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parent.parent / "vendor/sau/utils/cover_guard.py"
_spec = importlib.util.spec_from_file_location("cover_guard", _SRC)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


class _Keyboard:
    def __init__(self):
        self.keys = []

    async def press(self, key):
        self.keys.append(key)


class _Page:
    def __init__(self):
        self.keyboard = _Keyboard()
        self.shots = []
        self.timeouts = []

    async def wait_for_timeout(self, ms):
        self.timeouts.append(ms)

    async def screenshot(self, path):
        self.shots.append(path)
        Path(path).write_bytes(b"png")


class _Log:
    def __init__(self):
        self.warnings = []
        self.infos = []

    def warning(self, msg):
        self.warnings.append(msg)

    def info(self, msg):
        self.infos.append(msg)


def _attempts(*outcomes):
    """按序吐结果: True/False 返回, 异常实例则抛。"""
    seq = list(outcomes)
    calls = []

    async def attempt():
        calls.append(1)
        o = seq.pop(0)
        if isinstance(o, Exception):
            raise o
        return o
    return attempt, calls


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("SAU_DEBUG_DIR", str(tmp_path))
    monkeypatch.delenv("SAU_COVER_STRICT", raising=False)
    monkeypatch.delenv("SAU_COVER_RETRIES", raising=False)
    monkeypatch.delenv("SAU_COVER_SETTLE_S", raising=False)


def test_first_try_ok(capsys, tmp_path):
    page, log = _Page(), _Log()
    attempt, calls = _attempts(True)
    assert asyncio.run(guard.ensure_cover(page, attempt, log, "kuaishou")) is True
    out = capsys.readouterr().out
    assert out.startswith("[SAU_COVER] ok platform=kuaishou attempt=1")
    assert len(calls) == 1 and not page.keyboard.keys and not log.warnings
    assert len(list(tmp_path.glob("kuaishou_cover_ok_*.png"))) == 1   # 留证截图
    assert page.timeouts == [3000]                # 封面确认后落账等待(默认3s)再返回


def test_settle_env_override(monkeypatch):
    monkeypatch.setenv("SAU_COVER_SETTLE_S", "0")
    page, log = _Page(), _Log()
    assert asyncio.run(guard.ensure_cover(page, _attempts(True)[0], log, "douyin")) is True
    assert not page.timeouts                      # 0=不落账等待
    monkeypatch.setenv("SAU_COVER_SETTLE_S", "5")
    assert asyncio.run(guard.ensure_cover(page, _attempts(True)[0], log, "douyin")) is True
    assert page.timeouts == [5000]


def test_retries_then_ok(capsys):
    page, log = _Page(), _Log()
    attempt, calls = _attempts(RuntimeError("弹窗打不开\n  call log..."), False, True)
    assert asyncio.run(guard.ensure_cover(page, attempt, log, "douyin")) is True
    assert "[SAU_COVER] ok platform=douyin attempt=3" in capsys.readouterr().out
    assert len(calls) == 3 and page.keyboard.keys == ["Escape", "Escape"]
    assert len(log.warnings) == 2 and "弹窗打不开" in log.warnings[0]
    assert "call log" not in log.warnings[0]          # 只取首行, 不灌 playwright 调用栈


def test_exhausted_lenient_returns_false(capsys, tmp_path):
    page, log = _Page(), _Log()
    attempt, calls = _attempts(False, False, False)
    assert asyncio.run(guard.ensure_cover(page, attempt, log, "xiaohongshu")) is False
    out = capsys.readouterr().out
    assert "[SAU_COVER] failed platform=xiaohongshu reason=未确认生效" in out
    assert len(calls) == 3
    assert len(list(tmp_path.glob("xiaohongshu_cover_failed_*.png"))) == 1


def test_exhausted_strict_raises_before_publish(capsys, monkeypatch):
    monkeypatch.setenv("SAU_COVER_STRICT", "1")
    monkeypatch.setenv("SAU_COVER_RETRIES", "2")
    page, log = _Page(), _Log()
    attempt, calls = _attempts(RuntimeError("裁剪画布未出现"), RuntimeError("裁剪画布未出现"))
    with pytest.raises(guard.CoverNotSetError, match="裁剪画布未出现"):
        asyncio.run(guard.ensure_cover(page, attempt, log, "kuaishou"))
    assert len(calls) == 2
    assert "[SAU_COVER] failed platform=kuaishou reason=裁剪画布未出现" in capsys.readouterr().out


def test_marker_roundtrip_with_multipub(capsys):
    """守卫打的标记必须能被 multipub.cover_result 原样解析(两端协议不漂移)。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from pipeline import multipub
    page, log = _Page(), _Log()
    asyncio.run(guard.ensure_cover(page, _attempts(True)[0], log, "kuaishou"))
    assert multipub.cover_result(capsys.readouterr().out) == (True, "")
    asyncio.run(guard.ensure_cover(page, _attempts(*[RuntimeError("点不到 入口")] * 3)[0], log, "douyin"))
    assert multipub.cover_result(capsys.readouterr().out) == (False, "点不到 入口")
