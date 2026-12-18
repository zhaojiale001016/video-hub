"""FastAPI 管理台：队列预览 / 元数据编辑 / 一键发布 / 后台任务。"""
import copy
import json
import logging
import re
import sqlite3
import threading
import time
import uuid

import yaml
from pathlib import Path

import httpx

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import config as C
from pipeline import downloader, uploader, metagen, multipub, progress, ingest, clips, jobctl
from pipeline.db import DB

jobctl.install()        # 任务线程里起的子进程自动登记, 终止任务时能连带杀掉

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("web")

cfg = C.load_config()
CFG_LOCK = threading.RLock()       # settings 原子换引用 vs 源列表原地增删, 临界区必须互斥
db = DB(C.abs_path(cfg, C.get_setting(cfg, "db_file", "data/pipeline.db")))

app = FastAPI(title="Video Hub · 视频搬运中台")

DATA_DIR = Path(C.abs_path(cfg, "data"))
DATA_DIR.mkdir(exist_ok=True)
# 上传导入的临时落盘目录: 进程死在上传中途会留半截文件, 启动时清掉
__import__("shutil").rmtree(DATA_DIR / "uploads", ignore_errors=True)
# /media 只暴露 download_dir——data/ 顶层有 cookies.json/pipeline.db 等敏感文件不能暴露。
# download_dir 可在设置页热改, 因此每次请求都按当前配置解析, 不把启动时目录钉死。
def _download_dir() -> Path:
    return Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads"))


_download_dir().mkdir(parents=True, exist_ok=True)


# ---------------- 请求来源守卫 ----------------
# API 无鉴权靠"只听本机"兜底, 但浏览器里任何网页都能向 127.0.0.1 发请求:
#  · 跨站 POST(CSRF): 恶意页面可触发 publish-all / skip(删本地文件) —— 校验 Origin 同源;
#  · DNS 重绑定: 恶意域名解析到 127.0.0.1 后可读写全部 API —— 校验 Host 是本机名。
# 非浏览器调用方(CLI/MCP/dsh 插件/curl)不带 Origin, 不受影响。
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _hostname(netloc: str) -> str:
    from urllib.parse import urlsplit
    try:
        return (urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


@app.middleware("http")
async def _origin_guard(request: Request, call_next):
    import os
    host = request.headers.get("host") or ""
    if os.environ.get("VIDEOHUB_ALLOW_REMOTE") != "1" \
            and _hostname(host) not in _LOCAL_HOSTS:
        return JSONResponse({"detail": f"拒绝非本机 Host: {host}"}, status_code=403)
    if request.method not in _SAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None:
            netloc = origin.split("://", 1)[-1].lower()
            # 同源, 或来源本身就是本机回环(经本机反向代理/IDE 预览访问时 Host 被
            # 改写成上游地址, 与浏览器 Origin 的端口对不上——但仍是本机页面)
            trusted = netloc == host.lower() or _hostname(netloc) in _LOCAL_HOSTS - {"testserver"}
            # 浏览器采集插件只放行单链接采集合约口; 其余控制台写接口仍不接受扩展跨域
            if not trusted and request.url.path == "/api/import-url" and                     (origin.startswith("chrome-extension://") or origin.startswith("moz-extension://")):
                trusted = True
        else:
            trusted = request.headers.get("sec-fetch-site") != "cross-site"
        if not trusted:
            return JSONResponse({"detail": "拒绝跨站请求"}, status_code=403)
    resp = await call_next(request)
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"   # 每次带 ETag 校验, 没变回 304
    return resp


@app.get("/media/{path:path}")
def media_file(path: str):
    """下载目录内文件流。不能用启动时 StaticFiles 固定根目录——
    download_dir 是可在设置页热改的用户配置; 路径必须解析后仍留在当前根内。"""
    root = _download_dir().resolve()
    fp = (root / path).resolve()
    try:
        fp.relative_to(root)
    except ValueError:
        raise HTTPException(404, "文件不存在")
    if not fp.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(str(fp))


app.mount("/static", StaticFiles(directory=str(ROOT / "web" / "static")), name="static")

# ---------------- 后台任务 ----------------
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()


def _running_job(name: str) -> str | None:
    """同族任务防并发: 'download'/'download:1061' 同族, 'publish-all'/'publish:1' 同族,
    防止批量任务和单条任务同时加工同一文件。"""
    fam = name.split(":")[0].split("-")[0]     # 归一: publish-all→publish
    with JOBS_LOCK:
        for jid, j in JOBS.items():
            if (j["status"] == "running"
                    and j["name"].split(":")[0].split("-")[0] == fam):
                return jid
    return None


def _prune_jobs():
    """JOBS 表常驻内存, 防无界增长: 非 running 任务只留最近200条。"""
    with JOBS_LOCK:
        stale = sorted((k for k, v in JOBS.items() if v["status"] != "running"),
                       key=lambda k: JOBS[k]["ts"])
        for k in stale[:-200]:
            JOBS.pop(k, None)


class JobBusy(Exception):
    """同族任务在跑但不同名——请求未被覆盖，不能静默折叠。"""
    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


JOB_CTL: dict[str, jobctl.Ctl] = {}       # 在跑任务的控制柄(终止/跳过), 结束即摘
_LOG_CAP = 3000                            # 单任务日志行数上限, 超了丢最旧的


def run_job(name: str, fn, *args, **kwargs) -> str:
    """同名任务在跑时复用其 job_id(双击幂等); 同族不同名抛 JobBusy。
    check+insert 同锁原子, 快速双击不会产生双任务。"""
    fam = name.split(":")[0].split("-")[0]
    jid = uuid.uuid4().hex[:8]
    ctl = jobctl.Ctl(jid, name)
    with JOBS_LOCK:
        for k, j in JOBS.items():
            if j["status"] != "running":
                continue
            if j["name"] == name:
                return k
            if j["name"].split(":")[0].split("-")[0] == fam:
                raise JobBusy(j["name"])
        JOBS[jid] = job = {"id": jid, "name": name, "status": "running", "log": [], "log_t": [],
                           "ts": time.time()}
        JOB_CTL[jid] = ctl
        _save_running()
    _prune_jobs()

    def finish(status: str, result, brief: str, **extra):
        with JOBS_LOCK:
            job.update(status=status, result=result, ended=time.time(), items=list(ctl.items), **extra)
            job.pop("stopping", None)
            JOB_CTL.pop(jid, None)
            _save_running()
            snap = dict(job, log=list(job["log"]), log_t=list(job["log_t"]))
        _job_archive(snap)
        _jobs_log(name, status, brief, jid=jid, dur=int(snap["ended"] - snap["ts"]))

    def worker():
        jobctl.bind(ctl)
        try:
            result = fn(*args, **kwargs)
            finish("done", json.loads(json.dumps(result, ensure_ascii=False, default=str)),
                   _job_brief(result, name))
            _notify(f"{name} 完成", _job_brief(result, name))
        except (jobctl.JobCancelled, jobctl.ItemSkipped):
            # 终止不是失败: 条目状态原样留队, 只清掉本任务留下的进度登记
            for iid in ctl.items:
                progress.clear(iid)
            how = "已强制终止" if ctl.force else "已终止"
            finish("cancelled", how, how)
        except Exception as e:
            log.exception("job %s failed", name)
            import traceback
            finish("error", str(e)[:500], str(e)[:120], trace=traceback.format_exc()[-4000:])
            _notify(f"{name} 失败", str(e)[:80])
        finally:
            jobctl.bind(None)

    threading.Thread(target=worker, daemon=True).start()
    return jid


def _job_archive(job: dict):
    """结束的任务把完整日志/结果落盘(data/job_details/<id>.json), 重启后详情仍可查; 留最近 300 份。"""
    try:
        d = DATA_DIR / "job_details"
        d.mkdir(exist_ok=True)
        (d / f"{job['id']}.json").write_text(json.dumps(job, ensure_ascii=False, default=str),
                                             encoding="utf-8")
        files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in files[:-300]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def _job_view(job: dict, detail: bool = False) -> dict:
    """任务 → API 形状: 补「能做什么」(终止/跳过当前条目)与当前条目; detail 时把涉及条目展开成卡片信息。"""
    ctl = JOB_CTL.get(job.get("id") or "")
    out = dict(job)
    running = job["status"] == "running" and ctl is not None
    out["can_cancel"] = running
    out["can_skip"] = bool(running and ctl.item and (ctl.item.get("total") or 0) > 1 and not ctl.cancel)
    if running:
        out["item"] = ctl.item
        out["stopping"] = "force" if ctl.force else "cancel" if ctl.cancel else "skip" if ctl.skip else ""
        out["shielded"] = ctl.shield > 0
        ids = list(ctl.items)
    else:
        ids = list(job.get("items") or [])
    if not detail:
        out["log"] = job["log"][-40:]
        out["log_t"] = (job.get("log_t") or [])[-40:]
        out["log_total"] = len(job["log"])
        out["items"] = ids[-50:]
        out.pop("trace", None)
        return out
    out["log"], out["log_t"] = list(job["log"]), list(job.get("log_t") or [])
    m = re.search(r":(\d+)$", job["name"])
    if m and int(m.group(1)) not in ids:
        ids.append(int(m.group(1)))
    prog = progress.snapshot()
    items = []
    for i in ids[-200:]:
        it = db.get(i)
        if not it:
            continue
        it = _decorate(it)
        items.append({"id": i, "title": it.get("title") or it.get("orig_title") or "", "status": it["status"],
                      "line": it.get("line") or "", "cover_url": it.get("cover_path_url") or "",
                      "fail_reason": it.get("fail_reason") or "", "series_id": it.get("series_id") or 0,
                      "progress": prog.get(i)})
    out["items"] = items
    return out


def _save_running():
    """在跑任务清单落盘(调用方持 JOBS_LOCK)。任务本身在内存线程里, 进程一死就没了——
    留这份清单是为了重启后能说清"上次死的时候什么在跑", 而不是悄无声息。"""
    try:
        (DATA_DIR / "jobs_running.json").write_text(json.dumps(
            [{"name": j["name"], "ts": int(j["ts"])} for j in JOBS.values()
             if j["status"] == "running"], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _report_interrupted() -> list[str]:
    """启动时: 上次进程退出时仍在跑的任务记进任务历史(interrupted)并通知。"""
    p = DATA_DIR / "jobs_running.json"
    try:
        left = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names = [str(j.get("name")) for j in left if isinstance(j, dict)]
    for n in names:
        _jobs_log(n, "interrupted", "服务重启时该任务仍在跑, 已中断(条目状态由启动调和接管)")
    if names:
        log.warning("上次退出时被中断的任务: %s", names)
        _notify("任务被中断", f"上次退出时 {len(names)} 个任务未跑完: {', '.join(names)[:60]}")
    try:
        p.write_text("[]", encoding="utf-8")
    except OSError:
        pass
    return names


def _run_or_409(name: str, fn, *args, **kwargs) -> str:
    """HTTP 层入口: 同族冲突转成 409 而非静默返回别人的 job_id。"""
    try:
        return run_job(name, fn, *args, **kwargs)
    except JobBusy as e:
        raise HTTPException(409, f"任务 {e.name} 进行中，等它结束再试")


def _notify(title: str, msg: str):
    """桌面通知(macOS osascript / Linux notify-send) + settings.notify 多渠道推送。"""
    try:
        import subprocess as sp
        import sys as _s
        if _s.platform == "darwin":
            safe = msg.replace("\\", "\\\\").replace('"', '\\"')
            sp.run(["osascript", "-e",
                    f'display notification "{safe}" with title "{title}"'],
                   capture_output=True, timeout=5)
        elif _s.platform.startswith("linux"):
            sp.run(["notify-send", title, msg],
                   capture_output=True, timeout=5)
    except Exception:
        pass
    try:
        from pipeline import notify
        notify.push(cfg, title, msg)
    except Exception:
        pass


def _jobs_log(name: str, status: str, brief: str, jid: str = "", dur: int | None = None):
    """任务结果落盘，重启后 cli.py jobs 仍能看到历史。"""
    try:
        p = DATA_DIR / "jobs.log"
        if p.exists() and p.stat().st_size > 1 << 20:   # 超1MB截断留最近500行
            p.write_text("\n".join(p.read_text(
                encoding="utf-8").splitlines()[-500:]) + "\n", encoding="utf-8")
        with open(p, "a", encoding="utf-8") as f:
            row = {"t": int(time.time()), "job": name, "status": status, "brief": brief}
            if jid:
                row["id"] = jid
            if dur is not None:
                row["dur"] = dur
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _job_brief(result, name: str = "") -> str:
    if isinstance(result, list):
        def num(v) -> int:
            try:
                return int(v or 0)
            except (TypeError, ValueError):
                return 0
        if name == "poll":
            rows = [r for r in result if isinstance(r, dict)]
            errs = sum(1 for r in rows if r.get("error"))
            throttled = sum(1 for r in rows if r.get("note"))
            bits = [f"{len(rows)}源",
                    f"发现{sum(num(r.get('found')) for r in rows)}",
                    f"新入队{sum(num(r.get('new')) for r in rows)}"]
            if throttled:
                bits.append(f"休渔{throttled}")
            if errs:
                bits.append(f"失败{errs}")
            return " · ".join(bits)
        rows = [r for r in result if isinstance(r, dict)]
        # 批级中止/闸门说明固定写作 id=None。它们不是稿件结果, 不能算进
        # 「共N条」更不能让摘要变成莫名其妙的「共1条, 成功0」。
        system = [str(r.get("error") or "")[:120] for r in rows
                  if "id" in r and r.get("id") is None and r.get("error")]
        item_rows = [r for r in rows
                     if not ("id" in r and r.get("id") is None and r.get("error"))]
        ok = sum(1 for r in item_rows if r.get("ok") or r.get("bvid"))
        base = f"共{len(item_rows)}条, 成功{ok}"
        if system:
            return ((base + " · ") if item_rows else "") + system[-1]
        return base
    if isinstance(result, dict):
        return " · ".join(f"{k} {v}" for k, v in result.items() if isinstance(v, (int, float, str)))[:80]
    return str(result)[:80]


# ---------------- API ----------------

@app.get("/")
def index():
    # no-cache: 前端频繁改，浏览器每次校验重取，避免旧JS继续跑。
    # 光 index 不缓存不够: app.js/style.css 没缓存头时浏览器会按启发式缓存继续用旧文件
    # (页面是新的、脚本是旧的)。这里给资源 URL 拼文件 mtime 版本号, 文件一改 URL 就变。
    static = ROOT / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    def ver(m):
        try:
            return f'"/static/{m.group(1)}?v={int((static / m.group(1)).stat().st_mtime)}"'
        except OSError:
            return m.group(0)
    html = re.sub(r'"/static/([\w./-]+\.(?:js|css))"', ver, html)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


_login_cache = {"ts": 0, "ok": None}


def _login_ok() -> bool | None:
    """探测 B站 cookie 是否有效(nav接口)，缓存5分钟。"""
    import time as _t
    from pipeline import missions
    if _login_cache["ok"] is not None and _t.time() - _login_cache["ts"] < 300:
        return _login_cache["ok"]
    if not missions._sessdata(cfg):
        _login_cache.update(ts=_t.time(), ok=False)
        return False
    try:
        r = httpx.get("https://api.bilibili.com/x/web-interface/nav",
                      headers=missions._headers(cfg), timeout=10)
        ok = bool((r.json().get("data") or {}).get("isLogin"))
    except Exception:
        ok = None
    _login_cache.update(ts=_t.time(), ok=ok)
    return ok


_disk_cache = {"ts": 0, "free": 0.0, "used": 0.0}


def _disk_stats() -> dict:
    """downloads 目录占用+剩余空间，缓存60秒。"""
    if time.time() - _disk_cache["ts"] < 60:
        return _disk_cache
    import shutil
    dl = Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads"))
    used = 0.0
    try:
        used = sum(f.stat().st_size for f in dl.rglob("*") if f.is_file()) / (1 << 30)
    except OSError:
        pass
    free = shutil.disk_usage(str(dl if dl.exists() else DATA_DIR)).free / (1 << 30)
    _disk_cache.update(ts=time.time(), free=round(free, 1), used=round(used, 1))
    return _disk_cache


@app.get("/api/stats")
def stats():
    c = db.counts()
    d = _disk_stats()
    downloaded = db.downloaded_today()
    dl_cap = int(C.get_setting(cfg, "daily_download_limit", 5) or 0)
    ready_state = downloader.ready_limit_state(cfg, db)
    return {"counts": c, "local_counts": {
                s: db.count_items(status=s, origin="local")
                for s in ("new", "downloaded", "ready", "published", "failed")},
            "published_today": db.published_today(),
            "disk_free_gb": d["free"], "downloads_gb": d["used"],
            "daily_limit": C.get_setting(cfg, "daily_upload_limit", 3),
            "downloaded_today": downloaded,
            "daily_download_limit": dl_cap,
            "download_remaining_today": (max(0, dl_cap - downloaded) if dl_cap else None),
            "ready_stock": ready_state["count"],
            "ready_stock_gb": ready_state["gb"],
            "download_ready_cap": ready_state["cap"],
            "download_ready_gb_limit": ready_state["gb_limit"],
            "download_gate": ready_state["detail"],
            "llm_enabled": metagen.llm.is_enabled(cfg),
            "login_ok": _login_ok(),
            "extra_login": {p: multipub.logged_in(cfg, p)
                            for p in multipub.enabled_platforms(cfg)},
            "next_poll_in": (max(0, int(_sched["next_poll"] - time.time()))
                             if _sched["next_poll"] else None),
            "line_icons": (cfg.get("settings") or {}).get("line_icons") or {},
            "proxy": _mask_secret("settings", "proxy", C.proxy(cfg) or "")}


@app.get("/api/platforms")
def get_platforms():
    """全部可投递平台(字典): B站 + sau 全平台 + extra_platforms 自定义 id。
    enabled 按配置; 附登录态/发稿量/创作中心链接供抽屉勾选与平台中枢共用。"""
    ep = cfg.get("extra_platforms") or {}
    counts = db.platform_pub_counts()

    def _row(pid, name, enabled, logged_in, extra=None):
        meta = multipub.PLATFORM_META.get(pid) or {}
        ok, fail = counts.get(pid, [0, 0])
        row = {"name": name, "icon": meta.get("icon", "🌐"),
               "enabled": enabled, "logged_in": logged_in,
               "ok_count": ok, "fail_count": fail,
               "private": multipub.supports_private(pid) and (
                   pid != "bilibili" or uploader._bili_private_args(cfg) is not None),
               "links": {k: meta[k] for k in ("home", "manage", "publish")
                         if meta.get(k)}}
        row.update(extra or {})
        return row

    out = {"bilibili": _row("bilibili", "B站", True, _login_ok(),
                            {"builtin": True})}
    def _plat_cfg(c):
        """平台卡可编辑字段回显: 错峰/有头/声明/账号(封面策略另按能力给)。"""
        c = c or {}
        return {"account": c.get("account") or "main",
                "offset_min": c.get("offset_min") or 0,
                "headed": bool(c.get("headed")),
                "declaration": c.get("declaration") or "",
                "declare_original": c.get("declare_original") or "auto"}

    for p in multipub.SAU_PLATFORMS:
        c = ep.get(p) or {}
        extra = _plat_cfg(c)
        if p not in multipub._NO_THUMB:      # 支持封面的平台才有封面策略
            extra["cover"] = str(c.get("cover") or "file")
        out[p] = _row(p, multipub.PLATFORMS.get(p, p),
                      bool(c.get("enabled")),
                      multipub.logged_in(cfg, p), extra)
    for p, c in ep.items():                      # 自定义 id 也回显
        if p not in out and p not in multipub._RESERVED:
            out[p] = _row(p, p, bool((c or {}).get("enabled")),
                          multipub.logged_in(cfg, p),
                          {**_plat_cfg(c), "custom": True,
                           "cover": str((c or {}).get("cover") or "file")})
    return out


@app.post("/api/platforms/{pid}/open")
def platform_open(pid: str, body: dict = Body(default={})):
    """带 sau 登录态拉起真实浏览器直达创作平台页(target=home/manage/publish)。"""
    if pid not in get_platforms():          # 未知 pid 拒在 glob 之前
        raise HTTPException(404, f"未知平台 {pid}")
    ok, msg = multipub.open_creator(cfg, pid, (body or {}).get("target", "home"))
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "url": msg}


@app.post("/api/platforms/{pid}/login")
def platform_login(pid: str):
    """拉起 sau 扫码登录浏览器(B站走 /api/bili/qrcode 的 QR 通道)。"""
    if pid == "bilibili":
        raise HTTPException(400, "B站用扫码登录(B站APP)")
    if pid not in get_platforms():
        raise HTTPException(404, f"未知平台 {pid}")
    cmd, cwd = multipub.login_cmd(pid, cfg)
    import subprocess
    subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return {"ok": True}


@app.get("/api/bili/qrcode")
def bili_qrcode():
    """B站扫码登录: 生成 TV 二维码(B站APP扫)。不依赖 biliup 二进制/终端,
    Windows/服务器等无终端环境也能登录。"""
    import base64
    import io

    import qrcode
    st = uploader.qr_login_start(cfg)
    buf = io.BytesIO()
    qrcode.make(st["url"]).save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    return {"auth_code": st["auth_code"],
            "img": f"data:image/png;base64,{b64}"}


@app.get("/api/bili/qrcode/poll")
def bili_qrcode_poll(auth_code: str = ""):
    r = uploader.qr_login_poll(cfg, auth_code)
    if r.get("status") == "done":
        _login_cache["ok"] = None            # 登录态缓存立即失效重查
    return r


_sched = {"next_poll": 0}


@app.get("/api/progress")
def api_progress():
    """实时处理进度: {item_id: {stage,pct,detail}}，供前端进度条轮询。"""
    from pipeline import progress
    return {"progress": progress.snapshot()}


def _decorate(r: dict) -> dict:
    """库行 → API 条目: 解 JSON 字段、补生效版权、补可预览 URL。"""
    default_cr = int(C.get_setting(cfg, "default_copyright", 1) or 1)
    try:
        r["tags"] = json.loads(r.get("tags") or "[]")
    except Exception:
        r["tags"] = []
    if not r.get("copyright"):
        r["copyright"] = default_cr   # 空值=跟随全局默认,前端显示生效值
    try:
        r["stats"] = json.loads(r.get("stats") or "{}")
    except Exception:
        r["stats"] = {}
    try:
        r["cover_text"] = json.loads(r.get("cover_text") or "{}") or None
    except Exception:
        r["cover_text"] = None
    # 转可预览 URL: 当前 download_dir 内走 /media; 目录外/悬空路径
    # 回退到条目作用域的文件端点, 任意位置都能预览
    for k, kind in (("file_path", "video"), ("cover_path", "cover"),
                    ("cover_portrait_path", "portrait")):
        p = r.get(k) or ""
        if p and not Path(p).is_file():
            p = r[k] = ""        # 悬空路径(旧数据/外部删除)按无文件回话, 防前端对空气操作
        url = ""
        if p:
            try:
                url = "/media/" + Path(p).relative_to(_download_dir()).as_posix()
            except ValueError:
                url = f"/api/items/{r['id']}/file?kind={kind}"
            if kind != "video":     # 封面原地改写同名文件, 带版本参数防浏览器缓存旧图
                url += ("&" if "?" in url else "?") + f"v={r.get('updated_at') or 0}"
        r[k + "_url"] = url
    return r


@app.get("/api/items")
def items(status: str | None = None, line: str | None = None,
          limit: int = 100, offset: int = 0, q: str | None = None,
          origin: str | None = None):
    """origin: local=本地导入(原创线) | feed=订阅源(搬运线) | 不传=全部。"""
    if origin not in (None, "", "local", "feed"):
        raise HTTPException(400, "origin 须为 local/feed")
    origin = origin or None
    rows = db.list_items(status=status, line=line, limit=limit, offset=offset, q=q,
                         origin=origin)
    total = db.count_items(status=status, line=line, q=q, origin=origin)
    rows = [_decorate(r) for r in rows]
    return {"items": rows, "total": total}


def _parse_json_field(v, default):
    try:
        return json.loads(v or "") or default
    except Exception:
        return default


def _asset_view(r: dict) -> dict:
    """素材库行: 媒体信息/QA/剪辑计数/全文片段都挂在一个 asset 下。"""
    x = dict(r)
    x["media"] = _parse_json_field(r.get("media_info"), {})
    x["qa"] = _parse_json_field(r.get("qa_report"), {})
    clips = db.clips_for_item(r["id"], limit=200)
    x["clip_count"] = len(clips)
    x["clips_ready"] = sum(1 for c in clips if c.get("file_path") and Path(c["file_path"]).exists())
    return x


@app.get("/api/library")
def library(q: str | None = None, line: str | None = None, platform: str | None = None,
            status: str | None = None, origin: str | None = None,
            limit: int = 60, offset: int = 0, require_file: bool = True):
    """内容资产库: 全文检索(标题/简介/标签/UP主/字幕)+资产维度筛选。"""
    limit = min(max(1, limit), 200)
    q = (q or "").strip()
    def meta_ok(r):
        if line and r.get("line") != line: return False
        if platform and r.get("platform") != platform: return False
        if status and r.get("status") not in status.split(","): return False
        if origin == "local" and r.get("platform") != "local": return False
        if origin == "feed" and r.get("platform") == "local": return False
        return True
    if q:
        ids = db.search_item_ids(q, limit=500)
        rows = [_decorate(it) for i in ids if (it := db.get(i))]
    elif require_file:
        # 素材库默认只展示真实可剪辑文件; 先取 file_path 候选, _decorate 会把悬空路径清掉
        rows = [_decorate(r) for r in db.items_with_file_paths(
            status=status, line=line, origin=origin or None, limit=5000)]
    else:
        rows = [_decorate(r) for r in db.list_items(
            status=status, line=line, limit=5000, origin=origin or None)]
    rows = [r for r in rows if meta_ok(r) and (not require_file or r.get("file_path"))]
    total = len(rows)
    rows = rows[offset:offset + limit]
    rows = [_asset_view(r) for r in rows]
    return {"items": rows, "total": total, "fts": bool(q), "require_file": require_file}


@app.post("/api/items/{item_id}/refresh-asset")
def refresh_asset(item_id: int):
    """重新探测媒体信息+QA+全文索引(导入外部改动/历史数据补建索引用)。"""
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "条目不存在")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中")
    from pipeline import assets
    return assets.refresh_item_asset(db, cfg, item_id)


@app.post("/api/assets/refresh")
def refresh_assets():
    """后台重建全部历史资产 QA/媒体信息/全文索引。"""
    from pipeline import assets
    jid = _run_or_409("assets:refresh", lambda: assets.refresh_all_assets(db, cfg))
    return {"job_id": jid}


@app.get("/api/items/{item_id}")
def get_item(item_id: int):
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "条目不存在")
    x = _asset_view(_decorate(it))
    x["platform_meta_parsed"] = _parse_json_field(it.get("platform_meta"), {})
    return x


