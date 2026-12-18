"""多平台投递: 通过 vendor/sau(social-auto-upload)的 CLI 子进程发布到各平台。

sau 用 patchright 浏览器自动化模拟投稿页，登录态存 cookies/<platform>_<account>.json。
extra_platforms 里 enabled 的平台都会被投递; 支持 sau 全平台
(快手/视频号/抖音/小红书/百家号/微博/TikTok 等, 见 vendor/sau/sau_cli.py)。
首次需 `cli.py login-extra <平台id>` 扫码(开可视浏览器; ks/sph 为便捷别名)。
注意: sau 系平台无"转载"声明位, 简介已自动带源链接做标注。
"""
import json
import logging
import math
import os
import re
import signal
import subprocess
from pathlib import Path

from . import config as C
from . import errfmt
from . import jobctl

log = logging.getLogger("multipub")

SAU_DIR = "vendor/sau"
# 平台显示名(已知的映射中文名; 未列出的 sau 平台直接用 id 展示)。
# sau 实际支持: douyin/xiaohongshu/bilibili/tencent/kuaishou/weibo/
# baijiahao/tiktok(以 sau_cli.py PLATFORMS 为准), extra_platforms 任意加。
# sau_cli.PLATFORMS 全部视频平台(去掉 article/facebook/xueqiu 纯图文、
# bilibili 由内置 biliup 走)。extra_platforms 可勾选其中任意平台;
# 未列出的自定义 id 也允许(按 sau 实际支持)。
SAU_PLATFORMS = [
    "kuaishou", "tencent", "douyin", "xiaohongshu", "baijiahao",
    "weibo", "youtube", "facebook-page", "instagram",
    "alipay", "hupu",
    # zhihu/dayu 移出注册表: 其 sau 命令有 multipub 未传的必填参数
    # (zhihu --originality; dayu --category/--source/--thumbnail), 注册即必败。
    # 要支持得先按 sau_commands/*.py 补齐必填参数注入。
]
PLATFORMS = {"kuaishou": "快手", "tencent": "视频号", "douyin": "抖音",
             "xiaohongshu": "小红书", "baijiahao": "百家号", "weibo": "微博",
             "youtube": "YouTube", "facebook-page": "Facebook主页",
             "instagram": "Instagram", "alipay": "支付宝", "hupu": "虎扑"}
_RESERVED = {"bilibili", "article"}   # 不允许进 extra_platforms
_PLATFORM_ID_RE = __import__("re").compile(r"[a-z][a-z0-9_-]{0,19}")


def valid_platform_id(pid: str) -> str | None:
    """平台 id 合法性: 返回错误原因或 None。
    强制 slug(会拼进 cookie 文件名/subprocess 参数)且非保留字。"""
    if not isinstance(pid, str) or not _PLATFORM_ID_RE.fullmatch(pid):
        return "平台id须为小写slug([a-z][a-z0-9_-]{0,19})"
    if pid in _RESERVED:
        return f"{pid} 为保留平台id, 不可配在 extra_platforms"
    return None

# sau 各平台 upload-video 可选参数支持矩阵(见 vendor/sau/sau_commands/*.py):
_NO_THUMB = {"facebook-page"}            # 不支持 --thumbnail
_NO_TAGS = set()                         # 不支持 --tags(当前注册平台都支持)
_LAND_THUMB = {"tencent", "douyin"}      # 支持 --thumbnail-landscape 横版位 + --thumbnail-portrait 竖版位
_PORTRAIT_THUMB = {"kuaishou", "xiaohongshu"}  # 竖版信息流: 有 3:4 竖封时优先喂竖封
_NO_SCHEDULE = {"weibo", "instagram", "hupu",
                "baijiahao", "alipay"}   # 不支持 --schedule
LOGIN_CMD = {"kuaishou": "ks", "tencent": "sph"}   # 便捷别名; 通用命令 login-extra <platform>
# 「仅自己可见」能力: 只登记 sau 上传器真有可见性开关的平台(youtube --visibility)。
# 不在表里的平台遇到私密稿直接拒投该腿——宁可不发, 不能把私密稿公开发出去。
# 加平台: 先在 vendor/sau 上传器里实现并实测私密选项, 再登记到这里。
PRIVATE_OK = {"youtube": ["--visibility", "private"]}
# 合集/播放列表参数(片库按剧归集): 国内平台要求合集已在创作中心建好
_COLLECTION_ARG = {"youtube": "--playlist", "douyin": "--collection",
                   "kuaishou": "--collection", "tencent": "--collection",
                   "weibo": "--collection"}


