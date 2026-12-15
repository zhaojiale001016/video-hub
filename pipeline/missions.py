"""B站投稿活动(mission)自动匹配。

原理: 投稿页"参与活动"对应 mission_id，投稿时带上即自动参加活动
(biliup-rs --mission-id)。活动列表从 member.bilibili.com 拉取，
需要登录 cookie(biliup 登录后的 cookies.json)。
"""
import json
import logging
import time
from pathlib import Path

import httpx

from . import config as C

log = logging.getLogger("missions")

# 投稿页"参与活动/话题"数据源: 话题列表(v2分页更大)+话题搜索
TOPIC_LIST_URL = "https://member.bilibili.com/x/vupre/web/topic/type/v2"
TOPIC_SEARCH_URL = "https://member.bilibili.com/x/vupre/web/topic/search"

_cache: dict = {"ts": 0, "list": []}


def _sessdata(cfg: dict) -> str | None:
    """从 biliup cookies.json 里提取 SESSDATA（兼容不同结构）。"""
    p = Path(C.abs_path(cfg, C.get_setting(cfg, "biliup_cookie", "data/cookies.json")))
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    stack = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if cur.get("name") == "SESSDATA" and cur.get("value"):
                return cur["value"]
            stack += list(cur.values())
        elif isinstance(cur, list):
            stack += cur
    return None


def _cookie_str(cfg: dict) -> str:
    """从 cookies.json 拼完整 Cookie 头。"""
    p = Path(C.abs_path(cfg, C.get_setting(cfg, "biliup_cookie", "data/cookies.json")))
    if not p.exists():
        return ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return ""
    out = {}

    def walk(n):
        if isinstance(n, dict):
            if n.get("name") and n.get("value"):
                out[n["name"]] = n["value"]
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(data)
    return "; ".join(f"{k}={v}" for k, v in out.items())


_buvid_cache: dict = {"buvid3": ""}