@app.get("/api/items/{item_id}/file")
def item_file(item_id: int, kind: str = "video"):
    """条目文件流(file_path/cover_path)——download_dir 不在 data/ 下时也能预览。"""
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "条目不存在")
    p = it.get({"cover": "cover_path", "portrait": "cover_portrait_path"}
               .get(kind, "file_path")) or ""
    fp = Path(p)
    if not p or not fp.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(str(fp))


class ItemPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    tid: int | None = None
    mission_id: int | None = None
    pub_platforms: list[str] | None = None
    copyright: int | None = None
    dtime: int | None = None
    sub_policy: str | None = None        # ''跟随线 / always / auto / subs_only / never
    dub_policy: str | None = None        # ''跟随线 / on 强制配音 / off 不配音
    platform_meta: dict | None = None     # 分平台标题/简介/标签/封面/定时版本


@app.patch("/api/items/{item_id}")
def patch_item(item_id: int, p: ItemPatch):
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "not found")
    if it["status"] == "published":
        raise HTTPException(400, "已发布稿件不可编辑(会与线上稿件脱节)")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中，等任务结束再编辑")
    fields = {}
    if p.title is not None:
        fields["title"] = p.title[:80]
    if p.description is not None:
        fields["description"] = p.description
    if p.tags is not None:
        fields["tags"] = json.dumps([t[:20] for t in p.tags[:12]], ensure_ascii=False)
    if p.tid is not None:
        fields["tid"] = p.tid
    if p.mission_id is not None:
        fields["mission_id"] = p.mission_id
    if p.pub_platforms is not None:
        # 平台 id: bilibili + 已配置/已知的 sau 平台; 未知 id 按 slug 规则放行
        # (投递时按 enabled 过滤, 存着不碍事——保留用户意图)
        import re as _re
        fields["pub_platforms"] = json.dumps(
            [x for x in p.pub_platforms
             if isinstance(x, str) and _re.fullmatch(r"[a-z][a-z0-9_-]{0,19}", x)],
            ensure_ascii=False)
    if p.copyright is not None and p.copyright in (1, 2):
        fields["copyright"] = p.copyright
    if p.dtime is not None:
        fields["dtime"] = p.dtime
    if p.sub_policy is not None:
        if p.sub_policy not in ("", "always", "auto", "subs_only", "never"):
            raise HTTPException(400, "sub_policy 须为 ''/always/auto/subs_only/never")
        fields["sub_policy"] = p.sub_policy
    if p.dub_policy is not None:
        if p.dub_policy not in ("", "on", "off"):
            raise HTTPException(400, "dub_policy 须为 ''/on/off")
        fields["dub_policy"] = p.dub_policy
    if p.platform_meta is not None:
        from pipeline import pmeta
        cleaned = pmeta.clean(p.platform_meta)
        if len(json.dumps(cleaned, ensure_ascii=False)) > 12000:
            raise HTTPException(400, "platform_meta 过大(≤12KB)")
        fields["platform_meta"] = json.dumps(cleaned, ensure_ascii=False)
    db.update(item_id, **fields)
    return {"ok": True}


def _item_busy(item_id: int) -> bool:
    """该条目正被下载/加工/发布中(progress 登记或专属任务在飞)。"""
    if item_id in progress.snapshot():
        return True
    with JOBS_LOCK:
        return any(j["status"] == "running"
                   and j["name"].endswith(f":{item_id}")
                   for j in JOBS.values())


@app.post("/api/items/{item_id}/skip")
def skip(item_id: int):
    """跳过即删文件腾磁盘；unskip 会清 archive 允许重新下载。"""
    item = db.get(item_id)
    if not item:
        raise HTTPException(404)
    if item["status"] == "published":
        raise HTTPException(400, "已发布稿件不可跳过")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中，等任务结束再跳过")
    db.set_status(item_id, "skipped")
    uploader._delete_files(item, db)
    return {"ok": True}


def _remove_archive_entry(platform: str, source_id: str):
    """从 yt-dlp archive 删除一条记录，使 unskip 后能重新下载。"""
    af = Path(C.abs_path(cfg, C.get_setting(cfg, "archive_file", "data/downloaded.archive")))
    if not af.exists() or not source_id:
        return
    try:
        key = f"{platform} {source_id}".strip()
        kept = [l for l in af.read_text().splitlines() if l.strip() != key]
        af.write_text("\n".join(kept) + "\n")
    except OSError:
        pass


@app.post("/api/items/{item_id}/unskip")
def unskip(item_id: int):
    """撤销跳过: 清 archive 记录+回 new，下次下载任务会重新抓取。"""
    item = db.get(item_id)
    if not item:
        raise HTTPException(404)
    if item["status"] != "skipped":
        raise HTTPException(400, f"status={item['status']} 不是已跳过")
    _remove_archive_entry(item.get("platform") or "", item.get("source_id") or "")
    db.unskip(item_id)
    return {"ok": True}


@app.post("/api/items/{item_id}/retry")
def retry(item_id: int):
    item = db.get(item_id)
    if not item:
        raise HTTPException(404)
    if item["status"] != "failed":
        raise HTTPException(400, f"status={item['status']} 仅失败条目可重试")
    back = _retry_one(item)
    return {"ok": True, "status": back}


def _retry_one(item: dict) -> str:
    """失败条目回队: 文件在 → ready; 文件没了 → new 并清 archive 允许重下。"""
    back = ("ready" if item.get("file_path")
            and Path(item["file_path"]).exists() else "new")
    if back == "new":
        _remove_archive_entry(item.get("platform") or "", item.get("source_id") or "")
    db.update(item["id"], status=back, fail_reason="", retries=0)
    return back


@app.post("/api/items/bulk")
def bulk(body: dict = Body(...)):
    """批量操作。action: retry(失败→回队) | unskip(已跳过→待下载) | skip(跳过并删文件)。
    范围二选一: ids=[...] 显式点名; 或 filter={line?, q?} 作用于该动作对应状态的全部匹配条目。
    skip 会删本地文件, 只接受 ids, 不接受 filter。"""
    action = body.get("action")
    need = {"retry": "failed", "unskip": "skipped", "skip": None}
    if action not in need:
        raise HTTPException(400, f"未知 action: {action!r}")
    ids = body.get("ids")
    if ids is not None:
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            raise HTTPException(400, "ids 须为整数数组")
        rows = [it for i in ids[:5000] if (it := db.get(i))]
    else:
        if action == "skip":
            raise HTTPException(400, "skip 会删本地文件, 必须用 ids 显式点名")
        f = body.get("filter")
        if not isinstance(f, dict):
            raise HTTPException(400, "需要 ids 或 filter")
        rows = db.list_items(status=need[action], line=f.get("line") or None,
                             q=f.get("q") or None, limit=10 ** 6,
                             origin=f.get("origin") if f.get("origin") in ("local", "feed") else None)
    done, skipped = [], []
    for it in rows:
        st = it["status"]
        if (need[action] and st != need[action]) or _item_busy(it["id"]) \
                or (action == "skip" and st == "published"):
            skipped.append(it["id"])
            continue
        if action == "retry":
            _retry_one(it)
        elif action == "unskip":
            _remove_archive_entry(it.get("platform") or "", it.get("source_id") or "")
            db.unskip(it["id"])
        else:
            db.set_status(it["id"], "skipped")
            uploader._delete_files(it, db)
        done.append(it["id"])
    return {"ok": True, "action": action, "done": len(done), "skipped": len(skipped),
            "ids": done[:200]}


@app.post("/api/items/run")
def items_run(body: dict = Body(...)):
    """对点名的条目起一个任务。action: download(下载+加工, 不占每日额度) | publish(逐条投递)。
    状态不符的条目略过; 与同族任务互斥(409)。任务可在任务中心终止/跳过当前条目。"""
    action, ids = body.get("action"), body.get("ids")
    if action not in ("download", "publish"):
        raise HTTPException(400, f"未知 action: {action!r}")
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids) or not ids:
        raise HTTPException(400, "ids 须为非空整数数组")
    want = ("new", "downloaded") if action == "download" else ("ready",)
    rows = [it for i in ids[:500] if (it := db.get(i)) and it["status"] in want and not _item_busy(i)]
    if not rows:
        raise HTTPException(400, "所选条目里没有" + ("可下载加工的(需待下载/处理中)" if action == "download" else "可发布的(需待发布)"))
    run = [it["id"] for it in rows]
    name = f"{action}:batch"
    if action == "download":
        def job():
            return downloader.process_new_items(cfg, db, item_ids=run, ignore_cap=True,
                                                progress=lambda m: _job_log(name, m))
    else:
        def job():
            out = []
            for n, i in enumerate(run, 1):
                try:
                    jobctl.begin_item(i, n, len(run))
                    _job_log(name, f"[{n}/{len(run)}] 发布 #{i}")
                    try:
                        out.append({"id": i, "bvid": uploader.publish(i, cfg, db)})
                        _job_log(name, f"#{i} 成功")
                    except Exception as e:
                        _job_log(name, f"#{i} 失败: {str(e)[:120]}")
                        out.append({"id": i, "error": str(e)[:200]})
                except jobctl.ItemSkipped:
                    progress.clear(i)
                    _job_log_id(jobctl.current().job_id, f"#{i} 已手动跳过本轮")
                    out.append({"id": i, "skipped": True, "error": "手动跳过本轮"})
            return out
    return {"job_id": _run_or_409(name, job), "count": len(run), "skipped": len(ids) - len(run)}


@app.post("/api/items/{item_id}/cover")
async def set_cover(item_id: int, request: Request, mode: str = "llm",
                    main: str = "", sub: str = ""):
    """改封面(横版+竖版一起重出)。mode: text(用 main/sub 压字) | llm(LLM 重写钩子字)
    | plain(去字) | frame(从视频换一帧) | upload(请求体=图片字节, 原样当封面)。
    参数走 query; 仅 upload 读请求体。"""
    item = db.get(item_id)
    if not item:
        raise HTTPException(404, "条目不存在")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中，等任务结束再改封面")
    image = None
    if mode == "upload":
        image = await request.body()
        if len(image) > 20 << 20:
            raise HTTPException(413, "图片超过 20MB")
    from starlette.concurrency import run_in_threadpool
    try:
        out = await run_in_threadpool(downloader.rebuild_covers, item, cfg,
                                      mode, main, sub, image)
    except ValueError as e:
        raise HTTPException(400, str(e))
    txt = out.pop("text", None)
    db.update(item_id, **out)
    fresh = _decorate(db.get(item_id))
    return {"ok": True, "text": txt, "updated_at": fresh["updated_at"],
            "cover_text": fresh["cover_text"],
            "cover_path_url": fresh["cover_path_url"],
            "cover_portrait_path_url": fresh["cover_portrait_path_url"]}


