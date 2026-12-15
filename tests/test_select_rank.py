"""下载挑选打分与排序: view_count 质量信号 + 时长甜区 + 排序稳定性。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.downloader import _pop_score, _dur_score, select_score, rank_for_download, _interleave_by_line


def test_pop_score_log_scale():
    assert _pop_score(None) == 0.5                  # 无数据=中性(不歧视新片)
    assert _pop_score(1_000_000) == 1.0             # 1M+ 满分
    assert abs(_pop_score(10_000) - 4 / 6) < 0.01   # 10k≈0.67
    assert abs(_pop_score(1_000) - 0.5) < 0.01
    assert _pop_score(0) < 0.2                      # 真0播放=低分(与None区分)


def test_dur_score_sweet_spot():
    assert _dur_score(20 * 60) == 1.0               # 20分钟甜区
    assert _dur_score(4 * 60) == 1.0
    assert _dur_score(35 * 60) == 1.0
    assert _dur_score(50 * 60) == 0.7               # 长片软惩罚
    assert _dur_score(90 * 60) == 0.4               # 超长重惩罚
    assert _dur_score(90) == 0.3                    # <2min 太碎
    assert _dur_score(3 * 60) == 0.7                # 2-4min 中等
    assert _dur_score(0) == 0.6                     # 未知时长中性偏上


def test_select_score_weights_configurable():
    it = {"view_count": 1_000_000, "duration": 20 * 60}
    assert abs(select_score(it, None) - 0.865) < 0.01               # 默认含中性观众适配 .55
    cfg = {"settings": {"select_w_popularity": 1.0, "select_w_duration": 0.0, "select_w_audience": 0.0}}
    assert abs(select_score(it, cfg) - 1.0) < 0.01
    it2 = {"view_count": 100, "duration": 90 * 60}
    assert select_score(it, None) > select_score(it2, None)         # 爆款甜区 > 冷片超长


def test_rank_orders_by_score_then_recency():
    items = [
        {"id": 1, "view_count": 100, "duration": 600},        # 低分
        {"id": 2, "view_count": 500_000, "duration": 600},    # 高分
        {"id": 3, "view_count": 500_000, "duration": 600},    # 同分, id新→排前
    ]
    out = rank_for_download(items)
    assert [x["id"] for x in out] == [3, 2, 1]


def test_rank_then_interleave_keeps_line_mix():
    """高分集中单线时不挤占其他线: interleave 后每线第一条仍按分数内序。"""
    items = [
        {"id": 1, "line": "a", "view_count": 900_000, "duration": 600},
        {"id": 2, "line": "a", "view_count": 800_000, "duration": 600},
        {"id": 3, "line": "b", "view_count": 100, "duration": 600},
    ]
    mixed = _interleave_by_line(rank_for_download(items))
    lines = [x["line"] for x in mixed]
    assert lines[0] == "a" and lines[1] == "b"      # 线轮转仍在
    assert mixed[0]["id"] == 1                      # a线内高分先出


def test_view_count_migration_and_insert(tmp_path):
    """v7迁移后 insert_item 落 view_count; 旧行保持 NULL。"""
    from pipeline.db import DB
    db = DB(str(tmp_path / "t.db"))
    cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(items)")}
    assert "view_count" in cols
    rid = db.insert_item({"source_name": "s", "line": "l", "platform": "yt",
                          "source_id": "x1", "view_count": 42000})
    assert db.get(rid)["view_count"] == 42000
    rid2 = db.insert_item({"source_name": "s", "line": "l", "platform": "yt",
                           "source_id": "x2"})
    assert db.get(rid2)["view_count"] is None       # 未捕获=NULL, 与0区分


def test_touch_view_count_backfill(tmp_path):
    """轮询回填: NULL→有值, 单调只涨不跌。"""
    from pipeline.db import DB
    db = DB(str(tmp_path / "t.db"))
    rid = db.insert_item({"source_name": "s", "line": "l", "platform": "yt", "source_id": "v1"})
    assert db.get(rid)["view_count"] is None
    db.touch_view_count("yt", "v1", 5000)          # 回填
    assert db.get(rid)["view_count"] == 5000
    db.touch_view_count("yt", "v1", 3000)          # 跌了不更新
    assert db.get(rid)["view_count"] == 5000
    db.touch_view_count("yt", "v1", 9000)          # 涨了刷新
    assert db.get(rid)["view_count"] == 9000
    db.touch_view_count("yt", "nonexistent", 100)  # 不存在不炸


def test_interleave_rotation_fairness():
    """按天旋转: 奖励槽位不固定喂前几线——rotate=0/1 时首槽线不同, 各线逐日轮庄。"""
    items = [{"id": i, "line": ln, "view_count": 100, "duration": 600}
             for i, ln in enumerate(["a", "a", "b", "c"], 1)]
    day0 = _interleave_by_line(items, rotate=0)
    day1 = _interleave_by_line(items, rotate=1)
    assert day0[0]["line"] == "a"          # 不旋转时 a 先
    assert day1[0]["line"] == "b"          # 旋转1位后 b 先(奖励槽让给b)
    assert {x["line"] for x in day0[:3]} == {"a", "b", "c"}   # 多样性保持
    # 单线时旋转不炸
    one = _interleave_by_line([{"id": 1, "line": "x"}], rotate=5)
    assert len(one) == 1


def test_local_originals_get_neutral_audience_score():
    """语言成本是搬运/外语内容指标; 本地原创解说不能被该策略误伤。"""
    cfg = {"settings": {"select_w_popularity": 0, "select_w_duration": 0, "select_w_audience": 1}}
    local = {"platform": "local", "duration": 600, "orig_title": "我的深度分析教程"}
    foreign = {"platform": "youtube", "duration": 600, "orig_title": "analysis documentary interview"}
    assert abs(select_score(local, cfg) - 0.55) < 0.01
    assert select_score(foreign, cfg) < 0.2


def test_select_score_zero_or_negative_weights_fall_back():
    """手写 yaml 把三项权重都配成 0/负值时不能全稿同分——回退默认权重。"""
    it = {"view_count": 1_000_000, "duration": 20 * 60}
    zero = {"settings": {"select_w_popularity": 0, "select_w_duration": 0, "select_w_audience": 0}}
    negative = {"settings": {"select_w_popularity": -1, "select_w_duration": -1, "select_w_audience": -1}}
    assert abs(select_score(it, zero) - 0.865) < 0.01
    assert abs(select_score(it, negative) - 0.865) < 0.01


def test_recency_score_fresh_beats_old_and_evergreen_neutral():
    import time
    from pipeline.downloader import _recency_score
    now = time.time()
    fresh = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 6 * 3600))
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30 * 86400))
    cfg = {"settings": {"recency_half_life_h": 72}, "sources": [
        {"name": "s", "line": "sports"},
        {"name": "ever", "line": "sports", "evergreen": True},
    ]}
    a = {"source_name": "s", "upload_date": fresh}
    b = {"source_name": "s", "upload_date": old}
    assert _recency_score(a, cfg, now=now) > 0.8
    assert _recency_score(b, cfg, now=now) < 0.1
    assert _recency_score({**a, "source_name": "ever"}, cfg, now=now) == 0.55
    assert _recency_score({"source_name": "s", "upload_date": ""}, cfg, now=now) == 0.55


def test_select_score_recency_weight_is_opt_in():
    import time
    today = time.strftime("%Y%m%d", time.gmtime())
    old = time.strftime("%Y%m%d", time.gmtime(time.time() - 20 * 86400))
    base = {"view_count": 1000, "duration": 600, "orig_title": "NBA highlights"}
    fresh = {**base, "id": 1, "upload_date": today}
    stale = {**base, "id": 2, "upload_date": old}
    off = {"settings": {"select_w_popularity": 0, "select_w_duration": 0,
                        "select_w_audience": 0, "select_w_recency": 0}}
    on = {"settings": {"select_w_popularity": 0, "select_w_duration": 0,
                       "select_w_audience": 0, "select_w_recency": 1,
                       "recency_half_life_h": 72}}
    assert abs(select_score(fresh, off) - select_score(stale, off)) < 0.001
    assert select_score(fresh, on) > select_score(stale, on)


def test_interleave_focus_first_keeps_focus_before_fallback_lines():
    from pipeline.downloader import interleave_focus_first
    cfg = {"settings": {"focus_lines": ["sports", "esports"]}}
    items = [
        {"id": 1, "line": "relax"}, {"id": 2, "line": "sports"},
        {"id": 3, "line": "food"}, {"id": 4, "line": "esports"},
    ]
    assert [x["id"] for x in interleave_focus_first(items, cfg)] == [2, 4, 1, 3]
    assert [x["id"] for x in interleave_focus_first(items, {"settings": {}})] == [1, 2, 3, 4]


def test_focus_core_lines_get_spread_weighted_slots():
    from pipeline.downloader import interleave_focus_first
    cfg = {"settings": {"focus_lines": ["a", "b", "c"],
                        "focus_core_lines": ["a"], "focus_core_weight": 2}}
    items = ([{"id": i, "line": "a"} for i in (1, 2, 3)]
             + [{"id": i, "line": "b"} for i in (4, 5)]
             + [{"id": 6, "line": "c"}])
    out = interleave_focus_first(items, cfg)
    assert [x["line"] for x in out[:4]] == ["a", "b", "c", "a"]  # 加权槽穿插, 不把 a 连发
    assert [x["line"] for x in out].count("a") == 3
    assert len(out) == len(items)


def test_focus_core_lines_do_not_boost_fallback_nonfocus():
    from pipeline.downloader import interleave_focus_first
    cfg = {"settings": {"focus_lines": ["b"],
                        "focus_core_lines": ["a"], "focus_core_weight": 2}}
    items = [{"id": 1, "line": "a"}, {"id": 2, "line": "b"},
             {"id": 3, "line": "a"}]
    assert [x["id"] for x in interleave_focus_first(items, cfg)] == [2, 1, 3]


def test_focus_core_weight_requires_focus_lines_enabled():
    from pipeline.downloader import interleave_focus_first
    items = ([{"id": f"a{i}", "line": "a"} for i in range(3)]
             + [{"id": f"b{i}", "line": "b"} for i in range(3)])
    plain = [x["id"] for x in interleave_focus_first(items, {"settings": {}})]
    stale_core_only = [x["id"] for x in interleave_focus_first(
        items, {"settings": {"focus_core_lines": ["a"], "focus_core_weight": 2}})]
    assert stale_core_only == plain


def test_focus_core_weighted_slots_do_not_repeat_line_while_peers_remain():
    from pipeline.downloader import interleave_focus_first
    cfg = {"settings": {"focus_lines": ["a", "b", "c"],
                        "focus_core_lines": ["c"], "focus_core_weight": 2}}
    items = ([{"id": f"a{i}", "line": "a"} for i in range(3)]
             + [{"id": f"b{i}", "line": "b"} for i in range(3)]
             + [{"id": f"c{i}", "line": "c"} for i in range(6)])
    lines = [x["line"] for x in interleave_focus_first(items, cfg)]
    assert lines == ["c", "a", "b", "c", "a", "c", "b", "c", "a", "c", "b", "c"]
    assert all(a != b for a, b in zip(lines, lines[1:]))


def test_recency_falls_back_to_first_seen_when_flat_entry_has_no_upload_date():
    import time
    from pipeline.downloader import _recency_score
    now = time.time()
    cfg = {"settings": {"recency_half_life_h": 72}}
    fresh = {"source_name": "unknown", "upload_date": "", "created_at": int(now - 6 * 3600)}
    old = {"source_name": "unknown", "upload_date": "", "created_at": int(now - 30 * 86400)}
    assert _recency_score(fresh, cfg, now=now) > _recency_score(old, cfg, now=now)
    assert _recency_score({"source_name": "unknown", "upload_date": "", "created_at": 0}, cfg, now=now) == 0.55


def test_entry_upload_date_accepts_ytdlp_timestamp_variants():
    from pipeline.downloader import _entry_upload_date
    assert _entry_upload_date({"upload_date": "20261201"}) == "20261201"
    assert _entry_upload_date({"timestamp": 1767225600}) == "1767225600"
    assert _entry_upload_date({"timestamp": 1767225600.0}) == "1767225600"
    from pipeline.downloader import _upload_ts
    assert _upload_ts("1767225600.0") == 1767225600.0
    assert _upload_ts(20261213) == _upload_ts("20261213")
    assert _entry_upload_date({"release_timestamp": 1767225600}) == "1767225600"
    assert _entry_upload_date({}) == ""


def test_title_date_fallback_parses_full_match_dates_only():
    from pipeline.downloader import _entry_upload_date, _title_date
    assert _title_date("NBA's Top 10 Plays of the Night | December 13, 2026") == "20261213"
    assert _title_date("Sabres vs. Senators | NHL Highlights | Dec 14, 2026") == "20261214"
    assert _title_date("NBA Highlights | Dec 14,2026") == "20261214"
    assert _title_date("13 December 2026 best goals") == "20261213"
    assert _title_date("2026-12-13 finals highlights") == "20261213"
    assert _title_date("2026年12月13日 总决赛高光") == "20261213"
    assert _title_date("Best AWP Flicks & Insane Kills 2024") == ""
    assert _title_date("Funniest NBA Moments and Bloopers of 2026/2027") == ""
    assert _entry_upload_date({"title": "NBA Top Plays | December 13, 2026"}) == "20261213"


def test_recency_title_date_beats_first_seen_for_dated_sports_backlog():
    import datetime as dt
    import time
    from pipeline.downloader import _recency_score
    now = time.time()
    cfg = {"settings": {"recency_half_life_h": 24}}
    old_dt = dt.datetime.now(dt.UTC) - dt.timedelta(days=14)
    old_title_date = f"{old_dt:%B} {old_dt.day}, {old_dt.year}"
    stale_title = {"source_name": "unknown", "upload_date": "",
                   "created_at": int(now - 3600),
                   "orig_title": f"NBA's Top 10 Plays of the Night | {old_title_date}"}
    undated = dict(stale_title, orig_title="NBA Top Plays of the Night")
    assert _recency_score(stale_title, cfg, now=now) <= 0.05
    assert _recency_score(undated, cfg, now=now) > 0.9
