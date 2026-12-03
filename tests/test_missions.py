"""missions.pick_mission 打分: 活动文本命中是门槛, 语境命中只加权。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from pipeline import missions


def _cfg(match, use_llm=False):
    return {"settings": {}, "sources": [], "llm": {"enabled": False},
            "missions": {"enabled": True, "llm": use_llm, "match": match}}


def _fake(monkeypatch, ms):
    monkeypatch.setattr(missions, "fetch_missions", lambda c, force=False: ms)


M = [{"mission_id": 1, "name": "我在B站做美食", "desc": "投稿美食制作稿件", "tag": "美食"},
     {"mission_id": 2, "name": "跟着UP主看世界", "desc": "每一段旅途都值得被看见", "tag": "旅行"},
     {"mission_id": 3, "name": "搞笑小剧场", "desc": "投稿小剧场赢现金", "tag": "搞笑"}]


def test_mission_cross_domain_no_match(monkeypatch):
    """错配防线: 活动关键词未在稿件语境同现 → 宁可不参加。
    修马蹄被"美食"词拖进美食活动是真实事故: 错配(审核拒稿/蹭活动嫌疑)
    成本远高于漏配(视频照常发布)。"""
    _fake(monkeypatch, M)
    cfg = _cfg({"adventure": ["旅途", "探险"]})
    item = {"title": "丛林里的秘密小屋", "tags": '["荒野建造"]', "orig_title": "jungle hut",
            "uploader": "Primitive", "tid": 0, "source_name": "", "line": "adventure"}
    assert missions.pick_mission(cfg, "adventure", item) is None


def test_mission_two_way_hit_matches(monkeypatch):
    """关键词同现于活动名与稿件语境 → 正常参加。"""
    _fake(monkeypatch, M)
    cfg = _cfg({"adventure": ["旅途", "探险"]})
    item = {"title": "徒步穿越雨林之旅", "tags": '["旅途","户外"]', "line": "adventure"}
    m = missions.pick_mission(cfg, "adventure", item)
    assert m and m["mission_id"] == 2


def test_ctx_hit_outranks_plain_hit(monkeypatch):
    """两个活动都命中时, 语境也一致的排前。"""
    ms = M + [{"mission_id": 4, "name": "美食侦探团", "desc": "美食测评活动", "tag": "美食"}]
    _fake(monkeypatch, ms)
    cfg = _cfg({"factory": ["美食"]})
    item = {"title": "糖果工厂流水线", "tags": '["美食","工厂"]', "line": "factory"}
    m = missions.pick_mission(cfg, "factory", item)
    assert m["mission_id"] in (1, 4)           # 美食类获胜而非无关活动
    # 两个美食活动平分秋色时先出现的赢; 关键是打败了不同主题的竞争者
    # 单关键词对决: 纯旅途活动(1命中0语境, 2分) 应输给 美食活动(1命中+1语境, 3分)
    ms2 = ms + [{"mission_id": 5, "name": "一个人的旅途", "desc": "旅行记录", "tag": "旅行"}]
    _fake(monkeypatch, ms2)
    cfg2 = _cfg({"factory": ["美食", "旅途"]})
    m2 = missions.pick_mission(cfg2, "factory", item)
    assert m2["mission_id"] in (1, 4)          # 语境同线加权生效
    # 但双关键词命中的活动(即便语境不验)应赢过单关键词+语境——主题贴合度优先
    ms3 = ms + [{"mission_id": 6, "name": "旅途美食两不误", "desc": "边旅行边吃", "tag": "旅行"}]
    _fake(monkeypatch, ms3)
    m3 = missions.pick_mission(cfg2, "factory", item)
    assert m3["mission_id"] == 6               # 2命中+1语境=5分 > 1命中+1语境=3分


def test_no_keyword_no_mission(monkeypatch):
    _fake(monkeypatch, M)
    cfg = _cfg({"music": ["音乐", "翻唱"]})
    assert missions.pick_mission(cfg, "music", {"title": "x", "tags": "[]"}) is None


def test_disabled_returns_none(monkeypatch):
    _fake(monkeypatch, M)
    cfg = {"settings": {}, "sources": [], "missions": {"enabled": False, "match": {"music": ["美食"]}}}
    assert missions.pick_mission(cfg, "music", {}) is None


def test_unknown_line_returns_none(monkeypatch):
    _fake(monkeypatch, M)
    cfg = _cfg({"music": ["美食"]})
    assert missions.pick_mission(cfg, "nosuchline", {"title": "x"}) is None


# ---------- LLM 语义匹配 ----------

def _llm_cfg(match):
    return {"settings": {}, "sources": [], "llm": {"enabled": True, "backend": "api"},
            "missions": {"enabled": True, "llm": True, "match": match}}


def _fake_llm(monkeypatch, missions_list, answer):
    monkeypatch.setattr(missions, "fetch_missions", lambda c, force=False: missions_list)
    monkeypatch.setattr(missions.llm if hasattr(missions, "llm") else missions,
                        "is_enabled", lambda c: True, raising=False)
    import pipeline.llm as llmmod
    monkeypatch.setattr(llmmod, "is_enabled", lambda c: True)
    monkeypatch.setattr(llmmod, "gen_json", lambda c, s, u, schema=None, timeout=None: answer)


def test_llm_picks_semantic_fit(monkeypatch):
    """词汇鸿沟用例: 风暴视频语义贴合"看世界"活动, 即便字面零重合。"""
    item = {"title": "【风暴实拍】完美龙卷风", "tags": '["风暴","自然"]',
            "line": "weather", "tid": 0, "source_name": ""}
    _fake_llm(monkeypatch, M, {"choose": 2, "reason": "自然力量实拍贴合看世界主题"})
    m = missions.pick_mission(_llm_cfg({"weather": ["自然"]}), "weather", item)
    assert m and m["mission_id"] == 2


def test_llm_zero_means_no_participation(monkeypatch):
    """模型明确判断无贴合 → 不参加, 不再落回关键词兜底。"""
    item = {"title": "【沉浸式修马蹄】生锈马蹄变镜面", "tags": '["修复"]',
            "line": "relax", "tid": 0, "source_name": ""}
    _fake_llm(monkeypatch, M, {"choose": 0, "reason": "修马蹄与所有活动主题不符"})
    assert missions.pick_mission(_llm_cfg({"relax": ["美食", "解压"]}), "relax", item) is None


def test_llm_invalid_id_falls_back_to_keyword(monkeypatch):
    """模型返回候选外id → 回退关键词严格双向; 双向也无同现则不参加。"""
    item = {"title": "随便一个视频", "tags": "[]", "line": "relax", "tid": 0, "source_name": ""}
    _fake_llm(monkeypatch, M, {"choose": 999, "reason": "幻觉"})
    assert missions.pick_mission(_llm_cfg({"relax": ["美食"]}), "relax", item) is None


def test_llm_none_falls_back_to_keyword(monkeypatch):
    """LLM调用失败 → 关键词严格双向兜底仍工作: 美食稿配美食活动。"""
    item = {"title": "糖果工厂流水线", "tags": '["美食","工厂"]', "line": "factory",
            "tid": 0, "source_name": ""}
    _fake_llm(monkeypatch, M, None)
    m = missions.pick_mission(_llm_cfg({"factory": ["美食"]}), "factory", item)
    assert m and m["mission_id"] == 1