def is_private(item: dict) -> bool:
    """片库分集恒为仅自己可见(不看 visibility 字段, 防被改成公开); 其余条目看 visibility。"""
    return bool(item.get("series_id")) or item.get("visibility") == "private"


def supports_private(platform: str) -> bool:
    return platform == "bilibili" or platform in PRIVATE_OK

# 各平台创作者中心直达链接(平台中枢面板用; 创作平台均禁 iframe 只能新开页)
# home=创作中心 manage=作品管理 publish=发布页
PLATFORM_META = {
    "bilibili":     {"icon": "📺", "home": "https://member.bilibili.com/platform/home",
                     "manage": "https://member.bilibili.com/platform/upload-manager/video",
                     "publish": "https://member.bilibili.com/platform/upload/video/frame"},
    "kuaishou":     {"icon": "⚡", "home": "https://cp.kuaishou.com/",
                     "manage": "https://cp.kuaishou.com/article/manage/video?status=2&from=publish",
                     "publish": "https://cp.kuaishou.com/article/publish/video"},
    "tencent":      {"icon": "💬", "home": "https://channels.weixin.qq.com/platform",
                     "manage": "https://channels.weixin.qq.com/platform/post/list",
                     "publish": "https://channels.weixin.qq.com/platform/post/create"},
    "douyin":       {"icon": "🎵", "home": "https://creator.douyin.com/",
                     "manage": "https://creator.douyin.com/creator-micro/content/manage",
                     "publish": "https://creator.douyin.com/creator-micro/content/upload"},
    "xiaohongshu":  {"icon": "📕", "home": "https://creator.xiaohongshu.com/",
                     "manage": "https://creator.xiaohongshu.com/new/note-manager",
                     "publish": "https://creator.xiaohongshu.com/publish/publish?from=homepage&target=video"},
    "baijiahao":    {"icon": "🅱️", "home": "https://baijiahao.baidu.com/builder/rc/home",
                     "manage": "https://baijiahao.baidu.com/builder/rc/manage",
                     "publish": "https://baijiahao.baidu.com/builder/rc/edit"},
    "weibo":        {"icon": "🔥", "home": "https://weibo.com/",
                     "manage": "https://me.weibo.com/",
                     "publish": "https://weibo.com/"},
    "youtube":      {"icon": "▶️", "home": "https://studio.youtube.com/",
                     "manage": "https://studio.youtube.com/",
                     "publish": "https://www.youtube.com/upload"},
    "facebook-page": {"icon": "📘", "home": "https://business.facebook.com/",
                      "manage": "https://business.facebook.com/latest/home",
                      "publish": "https://business.facebook.com/latest/composer"},
    "instagram":    {"icon": "📸", "home": "https://business.facebook.com/",
                     "manage": "https://business.facebook.com/latest/home",
                     "publish": "https://business.facebook.com/latest/composer"},
    "alipay":       {"icon": "💙", "home": "https://c.alipay.com/page/portal/home",
                     "manage": "https://c.alipay.com/page/content-creation/posts",
                     "publish": "https://c.alipay.com/page/content-creation/posts"},
    "hupu":         {"icon": "🏀", "home": "https://www.hupu.com/",
                     "manage": "https://www.hupu.com/",
                     "publish": "https://bbs.hupu.com/newpost"},
}

# 各平台字段上限(超了被截/失败); 未列出的走默认
_DEFAULT_LIMIT = {"title": 30, "desc": 1000, "tags": 5}
_LIMITS = {"kuaishou": {"title": 30, "desc": 1000, "tags": 5},
           "tencent": {"title": 40, "desc": 1000, "tags": 10}}


def _sau_py(cfg: dict) -> str:
    import sys
    sub = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    return str(Path(C.abs_path(cfg, SAU_DIR)) / ".venv" / sub)


def _account(cfg: dict, platform: str) -> str:
    return ((cfg.get("extra_platforms") or {}).get(platform) or {}).get("account", "main")


def enabled_platforms(cfg: dict) -> list[str]:
    """extra_platforms 里 enabled 的全部平台(不限制于内置两平台,
    sau 支持的任何平台 id 均可配)。"""
    ep = cfg.get("extra_platforms") or {}
    return [p for p, c in ep.items()
            if (c or {}).get("enabled") and p not in _RESERVED]


