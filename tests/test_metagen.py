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


def test_platform_meta_generation_uses_platform_versions(monkeypatch):
    """分平台文案: 一次LLM输出各平台原生版本; 入库存前走 pmeta 清洗。"""
    seen = {}

    def fake_gen(cfg, system, user, schema=None, timeout=None, **kw):
        seen["system"] = system
        seen["user"] = user
        return {
            "bilibili": {"title": "【CS2高光】2025年度最强AWP名场面完整版",
                         "desc": "完整盘点AWP名场面。视频仅供学习交流，如有侵权请联系删除。",
                         "tags": ["CS2", "AWP", "电竞"]},
            "douyin": {"title": "这一枪真的离谱",
                       "desc": "残局还能这么打？视频仅供学习交流，如有侵权请联系删除。",
                       "tags": ["CS2", "残局"]},
        }

    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(metagen.llm, "gen_json", fake_gen)
    cfg = {"settings": {"platform_meta_auto": True},
           "llm": {"line_glossaries": {"cs2": "clutch=残局"}},
           "extra_platforms": {"douyin": {"enabled": True}}}
    item = {"platform": "youtube", "line": "cs2", "orig_title": "Best AWP plays",
            "source_name": "s", "subtitle_path": ""}
    meta = {"title": "【CS2高光】2025年度最强AWP名场面",
            "desc": "通用简介。视频仅供学习交流，如有侵权请联系删除。", "tags": ["CS2"]}
    out = metagen.maybe_gen_platform_meta(item, cfg, meta)
    assert "bilibili" not in out, "B站主稿应沿用通用文案, 不被自动改写污染"
    assert out["douyin"]["title"] == "这一枪真的离谱"
    assert "抖音" in seen["user"] and "clutch=残局" in seen["user"]
    assert "不得编造" in seen["system"]


def test_platform_meta_auto_off_returns_empty(monkeypatch):
    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(metagen.llm, "gen_json",
                        lambda *a, **kw: {"douyin": {"title": "x", "desc": "y", "tags": []}})
    cfg = {"settings": {"platform_meta_auto": False},
           "extra_platforms": {"douyin": {"enabled": True}}}
    assert metagen.maybe_gen_platform_meta({"line": "cs2"}, cfg, {"title": "t"}) == {}


def test_merge_variants_preserves_manual_copy_and_noncopy_fields():
    old = {"douyin": {"title": "人工标题", "cover": "auto", "dtime": 123},
           "kuaishou": {"cover": "auto"}}
    new = {"douyin": {"title": "LLM标题", "desc": "LLM简介", "tags": ["新"]},
           "kuaishou": {"title": "快手标题", "desc": "快手简介", "tags": ["CS2"]}}
    from pipeline import pmeta
    merged = pmeta.merge_variants(old, new, overwrite=False)
    assert merged["douyin"]["title"] == "人工标题"
    assert merged["douyin"]["desc"] == "LLM简介"      # 空文案字段可补, 已有文案不覆盖
    assert merged["douyin"]["cover"] == "auto" and merged["douyin"]["dtime"] == 123
    assert merged["kuaishou"]["title"] == "快手标题" and merged["kuaishou"]["cover"] == "auto"
    overwritten = pmeta.merge_variants(old, new, overwrite=True)
    assert overwritten["douyin"]["title"] == "LLM标题"
    assert overwritten["douyin"]["cover"] == "auto" and overwritten["douyin"]["dtime"] == 123