@app.get("/api/items/{item_id}/attempts")
def item_attempts(item_id: int):
    """该条目的平台投递尝试历史(新→旧)。"""
    return {"attempts": db.attempts(item_id)}


@app.post("/api/items/{item_id}/regen")
def regen(item_id: int):
    """重新用 LLM/模板生成标题简介。"""
    item = db.get(item_id)
    if not item:
        raise HTTPException(404)
    if item["status"] == "published":
        raise HTTPException(400, "已发布稿件不可重新生成(会与线上稿件不同步)")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中，等任务结束再重新生成")
    from pipeline import series as _series
    if _series.is_series(item):     # 片库分集: 「重生成」= 按剧名+集号模板复位, 不让 LLM 改写
        meta = _series.meta({**item, "title": "", "description": "", "tags": "[]"}, db)
    else:
        meta = metagen.gen_meta(item, cfg, db)
    db.set_meta(item_id, meta["title"], meta["desc"], meta["tags"], meta["tid"])
    pm = {} if _series.is_series(item) else metagen.maybe_gen_platform_meta(item, cfg, meta)
    merged_pm = {}
    if pm:
        # 重生成只刷新 title/desc/tags 三类文案; 平台版本里的封面/定时等人工资产保留。
        # LLM 没返回的平台也整个保留——不能把人工改过的版本因一次缺响应清掉。
        from pipeline import pmeta
        old_pm = pmeta.raw(item)
        merged_pm = pmeta.merge_variants(old_pm, pm, overwrite=True)
        db.update(item_id, platform_meta=json.dumps(merged_pm, ensure_ascii=False))
    return {"ok": True, **meta,
            **({"platform_meta": merged_pm} if merged_pm else {})}


def _platform_meta_backfill_job() -> dict:
    """给当前 ready 库存补齐缺失的分平台文案；已有平台版本一律保留(可能是人工改过的)。"""
    from pipeline import pmeta
    platforms = list(multipub.enabled_platforms(cfg))
    platforms = [p for p in dict.fromkeys(platforms) if p in metagen.PLATFORM_COPY_STYLE]
    rows = [it for it in db.list_items(status="ready", limit=10 ** 6) if not it.get("series_id")]
    updated = skipped = failed = 0
    details = []
    for n, item in enumerate(rows, 1):
        try:
            jobctl.begin_item(item["id"], n, len(rows))
            old = pmeta.raw(item)
            missing = [p for p in platforms if p not in old]
            if not missing:
                skipped += 1
                continue
            try:
                tags = json.loads(item.get("tags") or "[]")
            except Exception:
                tags = []
            base = {"title": item.get("title") or item.get("orig_title") or "",
                    "desc": item.get("description") or "", "tags": tags}
            pm = metagen.gen_platform_meta(item, cfg, base, platforms=missing)
            if not pm:
                failed += 1
                details.append({"id": item["id"], "error": "LLM未生成分平台文案"})
                continue
            # LLM 可能要几十秒; 写入前重读一次, 生成期间人工保存的平台版本/封面不被快照覆盖。
            fresh = db.get(item["id"]) or item
            merged = pmeta.merge_variants(pmeta.raw(fresh), pm, overwrite=False)
            db.update(item["id"], platform_meta=json.dumps(merged, ensure_ascii=False))
            updated += 1
            details.append({"id": item["id"], "platforms": sorted(pm)})
            _job_log("platform-meta-backfill", f"#{item['id']} 补齐 {'/'.join(sorted(pm))}")
        except jobctl.ItemSkipped:
            details.append({"id": item["id"], "skipped": True})
        except Exception as e:
            failed += 1
            details.append({"id": item["id"], "error": str(e)[:160]})
    return {"updated": updated, "skipped": skipped, "failed": failed,
            "total": len(rows), "details": details[:100]}


@app.post("/api/platform-meta/backfill")
def platform_meta_backfill():
    """批量补齐 ready 库存缺失的分平台文案(LLM, 后台任务)。"""
    return {"job_id": _run_or_409("platform-meta-backfill", _platform_meta_backfill_job)}


def _collections_backfill_job() -> dict:
    """B站已发布稿件批量补挂合集(无合集自动建)。只处理: 有bvid、非私密、非片库、
    extra_pub.bilibili.collection.ok 不为 true 的条目。接口限流保守串行。"""
    from pipeline import collections as coll
    from pipeline import multipub as mp
    items = [it for it in db.list_items(status="published", limit=1000)
             if it.get("bvid") and not it.get("series_id")
             and (it.get("visibility") or "") != "private"]
    done, failed, skipped = 0, 0, 0
    details = []
    for it in items:
        try:
            ep = json.loads(it.get("extra_pub") or "{}")
        except Exception:
            ep = {}
        if ((ep.get("bilibili") or {}).get("collection") or {}).get("ok"):
            skipped += 1
            continue
        name = coll.classify(it, cfg)
        if not name:
            skipped += 1
            continue
        r = coll.bili_assign(it, cfg, name, it["bvid"])
        if r.get("ok"):
            done += 1
            ep.setdefault("bilibili", {})["collection"] = r
            db.update(it["id"], extra_pub=json.dumps(ep, ensure_ascii=False))
            details.append({"id": it["id"], "collection": name})
        else:
            failed += 1
            details.append({"id": it["id"], "collection": name, "error": r.get("msg", "")[:100]})
        import time as _t
        _t.sleep(1.5)      # 每条2~3个接口调用, 压节奏防风控
    return {"ok": True, "assigned": done, "failed": failed, "skipped": skipped,
            "details": details[:50]}


@app.post("/api/collections/backfill")
def collections_backfill():
    """B站已发布稿件批量补挂合集(后台任务)。"""
    return {"job_id": _run_or_409("collections-backfill", _collections_backfill_job)}


def _collections_sync_job() -> dict:
    """为 sau 系平台创建缺失合集(浏览器自动化, 低频操作)。

    名字来源: 近 90 天已发布 + 当前 ready 库存按分类器推演;
    微博/YouTube 投稿时自动新建不用管, 视频号/小红书当前无创建自动化。"""
    from pipeline import collections as coll
    from pipeline import saucollections as scoll
    import time as _t
    cutoff = int(_t.time()) - 90 * 86400
    items = [it for it in db.list_items(status="published", limit=500)
             if (it.get("published_at") or 0) >= cutoff and not it.get("series_id")]
    items += [it for it in db.list_items(status="ready", limit=500) if not it.get("series_id")]
    names = coll.wanted_names(items, cfg)
    out = {"wanted": names, "platforms": {}}
    for pid in multipub.enabled_platforms(cfg):
        if pid in ("weibo", "youtube", "xiaohongshu"):
            continue     # 微博/YouTube 投稿时自建; 小红书无合集概念挂载
        # 抖音创建合集要勾选≥2个同主题已发布作品: 搜索词首选"我们自己发布到该平台、
        # 且被分类器归进这个合集的稿件标题片段"(精确命中), 规则关键词兜底。
        kw_map = {}
        if pid == "douyin":
            from pipeline import pmeta as _pm
            for it in items:
                ep = _parse_json_field(it.get("extra_pub"), {})
                if not ((ep.get("douyin") or {}).get("ok")):
                    continue
                cname = coll.classify(it, cfg)
                if not cname:
                    continue
                t = ((_pm.variant(it, "douyin") or {}).get("title") or it.get("title") or "").strip()[:16]
                if t:
                    kw_map.setdefault(cname, [])
                    if t not in kw_map[cname]:
                        kw_map[cname].append(t)
        for n in names:
            kws = kw_map.get(n) or []
            if len(kws) < 2:
                kws = kws + [k for k in coll.rule_keywords(n, cfg) if k not in kws]
            kw_map[n] = kws[:6]
        r = scoll.sync_platform(pid, names, cfg, headed=bool(
            (cfg.get("extra_platforms") or {}).get(pid, {}).get("headed")), kw_map=kw_map)
        out["platforms"][pid] = r
    return {"ok": True, **out}


@app.post("/api/collections/sync")
def collections_sync():
    """为抖音/快手等平台创建缺失合集(浏览器自动化后台任务)。"""
    return {"job_id": _run_or_409("collections-sync", _collections_sync_job)}


@app.get("/api/collections/preview")
def collections_preview():
    """各平台合集现状预览: B站已有合集列表 + 当前库存/已发布稿件按分类器推演需要的合集名。"""
    from pipeline import collections as coll
    import time as _t
    cutoff = int(_t.time()) - 90 * 86400
    items = [it for it in db.list_items(limit=500)
             if (it.get("published_at") or 0) >= cutoff or it.get("status") == "ready"]
    wanted = coll.wanted_names(
        [it for it in items if not it.get("series_id")], cfg)
    assignments = []
    for it in items:
        if it.get("series_id"):
            continue
        cname = coll.classify(it, cfg)
        if cname:
            assignments.append({"id": it["id"], "title": (it.get("title") or "")[:40],
                                "collection": cname, "status": it.get("status")})
    out = {"wanted": wanted, "bilibili": [], "assignments": assignments[:200]}
    try:
        out["bilibili"] = [{"id": x["id"], "title": x["title"]}
                           for x in coll.bili_list_seasons(cfg)]
    except Exception as e:
        out["bilibili_error"] = str(e)[:150]
    return out


@app.delete("/api/items/{item_id}/files")
def delete_files(item_id: int):
    """手动清理稿件本地文件(视频+封面+字幕目录)。仅已发布条目可用;
    未全平台成功的稿件请先用「补投」, 文件是重投的必要材料。"""
    item = db.get(item_id)
    if not item:
        raise HTTPException(404)
    if item["status"] != "published":
        raise HTTPException(400, "仅已发布稿件可清理文件")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目有任务在跑，等结束再清理")
    uploader._delete_files(item, db)
    return {"ok": True}


# ---------------- AI 二创剪辑工坊 ----------------

class ClipRequest(BaseModel):
    target_sec: int = 60
    aspect: str = "9:16"
    title: str = ""
    segments: list[dict] | None = None


def _clip_base(item_id: int) -> dict:
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "条目不存在")
    if not (it.get("file_path") and Path(it["file_path"]).is_file()):
        raise HTTPException(400, "源视频文件不存在(可能已清理)")
    return it


@app.post("/api/items/{item_id}/evidence")
def clip_evidence(item_id: int):
    """生成证据包(字幕/场景/静音/密度), 供前端预览和 LLM 选段。"""
    it = _clip_base(item_id)
    try:
        return clips.build_evidence(it, cfg)
    except Exception as e:
        raise HTTPException(400, str(e)[:300])


@app.post("/api/items/{item_id}/clip-plan")
def clip_plan(item_id: int, body: ClipRequest):
    """只生成/校验剪辑计划不渲染——人工确认时间线后再点生成。"""
    it = _clip_base(item_id)
    try:
        ev = clips.build_evidence(it, cfg)
        plan = clips.make_plan(ev, cfg, target_sec=max(5, min(600, body.target_sec)),
                               manual_segments=body.segments, title=body.title)
        return {"plan": plan, "evidence_stats": ev.get("stats"), "duration": ev.get("duration")}
    except Exception as e:
        raise HTTPException(400, str(e)[:300])


@app.post("/api/items/{item_id}/clips")
def create_clip(item_id: int, body: ClipRequest):
    """后台渲染一条高光/手动剪辑。LLM 只选段, ffmpeg 命令本地确定性生成。"""
    _clip_base(item_id)
    if body.aspect not in clips.ASPECTS:
        raise HTTPException(400, "aspect 须为 " + "/".join(clips.ASPECTS))
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中")
    target = max(5, min(600, int(body.target_sec or 60)))
    jid = _run_or_409(f"clip:{item_id}", lambda: clips.create_clip(
        db, cfg, item_id, target_sec=target, aspect=body.aspect,
        title=body.title, manual_segments=body.segments))
    return {"job_id": jid}


@app.get("/api/items/{item_id}/clips")
def list_clips(item_id: int):
    if not db.get(item_id):
        raise HTTPException(404, "条目不存在")
    rows = []
    for c in db.clips_for_item(item_id, limit=200):
        x = dict(c)
        x["plan"] = _parse_json_field(c.get("plan_json"), {})
        x["qa"] = _parse_json_field(c.get("qa_json"), {})
        x["video_url"] = f"/api/clips/{c['id']}/file?kind=video"
        x["cover_url"] = f"/api/clips/{c['id']}/file?kind=cover"
        rows.append(x)
    return {"clips": rows}


@app.get("/api/clips/{clip_id}/file")
def clip_file(clip_id: int, kind: str = "video"):
    c = db.get_clip(clip_id)
    if not c:
        raise HTTPException(404, "clip 不存在")
    p = c.get("cover_path") if kind == "cover" else c.get("file_path")
    if not p or not Path(p).is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(p)


@app.post("/api/clips/{clip_id}/publish-item")
def clip_publish_item(clip_id: int, process: bool = True):
    """把 clip 转为正常发布条目: 复制进独立任务目录, 接字幕/元数据/审核/12平台投递。"""
    try:
        iid = clips.clip_to_item(db, cfg, clip_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not iid:
        raise HTTPException(409, "该 clip 已转换过")
    it = db.get(iid) or {}
    if process and it.get("status") in ("new", "downloaded"):
        return {"ok": True, "item_id": iid, "job_id": _process_imported(iid)}
    return {"ok": True, "item_id": iid}


@app.post("/api/items/{item_id}/publish")
def publish(item_id: int, force: bool = False, dtime: int = 0):
    if dtime:
        db.update(item_id, dtime=dtime)
    jid = _run_or_409(f"publish:{item_id}",
                  lambda: {"bvid": uploader.publish(item_id, cfg, db, force=force)})
    return {"job_id": jid}


def _poll_and_record() -> list[dict]:
    """轮询并把每源结果落盘成源健康档案(data/source_health.json)，重启不丢。"""
    res = downloader.poll_all(cfg, db)
    try:
        health = {r["source"]: {"t": int(time.time()), "found": r["found"],
                                "new": r["new"], "skipped": r["skipped"],
                                "error": r.get("error", ""), "note": r.get("note", "")}
                  for r in res}
        hp = DATA_DIR / "source_health.json"
        tmp = hp.with_suffix(".tmp")
        tmp.write_text(json.dumps(health, ensure_ascii=False), encoding="utf-8")
        tmp.replace(hp)                  # 原子替换: 进程中断不留半截 JSON
    except OSError:
        pass
    return res


@app.post("/api/poll")
def poll():
    jid = _run_or_409("poll", _poll_and_record)
    return {"job_id": jid}


def _job_log(job_name: str, msg: str):
    with JOBS_LOCK:
        cur = next((j for j in JOBS.values() if j["status"] == "running"
                    and j["name"] == job_name), None)
        if cur is not None:
            cur["log"].append(msg)
            cur.setdefault("log_t", []).append(int(time.time()))
            if len(cur["log"]) > _LOG_CAP:
                del cur["log"][:-_LOG_CAP], cur["log_t"][:-_LOG_CAP]
    jobctl.checkpoint()         # 写日志处也是检查点: 轮询等待型任务(aria2 下载)靠它响应终止


@app.post("/api/download")
def download(limit: int = 0):
    """批量下载，受 daily_download_limit 每日额度限制。"""
    jid = _run_or_409("download",
                  lambda: downloader.process_new_items(
                      cfg, db, limit=limit or None,
                      progress=lambda m: _job_log("download", m)))
    return {"job_id": jid}


def _auto_download_job() -> list[dict]:
    """一键跑一轮「轮询→下载」: 复刻调度器每轮核心动作。先同步轮询完全部源再启下载,
    否则下载快照拿不到刚入队的条目(同调度器顺序)。手动触发不看闲时窗/工作日——
    用户点的就是现在; 但仍守 daily_download_limit 每日额度(与总览「今日批量下载」同一口径)。"""
    res = _poll_and_record()
    total_new = sum(r.get("new") or 0 for r in res)
    errs = sum(1 for r in res if r.get("error"))
    throttled = sum(1 for r in res if r.get("note"))
    _job_log("download:auto",
             f"轮询完成: {len(res)} 源, 新入队 {total_new} 条"
             + (f", {throttled} 源休渔" if throttled else "")
             + (f", {errs} 源失败" if errs else ""))
    return downloader.process_new_items(
        cfg, db, progress=lambda m: _job_log("download:auto", m))


@app.post("/api/auto-download")
def auto_download():
    """手动触发一轮今日自动下载(轮询+下载连贯)——重启后不用干等调度器到点。
    任务名 download:auto 与 download 同族: 已有下载类任务在跑时 409, 不会并发双加工。"""
    jid = _run_or_409("download:auto", _auto_download_job)
    return {"job_id": jid}


@app.post("/api/items/{item_id}/download")
def download_one(item_id: int):
    """手动触发单条下载：不受每日额度限制。"""
    item = db.get(item_id)
    if not item:
        raise HTTPException(404, "not found")
    if item["status"] not in ("new", "downloaded"):
        raise HTTPException(400, f"status={item['status']} 不可下载")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中")
    jid = _run_or_409(f"download:{item_id}",
                  lambda: downloader.process_new_items(
                      cfg, db, item_ids=[item_id], ignore_cap=True,
                      progress=lambda m: _job_log(f"download:{item_id}", m)))
    return {"job_id": jid}


class UrlImport(BaseModel):
    url: str
    line: str = "url"
    tid: int = 0
    process: bool = True


@app.post("/api/import-url")
def import_url(body: UrlImport):
    """粘贴任意 yt-dlp 支持链接入队; process=true 时立即走下载+字幕+元数据链。"""
    line = (body.line or "url").strip() or "url"
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", line):
        raise HTTPException(400, "line 须为小写字母/数字/_/-, ≤20字符")
    try:
        r = ingest.import_url(body.url, cfg, db, line=line, tid=body.tid or 0)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"链接解析失败: {e}")
    if not r.get("ok"):
        raise HTTPException(409, r.get("error") or "链接已存在")
    if not body.process:
        return r
    jid = _run_or_409(f"download:{r['id']}",
                      lambda: downloader.process_new_items(
                          cfg, db, item_ids=[r["id"]], ignore_cap=True,
                          progress=lambda m: _job_log(f"download:{r['id']}", m)))
    return {**r, "job_id": jid}