def _buvid3() -> str:
    """搜类接口需要 buvid3 防412，用finger/spi领一个缓存着。"""
    if _buvid_cache["buvid3"]:
        return _buvid_cache["buvid3"]
    try:
        r = httpx.get("https://api.bilibili.com/x/frontend/finger/spi",
                      timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        b = (r.json().get("data") or {}).get("b_3") or ""
        _buvid_cache["buvid3"] = b
    except Exception:
        pass
    return _buvid_cache["buvid3"]


def _headers(cfg: dict) -> dict:
    cookie = _cookie_str(cfg)
    if "buvid3" not in cookie and (b := _buvid3()):
        cookie = f"buvid3={b}; " + cookie
    return {"Cookie": cookie,
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
            "Referer": "https://member.bilibili.com/platform/upload/video/frame"}


def _norm(t: dict) -> dict:
    return {
        "mission_id": t.get("mission_id") or 0,
        "topic_id": t.get("topic_id") or 0,
        "name": t.get("topic_name") or t.get("name") or "",
        "tag": t.get("topic_name") or "",          # 话题投稿按话题名当tag
        "desc": (t.get("activity_description") or t.get("description") or "")[:200],
        "activity_text": t.get("activity_text") or "",
    }


def fetch_missions(cfg: dict, force: bool = False) -> list[dict]:
    """拉取投稿页可选活动/话题(带mission_id的才是真活动)。
    返回 [{mission_id, topic_id, name, tag, desc, activity_text}]。"""
    if not force and _cache["list"] and time.time() - _cache["ts"] < 3600:
        return _cache["list"]
    if not _sessdata(cfg):
        log.warning("no SESSDATA, run `cli.py login` first")
        return []
    missions = []
    try:
        for pn in (0, 1):  # 拉两页共800个
            r = httpx.get(TOPIC_LIST_URL, headers=_headers(cfg), timeout=15,
                          params={"pn": pn, "ps": 400})
            topics = (r.json().get("data") or {}).get("topics") or []
            for t in topics:
                m = _norm(t)
                if m["mission_id"] and m["name"]:   # 只有带mission_id的才是活动
                    missions.append(m)
            if len(topics) < 400:
                break
        _cache.update(ts=time.time(), list=missions)
        log.info("fetched %d missions", len(missions))
    except Exception as e:
        log.warning("mission fetch failed: %s", e)
    return missions


def _tid_name(tid: int) -> str:
    """tid→分区名，让"美食分区的视频"能匹配"美食活动"。"""
    try:
        p = C.ROOT / "config" / "tids.json"
        return (json.loads(p.read_text(encoding="utf-8")).get(str(tid)) or "")
    except Exception:
        return ""


MISSION_SCHEMA = {
    "type": "object",
    "properties": {
        "choose": {"type": "integer",
                   "description": "最贴合活动的mission_id; 没有真正合适的=0"},
        "reason": {"type": "string", "description": "一句话理由, 中文"},
    },
    "required": ["choose", "reason"],
}


def _item_ctx(item: dict, cfg: dict) -> str:
    """稿件语境文本: 供关键词同现与LLM判断共用。"""
    try:
        tags = json.loads(item.get("tags") or "[]")
    except Exception:
        tags = []
    src = C.get_source(cfg, item.get("source_name") or "") or {}
    return " ".join([item.get("title") or "", " ".join(tags),
                     src.get("category") or "", _tid_name(item.get("tid") or 0),
                     item.get("orig_title") or "", item.get("uploader") or ""])


def _pick_mission_llm(cfg: dict, line: str, item: dict, missions: list[dict],
                      ctx: str) -> dict | None:
    """LLM语义匹配: 关键词匹配解不开词汇鸿沟(风暴↔看世界/荒野↔旅途),
    而错配成本远高于漏配——让模型判断"内容是否真的贴合活动主题"。
    返回 None 表示LLM不可用/无效, 调用方回退关键词严格匹配。"""
    from . import llm
    if not item or not llm.is_enabled(cfg):
        return None
    # 同一mission_id可能挂多个子话题名, 去重后全量喂给模型(几十个活动prompt很小)
    seen, acts = set(), []
    for m in missions:
        if m["mission_id"] in seen:
            continue
        seen.add(m["mission_id"])
        desc = (m.get("desc") or "")[:60]
        acts.append(f"{m['mission_id']} | {m['name']} | {desc}")
    if not acts:
        return None
    system = ("你是短视频投稿活动匹配助手。判断稿件内容是否真正适合参加某个平台活动。\n"
              "规则: 稿件内容必须确实贴合活动主题才可选; 错配(不相关内容蹭活动)危害"
              "远大于不参加; 拿不准就不选(choose=0); 最多选一个。")
    user = (f"稿件: 内容线={line} 语境={ctx[:400]}\n\n"
            "可参加活动(mission_id | 名称 | 描述):\n" + "\n".join(acts[:80]))
    out = llm.gen_json(cfg, system, user, schema=MISSION_SCHEMA)  # 用 llm.timeout 配置; 冷启动慢后端可在 llm.timeout 调高
    if not out:
        return None
    try:
        choose = int(out.get("choose") or 0)
    except (TypeError, ValueError):
        return None
    if choose <= 0:
        log.info("llm mission: 无贴合活动(%s)", str(out.get("reason"))[:60])
        return {"mission_id": 0}            # 显式判断"不参加", 不再走关键词兜底
    for m in missions:
        if m["mission_id"] == choose:
            log.info("llm mission: %s(%s) — %s", m["name"], choose,
                     str(out.get("reason"))[:60])
            return m
    log.warning("llm mission: 返回了候选外id %s, 回退关键词", choose)
    return None


# 只做领域泛词, 不能单独证明"这条稿贴合这个活动"。例如"CS赛事狂欢"里的
# 赛事/游戏/电竞会把 LOL/瓦罗兰特稿也吸过去; 具体项目词(CS/英雄联盟/PGL)才行。
GENERIC_MISSION_KWS = {
    "电竞", "游戏", "赛事", "高光", "竞技", "名场面",
    "运动", "体育", "比赛", "纪录", "挑战", "技巧",
    "篮球", "足球", "羽毛球", "乒乓球", "网球", "basketball", "football",
    # 动作/赛制词跨联赛通用: CBA扣篮活动不能凭"扣篮"抬NBA稿, 英超活动不能凭"进球"抬欧冠稿
    "扣篮", "三分", "绝杀", "盖帽", "进球", "帽子戏法", "残局", "五杀",
    "世锦赛", "冠军赛", "大奖赛", "季后赛", "总决赛",
    "户外", "自然", "世界", "生活", "记录", "手工", "解压", "旅行", "美食", "搞笑",
}


def strong_keywords(words) -> list[str]:
    """能证明具体项目/主题的匹配词; 泛词和单字词不算。"""
    return [kw for kw in (words or [])
            if kw not in GENERIC_MISSION_KWS and len(str(kw).strip()) >= 2]

_REWARD_WORDS = ("奖金", "现金", "激励", "瓜分", "奖励", "万元")

# 同一项目在活动文案/稿件标题里常用不同叫法。只在同一组内允许异名互认;
# 不能把"NBA活动"宽松抬给街球稿, 也不能把"CS赛事"抬给其他电竞项目。
_MISSION_SYNONYM_GROUPS = [
    {"英雄联盟", "lol", "league of legends"},
    {"王者荣耀", "kpl", "王者"},
    {"无畏契约", "valorant", "瓦罗兰特", "vct"},
    {"cs", "cs2", "反恐精英", "counter-strike"},
    {"dota", "dota2", "刀塔"},
    {"pubg", "绝地求生", "吃鸡"},
    {"apex", "apex英雄"},
]


def _same_concept(a: str, b: str) -> bool:
    aa, bb = str(a).lower(), str(b).lower()
    if not aa or not bb:
        return False
    if aa in bb or bb in aa:
        return True
    return any(aa in {str(x).lower() for x in g} and bb in {str(x).lower() for x in g}
               for g in _MISSION_SYNONYM_GROUPS)


def is_rewarded(mission: dict) -> bool:
    """活动是否带现金/激励性质——用于发布排序的变现优先，不影响是否参加。"""
    text = (mission.get("activity_text") or "") + (mission.get("desc") or "")
    return "有奖" in (mission.get("activity_text") or "") or any(w in text for w in _REWARD_WORDS)


def keyword_match(cfg: dict, line: str, item: dict | None = None,
                  missions: list[dict] | None = None,
                  specific: bool = False) -> tuple[dict | None, int]:
    """关键词双向匹配。返回 (mission, score)。

    specific=True 时要求至少一个具体项目词同时命中活动与稿件语境;
    用于发布排序这种无 LLM 的廉价预估, 宁可漏估也不能把别的项目稿抬进
    CS/LOL 专项活动队列。真正的投稿匹配仍走 pick_mission(LLM优先)。
    """
    mc = cfg.get("missions", {})   # missions 是顶级配置，不在 settings 下
    if not mc.get("enabled", True):
        return None, 0
    prefs = (mc.get("match") or {}).get(line, [])
    if missions is None:
        missions = fetch_missions(cfg)
    if not missions or not prefs:
        return None, 0
    ctx = _item_ctx(item, cfg) if item else ""
    best, best_score = None, 0
    for m in missions:
        text = m["name"] + m.get("desc", "")
        kws = [kw for kw in prefs if kw in text]
        if not kws:
            continue
        ctx_kws = [kw for kw in kws if ctx and kw in ctx]
        if ctx and not ctx_kws and not specific:
            continue                    # 有语境证据却零同现 = 跨领域错配, 拦下
        if specific:
            # 具体项目词要在活动侧与稿件侧都出现，但不要求是同一个字符串:
            # "英雄联盟年终盘点" ↔ "LOL世界赛五杀" 是同义词组; 反之CS活动不会吸走
            # 瓦罗兰特稿, 因为 CS 不在 valorant 线词表里, 活动侧只剩泛词"赛事"。
            act_strong = strong_keywords(kws)
            ctx_strong = strong_keywords([kw for kw in prefs if ctx and kw in ctx])
            if not any(_same_concept(a, c) for a in act_strong for c in ctx_strong):
                continue
        score = len(kws) * 2 + len(ctx_kws)
        if score > best_score:
            best, best_score = m, score
    return best, best_score


def pick_mission(cfg: dict, line: str, item: dict | None = None) -> dict | None:
    """给条目挑活动：关键词必须同时出现在活动名和条目上下文里，
    避免"A类视频跑去参加B类活动"这种错配。"""
    mc = cfg.get("missions", {})   # missions 是顶级配置，不在 settings 下
    if not mc.get("enabled", True):
        return None
    missions = fetch_missions(cfg)
    if not missions:
        return None
    # 条目上下文: 生成标题+标签+品类+分区名+原标题+UP主
    ctx = _item_ctx(item, cfg) if item else ""
    # LLM语义匹配优先: 返回活动=参加; 返回mission_id=0的哨兵=模型明确判断无贴合, 不参加;
    # 返回None=LLM不可用/异常, 回退关键词严格双向匹配。
    if mc.get("llm", True) is not False and ctx:
        r = _pick_mission_llm(cfg, line, item, missions, ctx)
        if r is not None:
            return None if r.get("mission_id") == 0 else r
    # 打分: 关键词命中活动名/描述是基础分(必须≥1才候选), 命中稿件语境额外加权。
    # 语境双向门槛: 命中活动的关键词必须也在稿件语境同现, 否则宁可不参加。
    # 错配成本(活动审核拒稿/蹭活动嫌疑)远高于漏配成本(视频照常发布)——
    # 修马蹄进美食活动这类污染词错配("美食"同时挂在relax/factory/food词表)
    # 比"丛林小屋漏配旅行活动"危害大得多, 不对称成本决定严格化。
    best, _ = keyword_match(cfg, line, item, missions)
    return best
