"""片库搜索中台: 片名 → 各搜索源(provider)候选 → 用户挑选 → 下载后端 → 收为分集。

搜索源全部由用户在 finder.providers 里自己配, 本模块只实现协议适配, 不内置任何站点:
  torznab  Prowlarr/Jackett 标准接口 {kind: torznab, url, api_key}
  ytdlp    yt-dlp 站内搜索前缀    {kind: ytdlp, prefix: ytsearch}
  http     自定义 JSON 接口模板   {kind: http, url: "https://x/api?q={q}", items: "data.list",
                                   fields: {title: name, url: magnet, size: size, seeders: seeds}}
下载后端: magnet/torrent → aria2 JSON-RPC(finder.aria_rpc); 其余链接 → yt-dlp。
LLM(task=search)只做片名归一/别名扩展, 不产出下载地址。"""
import hashlib
import json
import logging
import math
import re
import shutil
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from . import config as C
from . import llm, series

log = logging.getLogger("finder")

KINDS = ("torznab", "ytdlp", "http")
_TORZNAB_NS = "{http://torznab.com/schemas/2015/feed}"
_QUALITY = re.compile(r"(?i)\b(2160p|4k|1080p|720p|480p)\b")
_QSCORE = {"2160p": 0.9, "4k": 0.9, "1080p": 1.0, "720p": 0.7, "480p": 0.3}   # 1080p 最适合烧录+上传


def fcfg(cfg: dict) -> dict:
    return cfg.get("finder") or {}


def providers(cfg: dict) -> dict:
    """已启用且配置合法的搜索源 {name: conf}。"""
    return {n: p for n, p in (fcfg(cfg).get("providers") or {}).items()
            if isinstance(p, dict) and p.get("enabled", True) and p.get("kind") in KINDS}


def url_kind(url: str) -> str:
    u = (url or "").lower()
    if u.startswith("magnet:"):
        return "magnet"
    if u.split("?")[0].endswith(".torrent"):
        return "torrent"
    return "page"


