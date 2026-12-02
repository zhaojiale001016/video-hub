"""标题/简介/标签生成：LLM 优先，模板兜底。"""
import logging
import re
from pathlib import Path

from . import config as C
from . import llm

log = logging.getLogger("metagen")

DISCLAIMER = "视频仅供学习交流，如有侵权请联系删除。"

LINE_STYLE = {
    # 公共仓库不内置线名风格——个人内容线风格放私有 config llm.line_styles;
    # 未命中的线一律走下方 DEFAULT_LINE_STYLE
}
# 未配置 line_styles 的自定义内容线使用的通用风格
DEFAULT_LINE_STYLE = "短视频搬运通用风格：突出视频核心看点和反差爽点，口语化有吸引力，标题带【品类/看点】前缀"

SYSTEM = """你是短视频多平台搬运号运营，负责把外网优质视频包装成中文投稿(B站/抖音/快手/视频号/小红书等平台通用)。
根据视频信息输出 JSON：{"title": "...", "desc": "...", "tags": ["..."]}
要求：
- title 全中文为主(歌名/人名可留原文)，含标点总长≤55字，突出看点和情绪价值，不夸大不标题党
- desc 80~200字：一句话内容概括 + 2~3个看点 + 结尾固定加一句免责声明；如需编号，格式为“看点一：…；看点二：…；看点三：…”或“①…②…③…”，语句通顺；不提来源链接/转载/原作者
- tags 5~8个：优先中文，必含原作者/频道名，每个≤12字
- 只输出 JSON，不要解释"""


# 本地导入的稿件按「自己的原创」写: 不是搬运口吻, 不加侵权免责声明, 不编造原作者
SYSTEM_ORIGINAL = """你是创作者本人的运营助手，为创作者自己拍摄/制作的原创视频撰写中文投稿信息(B站/抖音/快手/视频号/小红书等平台通用)。
根据视频信息输出 JSON：{"title": "...", "desc": "...", "tags": ["..."]}
要求：
- 第一人称创作者口吻，不出现"搬运/转载/外网/原作者/侵权"等字样，不加任何免责声明
- title 含标点总长≤55字，突出看点，不夸大不标题党；创作者已给出标题时在其基础上润色，保留原意和关键词
- desc 60~200字：一句话内容概括 + 2~3个看点；如需编号，格式为“看点一：…；看点二：…；看点三：…”或“①…②…③…”；创作者给了简介要点就围绕要点展开，不编造视频里没有的内容
- tags 5~8个：内容主题词，每个≤12字，不放人名频道名
- 只输出 JSON，不要解释"""
DEFAULT_ORIGINAL_STYLE = "原创短视频通用风格：真实自然，突出内容本身的看点与信息量，口语化"


def is_original(item: dict) -> bool:
    """本地导入线 = 原创线(platform=local)。订阅源来的一律按搬运线处理。"""
    return (item.get("platform") or "") == "local"


def _subtitle_snippet(item: dict, limit: int = 500) -> str:
    p = item.get("subtitle_path")
    if not p:
        return ""
    try:
        text = Path(p).read_text(encoding="utf-8", errors="ignore")
        text = re.sub(r"<[^>]+>|\{\{[^}]+\}\}|^\d+$|^\s*$|.*?-->.*?\n", "", text, flags=re.M)
        return re.sub(r"\s+", " ", text).strip()[:limit]
    except OSError:
        return ""


def _clip_title(t: str) -> str:
    t = re.sub(r"\s+", " ", t).strip().strip('"')
    return t[:80]


def _clip_tags(tags: list, src_tags: list) -> list:
    out, seen = [], set()
    for t in list(tags or []) + list(src_tags or []):
        t = str(t).strip().lstrip("#")
        if not t or t.lower() in seen:
            continue
        seen.add(t.lower())
        out.append(t[:20])
        if len(out) >= 12:
            break
    return out


