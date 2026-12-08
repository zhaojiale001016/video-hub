"""观众语言成本与视觉集锦适配评估。

核心问题不是"有没有字幕"，而是观众是否必须听懂/读懂大段外语才能获得价值。
本模块用标题/简介/来源分类/标签做轻量先验:
- visual/highlight 类关键词提高观众适配分
- analysis/commentary/documentary 类关键词降低观众适配分
- 源级 language_cost(low/medium/high) 是人工强先验
- commentary_filter_lines 命中的内容线在入库前硬过滤解说向标题
"""
import re

from . import config as C

# 低语言成本/视觉驱动信号: 动作、集锦、过程、现场、改造——看懂画面即可获得大部分价值。
VISUAL_KEYWORDS = [
    "highlight", "highlights", "top 10", "top10", "top 5", "best plays", "best moments",
    "compilation", "montage", "skills", "goals", "goal", "saves", "save", "dunks", "dunk",
    "blocks", "block", "assists", "touchdowns", "home runs", "knockouts", "trick shots",
    "clutch", "insane moments", "funny moments", "plays", "moments", "ace", "pentakill",
    "gameplay", "transformation", "restoration", "satisfying", "process", "factory",
    "production line", "cleaning", "cooking", "build", "building", "making", "handmade",
    "live performance", "concert", "music video", "asmr", "timelapse",
    # 过程/手工/解压: 动作和结果就是内容, 听不懂也不损失核心价值
    "pressure washing", "detailing", "grooming", "mowing", "woodworking", "forging", "blacksmith",
    "pottery", "mass production", "production line", "how it's made", "making of",
    # 户外/建造/寻宝: 发现、搭建、收获是视觉事件
    "treasure", "gold panning", "metal detecting", "magnet fishing", "bushcraft", "survival",
    "shelter", "camping", "overnight", "wilderness", "off-grid", "urbex",
    # 美食/风光/动物/极限动作: 画面本身承担叙事
    "street food", "tuna cutting", "food factory", "cooking process", "wildlife", "animals",
    "nature", "drone", "aerial", "scenic", "underwater", "ocean", "4k",
    "skiing", "snowboard", "mountain bike", "bmx", "skateboard", "parkour", "surf", "downhill", "tricks",
    "streetball", "1v1", "3v3", "ankle breaker", "one on one", "pickup game", "aau",
    "dance", "choreography", "choreo", "dance practice", "storm", "tornado", "supercell", "lightning",
    "volcano", "waves", "heavy machinery", "excavator", "bulldozer", "machine", "machinery", "train",
    "aircraft", "ship", "slow motion", "macro", "fluid", "magnet", "physics", "glitch", "funny moments",
    "no talking", "cutting", "soap", "kinetic sand",
    "集锦", "高光", "十佳球", "五佳球", "名场面", "混剪", "精彩瞬间", "最佳进球", "神操作",
    "过程", "修复", "翻新", "解压", "沉浸式", "制造", "工厂", "流水线", "清洁", "改造",
    "烹饪", "现场", "演唱会",
    # 中文源分类/标签同样参与证据; 否则人工整理的分类信息会被语言不匹配浪费掉
    "音乐现场", "乐队现场", "翻唱", "演奏", "盲选", "洗地毯", "深度清洁", "修牛蹄", "修马蹄",
    "割草", "院子改造", "金属加工", "手工", "手作", "木工", "锻刀", "打铁", "洗车", "宠物美容",
    "切割", "淘金", "寻宝", "户外", "探险", "荒野", "丛林", "野外", "生存", "建造", "露营",
    "徒步", "美食", "街头美食", "刀工", "金枪鱼", "解体秀", "制作过程", "量产", "风光", "航拍",
    "自然", "动物", "海洋", "野生动物", "极限运动", "滑雪", "骑行", "速降", "特技", "动作",
    "街球", "单挑", "野球", "脚踝终结", "业余联赛",
    "舞蹈", "编舞", "练习室", "直拍", "延时摄影", "风暴", "龙卷", "闪电", "火山", "海浪", "机械",
    "挖掘机", "重型机械", "工程", "慢动作", "微观", "流体", "视觉实验", "游戏", "搞笑瞬间", "声控",
    # 中文内容线(2026-12-08 扩): 民乐演奏/传统手艺/街头现场 — 中文标题不再吃语言亏
    "古筝", "二胡", "琵琶", "民乐", "国乐", "笛子", "唢呐", "戏曲", "榫卯", "非遗",
    "手工艺", "匠人", "街头艺人", "路演唱", "古琴", "戏曲", "武术", "太极",
]

# 高语言成本/语言驱动信号: 没听懂就只剩看图说话，字幕再全也要持续阅读。
TALKY_KEYWORDS = [
    "analysis", "analyse", "breakdown", "explained", "explainer", "deep dive", "documentary",
    "interview", "podcast", "discussion", "debate", "reaction", "review", "commentary",
    "tactical analysis", "tactics analysis", "scout report", "press conference", "trade grades",
    "power rankings", "rumors", "rumours", "prediction", "predictions", "preview", "film study",
    "story of", "retrospective", "tier list", "essay", "opinion", "recap show", "transfer news",
    "offseason news", "news", "re:^(why|how)\\b",
    "解说", "复盘", "锐评", "深度分析", "分析", "访谈", "播客", "纪录片", "评论", "战术分析",
    "解读", "杂谈", "预测",
]

