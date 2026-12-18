"""多平台合集归集: 智能分类 + 按平台能力挂载/创建。

能力分层(改代码前必读, AGENTS.md 有摘要):
- bilibili: 纯 API(biliup cookies.json 里的 SESSDATA/bili_jct 直调 member.bilibili.com
  创作中心接口)。稿件发布后: 没有合集自动创建(封面=该稿封面重新上传), 再塞进默认小节。
  失败绝不能影响发布结论, 结果记 extra_pub.bilibili.collection。
- sau 系(抖音/快手/视频号/微博/YouTube): 发布时经 sau `--collection/--playlist` 传合集名,
  投稿页下拉勾选(multipub._COLLECTION_ARG)。下拉找不到就静默跳过(sau 行为)——所以合集要
  提前建好: `POST /api/collections/sync` 浏览器流程逐个平台创建缺失合集。
- 片库分集: 沿用 series.collection 显式配置(用户指定才有), 不参与自动分类——私密稿
  进公开合集没有意义。

分类器优先级(非片库条目):
  1. 源级 collection 覆盖(sources.yaml 里该源显式指定)
  2. collections.rules 顺序匹配(关键词命中标题/原标题/标签/category/UP主)
  3. 标题【前缀】提取(2~20 字, 剔除纯泛词)
  4. 内容线兜底(line_icons 中文名)
"""
import json
import logging
import re
import time
from pathlib import Path

from . import config as C

log = logging.getLogger("collections")

# B站合集标题长度上限保守取值(实测超长在创建接口报错前无从考证, 30 内安全)
_MAX_NAME = 30
# 纯泛词前缀不配当合集名(会被线级兜底替代, 分组质量更高)
_GENERIC_BRACKETS = {
    "高光", "集锦", "名场面", "瞬间", "最佳", "精选", "盘点", "合集",
    "top", "best", "ep", "episode",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def clean_name(name: str) -> str:
    """合集名清洗: 去首尾空白/首尾标点, 限长。空串=不归集。"""
    n = re.sub(r"\s+", " ", (name or "")).strip().strip("【】[]()（）")
    return n[:_MAX_NAME].strip()


def _bracket_prefix(title: str) -> str:
    m = re.match(r"^\s*【([^】]{2,20})】", title or "")
    if not m:
        return ""
    inner = m.group(1).strip()
    if _norm(inner) in _GENERIC_BRACKETS:
        return ""
    return inner


def line_display(cfg: dict, line: str) -> str:
    ic = (C.get_setting(cfg, "line_icons") or {}).get(line)
    if isinstance(ic, (list, tuple)) and len(ic) > 1 and ic[1]:
        return str(ic[1])
    return line or ""


def classify(item: dict, cfg: dict) -> str:
    """算出条目该进的合集名; ''=不归集(发布照常, 只是不入合集)。"""
    # 1. 源级覆盖
    src_name = item.get("source_name") or ""
    for src in cfg.get("sources") or []:
        if src.get("name") == src_name and src.get("collection"):
            return clean_name(str(src["collection"]))
    hay = " ".join(str(x or "") for x in (
        item.get("title"), item.get("orig_title"), item.get("tags"),
        item.get("category"), item.get("uploader"), item.get("source_name")))
    hay_n = _norm(hay)
    # 2. 规则顺序匹配
    rules = (cfg.get("collections") or {}).get("rules") or []
    if isinstance(rules, dict):      # 正典: {合集名: {keywords[], exclude[]}}(插入序即优先级)
        rules = [{"name": n, **(v if isinstance(v, dict) else {"keywords": v})}
                 for n, v in rules.items()]
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        name = clean_name(str(rule.get("name") or ""))
        kws = rule.get("keywords") or []
        exc = rule.get("exclude") or []
        if not name or not isinstance(kws, list):
            continue
        # exclude 负向词优先: 防止 LOL 真人剧/动画混进 LOL 比赛高光合集
        if any(_norm(str(x)) and _norm(str(x)) in hay_n for x in exc):
            continue
        if any(_norm(str(kw)) and _norm(str(kw)) in hay_n for kw in kws):
            return name
    # 3. 标题【前缀】
    bp = _bracket_prefix(item.get("title") or "")
    if bp:
        return clean_name(bp)
    # 4. 线级兜底
    if (cfg.get("collections") or {}).get("line_fallback", True):
        return clean_name(line_display(cfg, item.get("line") or ""))
    return ""


# ---------- B站: 创作中心合集 API ----------

def _bili_auth(cfg: dict) -> tuple[dict, str]:
    """从 biliup cookies.json 提取 requests 用 cookie dict 与 csrf。"""
    cp = Path(C.abs_path(cfg, C.get_setting(cfg, "biliup_cookie", "data/cookies.json")))
    data = json.loads(cp.read_text("utf-8"))
    cookies = {c["name"]: c["value"]
               for c in (data.get("cookie_info") or {}).get("cookies") or []
               if c.get("name") in ("SESSDATA", "bili_jct", "DedeUserID", "buvid3")}
    if not cookies.get("SESSDATA") or not cookies.get("bili_jct"):
        raise RuntimeError("cookies.json 缺 SESSDATA/bili_jct, 需重新扫码登录")
    return cookies, cookies["bili_jct"]


def _bili_req(cfg: dict, method: str, url: str, timeout: int = 15, **kw) -> dict:
    import httpx
    cookies, csrf = _bili_auth(cfg)
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
               "Referer": "https://member.bilibili.com/"}
    r = httpx.request(method, url, cookies=cookies, headers=headers,
                      timeout=timeout, **kw)
    try:
        out = r.json()
    except Exception:
        raise RuntimeError(f"合集接口非JSON({r.status_code}): {r.text[:150]}")
    if out.get("code") == -101:
        raise RuntimeError("B站登录态失效(-101), 请重新扫码")
    return out