@app.post("/api/import")
def import_local(body: dict = Body(...)):
    """导入本地视频文件进流水线(复制进 download_dir/<id>/, 默认自制版权)。
    process=true 时异步接字幕+元数据→ready, 返回 job_id; 否则停在 new。
    cover=封面图绝对路径(可空: 自动找视频同目录同名图片, 再没有按内容线封面策略)。
    本地线=原创线: title/desc/tags 给了就原样保留(LLM 只补没给的);
    subtitle=该条字幕策略覆盖(always/auto/subs_only/never, 空=跟随内容线)。"""
    path = str(body.get("path") or "").strip()
    if not path:
        raise HTTPException(400, "path 必填(本机绝对路径)")
    r = _import_local(path, body)
    if not body.get("process", True):
        return r
    return {**r, "job_id": _process_imported(r["id"])}


def _import_tags(v) -> list:
    if isinstance(v, str):
        v = re.split(r"[,，]", v)
    return [str(t).strip() for t in (v or []) if str(t).strip()]


def _import_local(path: str, opts: dict, move: bool = False) -> dict:
    try:
        r = downloader.import_local_file(
            path, cfg, db, line=str(opts.get("line") or "local").strip(),
            title=str(opts.get("title") or "").strip(),
            cover=str(opts.get("cover") or "").strip(),
            desc=str(opts.get("desc") or "").strip(),
            tags=_import_tags(opts.get("tags")),
            subtitle=str(opts.get("subtitle") or "").strip(),
            dub=str(opts.get("dub") or "").strip(), move=move)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"导入失败: {e}")
    if not r.get("ok"):
        raise HTTPException(400, r.get("error") or "导入失败")
    return r


def _process_imported(item_id: int) -> str:
    return _run_or_409(f"import:{item_id}",
                       lambda: downloader.process_new_items(
                           cfg, db, item_ids=[item_id], ignore_cap=True,
                           progress=lambda m: _job_log(f"import:{item_id}", m)))


@app.post("/api/items/{item_id}/process")
def process_local(item_id: int):
    """开始处理一条本地导入稿(字幕+元数据→ready)。走 import 任务族,
    不与订阅源的下载任务互斥——自己的稿子不用排在几十条搬运下载后面。"""
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "条目不存在")
    if it.get("platform") != "local":
        raise HTTPException(400, "仅本地导入稿可用; 订阅源条目走 /download")
    if it["status"] not in ("new", "downloaded"):
        raise HTTPException(400, f"status={it['status']} 无需处理")
    return {"job_id": _process_imported(item_id)}


@app.post("/api/import/upload")
async def import_upload(request: Request, filename: str, line: str = "local",
                        title: str = "", desc: str = "", tags: str = "",
                        subtitle: str = "", dub: str = "", process: bool = True):
    """浏览器直接上传视频文件导入(请求体=文件字节, 流式落盘不进内存; 元数据走 query)。
    给本地原创线用: 不必知道文件在本机的绝对路径。封面另走 /api/items/{id}/cover?mode=upload
    ——要自带封面就先 process=false 导入, 传完封面再 POST /api/items/{id}/process 开始处理。"""
    name = Path(filename).name                       # 只取文件名, 防路径穿越
    if Path(name).suffix.lower() not in downloader.LOCAL_EXTS:
        raise HTTPException(400, f"不支持的类型 {Path(name).suffix or name!r}"
                                 f"(支持: {', '.join(sorted(downloader.LOCAL_EXTS))})")
    import shutil
    size = int(request.headers.get("content-length") or 0)
    free = shutil.disk_usage(str(DATA_DIR)).free
    min_free = downloader.min_free_gb(cfg) * (1 << 30)
    if size and free - size < min_free:
        raise HTTPException(507, f"磁盘空间不足: 剩余 {free / (1 << 30):.0f}GB, "
                                 f"传完会低于水位 {min_free / (1 << 30):.0f}GB")
    tmp_dir = DATA_DIR / "uploads" / uuid.uuid4().hex[:12]
    tmp_dir.mkdir(parents=True)
    tmp = tmp_dir / name
    try:
        got = 0
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
                got += len(chunk)
        if not got:
            raise HTTPException(400, "空文件")
        from starlette.concurrency import run_in_threadpool
        r = await run_in_threadpool(
            _import_local, str(tmp),
            {"line": line, "title": title, "desc": desc,
             "tags": tags, "subtitle": subtitle, "dub": dub}, True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if not process:
        return r
    return {**r, "job_id": _process_imported(r["id"])}


# ---------------- 私人片库 ----------------

def _series_or_404(sid: int) -> dict:
    s = db.get_series(sid)
    if not s:
        raise HTTPException(404, "剧集不存在")
    return s


def _series_fields(body: dict) -> dict:
    from pipeline import series as _series
    out = {}
    for k, cap in (("title", 80), ("orig_title", 120), ("year", 9), ("collection", 60),
                   ("note", 1000), ("glossary", 4000)):
        if body.get(k) is not None:
            out[k] = str(body[k]).strip()[:cap]
    if body.get("kind") is not None:
        if body["kind"] not in _series.KINDS:
            raise HTTPException(400, f"kind 须为 {'/'.join(_series.KINDS)}")
        out["kind"] = body["kind"]
    for k in ("tid", "follow_season"):
        if body.get(k) is not None:
            try:
                out[k] = max(0, int(body[k]))
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} 须为整数")
    if body.get("follow") is not None:
        out["follow"] = 1 if body["follow"] else 0
    if body.get("follow_q") is not None:
        out["follow_q"] = str(body["follow_q"]).strip()[:120]
    return out


def _series_view(s: dict) -> dict:
    """剧集行 → API: 补海报 URL, 去掉内部记账字段。"""
    x = {k: v for k, v in s.items() if k not in ("follow_seen", "poster_path")}
    p = s.get("poster_path") or ""
    x["poster_url"] = ""
    if p and Path(p).is_file():
        try:
            x["poster_url"] = "/media/" + Path(p).relative_to(_download_dir()).as_posix() + f"?v={s.get('updated_at') or 0}"
        except ValueError:
            x["poster_url"] = f"/api/series/{s['id']}/poster?v={s.get('updated_at') or 0}"
    return x


@app.get("/api/series")
def series_list():
    out = []
    for s in db.list_series():
        eps = db.series_items(s["id"])
        cover = next((d["cover_path_url"] for e in eps
                      if (d := _decorate(dict(e)))["cover_path_url"]), "")
        out.append({**_series_view(s), "ready": s["ready"] or 0, "published": s["published"] or 0,
                    "processing": sum(e["status"] in ("new", "downloaded") for e in eps),
                    "failed": sum(e["status"] == "failed" for e in eps),
                    "held": sum(e.get("sub_hold") == 1 and e["status"] == "downloaded" for e in eps),
                    "cover_url": cover})
    return {"series": out}


@app.get("/api/series/caps")
def series_caps():
    """各发布平台是否支持「仅自己可见」——片库上传弹层按此禁选不支持的平台。"""
    out = {"bilibili": {"name": "B站", "private": uploader._bili_private_args(cfg) is not None,
                        "hint": "" if uploader._bili_private_args(cfg) is not None
                        else "需升级 biliup(当前版本无 --is-only-self)"}}
    for p in multipub.enabled_platforms(cfg):
        ok = multipub.supports_private(p)
        out[p] = {"name": multipub.PLATFORMS.get(p, p), "private": ok,
                  "logged_in": multipub.logged_in(cfg, p),
                  "hint": "" if ok else "上传器暂不支持仅自己可见"}
    out["bilibili"]["logged_in"] = _login_ok()
    from pipeline import llm as _llm
    sc = cfg.get("subtitles") or {}
    # 熟肉链路体检: 这三项任一不满足, 生肉就不会变熟肉——页面上要提前说清楚
    env = {"subtitles": bool(sc.get("enabled")), "burn": sc.get("burn", True) is not False,
           "llm": _llm.is_enabled(_llm.for_task(cfg, "translate"))}
    from pipeline import finder as _finder
    # 已接入的搜索源: 剧集页据此决定显示「搜索」还是「先接一个源」
    srcs = [{"name": n, "kind": p["kind"]} for n, p in _finder.providers(cfg).items()]
    return {"platforms": out, "env": env, "sources": srcs}


@app.post("/api/series")
def series_create(body: dict = Body(...)):
    """新建一部。candidate=资料库候选(来自 /api/showmeta/search)时直接套用海报/简介/年份,
    分类跟着资料走(电影/剧集), 不必人工选; 否则按片名静默自动匹配。"""
    from pipeline import series as _series
    cand = body.get("candidate") if isinstance(body.get("candidate"), dict) else None
    if cand and body.get("kind") is None and cand.get("kind") in _series.KINDS:
        body = {**body, "kind": cand["kind"]}
    f = _series_fields(body)
    if not f.get("title"):
        raise HTTPException(400, "title 必填")
    sid = db.insert_series(f.pop("title"), **f)
    if cand and cand.get("source"):
        try:
            from pipeline import showmeta
            showmeta.apply(cfg, db, sid, cand)
        except Exception as e:                  # 资料套不上不影响建剧, 页面上可再手动匹配
            log.info("series %s apply candidate failed: %s", sid, e)
    elif body.get("auto_meta", True):         # 片名对得上就静默配上海报/简介, 对不上不动
        _series_auto_meta(sid)
    return {"ok": True, "id": sid}


def _series_auto_meta(sid: int):
    def _auto():
        try:
            from pipeline import showmeta
            showmeta.auto_match(cfg, db, sid)
        except Exception as e:
            log.info("series %s auto meta failed: %s", sid, e)
    threading.Thread(target=_auto, daemon=True).start()


@app.post("/api/showmeta/search")
def showmeta_search(body: dict = Body(default={})):
    """按片名查资料候选(不绑定已有剧集): 片库「输入片名 → 挑海报 → 建好」用。"""
    from pipeline import showmeta
    q = str(body.get("q") or "").strip()
    if not q:
        raise HTTPException(400, "片名不能为空")
    return showmeta.search(cfg, q)


@app.get("/api/showmeta/poster")
def showmeta_poster(url: str):
    """候选海报预览代理(只代白名单图床): 浏览器直连豆瓣图床会被防盗链挡掉。"""
    from fastapi.responses import Response
    from pipeline import showmeta
    try:
        got = showmeta.fetch_poster(cfg, url)
    except Exception:
        got = None
    if not got:
        raise HTTPException(404, "取不到海报")
    return Response(got[0], media_type=got[1], headers={"Cache-Control": "max-age=86400"})


@app.post("/api/series/from-path")
def series_from_path(body: dict = Body(...)):
    """丢一个本机文件夹/视频进来就建好: 片名从发布名里猜(可显式给 title), 同名的剧已存在就收进去;
    单个没有集号的视频按电影建。之后与「导入本机文件」同一条链(字幕→烧录)。"""
    from pipeline import series as _series
    path = str(body.get("path") or "").strip()
    p = Path(path).expanduser()
    if not path or not p.exists():
        raise HTTPException(400, "path 不存在(需要本机视频文件或文件夹的绝对路径)")
    title = str(body.get("title") or "").strip()[:80] or _series.guess_title(p.name)
    if not title:
        raise HTTPException(400, "猜不出片名, 请填 title")
    old = next((s for s in db.list_series() if s["title"].strip().lower() == title.lower()), None)
    sid = old["id"] if old else db.insert_series(title, kind=_series.guess_kind(p))
    pol = str(body.get("subtitle") or "").strip()
    try:
        if p.is_dir():
            res = _series.scan_dir(db, cfg, sid, str(p), sub_policy=pol, review=bool(body.get("review")))
        else:
            res = [{"file": p.name, **_series.add_file(db, cfg, sid, str(p), sub_policy=pol,
                                                       review=bool(body.get("review")))}]
    except ValueError as e:
        res = [{"file": p.name, "ok": False, "error": str(e)}]
    ok = [r["id"] for r in res if r.get("ok")]
    if not ok:
        if not old:
            db.delete_series(sid)               # 一集都没收进来: 不留空壳
        raise HTTPException(400, "; ".join(f"{r['file']}: {r.get('error')}" for r in res)[:400]
                            or "这个文件夹里没有视频文件(不递归子目录)")
    if not old:
        _series_auto_meta(sid)
    jid = _series_process(sid, ok) if body.get("process", True) else None
    return {"ok": True, "id": sid, "title": title, "created": not old, "imported": len(ok),
            "results": res, "job_id": jid}


@app.get("/api/fs/browse")
def fs_browse(path: str = ""):
    """本机目录浏览(只读, 只列子目录与视频文件): 导入时点选文件夹, 不用手敲绝对路径。"""
    home = Path.home()
    p = Path(path).expanduser() if path.strip() else home
    try:
        p = p.resolve()
        if not p.is_dir():
            raise HTTPException(400, f"不是目录: {p}")
        dirs, files = [], []
        for x in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if x.name.startswith("."):
                continue
            try:
                if x.is_dir():
                    n = 0
                    try:
                        for i, y in enumerate(x.iterdir()):
                            if i >= 500:
                                break
                            n += y.suffix.lower() in downloader.LOCAL_EXTS
                    except OSError:
                        n = -1                  # 没权限进去
                    dirs.append({"name": x.name, "path": str(x), "videos": n})
                elif x.suffix.lower() in downloader.LOCAL_EXTS:
                    files.append({"name": x.name, "path": str(x), "size": x.stat().st_size})
            except OSError:
                continue
    except OSError as e:
        raise HTTPException(400, f"打不开目录: {e}")
    marks = [{"name": n, "path": str(d)} for n, d in (("主目录", home), ("下载", home / "Downloads"),
             ("影片", home / "Movies"), ("桌面", home / "Desktop"), ("下载目录(本项目)", _download_dir())) if d.is_dir()]
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else "",
            "dirs": dirs[:500], "files": files[:500], "shortcuts": marks}


@app.get("/api/series/{sid}")
def series_get(sid: int):
    s = _series_or_404(sid)
    return {"series": _series_view(s), "episodes": [_decorate(e) for e in db.series_items(sid)]}


@app.get("/api/series/{sid}/poster")
def series_poster(sid: int):
    p = _series_or_404(sid).get("poster_path") or ""
    if not p or not Path(p).is_file():
        raise HTTPException(404, "没有海报")
    return FileResponse(p)


@app.post("/api/series/{sid}/meta/search")
def series_meta_search(sid: int, body: dict = Body(default={})):
    """按片名查资料候选(海报/原名/年份/简介), 供用户挑选。"""
    from pipeline import showmeta
    s = _series_or_404(sid)
    try:
        return showmeta.search(cfg, str(body.get("q") or "").strip() or s["title"])
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/series/{sid}/meta/auto")
def series_meta_auto(sid: int):
    """静默自动匹配: 片名对得上才套用(海报/原名/年份/简介), 对不上返回 matched=false 不动数据。"""
    from pipeline import showmeta
    _series_or_404(sid)
    r = showmeta.auto_match(cfg, db, sid)
    return {"ok": True, "matched": bool(r), **(r or {})}


@app.post("/api/series/{sid}/meta/apply")
def series_meta_apply(sid: int, body: dict = Body(...)):
    """套用一个候选: 下海报、写原名/年份/简介(外文简介在 LLM 可用时译成中文)。"""
    from pipeline import showmeta
    _series_or_404(sid)
    c = body.get("candidate")
    if not isinstance(c, dict) or not c.get("source"):
        raise HTTPException(400, "candidate 必填")
    return showmeta.apply(cfg, db, sid, c)


def _follow_job(sids: list[int], name: str) -> list[dict]:
    """逐部检查追更 → 下新集 → 处理到 ready(不上传: 上传永远手动)。"""
    from pipeline import finder
    out = []
    for sid in sids:
        s = db.get_series(sid)
        if not s:
            continue
        _job_log(name, f"检查《{s['title']}》")
        try:
            r = finder.follow_check(cfg, db, sid, progress=lambda m: _job_log(name, m))
        except Exception as e:
            _job_log(name, f"《{s['title']}》检查失败: {str(e)[:160]}")
            out.append({"series": s["title"], "error": str(e)[:200]})
            continue
        for p, m in (r.get("errors") or {}).items():
            _job_log(name, f"搜索源 {p}: {m}")
        if r["new"]:
            downloader.process_new_items(cfg, db, item_ids=r["new"], ignore_cap=True,
                                         progress=lambda m: _job_log(name, m))
            _notify("追更", f"《{s['title']}》新增 {len(r['new'])} 集 "
                            f"({', '.join(f'E{e:02d}' for e in r['episodes'])}), 已处理待上传")
        else:
            _job_log(name, f"《{s['title']}》没有新集")
        out.append({"series": s["title"], "new": len(r["new"]), "episodes": r["episodes"],
                    "failed": r["failed"]})
    return out


@app.post("/api/series/{sid}/follow-check")
def series_follow_check(sid: int):
    """立即检查这部剧有没有新集(不要求已开追更; 手动触发不受闲时窗限制)。"""
    from pipeline import finder
    _series_or_404(sid)
    if not finder.providers(cfg):
        raise HTTPException(400, "还没有配置搜索源: 到 设置→片库搜索 添加")
    name = f"fetch:follow{sid}"
    return {"job_id": _run_or_409(name, lambda: _follow_job([sid], name))}


@app.patch("/api/series/{sid}")
def series_patch(sid: int, body: dict = Body(...)):
    from pipeline import series as _series
    old = _series_or_404(sid)
    f = _series_fields(body)
    if "title" in f and not f["title"]:
        raise HTTPException(400, "title 不能为空")
    db.update_series(sid, **f)
    new = db.get_series(sid)
    retitled = 0
    if "tid" in f and (new.get("tid") or 0) != (old.get("tid") or 0):
        for e in db.series_items(sid):          # 改分区: 未发布分集跟着改
            if e["status"] != "published":
                db.update(e["id"], tid=new["tid"])
    if (new["title"], new["kind"]) != (old["title"], old["kind"]):
        # 改剧名/类型: 仍是旧模板标题的未发布分集跟着改; 用户手改过的标题不动
        for e in db.series_items(sid):
            if e["status"] != "published" and e.get("title") == \
                    _series.episode_title(old, e["season"] or 0, e["episode"] or 0):
                db.update(e["id"], title=_series.episode_title(new, e["season"] or 0, e["episode"] or 0),
                          source_name=new["title"])
                retitled += 1
    return {"ok": True, "retitled": retitled}


@app.patch("/api/series/{sid}/episodes/{item_id}")
def series_episode_patch(sid: int, item_id: int, body: dict = Body(...)):
    """改某一集的季/集号(文件名识别错时用); 标题还是模板标题的话跟着重算。"""
    from pipeline import series as _series
    s = _series_or_404(sid)
    e = db.get(item_id)
    if not e or e.get("series_id") != sid:
        raise HTTPException(404, "分集不存在")
    try:
        season, episode = int(body.get("season", e["season"]) or 0), int(body.get("episode", e["episode"]) or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "season/episode 须为整数")
    if not (0 <= season <= 99 and 0 <= episode <= 9999):
        raise HTTPException(400, "season 0~99, episode 0~9999")
    fields = {"season": season, "episode": episode}
    if e["status"] != "published" and e.get("title") == \
            _series.episode_title(s, e["season"] or 0, e["episode"] or 0):
        fields["title"] = _series.episode_title(s, season, episode)
    db.update(item_id, **fields)
    return {"ok": True, "title": fields.get("title") or e.get("title")}


