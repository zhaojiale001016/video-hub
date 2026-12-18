"""sau 系平台合集创建编排 —— 浏览器实现体在仓库根 sau_collections_cli.py。

为什么子进程化: patchright 只装在 vendor/sau/.venv, 且浏览器自动化必须和 sau
同环境同指纹; 编排侧(本模块, 项目 venv 运行)只负责: 需要哪些合集名 → 平台已有哪些
→ 缺的逐个起子进程创建。写接口有签名/风控, 页面流程稳定, 创建是低频操作。
"""
import json
import logging
from pathlib import Path

from . import config as C

log = logging.getLogger("saucollections")

# 平台合集标题长度上限(实测): 投稿按名勾选前必须按此截断, 否则永远匹配不上
NAME_LEN = {"douyin": 20, "kuaishou": 12, "tencent": 20, "weibo": 12, "youtube": 150}

# 有创建自动化的平台(微博/YouTube 投稿时 sau 自建, 不在这里)
CREATE_OK = {"douyin", "kuaishou"}


def trunc_name(platform: str, name: str) -> str:
    lim = NAME_LEN.get(platform, 30)
    return (name or "")[:lim].strip()


def _cookie_state(cfg: dict, platform: str) -> str | None:
    """sau cookies/<platform>_<account>.json 路径。"""
    acct = ((cfg.get("extra_platforms") or {}).get(platform) or {}).get("account", "main")
    sau = Path(C.abs_path(cfg, "vendor/sau"))
    for pat in (f"cookies/{platform}_{acct}.json", f"cookies/{platform}/{acct}.json"):
        hits = list(sau.glob(pat))
        if hits:
            return str(hits[0])
    hits = list(sau.glob(f"cookies/{platform}_{acct}*.json"))
    return str(hits[0]) if hits else None

def _sau_python(cfg: dict) -> str:
    sub = "Scripts/python.exe" if __import__("sys").platform == "win32" else "bin/python"
    return str(Path(C.abs_path(cfg, "vendor/sau")) / ".venv" / sub)


def _run_cli(cfg: dict, args: list[str], timeout: int = 180) -> dict:
    """用 sau venv python 跑本模块 CLI(patchright 只在 sau venv 里)。"""
    import subprocess
    import sys as _sys
    cmd = [_sau_python(cfg), str(Path(__file__).resolve().parent.parent / "sau_collections_cli.py")] + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=str(Path(__file__).resolve().parent.parent))
        line = (r.stdout or "").strip().splitlines()
        if line:
            try:
                return json.loads(line[-1])
            except json.JSONDecodeError:
                pass
        return {"ok": False, "error": (r.stderr or r.stdout or "no output")[-200:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"超时({timeout}s)"}
    except Exception as e:
        return {"ok": False, "error": str(e)[:150]}


def list_platform(platform: str, cfg: dict) -> list[str]:
    """已有合集名(仅抖音支持列表; 其余返回空=每次都尝试创建, 重名错误归 existing 幂等)。"""
    state = _cookie_state(cfg, platform)
    if not state:
        return []
    r = _run_cli(cfg, [platform, "list", "--state", state])
    return r.get("names") or []


def create_one(platform: str, name: str, cfg: dict, headed: bool = False,
               keywords: list | None = None) -> tuple[bool, str]:
    state = _cookie_state(cfg, platform)
    if not state:
        return False, "无登录cookie"
    cmd = [platform, "create", "--name", trunc_name(platform, name), "--state", state]
    if headed:
        cmd += ["--headed"]
    if keywords:
        cmd += ["--keywords", ",".join(keywords)]
    r = _run_cli(cfg, cmd)
    return bool(r.get("ok")), str(r.get("msg") or r.get("error") or "")


def _state_path(cfg: dict) -> Path:
    return Path(C.abs_path(cfg, "data")) / "collections_state.json"


def _state_load(cfg: dict) -> dict:
    try:
        return json.loads(_state_path(cfg).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _state_mark(cfg: dict, platform: str, names: list) -> None:
    """把"已确认存在"的合集名写进本地缓存(创建成功/重名错误都算)。

    快手没有列表接口, 不缓存的话每次 sync 都要把全部名字逐个撞一遍重名错误,
    每个都要开一遍浏览器(~40s)。缓存失效场景: 用户在平台上手动删了合集——
    投稿按名勾选静默跳过, 危害可控; 删掉 data/collections_state.json 即可重建。"""
    st = _state_load(cfg)
    cur = set(st.get(platform) or [])
    cur.update(n for n in names if n)
    st[platform] = sorted(cur)
    try:
        _state_path(cfg).write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        log.warning("合集状态缓存写入失败: %s", e)


def sync_platform(platform: str, names: list[str], cfg: dict,
                  headed: bool = False, kw_map: dict | None = None) -> dict:
    """为一个 sau 平台创建缺失合集。返回 {created, existing, failed}。"""
    if platform not in CREATE_OK:
        return {"skipped": True, "reason": "该平台无创建自动化"}
    if not _cookie_state(cfg, platform):
        return {"skipped": True, "reason": "无登录cookie"}
    existing = list_platform(platform, cfg)
    cached = set((_state_load(cfg).get(platform)) or [])
    out = {"created": [], "existing": [], "failed": []}
    for name in names:
        tn = trunc_name(platform, name)
        if not tn:
            continue
        if tn in existing or tn in cached or tn in out["created"]:
            out["existing"].append(tn)
            continue
        ok, msg = create_one(platform, tn, cfg, headed=headed,
                             keywords=(kw_map or {}).get(tn) or (kw_map or {}).get(name))
        if ok:
            out["created"].append(tn)
            _state_mark(cfg, platform, [tn])
        elif "已存在" in msg or "重复" in msg:
            out["existing"].append(tn)
            _state_mark(cfg, platform, [tn])
        else:
            out["failed"].append({"name": tn, "error": msg})
        import time as _t
        _t.sleep(2)          # 低频创建也压节奏, 防风控盯上批量操作
    return out


