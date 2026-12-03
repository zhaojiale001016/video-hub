"""观众语言成本/集锦适配: 元数据打分、解说向硬过滤、剪辑视觉优先模式。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _cfg():
    return {
        "settings": {
            "select_w_popularity": 0.0,
            "select_w_duration": 0.0,
            "select_w_audience": 1.0,
            "commentary_filter_lines": ["sports", "esports"],
        },
        "sources": [
            {"name": "nba_hi", "line": "sports", "language_cost": "low",
             "category": "NBA高光集锦", "tags": ["NBA", "集锦", "高光"]},
            {"name": "nba_talk", "line": "sports", "language_cost": "high",
             "category": "NBA战术分析", "tags": ["NBA", "分析", "评论"]},
        ],
    }


def test_fit_score_prefers_highlight_compilation_over_talky_analysis():
    from pipeline.audience import fit_score
    cfg = _cfg()
    hi = {"source_name": "nba_hi", "line": "sports",
          "orig_title": "NBA Top 10 Plays of All Time | Best Moments Compilation",
          "orig_desc": "greatest dunks, blocks and clutch shots", "uploader": "Hoops"}
    talk = {"source_name": "nba_talk", "line": "sports",
            "orig_title": "Why every Premier League team is using this tactic",
            "orig_desc": "tactical analysis and breakdown", "uploader": "Tactics Channel"}
    assert fit_score(hi, cfg) > 0.75
    assert fit_score(talk, cfg) < 0.35
    assert fit_score(hi, cfg) > fit_score(talk, cfg)


def test_commentary_hard_filter_only_applies_to_configured_lines():
    from pipeline.audience import commentary_filter_reason
    cfg = _cfg()
    assert commentary_filter_reason("NBA tactical analysis breakdown", "sports", cfg)
    assert commentary_filter_reason("The story of T1 documentary", "esports", cfg)
    assert commentary_filter_reason("NBA Top 10 Plays compilation", "sports", cfg) is None
    assert commentary_filter_reason("NBA tactical analysis breakdown", "music", cfg) is None


def test_blocked_uses_commentary_filter_at_poll_time():
    from pipeline.downloader import _blocked
    cfg = _cfg()
    src = {"name": "s", "line": "sports"}
    reason = _blocked({"title": "NBA film study breakdown", "duration": 600}, cfg, src)
    assert reason and "解说向" in reason
    assert _blocked({"title": "NBA Top 10 Plays", "duration": 600}, cfg, src) is None


def test_select_score_includes_audience_fit_when_weighted():
    from pipeline.downloader import select_score
    cfg = _cfg()
    hi = {"source_name": "nba_hi", "line": "sports", "duration": 600, "view_count": 1000,
          "orig_title": "NBA Top 10 Plays compilation", "orig_desc": "best moments"}
    talk = {"source_name": "nba_talk", "line": "sports", "duration": 600, "view_count": 1000000,
            "orig_title": "NBA tactical analysis breakdown", "orig_desc": "deep dive review"}
    assert select_score(hi, cfg) > select_score(talk, cfg)


def test_language_cost_manual_override_is_a_strong_prior():
    from pipeline.audience import fit_score
    cfg = _cfg()
    item = {"source_name": "nba_hi", "line": "sports", "orig_title": "untitled footage", "orig_desc": ""}
    assert fit_score(item, cfg) >= 0.7
    item["source_name"] = "nba_talk"
    assert fit_score(item, cfg) <= 0.3


def test_visual_first_detection_uses_source_cost_then_metadata_score():
    from pipeline.audience import is_visual_first
    cfg = _cfg()
    assert is_visual_first({"source_name": "nba_hi", "line": "sports", "orig_title": "x"}, cfg)
    assert not is_visual_first({"source_name": "nba_talk", "line": "sports", "orig_title": "x"}, cfg)
    assert is_visual_first({"source_name": "unknown", "line": "sports",
                            "orig_title": "Best goals highlights compilation"}, cfg)


def test_existing_visual_lines_score_high_without_source_manual_override():
    """存量线优化不能只靠人工标源: 美食/解压/户外/风光/极限动作的标题元数据本身也应有视觉正分。"""
    from pipeline.audience import fit_score
    for title in [
        "pressure washing satisfying compilation",
        "bushcraft survival shelter overnight rain",
        "korean street food amazing skills",
        "wildlife animals 4k nature film",
        "snowboard downhill best tricks",
        "mass production factory process",
    ]:
        assert fit_score({"orig_title": title, "line": "unknown"}, {}) >= 0.72, title


def test_commentary_hard_filter_wildcard_covers_all_lines():
    """低语言成本是全局采集原则: 配置 * 后, 音乐/美食/户外里的访谈纪录片同样入库前拦截。"""
    from pipeline.downloader import _blocked
    cfg = {"settings": {"commentary_filter_lines": ["*"]}}
    for line in ("music", "food", "adventure", "scenic"):
        reason = _blocked({"title": "interview documentary analysis", "duration": 600}, cfg,
                          {"name": "s", "line": line})
        assert reason and "解说向" in reason
    assert _blocked({"title": "pressure washing satisfying compilation", "duration": 600}, cfg,
                    {"name": "s", "line": "relax"}) is None


def test_commentary_filter_lines_accepts_comma_string_from_handwritten_yaml():
    from pipeline.audience import commentary_filter_reason
    cfg = {"settings": {"commentary_filter_lines": "sports,esports"}}
    assert commentary_filter_reason("NBA tactical analysis", "sports", cfg)
    assert commentary_filter_reason("NBA tactical analysis", "music", cfg) is None


def test_chinese_source_category_and_tags_count_as_visual_evidence():
    """存量源分类/tags 多是中文; 视觉证据不能只吃英文关键词。"""
    from pipeline.audience import fit_score, is_visual_first
    cfg = {"sources": [{"name": "danhurd", "line": "adventure", "language_cost": "medium",
                        "category": "户外淘金", "tags": ["淘金", "户外", "探险", "寻宝"]}]}
    item = {"source_name": "danhurd", "line": "adventure",
            "orig_title": "Gold panning adventure I found a huge nugget"}
    assert fit_score(item, cfg) >= 0.72
    assert is_visual_first(item, cfg)


def test_regex_keyword_payload_is_not_lowercased():
    """re: 自定义词的大小写语义要保留: \\S 不能被配置规范化改成 \\s。"""
    from pipeline.audience import hits
    assert hits("abc", ["re:\\S+"])
    assert not hits("   ", ["re:\\S+"])


def test_missing_commentary_filter_lines_defaults_to_global_low_language_cost():
    from pipeline.audience import commentary_filter_reason
    assert commentary_filter_reason("interview documentary", "music", {"settings": {}})
    assert commentary_filter_reason("interview documentary", "music",
                                    {"settings": {"commentary_filter_lines": []}}) is None


def test_new_low_language_cost_categories_have_visual_keywords():
    """舞蹈/延时/ASMR/视觉实验/天气/机械/游戏/动物也不靠人工逐条解释。"""
    from pipeline.audience import fit_score
    for title in [
        "dance choreography practice performance",
        "storm tornado lightning timelapse 4k",
        "heavy machinery excavator working compilation",
        "gaming funny moments physics glitch compilation",
        "slow motion macro fluid visual experiment",
        "wildlife animal moments nature 4k",
    ]:
        assert fit_score({"orig_title": title}, {}) >= 0.72, title