def _clean_desc(desc: str) -> str:
    """LLM 简介入库前轻量清洗: 修掉“看点点一”这类编号叠字并补标准分隔符。"""
    return re.sub(r"看点{2,}([一二三四五六七八九十123456789①②③④⑤⑥⑦⑧⑨])(?:\s*是)?\s*[:：，,、]?",
                  r"看点\1：", (desc or "").strip())


def gen_meta(item: dict, cfg: dict, db=None) -> dict:
    """生成 {title, desc, tags, tid}。LLM 失败自动退回模板。"""
    src = C.get_source(cfg, item.get("source_name", "")) or {}
    tid = src.get("tid") or item.get("tid") or 21
    src_tags = src.get("tags") or []
    category = src.get("category") or ""

    original = is_original(item)
    if llm.is_enabled(cfg) and original:
        line_styles = (cfg.get("llm") or {}).get("line_styles") or {}
        user = (
            f"内容方向: {line_styles.get(item.get('line', ''), DEFAULT_ORIGINAL_STYLE)}\n"
            f"创作者给的标题: {item.get('title') or item.get('orig_title', '')}\n"
            f"创作者给的简介要点: {(item.get('orig_desc') or '')[:600]}\n"
            f"字幕片段: {_subtitle_snippet(item)}\n"
            f"创作者给的标签: {', '.join(_own_tags(item))}"
        )
        data = llm.gen_json(cfg, SYSTEM_ORIGINAL, user)
        if data and data.get("title"):
            return {"title": _clip_title(data["title"]),
                    "desc": _clean_desc((data.get("desc") or "").replace(DISCLAIMER, "")),
                    "tags": _clip_tags(data.get("tags"), _own_tags(item)),
                    "tid": tid}
        log.warning("item %s llm failed, fallback to template", item.get("id"))
    elif llm.is_enabled(cfg):
        # 内容线风格: 内置三线 + cfg.llm.line_styles 自定义覆盖 + 中性兜底
        line_styles = {**LINE_STYLE,
                       **((cfg.get("llm") or {}).get("line_styles") or {})}
        line_style = line_styles.get(item.get("line", ""), DEFAULT_LINE_STYLE)
        user = (
            f"业务方向: {line_style}\n"
            f"视频品类: {category}\n"
            f"原作者/频道: {item.get('uploader','')}\n"
            f"原标题: {item.get('orig_title','')}\n"
            f"原简介: {(item.get('orig_desc') or '')[:400]}\n"
            f"字幕片段: {_subtitle_snippet(item)}\n"
            f"建议标签: {', '.join(src_tags)}\n"
            f"免责声明请用: {DISCLAIMER}"
        )
        data = llm.gen_json(cfg, SYSTEM, user)
        if data and data.get("title"):
            return {"title": _clip_title(data["title"]),
                    "desc": _clean_desc(data.get("desc") or ""),
                    "tags": _clip_tags(data.get("tags"), src_tags),
                    "tid": tid}
        log.warning("item %s llm failed, fallback to template", item.get("id"))

    return _template_meta(item, src, tid, src_tags, category)


def _own_tags(item: dict) -> list:
    """条目上已有的标签(本地导入时创作者自己给的), 库里是 JSON 串。"""
    t = item.get("tags") or []
    if isinstance(t, str):
        try:
            import json
            t = json.loads(t or "[]")
        except ValueError:
            t = []
    return [str(x) for x in t if str(x).strip()]


def _template_meta(item: dict, src: dict, tid: int, src_tags: list, category: str) -> dict:
    if is_original(item):               # 原创稿: 不加前缀、不加侵权免责声明
        title = item.get("title") or item.get("orig_title") or "未命名"
        return {"title": _clip_title(title), "desc": item.get("orig_desc") or title,
                "tags": _clip_tags(_own_tags(item), src_tags), "tid": tid}
    title = item.get("orig_title") or "未命名"
    uploader = item.get("uploader") or ""
    prefix = f"【{category or uploader}】" if (category or uploader) else ""
    full = _clip_title(prefix + title)
    desc = f"{title}\n\n{DISCLAIMER}"
    return {"title": full, "desc": desc, "tags": _clip_tags([], src_tags), "tid": tid}