def logged_in(cfg: dict, platform: str) -> bool:
    """该平台 cookie 文件是否存在(不验证有效性, sau 发布时自验)。"""
    sau = Path(C.abs_path(cfg, SAU_DIR))
    return any(sau.glob(f"cookies/{platform}_{_account(cfg, platform)}*.json")) or \
        any(sau.glob(f"cookies/{platform}/{_account(cfg, platform)}*.json"))


def _cookie_file(cfg: dict, platform: str) -> Path | None:
    """该平台最新的 storage_state cookie 文件。"""
    sau = Path(C.abs_path(cfg, SAU_DIR))
    acct = _account(cfg, platform)
    files = (list(sau.glob(f"cookies/{platform}_{acct}*.json")) +
             list(sau.glob(f"cookies/{platform}/{acct}*.json")))
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def _bili_storage_state(cfg: dict) -> Path | None:
    """biliup cookies.json → playwright storage_state(临时文件)。"""
    try:
        info = json.loads(Path(C.abs_path(
            cfg, C.get_setting(cfg, "biliup_cookie",
                               "data/cookies.json"))).read_text("utf-8")
                          )["cookie_info"]
    except Exception:
        return None
    domains = info.get("domains") or [".bilibili.com"]
    cookies = [{"name": c["name"], "value": c["value"], "domain": d,
                "path": "/", "expires": c.get("expires") or -1,
                "httpOnly": bool(c.get("http_only")),
                "secure": bool(c.get("secure")), "sameSite": "Lax"}
               for c in info.get("cookies") or [] for d in domains]
    tmp = Path(C.abs_path(cfg, "data/_bili_state.json"))
    tmp.write_text(json.dumps({"cookies": cookies, "origins": []}),
                   "utf-8")
    return tmp