def bili_list_seasons(cfg: dict, max_pages: int = 10) -> list[dict]:
    """全部合集: [{id,title,sections:[{id,title}]}]——分页拉全。"""
    out, pn = [], 1
    while pn <= max_pages:
        d = _bili_req(cfg, "GET",
                      f"https://member.bilibili.com/x2/creative/web/seasons?pn={pn}&ps=30")
        if d.get("code") != 0:
            raise RuntimeError(f"拉取合集列表失败: {str(d.get('message'))[:120]}")
        seasons = ((d.get("data") or {}).get("seasons")) or []
        for row in seasons:
            s = row.get("season") or {}
            secs = ((row.get("sections") or {}).get("sections")) or []
            out.append({"id": s.get("id"), "title": s.get("title") or "",
                        "sections": [{"id": x.get("id"), "title": x.get("title") or ""}
                                     for x in secs]})
        total = (d.get("data") or {}).get("total") or 0
        if len(out) >= total or not seasons:
            break
        pn += 1
    return out


def bili_upload_cover(cfg: dict, image_path: str) -> str:
    """封面图 → bfs URL(创作中心封面上传接口, base64 表单)。"""
    import base64
    raw = Path(image_path).read_bytes()
    if len(raw) > 8 << 20:
        raise RuntimeError("封面图超过8MB")
    _, csrf = _bili_auth(cfg)
    b64 = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    d = _bili_req(cfg, "POST", "https://member.bilibili.com/x/vu/web/cover/up",
                  data={"csrf": csrf, "cover": b64}, timeout=30)
    if d.get("code") != 0 or not ((d.get("data") or {}).get("url")):
        raise RuntimeError(f"合集封面上传失败: {str(d.get('message'))[:120]}")
    return d["data"]["url"]


def bili_create_season(cfg: dict, title: str, cover_url: str, desc: str = "") -> int:
    _, csrf = _bili_auth(cfg)
    d = _bili_req(cfg, "POST", "https://member.bilibili.com/x2/creative/web/season/add",
                  data={"title": title[:_MAX_NAME], "desc": desc[:200],
                        "cover": cover_url, "season_price": 0, "csrf": csrf},
                  timeout=20)
    if d.get("code") != 0 or not d.get("data"):
        raise RuntimeError(f"创建合集失败: {str(d.get('message'))[:120]}")
    return int(d["data"])


def bili_resolve_video(cfg: dict, bvid: str) -> tuple[int, int]:
    """bvid → (aid, 首个分P的cid)。"""
    d = _bili_req(cfg, "GET",
                  f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}")
    if d.get("code") != 0:
        raise RuntimeError(f"稿件信息读取失败({bvid}): {str(d.get('message'))[:100]}")
    data = d.get("data") or {}
    aid, cid = data.get("aid"), data.get("cid")
    if not cid and data.get("pages"):
        cid = data["pages"][0].get("cid")
    if not aid or not cid:
        raise RuntimeError(f"稿件 {bvid} 缺 aid/cid(可能还在审核队列)")
    return int(aid), int(cid)


