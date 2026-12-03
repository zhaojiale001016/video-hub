"""AI 剪辑工厂: 证据解析/计划校验/确定性渲染/转发布条目。"""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import shutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.db import DB  # noqa: E402
from pipeline import clips  # noqa: E402


def test_parse_srt_and_validate():
    cues = clips.parse_srt.__wrapped__ if hasattr(clips.parse_srt, "__wrapped__") else None
    # 直接写临时文件由下方 fixture 覆盖; 这里专测 validator 硬约束
    plan = {"title": "t", "segments": [
        {"start": -2, "end": 3, "reason": "a"},
        {"start": 2, "end": 8, "reason": "overlap"},
        {"start": 10, "end": 12, "reason": "b"},
        {"start": 999, "end": 1002, "reason": "out"}]}
    out = clips.validate_plan(plan, duration=30, target_sec=5)
    assert len(out["segments"]) == 2
    assert out["segments"][0]["start"] == 0 and out["segments"][1]["end"] == 12
    with pytest.raises(ValueError):
        clips.validate_plan({"segments": [{"start": 99, "end": 100}]}, 30, 10)


def test_parse_srt_file(tmp_path):
    p = tmp_path / "a.srt"
    p.write_text("1\n00:00:01,000 --> 00:00:02,500\n你好 <b>世界</b>\n\n", encoding="utf-8")
    rows = clips.parse_srt(str(p))
    assert rows == [{"start": 1.0, "end": 2.5, "text": "你好 世界"}]


def test_fallback_plan_nonoverlap():
    ev = {"duration": 120, "title": "测试", "scenes": [20, 50, 90],
          "cues": [{"start": i, "end": i + 1, "text": "关键内容"} for i in range(0, 110, 3)]}
    plan = clips.validate_plan(clips._fallback_plan(ev, 45), 120, 45)
    assert plan["segments"] and plan["total_duration"] >= 15
    for a, b in zip(plan["segments"], plan["segments"][1:]):
        assert a["end"] <= b["start"]


def test_aspect_filter_shape():
    f = clips.aspect_filter(1920, 1080, "9:16")
    assert "crop" in f and "scale=1080:1920" in f
    assert clips.aspect_filter(0, 0, "16:9").endswith("crop=1920:1080")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
def test_render_and_clip_to_item(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=20",
                    "-f", "lavfi", "-i", "sine=frequency=800:sample_rate=44100",
                    "-t", "8", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)],
                   capture_output=True, check=True)
    db = DB(str(tmp_path / "t.db"))
    iid = db.insert_item({"source_name": "s", "line": "test", "platform": "local",
                          "source_id": "x", "source_url": "", "orig_title": "T"})
    db.update(iid, file_path=str(src), status="ready")
    cfg = {"settings": {"download_dir": str(tmp_path / "dl")}, "llm": {"enabled": False}}
    plan = clips.validate_plan({"title": "高光", "segments": [
        {"start": 1, "end": 3, "reason": "a"}, {"start": 5, "end": 7, "reason": "b"}]}, 8, 5)
    rendered = clips.render_clip(db.get(iid), plan, cfg, "16:9")
    assert Path(rendered["file_path"]).exists() and rendered["qa"]["ok"]
    cid = db.insert_clip(iid, title="高光", file_path=rendered["file_path"],
                         cover_path=rendered["cover_path"])
    new_id = clips.clip_to_item(db, cfg, cid)
    it = db.get(new_id)
    assert it["platform"] == "local" and Path(it["file_path"]).exists()


def test_clip_item_inherits_parent_source_and_delete_preserves_clips(tmp_path):
    from pipeline.uploader import _delete_files
    db = DB(str(tmp_path / "t.db"))
    d = tmp_path / "dl" / "1"; (d / "clips").mkdir(parents=True)
    (d / "video.mp4").write_bytes(b"v"); (d / "clips" / "c.mp4").write_bytes(b"c")
    iid = db.insert_item({"source_name": "s", "line": "test", "platform": "youtube",
                          "source_id": "x", "source_url": "https://parent"})
    db.update(iid, file_path=str(d / "video.mp4"))
    cid = db.insert_clip(iid, title="c", file_path=str(d / "clips" / "c.mp4"))
    cfg = {"settings": {"download_dir": str(tmp_path / "dl"), "default_copyright": 2}}
    new_id = clips.clip_to_item(db, cfg, cid)
    assert db.get(new_id)["source_url"] == "https://parent"
    _delete_files(db.get(iid), db)
    assert not (d / "video.mp4").exists() and (d / "clips" / "c.mp4").exists()


def test_evidence_cache_reuses_expensive_detection(tmp_path, monkeypatch):
    src = tmp_path / "v.mp4"; src.write_bytes(b"fake")
    sub = tmp_path / "v.srt"; sub.write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n\n", encoding="utf-8")
    item = {"id": 1, "file_path": str(src), "subtitle_path": str(sub), "duration": 10,
            "title": "T", "orig_title": "T", "uploader": "u", "line": "test"}
    monkeypatch.setattr(clips.assets, "probe_media", lambda fp: {"exists": True, "duration": 10, "width": 100, "height": 100})
    calls = {"scene": 0, "silence": 0}
    monkeypatch.setattr(clips, "detect_scenes", lambda fp, d: calls.__setitem__("scene", calls["scene"] + 1) or [2.0])
    monkeypatch.setattr(clips, "detect_silences", lambda fp, d: calls.__setitem__("silence", calls["silence"] + 1) or [])
    ev1 = clips.build_evidence(item, {})
    ev2 = clips.build_evidence({**item, "title": "改名"}, {})
    assert calls == {"scene": 1, "silence": 1}
    assert ev1.get("cached") is not True and ev2["cached"] is True and ev2["title"] == "改名"
    src.write_bytes(b"fake-changed")
    clips.build_evidence(item, {})
    assert calls["scene"] == 2