def open_creator(cfg: dict, platform: str, target: str = "home") -> tuple[bool, str]:
    """带登录态拉起真实浏览器直达创作平台页。返回 (ok, msg|url)。"""
    meta = PLATFORM_META.get(platform) or {}
    url = meta.get(target) or meta.get("home")
    if not url:
        return False, f"{platform} 无 {target} 直达链接"
    if platform == "bilibili":
        cookie = _bili_storage_state(cfg)
    else:
        cookie = _cookie_file(cfg, platform)
    if not cookie:
        return False, f"{platform} 无登录态, 先 login-extra"
    sau = Path(C.abs_path(cfg, SAU_DIR))
    subprocess.Popen([_sau_py(cfg), str(sau / "open_creator.py"),
                      str(cookie), url], cwd=str(sau),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return True, url


_COVER_MARK = re.compile(r"^\[SAU_COVER\] (ok|failed|partial)\b(.*)$", re.M)
_COVER_LIVE_MARK = re.compile(r"^\[SAU_COVER_LIVE\] (ok|suspect|unknown)\b", re.M)


def live_cover_result(output: str) -> str | None:
    """从 sau 输出解析发布后结果级核验标记 → ok|suspect|unknown|None(未核验)。
    由上传器在发布成功后于作品管理列表读最新稿缩略图得出(不信 UI toast)。"""
    m = _COVER_LIVE_MARK.search(output or "")
    return m.group(1) if m else None


def cover_result(output: str) -> tuple[bool | None, str]:
    """从 sau 输出解析封面守卫标记 → (设上没, 说明)。
    True=确认设上(说明非空=部分槽位缺失); False=没设上(说明=原因);
    None=该平台上传器未接入守卫或本次没传封面(未知)。"""
    state, why = None, ""
    for kind, rest in _COVER_MARK.findall(output or ""):
        if kind == "partial":
            m = re.search(r"missing=(\S+)", rest)
            why = f"{m.group(1) if m else '部分'}封面位未设上"
        else:
            state = kind == "ok"
            m = re.search(r"reason=(.*?)(?: shot=\S*)?$", rest)
            why = m.group(1).strip() if (m and not state) else ""
    return state, why


# 大文件上传预算: 4K/长片在浏览器自动化平台可远超 30min(#7655: 4.85GB 抖音
# 传了 30min 仍未完, 被外层硬超时误杀)。按文件大小 + 保守上行速率给预算,
# 下限仍保持原 30min; cap 防异常配置把一条腿挂到天荒地老。
SAU_TIMEOUT_FLOOR_S = 1800
SAU_UPLOAD_OVERHEAD_S = 900          # 进发布页/填文案/封面/发布跳转等固定开销
SAU_UPLOAD_MARGIN = 1.25             # 网络波动 + 平台服务端受理余量
SAU_DEFAULT_MIN_MB_S = 1.5
SAU_DEFAULT_TIMEOUT_CAP_S = 10800    # 3h


def _positive_float(v, default: float) -> float:
    try:
        out = float(v)
    except (TypeError, ValueError):
        return default
    return out if out > 0 else default


def _positive_int(v, default: int) -> int:
    try:
        out = int(v)
    except (TypeError, ValueError):
        return default
    return out if out > 0 else default


def sau_timeout(item: dict, cfg: dict) -> int:
    """该条稿件单平台 sau 腿的外层超时预算(秒)。

    小文件保持 1800s 原语义; 大文件按 `settings.sau_upload_min_mb_s`
    (保守上传速率, 默认 1.5 MB/s)估算传输耗时并加固定开销/余量,
    最高受 `settings.sau_upload_timeout_cap_s` 限制。文件不可读时退回下限。
    """
    try:
        size = Path(item.get("file_path") or "").stat().st_size
    except (OSError, TypeError, ValueError):
        return SAU_TIMEOUT_FLOOR_S
    rate = _positive_float(C.get_setting(cfg, "sau_upload_min_mb_s",
                                         SAU_DEFAULT_MIN_MB_S),
                           SAU_DEFAULT_MIN_MB_S)
    cap = _positive_int(C.get_setting(cfg, "sau_upload_timeout_cap_s",
                                      SAU_DEFAULT_TIMEOUT_CAP_S),
                        SAU_DEFAULT_TIMEOUT_CAP_S)
    transfer = size / (rate * 1_000_000)
    need = math.ceil(SAU_UPLOAD_OVERHEAD_S + transfer * SAU_UPLOAD_MARGIN)
    return max(SAU_TIMEOUT_FLOOR_S, min(cap, need))


def _kill_proc_tree(proc: subprocess.Popen) -> None:
    """杀整个进程组(python+node驱动+chromium)。Unix 用 killpg 连锅端;
    Windows 无 killpg 只能杀直接子进程(浏览器靠 playwright 自身退出清理, 同原行为)。"""
    try:
        if hasattr(os, "killpg"):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def _run_sau(cmd: list, cwd: str, env: dict, timeout: int) -> tuple:
    """跑 sau 子进程并收 output; 超时杀整个进程组(进程组隔离启动, killpg 连锅端),
    不留 node 驱动/chromium 僵尸(实测 subprocess.run(timeout) 只杀直接子进程,
    浏览器孙子进程挂了 25h 无人收尸)。返回 (returncode, 合并输出, 是否超时)。"""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            cwd=cwd, env=env, start_new_session=True)
    timed_out = False
    try:
        so, se = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_proc_tree(proc)
        so, se = proc.communicate()
    except BaseException:
        _kill_proc_tree(proc)       # 强制终止任务: 浏览器/驱动整组收掉再把终止往上抛
        raise
    full = (so or "") + "\n" + (se or "")
    if timed_out:
        full += f"\n[video-hub] 投递超时({timeout}s), 已杀整个进程组"
    return proc.returncode, full, timed_out