@app.delete("/api/series/{sid}")
def series_delete(sid: int):
    """删剧集分组; 分集条目与文件保留(解除归属后回到普通本地稿)。海报是剧集专属资产, 随剧删除。"""
    s = _series_or_404(sid)
    db.delete_series(sid)
    if (p := s.get("poster_path") or "") and Path(p).is_file():
        try:
            Path(p).unlink()
        except OSError:
            pass
    return {"ok": True}


def _series_process(sid: int, ids: list[int]) -> str | None:
    ids = [i for i in ids if (it := db.get(i)) and it["status"] in ("new", "downloaded")]
    if not ids:
        return None
    name = f"import:s{sid}"
    return _run_or_409(name, lambda: downloader.process_new_items(
        cfg, db, item_ids=ids, ignore_cap=True, progress=lambda m: _job_log(name, m)))


@app.post("/api/series/{sid}/import")
def series_import(sid: int, body: dict = Body(...)):
    """把本机视频收为分集。path 是文件→单集(season/episode 可显式给); 是目录→整季按文件名解析。
    同名外挂字幕自动带上; process=true 时接着跑 字幕(内嵌/外挂优先→转写→翻译)+烧录。"""
    from pipeline import series as _series
    _series_or_404(sid)
    path = str(body.get("path") or "").strip()
    if not path:
        raise HTTPException(400, "path 必填(本机视频文件或整季目录的绝对路径)")
    pol = str(body.get("subtitle") or "").strip()
    try:
        if Path(path).expanduser().is_dir():
            res = _series.scan_dir(db, cfg, sid, path, sub_policy=pol, review=bool(body.get("review")))
        else:
            res = [{"file": Path(path).name, **_series.add_file(
                db, cfg, sid, path, season=int(body.get("season") or 0),
                episode=int(body.get("episode") or 0),
                subtitle_file=str(body.get("subtitle_file") or "").strip(), sub_policy=pol,
                review=bool(body.get("review")))}]
    except ValueError as e:
        raise HTTPException(400, str(e))
    ok = [r["id"] for r in res if r.get("ok")]
    if not ok:
        raise HTTPException(400, "; ".join(f"{r['file']}: {r.get('error')}" for r in res)[:400] or "目录里没有视频文件")
    jid = _series_process(sid, ok) if body.get("process", True) else None
    return {"ok": True, "imported": len(ok), "results": res, "job_id": jid}


def _sub_item_or_400(item_id: int) -> dict:
    it = db.get(item_id)
    if not it:
        raise HTTPException(404, "条目不存在")
    sp = it.get("subtitle_path") or ""
    if not sp or not Path(sp).is_file():
        raise HTTPException(400, "该条目还没有字幕文件")
    return it


@app.get("/api/items/{item_id}/subtitle")
def item_subtitle(item_id: int):
    """字幕原文(srt)——烧录前校对用。burned=true 表示已烧进画面, 改了也不会重烧。"""
    it = _sub_item_or_400(item_id)
    return {"text": Path(it["subtitle_path"]).read_text(encoding="utf-8", errors="replace"),
            "held": it.get("sub_hold") == 1,
            "burned": Path(it.get("file_path") or "").stem in ("video_sub", "video_dub")}


@app.put("/api/items/{item_id}/subtitle")
def item_subtitle_put(item_id: int, body: dict = Body(...)):
    """保存校对后的字幕(整份 srt)。只在烧录前可改; 必须仍是可解析的 srt。"""
    from pipeline import subtitle as _sub
    it = _sub_item_or_400(item_id)
    if Path(it.get("file_path") or "").stem in ("video_sub", "video_dub"):
        raise HTTPException(400, "字幕已烧进画面, 不能再改(原片已删, 无法重烧)")
    if _item_busy(item_id):
        raise HTTPException(400, "该条目正在处理中")
    text = str(body.get("text") or "")
    n = len(_sub._parse_blocks(text))
    if not n:
        raise HTTPException(400, "不是合法的 srt(需要「序号 / 时间轴 / 文本」三段式)")
    if len(text) > 2_000_000:
        raise HTTPException(400, "字幕过大")
    Path(it["subtitle_path"]).write_text(text, encoding="utf-8")
    return {"ok": True, "cues": n}


@app.post("/api/items/{item_id}/subtitle/approve")
def item_subtitle_approve(item_id: int):
    """确认字幕无误, 继续烧录→ready。"""
    it = _sub_item_or_400(item_id)
    if it.get("sub_hold") != 1 or it["status"] not in ("new", "downloaded"):
        raise HTTPException(400, "该条目不在等待校对状态")
    db.update(item_id, sub_hold=2, fail_reason="")
    return {"job_id": _process_imported(item_id)}


@app.post("/api/series/{sid}/process")
def series_process(sid: int):
    """处理该剧全部未处理分集(字幕+烧录→ready)。"""
    _series_or_404(sid)
    jid = _series_process(sid, [e["id"] for e in db.series_items(sid)])
    if not jid:
        raise HTTPException(400, "没有待处理的分集")
    return {"job_id": jid}


@app.post("/api/series/{sid}/publish")
def series_publish(sid: int, body: dict = Body(...)):
    """手动上传分集(一律仅自己可见)。platforms 必填且只能选支持私密的平台;
    ids 缺省=全部 ready 分集。逐集串行投递, 每集每腿结果照常逐腿落盘。"""
    _series_or_404(sid)
    plats = body.get("platforms")
    if not isinstance(plats, list) or not plats:
        raise HTTPException(400, "platforms 必填")
    caps = series_caps()["platforms"]
    bad = [p for p in plats if not (caps.get(p) or {}).get("private")]
    if bad:
        raise HTTPException(400, f"这些平台不支持仅自己可见或未启用: {', '.join(map(str, bad))}")
    eps = {e["id"]: e for e in db.series_items(sid)}
    # 缺省范围: 就绪的 + 上次上传失败的(有投递记账=处理早已完成, 只是没传上去)
    ids = body.get("ids") or [i for i, e in eps.items() if e["status"] == "ready"
                              or (e["status"] == "failed" and e.get("extra_pub") and e.get("file_path"))]
    ids = [i for i in ids if i in eps and eps[i]["status"] in ("ready", "failed", "published")]
    if not ids:
        raise HTTPException(400, "没有可上传的分集(需先处理到 ready)")
    name = f"publish:s{sid}"

    def job():
        out = []
        for n, i in enumerate(ids, 1):
            try:
                jobctl.begin_item(i, n, len(ids))
                if eps[i]["status"] != "published":      # 已发布的只补投, 不改它的平台勾选
                    db.update(i, pub_platforms=json.dumps(plats))
                _job_log(name, f"上传 #{i} {(eps[i].get('title') or '')[:40]}")
                try:
                    uploader.publish(i, cfg, db)
                    out.append({"id": i, "ok": True})
                except Exception as e:
                    _job_log(name, f"#{i} 失败: {str(e)[:120]}")
                    out.append({"id": i, "ok": False, "error": str(e)[:200]})
            except jobctl.ItemSkipped:
                progress.clear(i)
                _job_log_id(jobctl.current().job_id, f"#{i} 已手动跳过本轮")
                out.append({"id": i, "ok": False, "skipped": True, "error": "手动跳过本轮"})
        return out
    return {"job_id": _run_or_409(name, job), "count": len(ids)}


@app.post("/api/finder/search")
def finder_search(body: dict = Body(...)):
    """按片名搜各搜索源, 返回按做种/画质/命中度排序的候选。"""
    from pipeline import finder
    try:
        return finder.search(cfg, str(body.get("q") or ""), expand=body.get("expand", True) is not False)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/finder/fetch")
def finder_fetch(body: dict = Body(...)):
    """下载选中的候选并收为该剧分集; process=true 时下完接着处理。"""
    from pipeline import finder
    sid = int(body.get("series_id") or 0)
    _series_or_404(sid)
    cands = [c for c in (body.get("candidates") or []) if isinstance(c, dict) and c.get("url")][:50]
    if not cands:
        raise HTTPException(400, "candidates 必填")
    name = f"fetch:s{sid}"

    def job():
        out, ok = [], []
        for n, c in enumerate(cands, 1):
            try:
                jobctl.begin_item(None, n, len(cands))
                _job_log(name, f"[{n}/{len(cands)}] {str(c.get('title') or c['url'])[:60]}")
                try:
                    res = finder.fetch(cfg, db, sid, c, progress=lambda m: _job_log(name, m),
                                       review=bool(body.get("review")))
                    out += res
                    ok += [r["id"] for r in res if r.get("ok")]
                except Exception as e:
                    _job_log(name, f"失败: {str(e)[:160]}")
                    out.append({"file": str(c.get("title") or "")[:80], "ok": False, "error": str(e)[:300]})
            except jobctl.ItemSkipped:
                _job_log_id(jobctl.current().job_id, f"[{n}/{len(cands)}] 已手动跳过该资源")
                out.append({"file": str(c.get("title") or "")[:80], "ok": False, "skipped": True,
                            "error": "手动跳过"})
        if ok and body.get("process", True):
            _job_log(name, f"下载完成, 开始处理 {len(ok)} 集")
            downloader.process_new_items(cfg, db, item_ids=ok, ignore_cap=True,
                                         progress=lambda m: _job_log(name, m))
        return out
    return {"job_id": _run_or_409(name, job)}


def _next_slot_ts(used: set) -> int | None:
    """下一个 ≥4小时后 的定时档位(今明两天内的 publish_slots)。
    档位容量=1条: 已占用(本次分配或库里已有dtime)的跳过。"""
    slots = C.get_setting(cfg, "publish_slots") or []
    now = time.time()
    occupied = set(used)
    for st in ("ready", "failed"):   # failed 重试会带原 dtime 回 ready, 也算占用
        for it in db.list_items(status=st, limit=10 ** 6):
            if it.get("dtime"):
                occupied.add(int(it["dtime"]))
    for day in (0, 1):
        base = time.strftime("%Y-%m-%d", time.localtime(now + day * 86400))
        for s in sorted(slots):
            try:
                ts = time.mktime(time.strptime(f"{base} {s}", "%Y-%m-%d %H:%M"))
            except Exception:
                continue
            gap_h = C.get_setting(cfg, "publish_slot_gap_h", 4)
            if ts - now >= gap_h * 3600 and int(ts) not in occupied:
                return int(ts)
    return None


@app.post("/api/verify-code")
def verify_code(payload: dict):
    """抖音等平台投递触发短信验证时, 把收到的验证码喂给等待中的 sau 进程。
    sau douyin 轮询 vendor/sau/verify_code.txt, 写入后下一轮自动拾取提交。"""
    code = str((payload or {}).get("code") or "").strip()
    if not code.isdigit() or not (4 <= len(code) <= 8):
        return {"ok": False, "error": "验证码应为 4-8 位数字"}
    from pipeline import multipub
    f = Path(C.abs_path(cfg, multipub.SAU_DIR)) / "verify_code.txt"
    f.write_text(code, encoding="utf-8")
    return {"ok": True, "path": str(f)}


@app.post("/api/publish-all")
def publish_all(schedule: bool = False):
    """按每日限额把 ready 队列发完，自动匹配活动。
    schedule=true 时按 publish_slots 错峰定时发布。"""
    jid = _run_or_409("publish-all", lambda: _publish_all_job(schedule))
    return {"job_id": jid}


def _bili_activity_eligible(item: dict) -> bool:
    """B站活动资格的技术前提: 自制语义 + 非私密 + 本次发布目标里真有B站。
    copyright 的业务口径仍完全读现有配置, 不在这里替用户判断。"""
    return (uploader.effective_copyright(item, cfg) == 1
            and not multipub.is_private(item)
            and "bilibili" in uploader.required_platforms(item, cfg))


def _mission_priority_boosts(ready: list[dict]) -> dict[int, tuple[float, dict]]:
    """B站有奖活动廉价预估加权: 只抬发布顺序, 不决定是否参加。

    真正的参加活动仍在 uploader.publish 前走 missions.pick_mission(LLM语义判断)。
    这里不用 LLM 扫全库存——20 条 ready 每条几秒会把发布任务拖慢; 只把具体项目词
    双向命中的高置信候选提前, 泛词(赛事/游戏/体育)不算数, 防止 LOL 稿被 CS 活动抬序。
    """
    from pipeline import missions
    try:
        boost = float(C.get_setting(cfg, "publish_mission_boost", 0.15) or 0)
    except (TypeError, ValueError):
        boost = 0.15
    if boost <= 0 or not (cfg.get("missions") or {}).get("enabled", True):
        return {}
    ms = missions.fetch_missions(cfg)
    if not ms:
        return {}
    out = {}
    for it in ready:
        if not _bili_activity_eligible(it):
            continue
        m, _score = missions.keyword_match(cfg, it.get("line", ""), it, ms, specific=True)
        if m:
            out[it["id"]] = (boost * (2 if missions.is_rewarded(m) else 1), m)
    return out