def test_evidence_includes_embedded_chapters(tmp_path, monkeypatch):
    """yt-dlp 默认把 YouTube 章节嵌进 mp4——证据包要读出来给 LLM 当语义分段线索。"""
    from pipeline import clips
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    monkeypatch.setattr(clips.assets, "probe_media",
                        lambda fp: {"exists": True, "duration": 100, "width": 100, "height": 100})
    monkeypatch.setattr(clips, "detect_scenes", lambda fp, d: [])
    monkeypatch.setattr(clips, "detect_silences", lambda fp, d: [])
    monkeypatch.setattr(clips, "read_chapters", lambda fp: [
        {"start": 0.0, "end": 30.0, "title": "开场"},
        {"start": 30.0, "end": 100.0, "title": "正片"}])
    ev = clips.build_evidence({"id": 1, "file_path": str(v), "title": "t"})
    assert ev["chapters"][1]["title"] == "正片"
    assert ev["chapters"][0]["end"] == 30.0


def test_evidence_without_chapters_empty_list(tmp_path, monkeypatch):
    """无章节(非 YouTube/本地片)不影响证据包。"""
    from pipeline import clips
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    monkeypatch.setattr(clips.assets, "probe_media",
                        lambda fp: {"exists": True, "duration": 10, "width": 100, "height": 100})
    monkeypatch.setattr(clips, "detect_scenes", lambda fp, d: [])
    monkeypatch.setattr(clips, "detect_silences", lambda fp, d: [])
    monkeypatch.setattr(clips, "read_chapters", lambda fp: [])
    ev = clips.build_evidence({"id": 1, "file_path": str(v), "title": "t"})
    assert ev["chapters"] == []


def test_read_chapters_parses_ffprobe_json(tmp_path, monkeypatch):
    """ffprobe 输出解析: start/end 转 float, tags.title 缺失给空串; 异常返回 []。"""
    import json as _json
    from pipeline import clips

    class R:
        returncode = 0
        stdout = _json.dumps({"chapters": [
            {"start_time": "0.000000", "end_time": "12.500000", "tags": {"title": "intro"}},
            {"start_time": "12.500000", "end_time": "60.000000", "tags": {}}]})

    monkeypatch.setattr(clips.subprocess, "run", lambda *a, **k: R())
    ch = clips.read_chapters("x.mp4")
    assert ch == [{"start": 0.0, "end": 12.5, "title": "intro"},
                  {"start": 12.5, "end": 60.0, "title": ""}]
    monkeypatch.setattr(clips.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("no ffprobe")))
    assert clips.read_chapters("x.mp4") == []


def test_visual_first_clip_prompt_uses_low_language_cost_source(monkeypatch):
    """体育/电竞等低语言成本源: LLM 选段提示必须明确避开讲解/访谈, 优先动作画面。"""
    ev = {"duration": 120, "title": "NBA Top 10 Plays", "line": "sports", "source_name": "nba_hi",
          "scenes": [20, 50], "silences": [], "chapters": [],
          "cues": [{"start": 1, "end": 4, "text": "what a play"}]}
    cfg = {"llm": {"enabled": True, "timeout": 5},
           "sources": [{"name": "nba_hi", "line": "sports", "language_cost": "low"}]}
    seen = {}

    def fake_gen(cfg, system, user, schema, timeout=None):
        seen["system"] = system
        return {"title": "高光", "segments": [{"start": 10, "end": 20, "reason": "动作"}]}

    monkeypatch.setattr(clips.llm, "is_enabled", lambda c: True)
    monkeypatch.setattr(clips.llm, "gen_json", fake_gen)
    plan = clips.make_plan(ev, cfg, target_sec=20)
    assert plan["segments"]
    assert "低语言成本" in seen["system"] and "避开" in seen["system"]


def test_visual_first_fallback_prefers_scene_density_over_speech_density():
    """普通剪辑可以追字幕密度; 视觉集锦不能将长篇英文旁白当成看点。"""
    cues = []
    for i in range(0, 40, 2):
        cues.append({"start": i, "end": i + 1.5, "text": "这是一段很密集的英文讲解台词"})
    ev = {"duration": 100, "title": "t", "scenes": [67, 69, 71], "cues": cues}
    talky = clips.validate_plan(clips._fallback_plan(ev, 30, visual_first=False), 100, 30)
    visual = clips.validate_plan(clips._fallback_plan(ev, 30, visual_first=True), 100, 30)
    assert talky["segments"][0]["start"] < 45
    assert any(s["start"] < 75 and s["end"] > 60 for s in visual["segments"])


def test_evidence_preserves_original_language_metadata_for_visual_detection(tmp_path, monkeypatch):
    """处理后 title 变成中文稿件题; 视觉/语言成本判定仍必须看到原始英文标题与简介。"""
    v = tmp_path / "v.mp4"; v.write_bytes(b"x")
    monkeypatch.setattr(clips.assets, "probe_media",
                        lambda fp: {"exists": True, "duration": 100, "width": 100, "height": 100})
    monkeypatch.setattr(clips, "detect_scenes", lambda fp, d: [])
    monkeypatch.setattr(clips, "detect_silences", lambda fp, d: [])
    ev = clips.build_evidence({"id": 1, "file_path": str(v), "title": "中文标题",
                               "orig_title": "Best goals highlights compilation",
                               "orig_desc": "documentary-free action moments"})
    assert ev["orig_title"] == "Best goals highlights compilation"
    assert "action moments" in ev["orig_desc"]
