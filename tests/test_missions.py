"""missions.pick_mission 打分: 活动文本命中是门槛, 语境命中只加权。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from pipeline import missions


def _cfg(match):
    return {"settings": {}, "sources": [], "missions": {"enabled": True, "match": match}}


def _fake(monkeypatch, ms):
    monkeypatch.setattr(missions, "fetch_missions", lambda c, force=False: ms)


M = [{"mission_id": 1, "name": "我在B站做美食", "desc": "投稿美食制作稿件", "tag": "美食"},
     {"mission_id": 2, "name": "跟着UP主看世界", "desc": "每一段旅途都值得被看见", "tag": "旅行"},
     {"mission_id": 3, "name": "搞笑小剧场", "desc": "投稿小剧场赢现金", "tag": "搞笑"}]


def test_mission_text_hit_without_ctx_now_matches(monkeypatch):
    """放宽核心: 外语片译制标题字面不含关键词(丛林小屋≠探险), 只命中活动文本也该能参加。"""
    _fake(monkeypatch, M)
    cfg = _cfg({"adventure": ["旅途", "探险"]})
    item = {"title": "丛林里的秘密小屋", "tags": '["荒野建造"]', "orig_title": "jungle hut",
            "uploader": "Primitive", "tid": 0, "source_name": "", "line": "adventure"}
    m = missions.pick_mission(cfg, "adventure", item)
    assert m and m["mission_id"] == 2          # 旅途命中活动文本即可, 不再要求语境同现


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