def bili_add_episode(cfg: dict, section_id: int, aid: int, cid: int, title: str) -> None:
    _, csrf = _bili_auth(cfg)
    body = {"sectionId": int(section_id),
            "episodes": [{"aid": aid, "cid": cid, "title": title[:80], "charging_pay": 0}]}
    d = _bili_req(cfg, "POST",
                  f"https://member.bilibili.com/x2/creative/web/season/section/episodes/add?csrf={csrf}",
                  json=body, timeout=20)
    if d.get("code") != 0:
        raise RuntimeError(f"加入合集失败: {str(d.get('message'))[:120]}")


def _season_cache(cfg: dict) -> dict:
    """name→season 映射缓存(进程内 10 分钟); 合集创建低频, 列表接口便宜。"""
    now = time.time()
    cache = getattr(_season_cache, "_c", None)
    if cache and now - cache[0] < 600:
        return cache[1]
    seasons = bili_list_seasons(cfg)
    mp = {s["title"]: s for s in seasons if s.get("title")}
    _season_cache._c = (now, mp)
    return mp


def invalidate_cache() -> None:
    _season_cache._c = None


def rule_keywords(name: str, cfg: dict) -> list[str]:
    """合集名对应的规则 keywords(抖音创建合集时搜索勾选同主题作品用)。"""
    rules = (cfg.get("collections") or {}).get("rules") or []
    if isinstance(rules, dict):
        rules = [{"name": n, **(v if isinstance(v, dict) else {"keywords": v})}
                 for n, v in rules.items()]
    for rule in rules:
        if isinstance(rule, dict) and clean_name(str(rule.get("name") or "")) == name:
            return [str(k) for k in (rule.get("keywords") or []) if k]
    return []


def bili_assign(item: dict, cfg: dict, name: str, bvid: str) -> dict:
    """把已发布稿件塞进B站合集(没有就建)。返回 {ok,name,season_id?,msg?}。
    全链路 best-effort: 任何一步失败只影响返回值, 调用方记账不阻断发布。"""
    name = clean_name(name)
    if not name or not bvid:
        return {"ok": False, "name": name, "msg": "无合集名或bvid"}
    try:
        seasons = _season_cache(cfg)
        season = seasons.get(name)
        if not season:
            cover_url = ""
            cp = item.get("cover_path") or ""
            if cp and Path(cp).is_file():
                cover_url = bili_upload_cover(cfg, cp)
            if not cover_url:
                raise RuntimeError("无可用封面图, 无法创建合集(接口必填封面)")
            sid = bili_create_season(cfg, name, cover_url,
                                     desc=f"{name}系列合集(自动创建)")
            invalidate_cache()
            seasons = _season_cache(cfg)   # 重建后重拉: 需要默认小节 id
            season = seasons.get(name) or {"id": sid, "sections": []}
            if not season.get("sections"):      # 列表偶有延迟, 再打一次
                time.sleep(2)
                invalidate_cache()
                season = _season_cache(cfg).get(name) or season
            log.info("B站合集已创建: %s(%s)", name, season.get("id"))
        sections = season.get("sections") or []
        if not sections:
            raise RuntimeError(f"合集「{name}」无可用小节")
        aid, cid = bili_resolve_video(cfg, bvid)
        bili_add_episode(cfg, sections[0]["id"], aid, cid,
                         item.get("title") or item.get("orig_title") or bvid)
        return {"ok": True, "name": name, "season_id": season.get("id")}
    except Exception as e:
        log.warning("item %s 入合集失败(%s): %s", item.get("id"), name, e)
        return {"ok": False, "name": name, "msg": str(e)[:160]}


# ---------- 需求统计(同步合集用) ----------

def wanted_names(items: list[dict], cfg: dict) -> list[str]:
    """这批条目需要的合集名集合(去重保序)。"""
    seen, out = set(), []
    for it in items:
        n = classify(it, cfg)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def enabled(cfg: dict) -> bool:
    return bool((cfg.get("collections") or {}).get("enabled", True))
