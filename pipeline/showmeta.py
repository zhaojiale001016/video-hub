"""片库资料匹配: 片名 → 海报/原名/年份/简介。

三个来源按序查, 单个失败不影响其余:
  tmdb    需 finder.tmdb_key(国内直连不通, 走 settings.proxy); 中文简介最全
  douban  豆瓣搜索建议接口: 中文片名命中率最高, 给海报/年份/原名, 没有简介
  tvmaze  免 key, 英文剧集库: 给英文简介与海报
选中候选后: 海报落到 download_dir/_posters/<series_id>.jpg; 候选没简介而有原名时
去 tvmaze 补一段, 外文简介在 LLM 可用时译成中文。"""
import html
import logging
import re
from pathlib import Path

import httpx

from . import config as C
from . import llm

log = logging.getLogger("showmeta")

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
_IMG_HOSTS = ("doubanio.com", "tvmaze.com", "tmdb.org")     # 海报只从这些图床下, 防任意 URL 落盘


def _get(cfg: dict, url: str, proxy: bool = False, **kw) -> httpx.Response:
    r = httpx.get(url, headers={**_UA, **kw.pop("headers", {})}, timeout=12,
                  proxy=C.proxy(cfg) if proxy else None, trust_env=False,
                  follow_redirects=True, **kw)
    r.raise_for_status()
    return r


def _strip(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _cand(source: str, sid, title: str, **kw) -> dict:
    return {"source": source, "id": str(sid), "title": (title or "").strip(),
            "orig_title": (kw.get("orig_title") or "").strip(),
            "year": str(kw.get("year") or "")[:4], "overview": _strip(kw.get("overview") or "")[:1000],
            "poster": kw.get("poster") or "", "kind": kw.get("kind") or ""}


def _tmdb(cfg: dict, q: str) -> list[dict]:
    key = (cfg.get("finder") or {}).get("tmdb_key")
    if not key:
        return []
    rows = _get(cfg, "https://api.themoviedb.org/3/search/multi", proxy=True, params={
        "api_key": key, "query": q, "language": "zh-CN", "include_adult": "false"}).json()
    out = []
    for x in (rows.get("results") or [])[:6]:
        if x.get("media_type") not in ("tv", "movie"):
            continue
        tv = x["media_type"] == "tv"
        out.append(_cand("tmdb", x.get("id"), x.get("name" if tv else "title"),
                         orig_title=x.get("original_name" if tv else "original_title"),
                         year=x.get("first_air_date" if tv else "release_date"),
                         overview=x.get("overview"), kind="tv" if tv else "movie",
                         poster=f"https://image.tmdb.org/t/p/w500{x['poster_path']}"
                         if x.get("poster_path") else ""))
    return out


def _douban(cfg: dict, q: str) -> list[dict]:
    rows = _get(cfg, "https://movie.douban.com/j/subject_suggest", params={"q": q},
                headers={"Referer": "https://movie.douban.com/"}).json()
    return [_cand("douban", x.get("id"), x.get("title"), orig_title=x.get("sub_title"),
                  year=x.get("year"), kind="tv" if x.get("episode") else "movie",
                  # 建议接口给的是小图, 同一张图换路径段就是大图
                  poster=str(x.get("img") or "").replace("s_ratio_poster", "l_ratio_poster"))
            for x in (rows or [])[:6] if x.get("type") == "movie" and x.get("title")]


def _tvmaze(cfg: dict, q: str) -> list[dict]:
    rows = _get(cfg, "https://api.tvmaze.com/search/shows", params={"q": q}).json()
    out = []
    for x in (rows or [])[:5]:
        s = x.get("show") or {}
        out.append(_cand("tvmaze", s.get("id"), s.get("name"), orig_title=s.get("name"),
                         year=s.get("premiered"), overview=s.get("summary"), kind="tv",
                         poster=(s.get("image") or {}).get("original") or ""))
    return out


_SOURCES = (("tmdb", _tmdb), ("douban", _douban), ("tvmaze", _tvmaze))


def search(cfg: dict, q: str) -> dict:
    """{results, errors}。结果按来源顺序排(tmdb→douban→tvmaze), 同源内保持接口返回的相关度顺序。"""
    q = (q or "").strip()
    if not q:
        raise ValueError("片名不能为空")
    results, errors = [], {}
    for name, fn in _SOURCES:
        try:
            results += [c for c in fn(cfg, q) if c["title"]]
        except Exception as e:
            errors[name] = f"{type(e).__name__}: {e}"[:160]
            log.info("showmeta %s failed: %s", name, e)
    return {"results": results, "errors": errors}


def _norm(s: str) -> str:
    return re.sub(r"[\s·:：,，.。!！\-—_]+|第[一二三四五六七八九十\d]+季", "", (s or "").lower())


def best_match(cands: list[dict], q: str) -> dict | None:
    """自动匹配只认「片名对得上」的候选(去标点/季数后相等), 对不上宁可不配, 交给用户手选。"""
    n = _norm(q)
    return next((c for c in cands if n and n in (_norm(c["title"]), _norm(c["orig_title"]))), None)


def _overview_zh(cfg: dict, text: str) -> str:
    """外文简介译成中文(LLM 不可用/失败就原样返回)。"""
    if not text or re.search(r"[一-鿿]", text):
        return text
    tcfg = llm.for_task(cfg, "translate")
    if not llm.is_enabled(tcfg):
        return text
    data = llm.gen_json(tcfg, "把下面的影视剧简介译成自然流畅的中文, 保留人名地名原意, 不要添加内容。"
                              "输出 JSON: {\"text\": \"译文\"}", text,
                        schema={"type": "object", "properties": {"text": {"type": "string"}},
                                "required": ["text"]}, timeout=90) or {}
    return str(data.get("text") or "").strip()[:1000] or text


def poster_dir(cfg: dict) -> Path:
    return Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads")) / "_posters"


def fetch_poster(cfg: dict, url: str) -> tuple[bytes, str] | None:
    """从白名单图床取一张海报 → (字节, content-type); 非白名单/非图片/过大返回 None。
    豆瓣图床对浏览器直连的防盗链很严(无 Referer 418), 候选海报预览与落盘都走这里。"""
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or "").lower()
    if urlsplit(url).scheme != "https" or not any(host == h or host.endswith("." + h) for h in _IMG_HOSTS):
        return None
    r = _get(cfg, url, proxy="tmdb.org" in host, headers={"Referer": "https://movie.douban.com/"})
    ct, body = r.headers.get("content-type", "").split(";")[0], r.content
    if not ct.startswith("image/"):
        # 豆瓣部分图床节点按 TLS 指纹拦 Python 客户端(回一段 JS 挑战页而不是图); 系统 curl 能过
        body, ct = _curl_image(url), ""
    kind = _image_type(body)
    if not kind or len(body) > 8_000_000:
        return None
    return body, ct if ct.startswith("image/") else kind


