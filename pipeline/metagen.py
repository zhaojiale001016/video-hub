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
- 专有名词优先按术语表；武器/技能/战术/道具名绝不能当成人名，没把握的人名/队名不要硬译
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


def _clip_tags(tags: list, src_tags: list, limit: int = 12) -> list:
    out, seen = [], set()
    for t in list(tags or []) + list(src_tags or []):
        t = str(t).strip().lstrip("#")
        if not t or t.lower() in seen:
            continue
        seen.add(t.lower())
        out.append(t[:20])
        if len(out) >= limit:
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
    glossary = ((cfg.get("llm") or {}).get("line_glossaries") or {}).get(item.get("line", ""), "")
    if llm.is_enabled(cfg) and original:
        line_styles = (cfg.get("llm") or {}).get("line_styles") or {}
        user = (
            f"内容方向: {line_styles.get(item.get('line', ''), DEFAULT_ORIGINAL_STYLE)}\n"
            f"创作者给的标题: {item.get('title') or item.get('orig_title', '')}\n"
            f"创作者给的简介要点: {(item.get('orig_desc') or '')[:600]}\n"
            f"字幕片段: {_subtitle_snippet(item)}\n"
            f"术语/译名表: {str(glossary)[:800]}\n"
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
            f"术语/译名表: {str(glossary)[:800]}\n"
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


# 分平台文案不是把通用稿简单截断: 抖音/快手标题上限通常只有30字,
# B站则更需要保留完整项目/赛事关键词吃搜索流量。长度与语气必须分平台写。
PLATFORM_COPY_STYLE = {
    "bilibili": "B站: 标题28~55字, 保留【项目/看点】前缀与完整赛事/项目关键词, 兼顾搜索与收藏; 简介可以结构化写2~3个看点",
    "douyin": "抖音: 标题18~28字, 前8个字必须有冲突/结果/悬念钩子; 口语短句, 少书名号少【】, 简介1~2句直给",
    "kuaishou": "快手: 标题18~28字, 直给高能结果, 语气热一点但别浮夸; 强调好看、刺激、离谱、绝杀/五杀等即时爽点",
    "tencent": "视频号: 标题20~38字, 信息清楚、正向克制, 少用夸张惊叹; 简介像朋友推荐, 不堆砌热搜词",
    "xiaohongshu": "小红书: 标题20~30字, 笔记感强, 突出值得看/学到什么/名场面盘点; 语气自然, 不要营销腔",
    "youtube": "YouTube: 标题可保留英文专名, 信息检索优先, 少用中文短视频夸张句式",
}

SYSTEM_PLATFORM_META = """你是多平台短视频运营，把已经审定的通用稿件文案改写成各平台原生版本。
根据输入输出 JSON：顶层 key 就是平台id，每个值是 {"title":"...","desc":"...","tags":["..."]}。
硬规则：
- 只能使用输入里已有的事实、人物、队伍、赛事、数据和看点；不得编造新赛果、新纪录、新选手或平台活动；字幕转写与通用文案冲突时以通用文案为准
- 专有名词优先按术语表；武器/技能/战术/道具名绝不能当成人名，没把握的人名/队名用“这名选手/这支队伍”等中性称呼
- 各平台标题必须符合该平台长度与语气要求；不是简单截断通用标题
- desc 精简自然；若通用简介末尾带免责声明，各平台简介末尾也保留同义免责声明
- tags 不带 #，优先中文和具体项目/赛事词，每个≤12字
- 不输出来源链接、联系方式、营销引流、虚假收益承诺
- 只输出 JSON，不要解释"""


def _platform_meta_schema(platforms: list[str]) -> dict:
    variant = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "该平台原生标题, 符合平台长度/语气"},
            "desc": {"type": "string", "description": "该平台简介, 事实不新增"},
            "tags": {"type": "array", "items": {"type": "string"},
                     "description": "4~8个平台标签, 不带#"},
        },
        "required": ["title", "desc", "tags"],
    }
    return {"type": "object",
            "properties": {p: variant for p in platforms},
            "required": []}


def gen_platform_meta(item: dict, cfg: dict, meta: dict,
                      platforms: list[str] | None = None) -> dict:
    """按启用平台生成分平台标题/简介/标签。失败返回 {}，调用方保持通用文案兜底。"""
    if not llm.is_enabled(cfg):
        return {}
    if platforms is None:
        from . import multipub
        # B站主稿沿用用户审定过的通用文案; 自动改写只补抖音/快手等短标题平台,
        # 避免次要的 LLM 改写反而污染主平台标题。
        platforms = multipub.enabled_platforms(cfg)
    platforms = [p for p in dict.fromkeys(platforms or []) if p in PLATFORM_COPY_STYLE]
    if not platforms:
        return {}
    glossary = ((cfg.get("llm") or {}).get("line_glossaries") or {}).get(item.get("line", ""), "")
    style_txt = "\n".join(f"- {PLATFORM_COPY_STYLE[p]}" for p in platforms)
    user = (
        f"内容线: {item.get('line', '')}\n"
        f"通用标题: {meta.get('title') or item.get('title') or ''}\n"
        f"通用简介: {(meta.get('desc') or item.get('description') or '')[:700]}\n"
        f"通用标签: {', '.join(meta.get('tags') or [])}\n"
        f"原标题: {item.get('orig_title', '')}\n"
        f"原简介: {(item.get('orig_desc') or '')[:400]}\n"
        f"字幕片段: {_subtitle_snippet(item)}\n"
        f"术语/译名表: {str(glossary)[:800]}\n\n"
        f"需要输出的平台与风格:\n{style_txt}"
    )
    data = llm.gen_json(cfg, SYSTEM_PLATFORM_META, user,
                        schema=_platform_meta_schema(platforms), timeout=90)
    if not isinstance(data, dict):
        return {}
    out = {}
    for p in platforms:
        v = data.get(p)
        if not isinstance(v, dict) or not v.get("title"):
            continue
        desc = _clean_desc(str(v.get("desc") or meta.get("desc") or ""))
        if DISCLAIMER in (meta.get("desc") or "") and DISCLAIMER not in desc:
            desc = desc.rstrip() + " " + DISCLAIMER
        out[p] = {
            "title": _clip_title(str(v.get("title") or "")),
            "desc": desc,
            "tags": _clip_tags(v.get("tags"), meta.get("tags") or [], limit=8),
        }
    from . import pmeta
    return pmeta.clean(out)


def maybe_gen_platform_meta(item: dict, cfg: dict, meta: dict) -> dict:
    """设置开启时才自动生成分平台文案——这是分发优化, 不改变版权/原创声明语义。"""
    if not C.get_setting(cfg, "platform_meta_auto", False):
        return {}
    try:
        return gen_platform_meta(item, cfg, meta)
    except Exception as e:
        log.warning("platform meta generation failed: %s", e)
        return {}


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
