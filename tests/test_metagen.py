"""标题/简介生成质量护栏。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import metagen  # noqa: E402


def test_llm_desc_normalizes_duplicate_dian_in_highlight_labels(monkeypatch):
    """回归: LLM 偶发把“看点一/二/三”写成“看点点一/二/三”时入库前修掉。"""
    bad = (
        "一台老打字机被重新救活。"
        "看点点一是锈到包浆的外壳翻新成焕然一新；"
        "看点点二金属件研磨抛光的过程超级解压；"
        "看点点三激光修复字标这种硬核细节。"
        + metagen.DISCLAIMER
    )
    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(
        metagen.llm, "gen_json",
        lambda cfg, system, user, **kw: {"title": "T", "desc": bad, "tags": ["修复"]},
    )
    item = {"platform": "youtube", "orig_title": "x", "line": "restore", "source_name": "s"}
    out = metagen.gen_meta(item, {})
    assert "看点点" not in out["desc"]
    assert "看点一：锈到包浆" in out["desc"]
    assert "看点二：金属件" in out["desc"]
    assert "看点三：激光" in out["desc"]


def test_clean_desc_only_touches_enumerated_highlight_typo():
    """不误伤普通文本: 只有“看点点+序号”这种明确错误会被归一。"""
    assert metagen._clean_desc("看点点一是外壳翻新") == "看点一：外壳翻新"
    assert metagen._clean_desc("看点点点三细节") == "看点三：细节"
    assert metagen._clean_desc("看点点心很好吃") == "看点点心很好吃"
    assert metagen._clean_desc("看点一：正常文案") == "看点一：正常文案"


def test_prompts_and_schema_pin_highlight_format():
    """提示词/结构化 schema 双侧约束看点编号格式，降低弱模型口误概率。"""
    for prompt in (metagen.SYSTEM, metagen.SYSTEM_ORIGINAL):
        assert "看点一：" in prompt and "①" in prompt
    desc_schema = metagen.llm.META_SCHEMA["properties"]["desc"]["description"]
    assert "语句通顺" in desc_schema