# 入库硬过滤默认词: 比打分词窄，避免把"高光回顾"这类可看的集锦误杀。
DEFAULT_COMMENTARY_KEYWORDS = [
    "analysis", "analyse", "breakdown", "explained", "explainer", "deep dive", "documentary",
    "interview", "podcast", "discussion", "debate", "reaction", "review", "commentary",
    "press conference", "trade grades", "power rankings", "film study", "story of",
    "retrospective", "tier list", "prediction", "predictions", "preview", "rumors", "rumours",
    "transfer news", "offseason news",
    "解说", "复盘", "锐评", "深度分析", "分析", "访谈", "播客", "纪录片", "评论", "战术分析",
    "解读", "杂谈", "预测",
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _hit_one(text: str, kw: str) -> bool:
    raw = str(kw or "").strip()
    if not raw:
        return False
    if raw.lower().startswith("re:"):
        # regex payload 不能小写化: \S/\W/字符类有大小写语义。
        # 匹配统一 IGNORECASE, 大小写敏感需求可用正则自身控制。
        try:
            return bool(re.search(raw[3:], text, re.IGNORECASE))
        except re.error:
            return False
    kw = _norm(raw)
    # 短英文词(ace/top/plays 的缩写类)必须按词边界，防 ace 命中 place/space。
    if re.fullmatch(r"[a-z0-9][a-z0-9+#]*", kw) and len(kw) <= 4:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text))
    return kw in text


def hits(text: str, keywords: list[str]) -> list[str]:
    """按配置顺序返回命中的去重关键词; 顺序稳定便于测试与解释。"""
    text = _norm(text)
    out = []
    for kw in keywords:
        raw = str(kw or "").strip()
        k = raw.lower()
        if k and k not in out and _hit_one(text, raw):
            out.append(k)
    return out


def _src(item: dict, cfg: dict | None) -> dict:
    if not cfg:
        return {}
    return C.get_source(cfg, item.get("source_name") or "") or {}


def _evidence_text(item: dict, cfg: dict | None) -> str:
    src = _src(item, cfg)
    tags = " ".join(str(x) for x in (src.get("tags") or []))
    return " ".join([
        item.get("orig_title") or item.get("title") or "",
        (item.get("orig_desc") or "")[:700],
        item.get("uploader") or "",
        src.get("category") or "", tags,
    ])


def fit_score(item: dict, cfg: dict | None = None) -> float:
    """观众适配分 0-1, 越高越接近"低语言成本/视觉驱动/集锦化"。

    base 先验: 源级 language_cost=low/medium/high → .72/.55/.22; 未标=.55。
    正向视觉词最多 +.28, 负向语言词最多 -.48。人工高低成本先验只定起点，
    不豁免元数据反证(低成本源发访谈仍会掉分)。
    """
    src = _src(item, cfg)
    cost = str(src.get("language_cost") or "").strip().lower()
    base = {"low": 0.72, "medium": 0.55, "high": 0.22}.get(cost, 0.55)
    text = _evidence_text(item, cfg)
    pos = hits(text, VISUAL_KEYWORDS)
    neg = hits(text, TALKY_KEYWORDS)
    score = base + min(0.28, 0.09 * len(pos)) - min(0.48, 0.16 * len(neg))
    return round(max(0.0, min(1.0, score)), 3)


def is_visual_first(item: dict, cfg: dict | None = None) -> bool:
    """是否按视觉集锦模式剪辑: 源级 low 强先验优先, 否则看元数据适配分。"""
    src = _src(item, cfg)
    cost = str(src.get("language_cost") or "").strip().lower()
    if cost == "low":
        return True
    if cost == "high":
        return False
    return fit_score(item, cfg) >= 0.72


def _commentary_keywords(cfg: dict | None) -> list[str]:
    custom = ((cfg or {}).get("settings") or {}).get("commentary_keywords")
    if isinstance(custom, list) and custom:
        return [str(x) for x in custom if str(x).strip()]
    return DEFAULT_COMMENTARY_KEYWORDS


def commentary_filter_reason(title: str, line: str, cfg: dict | None) -> str | None:
    """标题命中解说向关键词且内容线被配置为硬过滤时, 返回命中的关键词。"""
    st = (cfg or {}).get("settings") or {}
    lines = st["commentary_filter_lines"] if "commentary_filter_lines" in st else ["*"]
    if lines is None:
        lines = []
    if isinstance(lines, str):
        lines = re.split(r"[,，]", lines)
    if not isinstance(lines, list):
        lines = []
    lines = [str(x).strip() for x in lines if str(x).strip()]
    if "*" not in lines and (line or "") not in lines:
        return None
    found = hits(title or "", _commentary_keywords(cfg))
    return found[0] if found else None