def _candidate(provider: str, title: str, url: str, size=0, seeders=None, kind: str = "",
               duration=0) -> dict | None:
    title, url = (title or "").strip(), (url or "").strip()
    if not title or not re.match(r"(?i)(magnet:\?|https?://)", url):
        return None
    season, episode = series.parse_episode(title)
    q = _QUALITY.search(title)
    def _int(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return 0
    return {"provider": provider, "title": title[:300], "url": url,
            "kind": kind or url_kind(url), "size": _int(size),
            "seeders": None if seeders in (None, "") else _int(seeders),
            "season": season, "episode": episode,
            "quality": q.group(1).lower() if q else "", "duration": _int(duration)}


# ---------------- provider 适配 ----------------

def _client(cfg: dict, p: dict) -> httpx.Client:
    # 本机 Prowlarr/Jackett 不能走代理; 外网接口显式 proxy: true 才走 settings.proxy
    proxy = C.proxy(cfg) if p.get("proxy") else None
    return httpx.Client(timeout=float(p.get("timeout") or 30), proxy=proxy, follow_redirects=True,
                        trust_env=False)    # 不显式要代理就直连, 不吃环境里的代理


def _search_torznab(cfg: dict, name: str, p: dict, q: str, limit: int) -> list[dict]:
    with _client(cfg, p) as c:
        r = c.get(p["url"], params={"t": "search", "q": q, "limit": limit,
                                    "apikey": p.get("api_key") or ""})
    r.raise_for_status()
    root = ET.fromstring(r.text)
    if root.tag == "error":
        raise RuntimeError(root.get("description") or "torznab error")
    out = []
    for it in root.iter("item"):
        attrs = {a.get("name"): a.get("value") for a in it.iter(_TORZNAB_NS + "attr")}
        enc = it.find("enclosure")
        url = attrs.get("magneturl") or (enc.get("url") if enc is not None else "") \
            or it.findtext("link") or ""
        size = attrs.get("size") or it.findtext("size") or (enc.get("length") if enc is not None else 0)
        # torznab 的 enclosure 多是经索引器转发的 .torrent 下载地址, 没有 .torrent 后缀
        kind = "magnet" if url.lower().startswith("magnet:") else "torrent"
        if cand := _candidate(name, it.findtext("title"), url, size, attrs.get("seeders"), kind):
            out.append(cand)
    return out


def _search_ytdlp(cfg: dict, name: str, p: dict, q: str, limit: int) -> list[dict]:
    from yt_dlp import YoutubeDL
    from .downloader import _base_opts, _entry_url
    prefix = re.sub(r"[^a-z0-9]", "", str(p.get("prefix") or "ytsearch").lower()) or "ytsearch"
    # ignoreerrors 必须关: 开着时断网/被墙只在 stderr 打一行然后返回空, 页面上就成了"没搜到"
    with YoutubeDL(_base_opts(cfg) | {"extract_flat": True, "ignoreerrors": False,
                                      "socket_timeout": 15, "extractor_retries": 0}) as ydl:
        info = ydl.extract_info(f"{prefix}{min(limit, 30)}:{q}", download=False) or {}
    return [c for e in (info.get("entries") or []) if e
            if (c := _candidate(name, e.get("title"), _entry_url(e), kind="page",
                                duration=e.get("duration")))]


def _dig(obj, path: str):
    for k in [x for x in (path or "").split(".") if x]:
        obj = obj[int(k)] if isinstance(obj, list) and k.isdigit() else \
            (obj.get(k) if isinstance(obj, dict) else None)
        if obj is None:
            return None
    return obj


def _search_http(cfg: dict, name: str, p: dict, q: str, limit: int) -> list[dict]:
    from urllib.parse import quote
    f = p.get("fields") or {}
    with _client(cfg, p) as c:
        r = c.get(str(p["url"]).replace("{q}", quote(q)), headers=p.get("headers") or None)
    r.raise_for_status()
    rows = _dig(r.json(), p.get("items") or "") or []
    out = []
    for row in rows[:limit] if isinstance(rows, list) else []:
        if c := _candidate(name, _dig(row, f.get("title", "title")), _dig(row, f.get("url", "url")),
                           _dig(row, f.get("size", "size")),
                           _dig(row, f.get("seeders", "seeders"))):
            out.append(c)
    return out


_SEARCHERS = {"torznab": _search_torznab, "ytdlp": _search_ytdlp, "http": _search_http}

QUERY_SCHEMA = {"type": "object", "properties": {
    "queries": {"type": "array", "items": {"type": "string"},
                "description": "1~3 个搜索词: 原名/英文名/常见别名, 不带画质和集号"},
    "orig_title": {"type": "string"}, "year": {"type": "string"}}, "required": ["queries"]}
_QUERY_SYSTEM = ("你是影视片名归一助手。用户给一个电视剧/电影/综艺名(可能是中文译名或口语简称), "
                 "输出 JSON {queries:[...], orig_title, year}: queries 给 1~3 个最可能在资源索引里命中的"
                 "检索词(官方原名、英文名、通行译名), 不要编造不存在的作品, 不确定就只回用户原词。")


def expand_query(cfg: dict, name: str) -> list[str]:
    """片名 → 检索词列表(原词恒在首位)。LLM 不可用/失败时只有原词。"""
    name = (name or "").strip()
    out = [name]
    tcfg = llm.for_task(cfg, "search")
    if fcfg(cfg).get("llm_expand", True) is not False and llm.is_enabled(tcfg):
        data = llm.gen_json(tcfg, _QUERY_SYSTEM, name, schema=QUERY_SCHEMA, timeout=60) or {}
        for q in data.get("queries") or []:
            q = str(q).strip()[:80]
            if q and q.lower() not in [x.lower() for x in out]:
                out.append(q)
    return out[:4]


def title_hit(title: str, queries: list[str]) -> bool:
    """候选标题里有没有片名(整串, 或各词都在)。追更据此挡掉搜索源返回的无关结果。"""
    t = (title or "").lower()
    return any(q.lower() in t or all(w in t for w in re.split(r"[\s.]+", q.lower()) if w)
               for q in queries if q.strip())


def score(c: dict, queries: list[str]) -> float:
    """候选排序分: 做种数(log) + 画质 + 片名命中。纯本地打分, 可解释。"""
    s = c.get("seeders")
    seed = 0.4 if s is None else min(math.log10(max(s, 0) + 1) / 3.0, 1.0)
    hit = 1.0 if title_hit(c["title"], queries) else 0.0
    return round(0.45 * seed + 0.25 * _QSCORE.get(c.get("quality") or "", 0.5) + 0.30 * hit, 4)


def search(cfg: dict, name: str, limit: int = 40, expand: bool = True) -> dict:
    """{results, errors{provider: msg}, queries}。单源失败只记 errors, 不影响其他源。"""
    name = (name or "").strip()
    if not name:
        raise ValueError("片名不能为空")
    provs = providers(cfg)
    if not provs:
        raise ValueError("还没有配置搜索源: 到 设置→片库搜索 添加(Torznab/yt-dlp 搜索/自定义接口)")
    queries = expand_query(cfg, name) if expand else [name]
    results, errors, seen = [], {}, set()
    for pn, p in provs.items():
        for q in queries:
            try:
                rows = _SEARCHERS[p["kind"]](cfg, pn, p, q, limit)
            except Exception as e:
                from . import errfmt
                errors[pn] = errfmt.summarize(e, 200)
                log.warning("finder %s failed: %s", pn, e)
                break
            for c in rows:
                key = c["url"].split("&")[0] if c["kind"] == "magnet" else c["url"]
                if key not in seen:
                    seen.add(key)
                    results.append({**c, "score": score(c, queries)})
    results.sort(key=lambda c: -c["score"])
    return {"results": results[:limit * 2], "errors": errors, "queries": queries}


# ---------------- 下载后端 ----------------

class FetchError(Exception):
    pass


def _spawn_aria2(cfg: dict, rpc: str) -> bool:
    """本机 aria2 没在跑就代为拉起(仅 rpc 指向本机回环时; 只监听本机)。装了 aria2c 才行。"""
    import subprocess
    from urllib.parse import urlsplit
    u = urlsplit(rpc)
    exe = shutil.which("aria2c")
    if not exe or u.hostname not in ("127.0.0.1", "localhost", "::1"):
        return False
    cmd = [exe, "--enable-rpc", "--rpc-listen-all=false", f"--rpc-listen-port={u.port or 6800}", "-D"]
    if fcfg(cfg).get("aria_secret"):
        cmd.append(f"--rpc-secret={fcfg(cfg)['aria_secret']}")
    try:
        subprocess.run(cmd, capture_output=True, timeout=15)
    except Exception:
        return False
    time.sleep(1.5)
    log.info("aria2 未运行, 已自动拉起: %s", rpc)
    return True


def _aria2(cfg: dict, method: str, *params, _retry: bool = True):
    f = fcfg(cfg)
    rpc = f.get("aria_rpc") or "http://127.0.0.1:6800/jsonrpc"
    args = ([f"token:{f['aria_secret']}"] if f.get("aria_secret") else []) + list(params)
    try:
        # trust_env=False: 服务进程里可能带着系统/环境代理, 本机 RPC 被代理接走只会拿回一页错误 HTML
        r = httpx.post(rpc, json={"jsonrpc": "2.0", "id": "vh", "method": f"aria2.{method}",
                                  "params": args}, timeout=20, trust_env=False)
        body = r.json()
    except Exception as e:
        if _retry and _spawn_aria2(cfg, rpc):
            return _aria2(cfg, method, *params, _retry=False)
        raise FetchError(f"连不上 aria2({rpc}): {e}。磁力/种子下载需要 aria2: "
                         "brew install aria2 (装好后会自动拉起, 无需手动启动)") from e
    if body.get("error"):
        raise FetchError(f"aria2 {method}: {body['error'].get('message')}")
    return body.get("result")


def _aria2_download(cfg: dict, url: str, dest: Path, progress=None) -> list[Path]:
    from . import jobctl
    gid = _aria2(cfg, "addUri", [url], {"dir": str(dest), "seed-time": "0"})
    deadline = time.time() + float(fcfg(cfg).get("fetch_timeout_h") or 24) * 3600
    last = 0.0
    while True:
        try:
            jobctl.checkpoint()
        except (jobctl.JobCancelled, jobctl.ItemSkipped):
            try:                                # 任务被终止/跳过: aria2 那头也得停, 否则后台接着下
                _aria2(cfg, "remove", gid)
            except Exception:
                pass
            raise
        st = _aria2(cfg, "tellStatus", gid, ["status", "totalLength", "completedLength",
                                              "downloadSpeed", "errorMessage", "followedBy"])
        if st["status"] == "complete" and st.get("followedBy"):
            gid = st["followedBy"][0]           # 磁力/种子: 元数据任务完成后转入真正的内容任务
            continue
        if st["status"] == "complete":
            break
        if st["status"] in ("error", "removed"):
            raise FetchError(f"aria2 下载失败: {st.get('errorMessage') or st['status']}")
        if time.time() > deadline:
            _aria2(cfg, "remove", gid)
            raise FetchError("下载超时(无人做种或速度过慢), 已取消")
        if progress and time.time() - last > 15:
            last = time.time()
            tot, done = int(st.get("totalLength") or 0), int(st.get("completedLength") or 0)
            progress(f"下载中 {done / max(tot, 1):.0%} · {done / 1e9:.2f}/{tot / 1e9:.2f}GB · "
                     f"{int(st.get('downloadSpeed') or 0) / 1e6:.1f}MB/s")
        time.sleep(5)
    files = _aria2(cfg, "getFiles", gid) or []
    return [Path(f["path"]) for f in files if f.get("path")]


def _ytdlp_download(cfg: dict, url: str, dest: Path, progress=None) -> list[Path]:
    from yt_dlp import YoutubeDL
    from .downloader import _base_opts
    mh = int(C.get_setting(cfg, "max_height", 1080) or 1080)
    opts = _base_opts(cfg) | {
        "noplaylist": False, "playlistend": 200, "ignoreerrors": True,
        "outtmpl": str(dest / "%(title).150B.%(ext)s"), "merge_output_format": "mp4",
        "format": f"bv*[height<={mh}]+ba/b[height<={mh}]/b",
        "writesubtitles": True, "subtitleslangs": ["zh.*", "en.*"], "subtitlesformat": "srt/vtt/best"}
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    return [p for p in dest.rglob("*") if p.is_file()]


def _pick_videos(files: list[Path]) -> list[Path]:
    """下载产物里挑正片: 视频扩展名, 且剔除样片(体积 < 最大文件的 15%)。"""
    from .downloader import LOCAL_EXTS
    vids = [p for p in files if p.is_file() and p.suffix.lower() in LOCAL_EXTS]
    if not vids:
        return []
    top = max(p.stat().st_size for p in vids)
    return sorted(p for p in vids if p.stat().st_size >= top * 0.15)


def fetch(cfg: dict, db, series_id: int, cand: dict, progress=None,
          review: bool = False) -> list[dict]:
    """下载一个候选并把其中的视频收为该剧分集。返回每个文件的导入结果。"""
    url = str(cand.get("url") or "").strip()
    if not re.match(r"(?i)(magnet:\?|https?://)", url):
        raise FetchError("候选链接须为 magnet 或 http(s)")
    if not db.get_series(series_id):
        raise FetchError(f"剧集 #{series_id} 不存在")
    kind = cand.get("kind") if cand.get("kind") in ("magnet", "torrent", "page") else url_kind(url)
    dest = Path(C.abs_path(cfg, "data/fetch")) / hashlib.sha1(url.encode()).hexdigest()[:12]
    dest.mkdir(parents=True, exist_ok=True)
    try:
        files = (_aria2_download if kind in ("magnet", "torrent") else _ytdlp_download)(
            cfg, url, dest, progress)
        vids = _pick_videos(files)
        if not vids:
            raise FetchError("下载完成但没有找到视频文件")
        out = []
        for v in vids:
            # 包里只有一个视频时, 文件名认不出集号就用候选标题里的
            se = series.parse_episode(v.name)
            if not any(se) and len(vids) == 1:
                se = (int(cand.get("season") or 0), int(cand.get("episode") or 0))
            try:
                r = series.add_file(db, cfg, series_id, str(v), season=se[0], episode=se[1], move=True,
                                    review=review)
            except Exception as e:
                r = {"ok": False, "error": str(e)[:200]}
            out.append({"file": v.name, **r})
            if progress:
                progress(f"{v.name} → " + (f"#{r['id']}" if r.get("ok") else r.get("error", "失败")))
        return out
    finally:
        shutil.rmtree(dest, ignore_errors=True)     # 本模块自己建的临时目录; 已收入的视频已移走


# ---------------- 追更 ----------------

_FOLLOW_GIVEUP = 3      # 同一资源下载失败这么多次就不再试(死种/坏链), 等搜索源出新的
_FOLLOW_DONE = 99


def _ukey(url: str) -> str:
    m = re.search(r"(?i)btih:([0-9a-z]+)", url or "")
    return (m.group(1).lower() if m else hashlib.sha1((url or "").encode()).hexdigest())[:16]


def follow_pick(cfg: dict, db, s: dict) -> dict:
    """为一部在追的剧挑要下的新集: 集号大于已有最大集号、片名对得上、没试废过的候选,
    每集取排序最靠前的一条, 一次最多 follow_max 集(默认 3, 防一开追就把整季全拉下来)。
    整季包(认不出集号)不追——分不清里面是哪几集。返回 {picks, errors, queries}。"""
    fs = int(s.get("follow_season") or 0)
    have = [(e.get("season") or 0, e.get("episode") or 0) for e in db.series_items(s["id"])]
    max_ep = max((ep for se, ep in have if ep and (not fs or se in (0, fs))), default=0)
    try:
        seen = json.loads(s.get("follow_seen") or "{}")
    except ValueError:
        seen = {}
    r = search(cfg, (s.get("follow_q") or s.get("orig_title") or s["title"]).strip())
    names = list(dict.fromkeys([*r["queries"], s["title"], s.get("orig_title") or ""]))
    best: dict[int, dict] = {}
    for c in r["results"]:                      # 已按分数降序
        ep = c.get("episode") or 0
        if ep <= max_ep or (fs and (c.get("season") or 0) not in (0, fs)):
            continue
        if not title_hit(c["title"], names) or int(seen.get(_ukey(c["url"]), 0)) >= _FOLLOW_GIVEUP:
            continue
        best.setdefault(ep, c)
    cap = int(fcfg(cfg).get("follow_max") or 3)
    return {"picks": [best[k] for k in sorted(best)][:cap], "errors": r["errors"],
            "queries": r["queries"]}


def follow_check(cfg: dict, db, series_id: int, progress=None) -> dict:
    """检查一部剧有没有新集: 有就下载并收入(不处理——由调用方决定), 记下每条资源的成败。
    返回 {new: [item_id], episodes: [集号], errors, failed}。"""
    s = db.get_series(series_id)
    if not s:
        raise FetchError(f"剧集 #{series_id} 不存在")
    picked = follow_pick(cfg, db, s)
    try:
        seen = json.loads(s.get("follow_seen") or "{}")
    except ValueError:
        seen = {}
    new, eps, failed = [], [], []
    for c in picked["picks"]:
        key = _ukey(c["url"])
        if progress:
            progress(f"发现新集 E{c['episode']:02d}: {c['title'][:60]}")
        try:
            ok = [r for r in fetch(cfg, db, series_id, c, progress) if r.get("ok")]
        except Exception as e:
            ok = []
            if progress:
                progress(f"下载失败: {str(e)[:120]}")
        if ok:
            seen[key] = _FOLLOW_DONE
            new += [r["id"] for r in ok]
            eps.append(c["episode"])
        else:
            seen[key] = int(seen.get(key, 0)) + 1
            failed.append(c["title"][:80])
    # 只留最近 300 条记录, 防无界增长
    db.update_series(series_id, followed_at=int(time.time()),
                     follow_seen=json.dumps(dict(list(seen.items())[-300:])))
    return {"new": new, "episodes": eps, "errors": picked["errors"], "failed": failed}