def publish_to(platform: str, item: dict, cfg: dict, timeout: int | None = None) -> dict:
    """发布一条到指定平台，返回 {platform,name,ok,msg}。失败不抛异常。"""
    import time as _t
    from . import progress
    sau = Path(C.abs_path(cfg, SAU_DIR))
    lim = _LIMITS.get(platform, _DEFAULT_LIMIT)
    name = PLATFORMS.get(platform, platform)
    iid = item.get("id") or 0
    private = is_private(item)
    if private and platform not in PRIVATE_OK:
        return {"platform": platform, "name": name, "ok": False,
                "msg": "该平台上传器不支持「仅自己可见」, 已拒投(未发出)"}
    from . import pmeta
    pv = pmeta.variant(item, platform)
    title = (pv.get("title") or "")[:lim["title"]]
    tags = pv.get("tags") or []
    desc = (pv.get("desc") or "")[:lim["desc"]]
    cmd = [_sau_py(cfg), str(sau / "sau_cli.py"), platform, "upload-video",
           "--account", _account(cfg, platform),
           "--file", item["file_path"], "--title", title,
           "--desc", desc]
    # 有头模式: 风控严格平台(抖音等)需人工过验证码。extra_platforms.<p>.headed=true
    # 或服务级 sau_headed_platforms 名单 → 浏览器可见可交互
    if ((cfg.get("extra_platforms") or {}).get(platform) or {}).get("headed") \
            or platform in (C.get_setting(cfg, "sau_headed_platforms") or []):
        cmd += ["--headed"]
    if platform not in _NO_TAGS:
        cmd += ["--tags", ",".join(tags[:lim["tags"]])]
    if private:
        cmd += PRIVATE_OK[platform]
    if item.get("_collection") and platform in _COLLECTION_ARG:
        from . import saucollections as _sc
        cmd += [_COLLECTION_ARG[platform], _sc.trunc_name(platform, str(item["_collection"]))]
    # 自主声明(仅抖音 sau 命令支持): extra_platforms.douyin.declaration="内容由AI生成"
    # 显式才标, 默认不标——误标会误导平台且损害真实视频分发;
    # 配到其他平台会 rc=2 恒败, 故做能力白名单
    decl = ((cfg.get("extra_platforms") or {}).get(platform) or {}).get("declaration")
    if decl and platform == "douyin":
        cmd += ["--declaration", str(decl)]
    p_cfg = (cfg.get("extra_platforms") or {}).get(platform) or {}
    # cover="auto": 不传封面文件, 平台自带推荐封面系统接管
    # (抖音推荐帧/快手自动封面/视频号推荐帧/小红书自选帧)
    cover_mode = str(p_cfg.get("cover") or "file")
    if pv.get("cover_mode") == "auto":
        cover_mode = "auto"
    elif pv.get("cover_explicit"):
        cover_mode = "file"
    if platform not in _NO_THUMB and cover_mode != "auto":
        cover = pv.get("cover_path") or ""
        portrait = item.get("cover_portrait_path") or ""
        has_portrait = bool(portrait) and Path(portrait).exists()
        if platform in _LAND_THUMB:
            # 视频号/抖音双封面位: 4:3横版走landscape + 3:4竖版走portrait
            if cover:
                cmd += ["--thumbnail-landscape", cover]
            if has_portrait:
                cmd += ["--thumbnail-portrait", portrait]
        elif has_portrait and platform in _PORTRAIT_THUMB:
            cmd += ["--thumbnail", portrait]   # 竖版信息流平台喂 3:4
        elif cover:
            cmd += ["--thumbnail", cover]
    # B站定时发布→其他平台也定时, 避免一边预约一边先发了;
    # 不支持 --schedule 的平台直接即时发
    dtime = pv.get("dtime") or item.get("dtime") or 0
    # 分平台错峰: offset_min>0 时该平台的预约时间整体后移,
    # 防同一稿件多平台同刻发布被风控画像成矩阵号
    off = ((cfg.get("extra_platforms") or {}).get(platform) or {}).get("offset_min") or 0
    if off and dtime:
        dtime += int(float(off) * 60)
    if dtime and dtime > _t.time() + 600 and platform not in _NO_SCHEDULE:
        cmd += ["--schedule", _t.strftime("%Y-%m-%d %H:%M", _t.localtime(dtime))]
    import os
    env = dict(os.environ)
    # 封面设置等关键步骤的证据截图落这里(item目录发布成功后会被清理)
    env["SAU_DEBUG_DIR"] = str(C.abs_path(cfg, "data/debug"))
    # 封面守卫(vendor/sau/utils/cover_guard.py): 设封面失败先重试; cover_strict(默认开)
    # 时仍失败则在点「发布」前中止该腿——宁可这条腿失败可重投, 不带平台首帧发出去
    env["SAU_COVER_STRICT"] = \
        "1" if C.get_setting(cfg, "cover_strict", True) is not False else "0"
    # 封面确认→点发布之间的落账等待(秒): 平台后端处理封面图要时间
    try:
        env["SAU_COVER_SETTLE_S"] = \
            str(float(C.get_setting(cfg, "cover_settle_s", 3) or 0))
    except (TypeError, ValueError):
        env["SAU_COVER_SETTLE_S"] = "3"
    if platform == "tencent":
        # 视频号「视频标注」: 搬运内容默认不勾AI标注; 设置 tencent_content_label 可指定文案
        env["SAU_TENCENT_CONTENT_LABEL"] = C.get_setting(
            cfg, "tencent_content_label", "none") or "none"
        # 视频号「声明原创」(创作者分成计划前提): auto=仅本地原创稿勾; 搬运稿勾原创会被罚。
        # extra_platforms.tencent.declare_original: auto(默认)/always/never
        dgo = str(p_cfg.get("declare_original") or "auto")
        if dgo == "always" or (dgo == "auto" and item.get("platform") == "local"):
            env["SAU_TENCENT_DECLARE_ORIGINAL"] = "1"
    # 上传阶段超时预算与外层 subprocess 共用同一套文件大小感知 budget。
    # 抖音/快手/小红书上传器读这些 env; 其余平台暂不读但注入无副作用。
    budget = sau_timeout(item, cfg) if timeout is None else int(timeout)
    env["SAU_DY_UPLOAD_PROGRESS_TIMEOUT_S"] = str(budget)
    env["SAU_KS_UPLOAD_TIMEOUT_S"] = str(budget)
    env["SAU_XHS_UPLOAD_WAIT_TIMEOUT_S"] = str(budget)
    try:
        progress.set_stage(iid, f"{name}投递中", None, "浏览器自动化投稿")
        with jobctl.shield():       # 投递腿不可打断: 安全终止等它出结果, 只有强制终止才杀
            rc, full, timed_out = _run_sau(cmd, str(sau), env, budget)
        out = full[-2000:]
        ok = rc == 0 and not timed_out
        cover, why = cover_result(full)
        log.info("multipub %s rc=%s cover=%s: %s", platform, rc,
                 cover, out[-400:])
        # UI/记账只给归类后的单行原因, 原始输出留在日志里排查
        if ok:
            msg = "ok"
        elif cover is False:
            msg = f"封面未设上, 已在发布前中止(未发出, 可重投): {why}"[:200]
        else:
            msg = errfmt.summarize(out)
        res = {"platform": platform, "name": name, "ok": ok, "msg": msg}
        if cover is not None:
            res["cover"] = cover
            if ok and why:
                res["cover_msg"] = why
        live = live_cover_result(full)
        if live:
            res["cover_live"] = live
            # suspect 不判腿失败: 稿已发出, 判失败会触发重发=重复发帖, 只记嫌疑
            if ok and live == "suspect":
                res["cover_msg"] = \
                    "发布成功但作品列表缩略图异常(疑似仍是首帧), 请到创作中心核对封面"
        return res
    except Exception as e:
        log.warning("multipub %s failed: %s", platform, e)
        return {"platform": platform, "name": name, "ok": False,
                "msg": errfmt.summarize(e)}
    finally:
        with jobctl.shield():       # 这里抛终止会吞掉上面的 return, 腿结果就丢了
            progress.set_stage(iid, "收尾中")


