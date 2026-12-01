"""前端冒烟: node vm + 假 DOM 跑 app.js(转义/搜索/批量/封面面板), 无 node 则跳过。"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_frontend_smoke():
    if not shutil.which("node"):
        pytest.skip("node not installed")
    r = subprocess.run(["node", str(ROOT / "tests" / "frontend_smoke.mjs")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]


def _sgroups_keys():
    import re
    js = (ROOT / "web" / "static" / "app.js").read_text(encoding="utf-8")
    block = js[js.index("const SGROUPS = ["):js.index("const NOTIFY_KEYS")]
    return re.findall(r'^\s*\["([a-z_]+(?:\.[a-z_]+)?)", "[^"]*", "[^"]*"', block, re.M)


def test_settings_ui_matches_schema():
    """约定「配置项进 UI 三处同步」的自动核对: 设置页每个键后端都收,
    后端白名单里每个键设置页都有(否则存了没人读 / 能配但 UI 配不了)。"""
    import sys
    sys.path.insert(0, str(ROOT))
    from web.app import SETTINGS_SCHEMA
    ui = set(_sgroups_keys())
    assert len(ui) > 60
    schema = {f"{sec}.{k}" for sec, ks in SETTINGS_SCHEMA.items() for k in ks if k != "*"}
    schema |= {sec for sec, ks in SETTINGS_SCHEMA.items() if "*" in ks}
    assert ui - schema == set(), f"设置页有后端不收的键: {sorted(ui - schema)}"
    assert schema - ui == set(), f"后端可配但设置页缺: {sorted(schema - ui)}"


def test_shell_has_no_framework_runtime():
    """外壳不再依赖 tailwind 运行时编译器/daisyUI; 内联处理器引用的函数都在 app.js 里。"""
    import re
    html = (ROOT / "web" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert "tailwind" not in html and "daisyui" not in html
    called = set(re.findall(r'on(?:click|keydown|input|change)="(?:if\([^)]*\))?([A-Za-z_]\w*)\(', html + js))
    called -= {"event", "this", "window", "document", "if"}
    missing = [f for f in called if not re.search(rf"\bfunction {f}\b|\bconst {f} =", js)]
    assert not missing, f"内联事件调用了未定义函数: {missing}"