def _publish_all_job(schedule: bool):
    limit = int(C.get_setting(cfg, "daily_upload_limit", 3))
    used_slots: set = set()
    results = []
    # 片库分集只手动上传(仅自己可见), 不进批量自动发布
    ready = [it for it in db.list_items(status="ready", limit=10 ** 6) if not it.get("series_id")]
    focus_set = set(downloader.focus_lines(cfg))
    if focus_set and downloader.focus_mode(cfg) == "exclusive":
        ready = [it for it in ready if (it.get("line") or "") in focus_set]
    # 复用下载打分+跨线轮转: 发布名额给质量最高的稿而非仅最新的,
    # ready积压深时每天3个名额始终投当前最优, 时效线也不会被单线吃满。
    # 聚焦模式先排聚焦线, 非聚焦稿只在聚焦库存清空后补位。
    ranked = downloader.rank_for_download(ready, cfg)
    boosts = _mission_priority_boosts(ranked)
    if boosts:
        ranked = sorted(ranked,
                        key=lambda it: downloader.select_score(it, cfg)
                        + (boosts.get(it["id"]) or (0, None))[0],
                        reverse=True)
        hit = "、".join(f"#{iid}→{(bm[1].get('name') or '')[:12]}"
                        for iid, bm in list(boosts.items())[:5])
        _job_log("publish-all", f"活动变现优先 {len(boosts)} 条: {hit}")
    # 活动候选要真正抢到时间窗: 在聚焦/非聚焦各自分区内置顶, 再对剩余库存跨线轮转。
    # 若直接进轮转, 日级 rotate 会把“优先”抹成线内优先; 但也不能让非聚焦活动稿
    # 反过来踩到聚焦库存前面——focus priority/exclusive 的经营语义优先级更高。
    rot = int(time.time() // 86400)
    focus_part, rest_part = downloader.partition_focus(ranked, cfg)

    def split_pins(seq):
        pin = [it for it in seq if it["id"] in boosts]
        rest = [it for it in seq if it["id"] not in boosts]
        return pin, rest

    pin_focus, rest_focus = split_pins(focus_part)
    pin_rest, rest_other = split_pins(rest_part)
    ready = (pin_focus
             + downloader.interleave_focus_first(rest_focus, cfg, rotate=rot)
             + pin_rest
             + downloader.interleave_focus_first(rest_other, cfg, rotate=rot))
    for n, item in enumerate(ready, 1):
        if db.published_today() >= limit:
            _job_log("publish-all", f"达到每日上限 {limit}，剩余留待明天")
            break
        try:
            jobctl.begin_item(item["id"], n, len(ready))
            if schedule and not item.get("dtime"):
                ts = _next_slot_ts(used_slots)
                if ts:
                    used_slots.add(ts)
                    db.update(item["id"], dtime=ts)
                    _job_log("publish-all",
                             f"#{item['id']} 定时 {time.strftime('%m-%d %H:%M', time.localtime(ts))}")
            _job_log("publish-all", f"发布 #{item['id']} {(item.get('title') or '')[:40]}")
            try:
                bvid = uploader.publish(item["id"], cfg, db)
                _job_log("publish-all", f"#{item['id']} 成功 → {bvid}")
                results.append({"id": item["id"], "bvid": bvid})
            except Exception as e:
                _job_log("publish-all", f"#{item['id']} 失败: {str(e)[:120]}")
                results.append({"id": item["id"], "error": str(e)[:200]})
        except jobctl.ItemSkipped:
            progress.clear(item["id"])
            _job_log_id(jobctl.current().job_id, f"#{item['id']} 已手动跳过本轮(留在待发布)")
            results.append({"id": item["id"], "skipped": True, "error": "手动跳过本轮"})
    return results


@app.get("/api/jobs")
def jobs():
    """最近任务(在跑的排前)。日志只带尾部 40 行, 全量看 /api/jobs/{id}。"""
    with JOBS_LOCK:
        rows = sorted(JOBS.values(), key=lambda j: (j["status"] != "running", -j["ts"]))[:50]
        return {"jobs": [_job_view(j) for j in rows]}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    """任务详情: 全量日志 + 结果 + 涉及条目。出了内存表的历史任务读落盘档案。"""
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if j:
            j = dict(j, log=list(j["log"]), log_t=list(j.get("log_t") or []))
    if not j:
        if not re.fullmatch(r"[0-9a-f]{8}", jid):
            raise HTTPException(404)
        try:
            j = json.loads((DATA_DIR / "job_details" / f"{jid}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(404)
    return _job_view(j, detail=True)


def _ctl_or_error(jid: str) -> jobctl.Ctl:
    with JOBS_LOCK:
        j, ctl = JOBS.get(jid), JOB_CTL.get(jid)
    if not j:
        raise HTTPException(404, "任务不存在")
    if j["status"] != "running" or ctl is None:
        raise HTTPException(409, "任务已结束")
    return ctl


@app.post("/api/jobs/{jid}/cancel")
def job_cancel(jid: str, body: dict = Body(default={})):
    """终止任务。默认安全终止: 下载/转写/烧录立即停, 正在上传的那条平台腿等它出结果再停;
    force=true 连上传进程一起杀(平台侧可能留半截稿件)。条目状态原样留队, 不记失败。"""
    ctl = _ctl_or_error(jid)
    force = bool((body or {}).get("force"))
    ctl.request_cancel(force=force)
    _job_log_id(jid, "收到强制终止请求" if force else
                "收到终止请求" + (", 等当前上传腿出结果后停止" if ctl.shield else ""))
    return {"ok": True, "force": force, "waiting_upload": bool(ctl.shield and not force)}


@app.post("/api/jobs/{jid}/skip-item")
def job_skip_item(jid: str):
    """批处理任务里跳过当前这一条(本轮不再处理它, 状态留队), 任务继续跑下一条。"""
    ctl = _ctl_or_error(jid)
    if not ctl.item or (ctl.item.get("total") or 0) <= 1:
        raise HTTPException(400, "该任务不是多条目批处理, 请直接终止")
    ctl.request_skip()
    _job_log_id(jid, f"收到跳过请求: #{ctl.item.get('id')}"
                + (", 等当前上传腿出结果后跳过" if ctl.shield else ""))
    return {"ok": True, "item": ctl.item}


def _job_log_id(jid: str, msg: str):
    """HTTP 线程往指定任务日志里记一行(不过检查点)。"""
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if j is not None:
            j["log"].append(msg)
            j.setdefault("log_t", []).append(int(time.time()))


@app.get("/api/tids")
def tids():
    p = ROOT / "config" / "tids.json"
    return json.loads(p.read_text(encoding="utf-8"))


@app.post("/api/verify")
def verify(max_age: int = 0):
    """核对已发稿件存活状态，下架/退回标出。默认立即全量复核。"""
    return {"results": uploader.verify_published(cfg, db, max_age=max_age)}



# ---------------- 发布运营闭环: 日历/数据回流/选题建议 ----------------

@app.get("/api/calendar")
def publish_calendar(start: int = 0, end: int = 0):
    """发布日历/队列: 定时稿(dtime)与已发布稿按时间归并, 前端做周视图/列表。"""
    now = int(time.time())
    start = start or now - 3 * 86400
    end = end or start + 21 * 86400
    rows = []
    for it in db.scheduled_items(start, end, limit=800):
        x = _decorate(it)
        x["extra_pub"] = _parse_json_field(it.get("extra_pub"), {})
        x["when"] = it.get("dtime") or it.get("published_at") or it.get("updated_at")
        rows.append(x)
    return {"items": rows, "start": start, "end": end}


def _metric_num(m: dict, *keys) -> float:
    for k in keys:
        try:
            return float(m.get(k) or 0)
        except (TypeError, ValueError):
            pass
    return 0.0


def _title_style(title: str) -> str:
    if re.search(r"[【\[]", title or ""):
        return "bracket"
    if re.search(r"[?？!！]", title or ""):
        return "question"
    if re.search(r"\d", title or ""):
        return "numeric"
    return "plain"


def analytics_rows() -> list[dict]:
    """每 item+platform 最新指标; 无 post_metrics 历史时兼容 items.stats 旧字段。"""
    latest = {(m["item_id"], m["platform"]): m["metrics"] for m in db.latest_metrics(5000)}
    rows = []
    for it in db.list_items(status="published", limit=5000):
        pairs = [(p, m) for (iid, p), m in latest.items() if iid == it["id"]]
        if not pairs and it.get("stats"):
            legacy = _parse_json_field(it.get("stats"), {})
            if legacy:
                pairs = [("bilibili", legacy)]
        for pid, m in pairs:
            view = _metric_num(m, "view", "views", "play")
            like = _metric_num(m, "like", "likes")
            engage = like + _metric_num(m, "coin") + _metric_num(m, "favorite", "collect") + \
                _metric_num(m, "reply", "comment") + _metric_num(m, "share")
            rows.append({"id": it["id"], "platform": pid, "line": it.get("line") or "",
                         "title": it.get("title") or it.get("orig_title") or "",
                         "title_style": _title_style(it.get("title") or ""),
                         "cover_style": "hook" if it.get("cover_text") else "plain",
                         "view": view, "like": like, "engage": engage,
                         "er": round(engage / view, 5) if view else 0,
                         "metrics": m, "published_at": it.get("published_at") or 0})
    return rows


def _agg(rows: list[dict], key: str) -> dict:
    out = {}
    for r in rows:
        k = r.get(key) or "unknown"
        a = out.setdefault(k, {"count": 0, "views": 0, "likes": 0, "engage": 0, "er_sum": 0.0})
        a["count"] += 1; a["views"] += int(r["view"]); a["likes"] += int(r["like"])
        a["engage"] += int(r["engage"]); a["er_sum"] += float(r["er"])
    for a in out.values():
        a["avg_view"] = round(a["views"] / max(1, a["count"]), 1)
        a["avg_er"] = round(a["er_sum"] / max(1, a["count"]), 5)
        a.pop("er_sum", None)
    return dict(sorted(out.items(), key=lambda kv: kv[1]["views"], reverse=True))


@app.get("/api/analytics/overview")
def analytics_overview():
    """运营总览: 平台/内容线/标题风格/封面风格表现对比 + top 稿件。"""
    rows = analytics_rows()
    top = sorted(rows, key=lambda r: (r["view"], r["er"]), reverse=True)[:30]
    return {"rows": rows[:500], "top": top,
            "by_platform": _agg(rows, "platform"), "by_line": _agg(rows, "line"),
            "by_title_style": _agg(rows, "title_style"), "by_cover_style": _agg(rows, "cover_style")}


_SUGGEST_CACHE: dict = {}

SUGGEST_SCHEMA = {"type": "object", "properties": {
    "suggestions": {"type": "array", "items": {"type": "string"}, "description": "5条可执行建议"}},
    "required": ["suggestions"]}


@app.get("/api/analytics/suggestions")
def analytics_suggestions():
    """基于已回流数据生成下周选题/标题/封面建议; LLM 不可用则规则兜底。"""
    rows = analytics_rows()
    cache_key = (len(rows), int(sum(r["view"] for r in rows)), int(sum(r["like"] for r in rows)))
    hit = _SUGGEST_CACHE.get(cache_key)
    if hit and time.time() - hit["t"] < 6 * 3600:
        return hit["payload"] | {"cached": True}
    aggs = {"by_platform": _agg(rows, "platform"), "by_line": _agg(rows, "line"),
            "by_title_style": _agg(rows, "title_style"), "by_cover_style": _agg(rows, "cover_style"),
            "top": sorted(rows, key=lambda r: r["view"], reverse=True)[:10]}
    fallback = []
    if aggs["by_line"]:
        best = next(iter(aggs["by_line"]))
        fallback.append(f"优先加做「{best}」内容线：当前总播放和均值领先")
    if aggs["by_title_style"]:
        ts = next(iter(aggs["by_title_style"]))
        label = {"bracket": "【看点】前缀式", "question": "疑问/冲突式", "numeric": "数字化", "plain": "自然陈述式"}.get(ts, ts)
        fallback.append(f"标题优先沿用表现最好的 {label} 结构, 同时每线保留1条对照组")
    if aggs["by_cover_style"].get("hook", {}).get("avg_er", 0) > aggs["by_cover_style"].get("plain", {}).get("avg_er", 0):
        fallback.append("带钩子字封面互动率更高, 下周继续压主标题+副标题; 注意每3条换措辞防审美疲劳")
    fallback += ["对 top 稿件做 30-60 秒二创切片, 复用已验证选题再分发",
                 "低效平台不要机械全量同步: 按平台文案版本改标题前10字和首行简介"]
    data = None
    try:
        from pipeline import llm
        if llm.is_enabled(cfg):
            data = llm.gen_json(
                cfg,
                "你是中文短视频矩阵运营分析师。只根据输入数据输出下周可执行建议, 不编造数据。",
                json.dumps(aggs, ensure_ascii=False)[:8000], SUGGEST_SCHEMA, timeout=90)
    except Exception:
        data = None
    sugg = [str(x)[:180] for x in (data or {}).get("suggestions", []) if str(x).strip()][:8]
    payload = {"suggestions": sugg or fallback[:5], "llm": bool(sugg), "sample_size": len(rows)}
    _SUGGEST_CACHE.clear(); _SUGGEST_CACHE[cache_key] = {"t": time.time(), "payload": payload}
    return payload


@app.post("/api/cleanup")
def cleanup(days: int = 7):
    """清理无效条目本地文件: 孤儿目录/skipped/failed 且超 days 天未动。"""
    return downloader.cleanup_stale(cfg, db, days)


@app.get("/api/missions")
def api_missions(refresh: bool = False):
    from pipeline import missions
    return {"missions": missions.fetch_missions(cfg, force=refresh)}


@app.get("/api/missions/opportunities")
def api_mission_opportunities(refresh: bool = False):
    """当前B站活动机会: 内容线相关活动 + ready库存的高置信候选。

    这里是运营雷达, 不决定是否参加；投稿前仍由 missions.pick_mission 做 LLM 复核。
    """
    from pipeline import missions
    if not (cfg.get("missions") or {}).get("enabled", True):
        return {"enabled": False, "activities": [], "matches": []}
    ms = missions.fetch_missions(cfg, force=refresh)
    unique, seen = [], set()
    for m in ms:
        mid = int(m.get("mission_id") or 0)
        if mid and mid not in seen:
            seen.add(mid)
            unique.append(m)
    match_cfg = (cfg.get("missions") or {}).get("match") or {}
    lines = downloader.focus_lines(cfg) or sorted(match_cfg)

    def strong_prefs(line: str) -> list[str]:
        return missions.strong_keywords(match_cfg.get(line) or [])

    acts = {}
    for m in unique:
        text = (m.get("name") or "") + (m.get("desc") or "")
        rel = [ln for ln in lines if any(kw in text for kw in strong_prefs(ln))]
        if not rel:
            continue
        mid = int(m.get("mission_id") or 0)
        acts[mid] = {"mission_id": mid, "name": m.get("name") or "",
                     "desc": m.get("desc") or "", "activity_text": m.get("activity_text") or "",
                     "rewarded": missions.is_rewarded(m), "lines": rel, "ready": []}

    matches = []
    ready = [it for it in db.list_items(status="ready", limit=10 ** 6) if not it.get("series_id")]
    for it in ready:
        if not _bili_activity_eligible(it):
            continue
        m, score = missions.keyword_match(cfg, it.get("line", ""), it, unique, specific=True)
        if not m:
            continue
        mid = int(m.get("mission_id") or 0)
        row = {"item_id": it["id"], "title": it.get("title") or it.get("orig_title") or "",
               "line": it.get("line") or "", "mission_id": mid,
               "mission_name": m.get("name") or "", "score": score,
               "rewarded": missions.is_rewarded(m)}
        matches.append(row)
        acts.setdefault(mid, {"mission_id": mid, "name": m.get("name") or "",
                              "desc": m.get("desc") or "", "activity_text": m.get("activity_text") or "",
                              "rewarded": missions.is_rewarded(m), "lines": [it.get("line") or ""],
                              "ready": []})
        acts[mid]["ready"].append({"id": it["id"], "title": row["title"], "line": row["line"]})
    ordered = sorted(acts.values(),
                     key=lambda a: (not a.get("rewarded"), -len(a.get("ready") or []), a.get("name") or ""))
    # 变现闭环不能只看"还能参加什么"：也要看见"已经参加了多少"。
    # 数据量本地很小, 直接扫 published 即可；mission_id=0 是未参加。
    now = int(time.time())
    def participated(it: dict) -> bool:
        if int(it.get("mission_id") or 0) <= 0:
            return False
        ep = _parse_json_field(it.get("extra_pub"), {})
        # mission_id 也可能被人工填上但B站腿未投/未成功; 只有B站确实发出才算已参与活动。
        return bool(it.get("bvid") or (ep.get("bilibili") or {}).get("ok"))

    mission_posts = [it for it in db.list_items(status="published", limit=10 ** 6)
                     if participated(it)]
    mission_posts.sort(key=lambda x: x.get("published_at") or x.get("updated_at") or 0, reverse=True)
    return {"enabled": True, "activities": ordered[:12], "matches": matches,
            "mission_published": len(mission_posts),
            "mission_published_7d": sum(1 for it in mission_posts
                                        if (it.get("published_at") or 0) >= now - 7 * 86400),
            "mission_recent": [{"item_id": it["id"], "title": it.get("title") or "",
                                "mission_id": int(it.get("mission_id") or 0),
                                "bvid": it.get("bvid") or "",
                                "published_at": it.get("published_at") or 0}
                               for it in mission_posts[:5]],
            "fetched": len(unique), "generated_at": now}


@app.get("/api/sources")
def sources():
    try:
        health = json.loads((DATA_DIR / "source_health.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        health = {}

    def _health(name: str):
        h = health.get(name)
        if isinstance(h, dict) and not h.get("note") and "休渔" in str(h.get("error") or ""):
            # 老版本把调度休渔误写进 error。兼容已有健康档案: 展示/统计都按休渔, 不当源故障。
            h = dict(h)
            h["note"] = h.pop("error")
        return h

    return {"sources": [
        {**{k: s.get(k) for k in ("name", "line", "kind", "url", "tid",
                                  "category", "limit", "subtitle",
                                  "language_cost", "min_height", "max_height")},
         "enabled": s.get("enabled", True),
         "health": _health(s["name"])}
        for s in cfg.get("sources", [])]}


def _persist_sources():
    """当前生效源列表写回 sources.yaml。不走进覆盖层——列表型数据进 overrides 会形成快照,
    永久遮蔽 sources.yaml 的后续手工编辑(实测坑过: UI加源后 yaml 新源全部不生效)。"""
    path = C.DEFAULT_CONFIG
    try:
        base = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        base = {}
    base["sources"] = cfg.get("sources", [])
    path.write_text(yaml.safe_dump(base, allow_unicode=True, sort_keys=False), encoding="utf-8")


@app.post("/api/sources")
def add_source(s: dict = Body(...)):
    name = str(s.get("name") or "").strip()
    if not re.match(r"^[\w.-]{1,40}$", name):
        raise HTTPException(400, "name 仅允许字母/数字/_/./-, ≤40字符")
    if C.get_source(cfg, name):
        raise HTTPException(400, f"源 {name} 已存在")
    kind = s.get("kind") or "channel"
    if kind not in ("channel", "search", "douyin", "rss"):
        raise HTTPException(400, "kind 须为 channel/search/douyin/rss")
    line = s.get("line") or ""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", line):
        raise HTTPException(400, "line 须为小写字母/数字/_/- 的自定义内容线名, ≤20字符")
    url = str(s.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "url 必填")
    if kind in ("channel", "douyin", "rss") and not re.match(r"^https?://[\w.-]+", url):
        raise HTTPException(400, f"{kind} 源 url 须为 http(s):// 链接")
    if kind == "douyin":
        from pipeline import douyin_src
        if not douyin_src.is_douyin_url(url):
            raise HTTPException(400, "douyin 源 url 须为 douyin.com 链接")
    if kind == "search" and not re.match(r"^ytsearch\d*:", url):
        raise HTTPException(400, "search 源 url 须为 ytsearch[数量]:关键词")
    if s.get("subtitle") not in (None, "", "always", "auto", "subs_only", "never"):
        raise HTTPException(400, "subtitle 须为 always/auto/subs_only/never")
    if s.get("language_cost") not in (None, "", "low", "medium", "high"):
        raise HTTPException(400, "language_cost 须为 low/medium/high")
    src = {"name": name, "kind": kind, "url": url,
           "line": s["line"], "enabled": True}
    for k in ("tid", "limit", "min_height", "max_height"):
        if s.get(k) not in (None, ""):
            try:
                src[k] = int(s[k])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} 须为整数")
            if src[k] < 0:
                raise HTTPException(400, f"{k} 不能为负数")
    effective_max = src.get("max_height") or C.get_setting(cfg, "max_height", 1080)
    if src.get("min_height") and effective_max and src["min_height"] > int(effective_max):
        raise HTTPException(400, "min_height 不能大于生效清晰度上限")
    for k in ("category", "subtitle", "language_cost"):
        if s.get(k) not in (None, ""):
            src[k] = s[k]
    if kind == "rss":
        for k in ("keyword_include", "keyword_blacklist"):
            if isinstance(s.get(k), str):
                src[k] = [x.strip() for x in re.split(r"[,，]", s[k]) if x.strip()]
            elif isinstance(s.get(k), list):
                src[k] = [str(x).strip() for x in s[k] if str(x).strip()][:20]
        for k in ("min_duration", "max_duration"):
            if s.get(k) not in (None, ""):
                try:
                    src[k] = max(0, int(s[k]))
                except (TypeError, ValueError):
                    raise HTTPException(400, f"{k} 须为整数秒")
    with CFG_LOCK:
        if C.get_source(cfg, name):     # 并发添加必须在同一临界区复查
            raise HTTPException(400, f"源 {name} 已存在")
        cfg.setdefault("sources", []).append(src)
        _persist_sources()
    return {"ok": True}


@app.post("/api/sources/{name}/toggle")
def toggle_source(name: str, enabled: bool = True):
    with CFG_LOCK:
        src = C.get_source(cfg, name)
        if not src:
            raise HTTPException(404)
        src["enabled"] = bool(enabled)
        _persist_sources()
        return {"ok": True, "enabled": src["enabled"]}


@app.delete("/api/sources/{name}")
def delete_source(name: str):
    with CFG_LOCK:
        before = len(cfg.get("sources", []))
        cfg["sources"] = [s for s in cfg.get("sources", []) if s.get("name") != name]
        if len(cfg["sources"]) == before:
            raise HTTPException(404)
        _persist_sources()
    return {"ok": True}


# UI 可编辑配置白名单: {段: {键: 类型}}。覆盖层持久化+内存热更新, 不重启生效。
SETTINGS_SCHEMA = {
    "settings": {
        "proxy": str, "cookies_file": str, "cookies_browser": str, "max_height": int, "poll_limit": int,
        "per_source_poll_cap": int, "poll_line_queue_cap": int, "poll_queue_cap": int, "daily_upload_limit": int,
        "daily_download_limit": int, "download_ready_cap": int, "download_ready_gb": float,
        "default_copyright": int,
        "focus_lines": list, "focus_mode": str,
        "focus_core_lines": list, "focus_core_weight": int,
        "prefer_high_fps": bool,
        "download_mix_lines": bool, "trim_black_intro": bool, "platform_meta_auto": bool,
        "auto_poll_interval_min": int, "auto_workdays_only": bool,
        "auto_download_after_poll": bool, "delete_after_publish": bool,
        "publish_slots": list, "min_free_gb": int,
        "precheck_before_download": bool, "biliup_bin": str,
        "biliup_cookie": str, "download_dir": str, "archive_file": str,
        "stale_days": int, "publish_slot_gap_h": int,
        "precheck_threshold": float, "precheck_autoskip": float, "select_w_popularity": float,
           "select_w_duration": float, "select_w_audience": float, "select_w_recency": float,
           "recency_half_life_h": int, "publish_mission_boost": float,
        "commentary_filter_lines": list,    # 标题级解说向硬过滤生效线; ["*"] 表示全部内容线
        "commentary_keywords": list,        # 可覆盖默认解说向关键词(分析/复盘/访谈/纪录片等)
        "submit_api": str, "tencent_content_label": str,
        "cover_hook_text": bool, "cover_strict": bool, "cover_settle_s": float,
        "sau_upload_min_mb_s": float,       # sau 大文件上传预算的保守速率(MB/s)
        "sau_upload_timeout_cap_s": int,    # sau 单平台腿超时上限(秒)
        "cover_line_policy": dict,          # {线slug: auto|plain|manual}
        "watermark_enabled": bool,          # 总开关: 关掉时源上配 watermark 也不执行
        "sponsorblock": str,                # off(默认)|remove(切掉)|mark(只标章节) SponsorBlock 净片, 仅 YouTube
        "sponsorblock_cats": list,          # 切掉类别, 默认 sponsor/selfpromo/interaction/intro/outro
        "sau_headed_platforms": list,       # 服务级有头浏览器名单(高级兜底; 优先用平台级 headed)
        "idle_window": str, "ready_stale_days": int, "cleanup_stale_days": int,
           "ready_stale_by_line": dict,                 # "HH:MM-HH:MM" 闲时窗, 自动下载只在窗内跑
        "douyin_cookie": str,               # 抖音主页订阅源用; 单条链接不需要
        "series_keep_files": bool,          # 片库分集上传后保留本地文件(默认 true, 不受 delete_after_publish 影响)
        "notify": dict,                     # 多渠道推送 {bark,ntfy,telegram_*,dingtalk,xizhi,pushplus,email}
        "line_icons": dict},                 # {线slug: ["emoji","显示名"]}, 前端图标映射
    "extra_platforms": {"*": dict},   # 任意 sau 平台: {平台id: {enabled,account,cover,offset_min,headed,declaration}}
    "missions": {"enabled": bool, "llm": bool, "match": dict},
    "collections": {                        # 多平台合集归集
        "enabled": bool,                    # 总开关(默认开): 关掉则发布时不归集不挂载
        "line_fallback": bool,              # 无规则/前缀命中时是否用线名兜底成合集(默认开)
        "rules": dict},                     # {合集名: {keywords[], exclude[]}} 键序=优先级
    "dub": {
        "enabled": bool, "mode": str, "backend": str, "voice": str,
        "speed": float, "pitch": int, "bg_volume": float, "max_speed": float,
        "lines": dict, "mute_orig": bool,
        "minimax_key_env": str, "minimax_model": str, "minimax_url": str,
        "doubao_appid_env": str, "doubao_token_env": str,
        "doubao_url": str, "doubao_cluster": str},
    "subtitles": {
        "enabled": bool, "whisper_model": str, "whisper_device": str,
        "whisper_profile": str,             # eco|balanced|performance 资源策略
        "burn": bool, "burn_crf": int, "font_size": int, "margin_v": int, "policy": dict},
    "llm": {
        "enabled": bool, "backend": str, "model": str, "timeout": int,
        "base_url": str, "api_key_env": str, "line_styles": dict,
        "line_glossaries": dict,
        "profiles": dict},                  # 按任务接模型 {translate|search: {backend,model,base_url,api_key,api_key_env}}
    "finder": {                             # 片库搜索中台
        "providers": dict,                  # {名字: {kind: torznab|ytdlp|http, url, api_key, enabled, ...}}
        "aria_rpc": str, "aria_secret": str,   # 磁力/种子下载后端
        "llm_expand": bool,                 # 搜索前用 LLM 把片名扩成原名/英文名
        "fetch_timeout_h": int,
        "follow_interval_h": int,           # 追更检查间隔(小时), 默认 6, 0=关
        "follow_max": int,                  # 每部剧每次最多下几集, 默认 3
        "tmdb_key": str},                   # TMDB API key(可空): 配了资料匹配先查 TMDB
    "blacklist": {"uploaders": list, "keywords": list},
}

_SECRET_KEYS = {"api_key", "aria_secret", "tmdb_key"}
_MASK = "***"

# 配置取值边界: 类型检查只保证"能解析", 这里保证"在系统语义内有意义"。
# 目标不是限制高级用户手写 yaml, 而是拦住 UI/API 误输入造成的静默停摆或资源失控。
_INT_RANGES = {
    ("settings", "max_height"): (360, 4320),
    ("settings", "poll_limit"): (1, 30),
    ("settings", "per_source_poll_cap"): (1, 50),
    ("settings", "poll_line_queue_cap"): (0, 20),
    ("settings", "poll_queue_cap"): (0, 200),
    ("settings", "daily_upload_limit"): (0, 10),
    ("settings", "daily_download_limit"): (0, 30),
    ("settings", "download_ready_cap"): (0, 200),
    ("settings", "cleanup_stale_days"): (0, 60),
    ("settings", "min_free_gb"): (0, 200),
    ("settings", "stale_days"): (0, 60),
    ("settings", "ready_stale_days"): (0, 60),
    ("settings", "publish_slot_gap_h"): (0, 12),
    ("settings", "sau_upload_timeout_cap_s"): (1800, 21600),
    ("settings", "recency_half_life_h"): (1, 4320),
    ("settings", "focus_core_weight"): (1, 4),
    ("subtitles", "burn_crf"): (16, 28),
    ("subtitles", "font_size"): (0, 120),
    ("subtitles", "margin_v"): (0, 200),
    ("llm", "timeout"): (10, 600),
    ("dub", "pitch"): (-50, 50),
    ("finder", "fetch_timeout_h"): (1, 168),
    ("finder", "follow_interval_h"): (0, 72),
    ("finder", "follow_max"): (1, 10),
}
_FLOAT_RANGES = {
    ("settings", "precheck_threshold"): (0.50, 0.98),
    ("settings", "precheck_autoskip"): (0.50, 0.99),
    ("settings", "select_w_popularity"): (0.0, 1.0),
    ("settings", "select_w_duration"): (0.0, 1.0),
    ("settings", "select_w_audience"): (0.0, 1.0),
    ("settings", "select_w_recency"): (0.0, 1.0),
    ("settings", "publish_mission_boost"): (0.0, 1.0),
    ("settings", "cover_settle_s"): (0.0, 30.0),
    ("settings", "sau_upload_min_mb_s"): (0.3, 50.0),
    ("settings", "download_ready_gb"): (0.0, 200.0),
    ("dub", "speed"): (0.5, 2.0),
    ("dub", "max_speed"): (1.0, 3.0),
}
_ENUM_VALUES = {
    ("settings", "submit_api"): {"app", "web"},
    ("settings", "focus_mode"): {"priority", "exclusive"},
    ("settings", "sponsorblock"): {"off", "remove", "mark", ""},
    ("subtitles", "whisper_device"): {"cpu", "mps", "cuda", "auto"},
    ("subtitles", "whisper_profile"): {"eco", "balanced", "performance"},
    ("dub", "mode"): {"subtitle", "commentary"},
    ("dub", "backend"): {"edge", "minimax", "doubao", "kokoro"},
    ("llm", "backend"): {"kscc", "api"},
}


def _validate_config_value(sec: str, k: str, v):
    """标量/列表键的领域边界校验; dict 型键在各自合并分支里做结构校验。"""
    if isinstance(v, bool) or v is None:
        return
    key = (sec, k)
    if key in _INT_RANGES and isinstance(v, int):
        lo, hi = _INT_RANGES[key]
        if not lo <= v <= hi:
            raise ValueError(f"须在 {lo}~{hi} 之间")
    if key in _FLOAT_RANGES and isinstance(v, (int, float)):
        lo, hi = _FLOAT_RANGES[key]
        if not lo <= float(v) <= hi:
            raise ValueError(f"须在 {lo:g}~{hi:g} 之间")
    if key in _ENUM_VALUES and isinstance(v, str):
        if v not in _ENUM_VALUES[key]:
            raise ValueError(f"可选值: {'/'.join(sorted(x for x in _ENUM_VALUES[key] if x))}")
    if key == ("settings", "auto_poll_interval_min") and isinstance(v, int):
        if v and not 30 <= v <= 1440:
            raise ValueError("须为 0(关闭)或 30~1440 分钟")
    if key == ("settings", "idle_window") and isinstance(v, str) and v.strip():
        m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", v.strip())
        if not m or not (int(m.group(1)) < 24 and int(m.group(3)) < 24
                         and int(m.group(2)) < 60 and int(m.group(4)) < 60):
            raise ValueError("格式须为 HH:MM-HH:MM")
    if key == ("settings", "publish_slots") and isinstance(v, list):
        if len(v) > 8 or len(set(v)) != len(v):
            raise ValueError("定时档位须去重且不超过 8 个")
        for slot in v:
            if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", slot):
                raise ValueError(f"定时档位须为 HH:MM: {slot!r}")
    if key == ("settings", "commentary_filter_lines") and isinstance(v, list):
        for ln in v:
            if ln != "*" and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", ln):
                raise ValueError(f"内容线名非法: {ln!r}")
    if key in (("settings", "focus_lines"), ("settings", "focus_core_lines")) and isinstance(v, list):
        if len(v) > 40:
            raise ValueError("内容线最多 40 条")
        for ln in v:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", str(ln)):
                raise ValueError(f"内容线名非法: {ln!r}")
    if key == ("settings", "sponsorblock_cats") and isinstance(v, list):
        allowed = {"sponsor", "selfpromo", "interaction", "intro", "outro", "preview", "filler", "music_offtopic"}
        bad = [x for x in v if x not in allowed]
        if bad:
            raise ValueError(f"未知 SponsorBlock 类别: {bad}")
    if key == ("settings", "sau_headed_platforms") and isinstance(v, list):
        for pid in v:
            if err := multipub.valid_platform_id(pid):
                raise ValueError(f"平台id非法: {pid!r} ({err})")
    if key == ("settings", "ready_stale_by_line") and isinstance(v, dict):
        for ln, days in v.items():
            if not isinstance(days, (int, float)) or not 0 <= int(days) <= 60:
                raise ValueError("ready_stale_by_line 天数须在 0~60 之间")


def _mask_secret(sec: str, k: str, v):
    """回显脱敏: 代理里的 user:pass@ → ***@; 模型/搜索源密钥 → ***; 空/无凭据原样。"""
    if isinstance(v, str) and "://" in v and "@" in v:
        return re.sub(r"://[^/@]+@", "://***@", v)
    if k in _SECRET_KEYS and v:
        return _MASK
    if isinstance(v, dict):
        return {kk: _mask_secret(sec, kk, vv) for kk, vv in v.items()}
    return v


def _is_masked_value(v) -> bool:
    return isinstance(v, str) and ("***@" in v or v == _MASK)


def _merge_keyed(cur: dict, new: dict):
    """两层字典(名字→字段)的合并: 回显的掩码值不写回; 条目传 null = 删除。"""
    for name, fields in new.items():
        if fields is None:
            cur.pop(name, None)
        elif isinstance(fields, dict):
            cur.setdefault(name, {}).update(
                {k: v for k, v in fields.items() if not _is_masked_value(v)})


_PATCH_UNCHANGED = object()


def _sparse_diff(old, new):
    """两个字典有效配置的稀疏差异: 删除写 null, 未变字段省略。
    用「实际生效的归一化结果」而不是原始输入生成 overrides 补丁,
    避免非法/被过滤字段绕过运行期校验落盘。"""
    if old == new:
        return _PATCH_UNCHANGED
    if not (isinstance(old, dict) and isinstance(new, dict)):
        return copy.deepcopy(new)
    out = {}
    for k in old:
        if k not in new:
            out[k] = None
    for k, nv in new.items():
        if k not in old:
            out[k] = copy.deepcopy(nv)
            continue
        d = _sparse_diff(old[k], nv)
        if d is not _PATCH_UNCHANGED:
            out[k] = d
    return out


def _drop_masked(obj):
    """递归移除回显掩码, 供稀疏补丁落盘。运行配置合并在 _merge_keyed 已跳过掩码;
    若把 "***" 原样写进 overrides, 重启后掩码会变成真实密钥值。"""
    if isinstance(obj, dict):
        return {k: _drop_masked(v) for k, v in obj.items()
                if not _is_masked_value(v)}
    if isinstance(obj, list):
        return [_drop_masked(v) for v in obj]
    return obj


@app.get("/api/settings")
def get_settings():
    out = {}
    for sec, keys in SETTINGS_SCHEMA.items():
        if "*" in keys:                       # 通配段: 整个 dict 原样回显
            out[sec] = cfg.get(sec) or {}
        else:
            out[sec] = {k: _mask_secret(sec, k, (cfg.get(sec) or {}).get(k))
                        for k in keys}
    return out


@app.put("/api/settings")
def put_settings(body: dict = Body(...)):
    # 两个并发 PUT 若各自基于旧快照深拷贝, 后提交者会把先提交者的内存改动覆盖掉
    # (overrides 磁盘合并却仍含两者, 造成重启前后不一致)。整批校验+落盘+换引用串行化。
    with CFG_LOCK:
        return _put_settings_impl(body)


def _put_settings_impl(body: dict = Body(...)):
    global cfg
    # cookies_browser 先整体预检: 批量 PUT 中它非法时不能已把前面键热应用进内存。
    for sec, fields in (body or {}).items():
        if (sec == "settings" and isinstance(fields, dict)
                and fields.get("cookies_browser") not in (None, "", _MASK)):
            try:
                downloader._cookies_browser_spec(str(fields["cookies_browser"]))
            except ValueError as e:
                raise HTTPException(400, f"settings.cookies_browser 类型错误: {e}")
    work_cfg = copy.deepcopy(cfg)       # 先验完一整批再热提交: 非法批不能半落内存半不落盘
    pending = {}
    applied = {}
    reset_keys = []                     # null = 删除该项 override, 回退 yaml/程序默认
    base_cfg = None
    for sec, fields in (body or {}).items():
        schema = SETTINGS_SCHEMA.get(sec)
        if not schema or not isinstance(fields, dict):
            continue
        if not isinstance(work_cfg.get(sec), dict):
            work_cfg[sec] = {}          # 手写 yaml 把段落写成标量时, 设置页保存不能 500
        for k, v in fields.items():
            typ = schema.get(k, schema.get("*"))   # "*" 通配: 任意键按该类型收
            patch = None                           # dict 键持久化用稀疏补丁(含 null 删除符), 不快照整表
            if typ is None:
                continue
            if sec == "extra_platforms":
                # 平台 id 会拼进 cookie 文件名/subprocess 参数 → 强制 slug+拒保留字
                if err := multipub.valid_platform_id(k):
                    raise HTTPException(400, err)
            if isinstance(v, str) and ("***@" in v or v == _MASK):
                continue            # 回显的掩码值不写回
            if v is None:
                # null 是「恢复默认/删除覆盖」: overrides 只能覆盖不能表达删除,
                # 所以这里显式删掉覆盖键; 若 yaml 基础层本来写了值, 回退到 yaml 值而不是程序缺省。
                # dict 型键同样适用: 整个 map 传 null = 删除该 map 的 override(extra_platforms 可借此删自定义平台)。
                if base_cfg is None:
                    base_cfg = C.load_base_config()
                target = work_cfg.setdefault(sec, {})
                if not isinstance(target, dict):
                    target = work_cfg[sec] = {}
                base_sec = base_cfg.get(sec) if isinstance(base_cfg.get(sec), dict) else {}
                if k in base_sec:
                    target[k] = copy.deepcopy(base_sec[k])
                else:
                    target.pop(k, None)
                reset_keys.append((sec, k))
                applied[f"{sec}.{k}"] = None
                continue
            try:
                if typ is bool:
                    if isinstance(v, str):          # "false"→True 陷阱
                        v = v.strip().lower() in ("1", "true", "yes", "on")
                    else:
                        v = bool(v)
                elif typ is int:
                    v = int(v)
                    if v < 0 and not (sec == "dub" and k == "pitch"):
                        raise ValueError("不能为负数")
                    if k == "default_copyright" and v not in (1, 2):
                        raise ValueError("default_copyright 须为 1 或 2")
                elif typ is float:
                    v = float(v)
                    # 允许 >1 的键按名放行(语速/压缩比/等待秒数); 其余仍是比例语义
                    if k in ("speed", "max_speed", "cover_settle_s", "sau_upload_min_mb_s",
                             "download_ready_gb"):
                        hi = 200 if k == "download_ready_gb" else 100
                        if v < 0 or v > hi:
                            raise ValueError(f"须在 0~{hi} 之间")
                    elif v < 0 or v > 1:
                        raise ValueError("须在 0~1 之间")
                elif typ is list:
                    if not isinstance(v, list):
                        v = [x for x in str(v).split(",") if x.strip()]
                    v = [str(x).strip() for x in v if str(x).strip()]
                    if sec == "settings" and k == "commentary_keywords":
                        for x in v:
                            if len(x) > 160:
                                raise ValueError("单个解说向关键词不能超过160字符")
                            if x.lower().startswith("re:"):
                                try:
                                    re.compile(x[3:])   # 非法正则在这里直接 400, 不进轮询链
                                except re.error as exc:
                                    raise ValueError(f"非法正则 {x!r}: {exc}") from exc
                elif typ is dict:
                    if not isinstance(v, dict):
                        raise ValueError("not a dict")
                    # 嵌套配置按键深合并(保留未提交的字段, 如 account/policy 其他键)
                    cur = work_cfg.setdefault(sec, {}).setdefault(k, {})
                    if not isinstance(cur, dict):
                        cur = work_cfg[sec][k] = {}
                    before = copy.deepcopy(cur)
                    if sec == "extra_platforms":
                        # v 是该平台的字段字典 {enabled?, account?, cover?,
                        # offset_min?, headed?, declaration?};
                        # account 拼进 cookie 文件名 → 校验 slug
                        acct = v.get("account")
                        if acct is not None and not re.fullmatch(
                                r"[a-zA-Z0-9_-]{1,30}", str(acct)):
                            raise HTTPException(
                                400, f"extra_platforms.{k}.account 非法: {acct!r}")
                        if v.get("cover") is not None and \
                                v["cover"] not in ("file", "auto"):
                            raise HTTPException(
                                400, f"extra_platforms.{k}.cover 非法: {v['cover']!r}")
                        if v.get("offset_min") is not None:
                            try:
                                v["offset_min"] = max(0, int(v["offset_min"]))
                            except (TypeError, ValueError):
                                raise HTTPException(
                                    400, f"extra_platforms.{k}.offset_min 非法")
                        if v.get("declare_original") is not None and \
                                v["declare_original"] not in ("auto", "always", "never"):
                            raise HTTPException(
                                400, f"extra_platforms.{k}.declare_original 非法: {v['declare_original']!r}")
                        cur.update({kk: v[kk] for kk in (
                            "enabled", "account", "cover", "offset_min",
                            "headed", "declaration", "declare_original") if kk in v})
                    elif k == "cover_line_policy":
                        for pk, pv in v.items():
                            if pv is None:                 # 设置页删行 → 显式 null 删除
                                cur.pop(str(pk), None)
                                continue
                            if pv not in downloader.COVER_POLICIES:
                                raise HTTPException(
                                    400, f"cover_line_policy.{pk} 非法: {pv!r}"
                                         f"(可选 {'/'.join(downloader.COVER_POLICIES)})")
                            cur[str(pk)] = pv
                    elif sec == "subtitles" and k == "policy":
                        for pk, pv in v.items():
                            if pv is None:
                                cur.pop(pk, None)
                            elif pv in ("always", "auto", "subs_only", "never"):
                                cur[pk] = pv
                    elif sec == "missions" and k == "match":
                        # 活动词表必须保持 线slug→关键词数组; 字符串会被 Python 按字符遍历,
                        # 一个字符的"关键词"会把活动匹配污染成全命中。
                        for ln, kws in v.items():
                            if kws is None:
                                cur.pop(str(ln), None)
                                continue
                            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,29}", str(ln)):
                                raise HTTPException(400, f"missions.match 线名非法: {ln!r}")
                            if not isinstance(kws, list):
                                raise HTTPException(400, f"missions.match.{ln} 必须是关键词数组")
                            arr = [str(x).strip() for x in kws if str(x).strip()]
                            if any(len(x) > 60 for x in arr):
                                raise HTTPException(400, f"missions.match.{ln} 单个关键词不能超过60字符")
                            cur[str(ln)] = arr
                    elif sec == "llm" and k == "profiles":
                        from pipeline import llm as _llm
                        bad = set(v) - set(_llm.TASKS)
                        if bad:
                            raise HTTPException(400, f"llm.profiles 未知任务: {sorted(bad)}(可选 {'/'.join(_llm.TASKS)})")
                        _merge_keyed(cur, v)
                    elif sec == "finder" and k == "providers":
                        from pipeline import finder as _finder
                        for pn, pc in v.items():
                            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,29}", str(pn)):
                                raise HTTPException(400, f"搜索源名字须为小写字母/数字/_/-: {pn!r}")
                            if pc is None:
                                continue
                            kind = (pc or {}).get("kind") or (cur.get(pn) or {}).get("kind")
                            if not isinstance(pc, dict) or kind not in _finder.KINDS:
                                raise HTTPException(400, f"finder.providers.{pn}.kind 须为 {'/'.join(_finder.KINDS)}")
                            url = pc.get("url") or (cur.get(pn) or {}).get("url") or ""
                            if kind != "ytdlp" and not re.match(r"https?://", str(url)):
                                raise HTTPException(400, f"finder.providers.{pn}.url 须为 http(s) 地址")
                        _merge_keyed(cur, v)
                    else:
                        # map 型配置仍是合并语义(兼容 API 局部更新), 但 null 是显式删除;
                        # 前端编辑整表时会对被移除的旧键补 null, 否则删掉的内容永远复活。
                        for dk, dv in v.items():
                            if dv is None:
                                cur.pop(dk, None)
                            elif not _is_masked_value(dv):       # 回显掩码保留现值, 不写坏运行配置
                                cur[dk] = dv
                    diff = _sparse_diff(before, cur)
                    patch = _drop_masked(diff if diff is not _PATCH_UNCHANGED else {})
                    v = cur
                if sec == "settings" and k == "cookies_browser" and v:
                    downloader._cookies_browser_spec(str(v))
                _validate_config_value(sec, k, v)
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, f"{sec}.{k} 取值非法: {exc}") from exc
            work_cfg.setdefault(sec, {})[k] = v   # 先写工作副本, 全批验完再一次热提交
            if patch:                   # 空 diff(比如重复保存)不必在 overrides 留空壳
                pending.setdefault(sec, {})[k] = patch
            elif patch is None:
                pending.setdefault(sec, {})[k] = v
            applied[f"{sec}.{k}"] = _mask_secret(sec, k, v)

    # 跨字段逻辑约束: 单键合法不代表组合有意义。
    st = work_cfg.get("settings") or {}
    try:
        th = float(st.get("precheck_threshold", 0.72))
        skip = float(st.get("precheck_autoskip", 0.85))
        if skip < th:
            raise HTTPException(400, "settings.precheck_autoskip 不能低于 precheck_threshold")
        weights = [float(st.get(k, d)) for k, d in (
            ("select_w_popularity", 0.45), ("select_w_duration", 0.25), ("select_w_audience", 0.30))]
        if sum(max(0.0, w) for w in weights) <= 0:
            raise HTTPException(400, "select_w_* 三项权重不能同时为 0")
    except (TypeError, ValueError):
        raise HTTPException(400, "settings 数值配置类型非法")

    def _persist(o):
        for sec, key in reset_keys:
            if isinstance(o.get(sec), dict):
                o[sec].pop(key, None)
        for sec, fields in pending.items():
            # dict 键也是稀疏补丁: null 删除符先保留在补丁存储里, 重载时由
            # config._deep_merge 展开; 避免把当时整份合并结果快照进 overrides
            if not isinstance(o.get(sec), dict):
                o[sec] = {}             # 手改坏的 overrides 也不能让设置保存 500
            C.merge_patch(o[sec], fields)
    C.update_overrides(_persist)          # 先落盘成功再热提交; 任一步失败都不留半截内存配置
    with CFG_LOCK:
        # settings 走原子换引用, 源列表则由源端点原地增删。快照期间发生的源变更
        # 必须在换引用前重新并进来, 否则已写进 sources.yaml 的源会从内存里消失到重启。
        work_cfg["sources"] = copy.deepcopy(cfg.get("sources", []))
        cfg = work_cfg                    # 运行中任务继续用旧快照, 新任务用新配置
    return {"ok": True, "applied": applied}


@app.post("/api/notify/test")
def notify_test():
    """按当前 settings.notify 发一条测试推送, 返回 {渠道: 成功数}(空=没配渠道)。"""
    from pipeline import notify
    return {"sent": notify.push(cfg, "Video Hub 测试通知",
                                "收到这条说明推送渠道配置正确。")}


@app.get("/api/job-history")
def jobs_history(limit: int = 30):
    """持久化任务历史: data/jobs.log 尾部，重启/跨天可见。"""
    rows = []
    try:
        for line in (DATA_DIR / "jobs.log").read_text(
                encoding="utf-8").splitlines()[-max(1, min(limit, 200)):]:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return {"history": rows[::-1]}


@app.post("/api/reconcile")
def api_reconcile():
    """手动调和: 清理 published 残留文件 / 报告 downloaded 中途态。"""
    return _reconcile()


def _metrics_scheduler():
    """B站稿件指标周期快照(与存活校验解耦): 启动5分钟后首采, 之后每2小时一轮。
    30天窗口外的老稿自动停止追踪。其余平台(sau)暂未回传帖子id, 暂无法采集。"""
    time.sleep(300)                       # 启动先稳一会, 避开启动调和期
    while True:
        try:
            got = uploader.collect_bili_metrics(cfg, db)
            if got:
                log.info("metrics: 采集 %d 篇B站稿件快照", len(got))
        except Exception:
            log.exception("metrics collect failed")
        time.sleep(2 * 3600)


def _follow_interval_hours(cfg: dict) -> int:
    try:
        hours = (cfg.get("finder") or {}).get("follow_interval_h")
        return 6 if hours is None else int(hours)
    except (TypeError, ValueError):
        return 6


def _follow_scheduler():
    """追更调度: 每 follow_interval_h(默认 6, 0=关)小时把开了追更的剧检查一遍。
    属于自动下载——只在闲时窗内跑; 有别的下载在跑就让这一轮, 下轮再来。
    睡眠中也按当前配置重算到期点, 改间隔不用等上一个长间隔睡完。"""
    time.sleep(240)
    first = True
    cycle_start = time.time()
    while True:
        now = time.time()
        hours = _follow_interval_hours(cfg)
        if hours <= 0:
            cycle_start = now
            first = True                     # 重新开启时下一轮立即补跑(沿用旧调度语义)
            time.sleep(10)
            continue
        deadline = now if first else cycle_start + hours * 3600
        if now < deadline:
            time.sleep(min(10, max(1, deadline - now)))   # 墙钟到点制, 系统睡眠唤醒后不整轮推迟
            continue
        try:
            from pipeline import finder
            sids = [s["id"] for s in db.list_series() if s.get("follow")]
            if sids and finder.providers(cfg) and downloader.idle_window_open(cfg):
                if _running_job("download"):
                    log.info("follow: 有下载任务在跑, 本轮跳过")
                else:
                    try:
                        run_job("fetch:follow", lambda: _follow_job(sids, "fetch:follow"))
                    except JobBusy:
                        log.info("follow: 有追更/片库下载任务在跑, 本轮跳过")
        except Exception:
            log.exception("follow scheduler failed")
        finally:
            cycle_start = time.time()
            first = False


def _poll_cycle_due(cfg: dict, cycle_start: float, first: bool) -> float:
    """本轮 poll 到期时刻( epoch 秒 ); 0=自动轮询关闭。
    first 沿用启动补跑语义(2分钟); 之后按当前 auto_poll_interval_min。"""
    try:
        interval = int(C.get_setting(cfg, "auto_poll_interval_min", 0) or 0)
    except (TypeError, ValueError):
        interval = 0
    if interval <= 0:
        return 0
    return cycle_start + (120 if first else interval * 60)


def _scheduler():
    """常驻调度器：按配置间隔自动轮询(可选连带下载)，实现无人值守。
    睡眠中每 <=5 秒重读内存配置并重算到期点: 改轮询间隔不用等上一个长间隔睡完。
    启动后 2 分钟先补一轮(否则重启把首轮推迟一整个间隔)。"""
    first = True
    cycle_start = time.time()
    while True:
        now = time.time()
        deadline = _poll_cycle_due(cfg, cycle_start, first)
        if not deadline:
            _sched["next_poll"] = 0
            cycle_start = now             # 重新开启时按一次新的启动补跑处理, 不立即补打一大轮
            first = True
            time.sleep(5)
            continue
        _sched["next_poll"] = deadline
        if now < deadline:
            # 墙钟到点制: 分小段睡并比对时间。系统睡眠会冻结 monotonic sleep,
            # 唤醒后 deadline 已过 → 立即补 tick; 小段睡眠也让设置改动及时反映到 deadline
            time.sleep(min(5, max(1, deadline - now)))
            continue
        try:
            # 工作日限制: 周六日(5,6)整 tick 跳过,手动操作不受影响
            if (C.get_setting(cfg, "auto_workdays_only", True)
                    and time.localtime().tm_wday >= 5):
                log.info("scheduler: 周末跳过自动执行")
                continue
            # 同步轮询完再启下载，否则下载快照拿不到刚入队的条目
            _poll_and_record()
            _backup_db()
            _prune_stale_new()
            _prune_stale_ready()
            _cleanup_stale_files()
            dead = uploader.verify_published(cfg, db)
            for d in dead:
                if d.get("alive") is False:
                    _notify("稿件下架", f"#{d['id']} {d['bvid']} 审核未通过/已下架")
            if bool(C.get_setting(cfg, "auto_download_after_poll", True)):
                if not downloader.idle_window_open(cfg):
                    log.info("scheduler: 非闲时窗口(idle_window), 本轮自动下载跳过")
                else:
                    try:
                        run_job("download",
                                lambda: downloader.process_new_items(
                                    cfg, db,
                                    progress=lambda m: _job_log("download", m)))
                    except JobBusy:
                        pass            # 已有下载类任务在跑, 本轮跳过
        except Exception:
            log.exception("scheduler tick failed")
        finally:
            cycle_start = time.time()
            first = False


def _cleanup_stale_files():
    """定时垃圾回收: 孤儿目录/失败或跳过稿件的残留文件。

    手动 skip 会立即删文件，但下载/加工失败留下的半成品此前只能靠手动
    `/api/cleanup`；配置的保留期给人工重试，超期未处理再清，避免把
    还有修复价值的 ready/published 文件误删(cleanup_stale 本身只碰 skipped/failed/orphan)。"""
    try:
        days = int(C.get_setting(cfg, "cleanup_stale_days", 0) or 0)
        if days <= 0:
            return
        r = downloader.cleanup_stale(cfg, db, days)
        if r.get("removed"):
            log.info("cleanup: freed %.2fGB, item residue handled=%s", r.get("freed_gb") or 0, r["removed"])
            _notify("本地残留清理", f"释放 {r.get('freed_gb') or 0}GB，处理 {len(r['removed'])} 个条目残留")
    except Exception:
        log.exception("cleanup_stale_files failed")


def _prune_stale_new(max_age_days: int = 0):
    """积压老化: new 状态超 N 天未下载 → 自动 skipped(可恢复), 保持队列新鲜。"""
    try:
        max_age_days = max_age_days or int(C.get_setting(cfg, "stale_days", 14))
        if max_age_days <= 0:
            return                            # 0 = 关闭积压清理
        cutoff = time.time() - max_age_days * 86400
        # 只清订阅源来的积压: 本地导入是用户亲手放进来的稿子, 放多久都不自动跳过
        stale = [r for r in db.list_items(status="new", limit=5000, origin="feed")
                 if (r.get("created_at") or 0) < cutoff]
        for r in stale:
            db.set_status(r["id"], "skipped",
                          fail_reason=f"积压>{max_age_days}天自动跳过(可在已跳过里恢复)")
        if stale:
            _notify("积压清理",
                    f"{len(stale)} 条待下载超 {max_age_days} 天已自动跳过")
            log.info("prune: %d stale new items auto-skipped", len(stale))
    except Exception:
        log.exception("prune_stale_new failed")


def _prune_stale_ready():
    """ready 积压老化: 加工完毕却久未发布的稿 → 自动跳过+删文件(同手动skip)。
    new 有 stale_days 管, ready 此前没有出水口——文件占着磁盘, 时效稿(体育/电竞)还会放成废稿。
    ready_stale_days 全局阈值(默认12, 0=关闭); ready_stale_by_line 可按线收紧,
    例 {"sports":6,"esports":6}——赛事稿过期快。只清订阅源稿, 本地导入不碰;
    源级 evergreen=true 的盘点/技巧/训练库存不按赛事时效强清。"""
    try:
        base = int(C.get_setting(cfg, "ready_stale_days", 12) or 0)
        if base <= 0:
            return
        by_line = C.get_setting(cfg, "ready_stale_by_line") or {}
        source_cfgs = {str(s.get("name") or ""): s for s in (cfg.get("sources") or [])}
        now = time.time()
        cut = 0
        for r in db.list_items(status="ready", limit=5000, origin="feed"):
            src = source_cfgs.get(r.get("source_name") or "") or {}
            if src.get("evergreen"):
                continue        # 盘点/技巧/训练类价值不依赖24-48小时时效; 别按赛事节奏误杀库存
            days = int(by_line.get(r.get("line") or "", base))
            if days <= 0:
                continue
            # 以加工完成时间(downloaded_at)起算, 没有就用入队时间兜底
            t0 = r.get("downloaded_at") or r.get("created_at") or 0
            if t0 and (now - t0) > days * 86400:
                db.set_status(r["id"], "skipped",
                              fail_reason=f"ready积压>{days}天自动跳过(可在已跳过里恢复)")
                uploader._delete_files(r, db)
                cut += 1
        if cut:
            _notify("ready积压清理", f"{cut} 条加工完毕超期未发布的稿已自动跳过并清理文件")
            log.info("prune: %d stale ready items auto-skipped", cut)
    except Exception:
        log.exception("prune_stale_ready failed")


def _backup_db():
    """每日一份 DB 快照到 data/backups/，保留最近7份。"""
    try:
        src = Path(C.abs_path(cfg, C.get_setting(cfg, "db_file", "data/pipeline.db")))
        dst_dir = src.parent / "backups"
        dst_dir.mkdir(exist_ok=True)
        dst = dst_dir / f"pipeline-{time.strftime('%Y%m%d')}.db"
        if not dst.exists():
            tmp = dst.with_suffix(".tmp")
            tmp.unlink(missing_ok=True)
            db.backup(str(tmp))             # sqlite 在线备份: 拷文件可能拷到半页
            tmp.replace(dst)
        for old in sorted(dst_dir.glob("pipeline-*.db"))[:-7]:
            old.unlink(missing_ok=True)
    except (OSError, sqlite3.Error):
        log.exception("db backup failed")


def _reconcile():
    """启动调和: 稿件文件残留走 pipeline 层同一实现(CLI 复用),
    这里额外清理本进程任务进度登记——否则崩溃残留会让条目永远显示 busy。"""
    out = uploader.reconcile_pipeline(cfg, db)
    with JOBS_LOCK:
        running_ids = {int(j["name"].rsplit(":", 1)[1]) for j in JOBS.values()
                       if j["status"] == "running" and ":" in j["name"]
                       and j["name"].rsplit(":", 1)[1].isdigit()}
    for iid in list(progress.snapshot()):
        if iid not in running_ids:
            progress.clear(iid)
    return out


def _bootstrap_assets():
    """升级后首次启动补建资产索引。只在仍有 file_path 记录缺 media_info 时跑。"""
    time.sleep(2)
    try:
        rows = db.items_with_file_paths(limit=500)
        if not any(not r.get("media_info") for r in rows):
            return
        from pipeline import assets
        run_job("assets:refresh", lambda: assets.refresh_all_assets(db, cfg))
    except JobBusy:
        pass
    except Exception:
        log.exception("asset bootstrap failed")


def serve(host="127.0.0.1", port=8600):
    """管理台 API 无鉴权, 只允许监听本机回环。
    非本机绑定一律拒绝启动——如需局域网访问请自行加反代鉴权
    (显式放开: VIDEOHUB_ALLOW_REMOTE=1, 后果自负)。"""
    import os
    import uvicorn
    loopback = {"127.0.0.1", "localhost", "::1"}
    if host not in loopback and os.environ.get("VIDEOHUB_ALLOW_REMOTE") != "1":
        raise SystemExit(
            f"拒绝监听 {host}: API 无鉴权, 仅允许 {sorted(loopback)}。"
            "确需远程请自加鉴权反代, 或 VIDEOHUB_ALLOW_REMOTE=1 自担风险")
    _backup_db()
    _report_interrupted()
    _reconcile()
    _cleanup_stale_files()
    threading.Thread(target=_bootstrap_assets, daemon=True).start()
    threading.Thread(target=_scheduler, daemon=True).start()
    threading.Thread(target=_metrics_scheduler, daemon=True).start()
    threading.Thread(target=_follow_scheduler, daemon=True).start()
    uvicorn.run(app, host=host, port=port)