def publish_all(item: dict, cfg: dict, allow: set | None = None,
                on_result=None) -> list[dict]:
    """对启用平台逐一投递; 条目级 pub_platforms 可圈定子集(""=全部, "[]"=只发B站)。
    allow=显式白名单(重试去重: 调用方剔除已成功平台后传入)。
    on_result(r): 每条腿一出结果就回调——调用方借此立即落盘, 进程中途被杀时
    已成功的平台不丢账(否则重试会重复发稿)。"""
    def _emit(r):
        results.append(r)
        if on_result:
            try:
                on_result(r)
            except Exception:
                log.exception("multipub on_result failed")
    if allow is None:
        sel = (item.get("pub_platforms") or "").strip()
        if sel:
            try:
                allow = set(json.loads(sel))
            except Exception:
                allow = None
    results = []
    for p in enabled_platforms(cfg):
        if allow is not None and p not in allow:
            continue
        if jobctl.stop_requested():     # 任务被终止/跳过: 剩余平台腿不再起, 已出结果的照常记账
            break
        if not logged_in(cfg, p):
            _emit({"platform": p, "name": PLATFORMS.get(p, p), "ok": False,
                   "msg": f"未登录, 跑 cli.py login-extra {p}"})
            continue
        with jobctl.shield():           # 腿的结果落账前不可打断, 否则「已发出但没记账」→ 重试重复发稿
            _emit(publish_to(p, item, cfg))
    return results


def login_cmd(platform: str, cfg: dict) -> tuple[list[str], str]:
    """返回扫码登录命令(sau login --headed)和工作目录。"""
    sau = Path(C.abs_path(cfg, SAU_DIR))
    cmd = [_sau_py(cfg), str(sau / "sau_cli.py"), platform, "login",
           "--account", _account(cfg, platform), "--headed"]
    return cmd, str(sau)