def _image_type(b: bytes) -> str:
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _curl_image(url: str) -> bytes:
    import shutil
    import subprocess
    if not shutil.which("curl"):
        return b""
    try:
        return subprocess.run(["curl", "-sL", "-m", "15", "--max-filesize", "8000000", "-A", "Mozilla/5.0",
                               "-H", "Referer: https://movie.douban.com/", url],
                              capture_output=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return b""


def _save_poster(cfg: dict, series_id: int, url: str) -> str:
    got = fetch_poster(cfg, url)
    if not got:
        return ""
    d = poster_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    dst = d / f"{int(series_id)}.jpg"
    dst.write_bytes(got[0])
    return str(dst)


def apply(cfg: dict, db, series_id: int, cand: dict) -> dict:
    """把选中的候选写进剧集: 海报落盘 + 原名/年份/简介。已有的原名不覆盖(用户填的优先)。"""
    s = db.get_series(series_id)
    if not s:
        raise ValueError(f"剧集 #{series_id} 不存在")
    c = _cand(str(cand.get("source") or ""), cand.get("id"), cand.get("title") or "",
              **{k: cand.get(k) for k in ("orig_title", "year", "overview", "poster", "kind")})
    overview = c["overview"]
    if not overview and c["orig_title"]:           # 豆瓣没简介: 用原名去 tvmaze 补
        try:
            hit = next((x for x in _tvmaze(cfg, c["orig_title"]) if x["overview"]), None)
            overview = hit["overview"] if hit else ""
        except Exception as e:
            log.info("showmeta overview enrich failed: %s", e)
    fields = {"meta_src": f"{c['source']}:{c['id']}"[:60]}
    if overview:
        fields["note"] = _overview_zh(cfg, overview)
    if c["year"]:
        fields["year"] = c["year"]
    if c["orig_title"] and not (s.get("orig_title") or "").strip() and c["orig_title"] != s["title"]:
        fields["orig_title"] = c["orig_title"][:120]
    poster_err = ""
    if c["poster"]:
        try:
            if p := _save_poster(cfg, series_id, c["poster"]):
                fields["poster_path"] = p
        except Exception as e:
            poster_err = f"海报下载失败: {e}"[:120]
    db.update_series(series_id, **fields)
    return {"ok": True, "applied": sorted(fields), **({"warn": poster_err} if poster_err else {})}


def auto_match(cfg: dict, db, series_id: int) -> dict | None:
    """新建剧集后的静默匹配: 片名对得上才自动套用, 否则什么都不做。"""
    s = db.get_series(series_id)
    if not s or s.get("meta_src"):
        return None
    c = best_match(search(cfg, s["title"])["results"], s["title"])
    return apply(cfg, db, series_id, c) if c else None
