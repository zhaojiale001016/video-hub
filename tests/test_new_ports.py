"""新增移植模块的纯逻辑测试: notify 扇出 / idle_window / dubbing / douyin_src。"""
import sys
import shutil
import subprocess
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import notify, downloader, dubbing, douyin_src  # noqa: E402


# ---- notify.push ----

def _cfg(notify=None):
    return {"settings": {"notify": notify} if notify is not None else {}}


def test_push_no_channels(monkeypatch):
    calls = []
    monkeypatch.setattr(notify.httpx, "post", lambda *a, **k: calls.append(a))
    assert notify.push(_cfg(), "t", "m") == {}
    assert calls == []


def test_push_bark_fanout(monkeypatch):
    class R:
        status_code = 200
        def json(self): return {"code": 200}
    urls = []
    monkeypatch.setattr(notify.httpx, "post",
                        lambda url, json, timeout: (urls.append((url, json)), R())[1])
    cfg = _cfg({"bark": "https://api.day.app/K1/, https://api.day.app/K2/"})
    assert notify.push(cfg, "T", "M") == {"bark": 2}
    assert urls[0][0] == "https://api.day.app/K1/" and urls[1][1]["title"] == "T"


def test_push_failure_isolated(monkeypatch):
    monkeypatch.setattr(notify.httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    # bark 失败不影响其余渠道记账; 未配置渠道不出现
    assert notify.push(_cfg({"bark": "https://b/"}), "t", "m") == {"bark": 0}


def test_split_chinese_comma():
    assert notify._split("a，b,c") == ["a", "b", "c"]


# ---- idle_window ----

def _at(h, m):
    return time.mktime((2024, 6, 1, h, m, 0, 0, 0, -1))


def _idle_cfg(w):
    return {"settings": {"idle_window": w}}


def test_idle_window_empty_means_always():
    for w in (None, "", "  "):
        assert downloader.idle_window_open(_idle_cfg(w), _at(15, 0))


def test_idle_window_normal_range():
    cfg = _idle_cfg("02:00-07:00")
    assert downloader.idle_window_open(cfg, _at(2, 0))
    assert downloader.idle_window_open(cfg, _at(6, 59))
    assert not downloader.idle_window_open(cfg, _at(7, 0))
    assert not downloader.idle_window_open(cfg, _at(23, 30))


def test_idle_window_cross_midnight():
    cfg = _idle_cfg("22:00-06:00")
    assert downloader.idle_window_open(cfg, _at(23, 59))
    assert downloader.idle_window_open(cfg, _at(0, 30))
    assert not downloader.idle_window_open(cfg, _at(12, 0))


def test_idle_window_same_start_end_means_off():
    assert not downloader.idle_window_open(_idle_cfg("03:00-03:00"), _at(3, 0))


def test_idle_window_bad_format_means_always():
    assert downloader.idle_window_open(_idle_cfg("晚上十点到早上六点"), _at(12, 0))


# ---- dubbing ----

def test_dub_enabled_gate():
    assert not dubbing.enabled_for({"line": "adventure"}, {"dub": {}})
    assert not dubbing.enabled_for({"line": "adventure"},
                                   {"dub": {"enabled": True,
                                            "lines": {"adventure": False}}})
    assert dubbing.enabled_for({"line": "vlog"},
                               {"dub": {"enabled": True,
                                        "lines": {"adventure": False}}})


def test_fit_within_and_clamp():
    import numpy as np
    a = np.ones(100, dtype=np.float32)
    assert len(dubbing._fit(a, 200, 1.6)) == 100          # 本来就放得下
    got = dubbing._fit(np.ones(160, dtype=np.float32), 100, 1.6)
    assert len(got) == 100                                # 1.6x 内重采样进缝
    got = dubbing._fit(np.ones(500, dtype=np.float32), 100, 1.6)
    assert len(got) == 100                                # 压不动直接截断
    assert np.all(got == 1)


def test_subtitle_segs_parse(tmp_path):
    srt = tmp_path / "video.zh.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\n你好\n\n"
                   "2\n00:00:05,000 --> 00:00:06,000\n世界\n\n"
                   "3\n00:02:00,000 --> 00:02:01,000\n超界\n", encoding="utf-8")
    segs = dubbing._subtitle_segs(str(srt), total_s=60.0)
    assert [(s["t"], s["text"]) for s in segs] == [(1.0, "你好"), (5.0, "世界")]
    # 超出 total_s 的段被剔除


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
def test_interrupted_burn_removes_partial_output(tmp_path, monkeypatch):
    from pipeline import subtitle
    src = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                   capture_output=True, check=True)
    srt = tmp_path / "video.zh.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")

    def fake_run(cmd, *args, **kwargs):
        Path(cmd[-1]).write_bytes(b"partial")
        raise KeyboardInterrupt()
    monkeypatch.setattr(subtitle, "_run_ffmpeg_progress", fake_run)
    with pytest.raises(KeyboardInterrupt):
        subtitle.burn_subtitle(str(src), str(srt), {"subtitles": {}}, 0)
    assert not (tmp_path / "video_sub.mp4").exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
def test_pre_spawn_burn_error_preserves_existing_output(tmp_path, monkeypatch):
    from pipeline import subtitle
    src = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                   capture_output=True, check=True)
    srt = tmp_path / "video.zh.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")
    old = tmp_path / "video_sub.mp4"
    old.write_bytes(b"good")

    def fake_run(cmd, *args, **kwargs):
        raise OSError("ffmpeg missing")
    monkeypatch.setattr(subtitle, "_run_ffmpeg_progress", fake_run)
    with pytest.raises(OSError):
        subtitle.burn_subtitle(str(src), str(srt), {"subtitles": {}}, 0)
    assert old.read_bytes() == b"good"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
def test_burn_crf_is_configurable(tmp_path, monkeypatch):
    from pipeline import subtitle
    src = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                   capture_output=True, check=True)
    srt = tmp_path / "video.zh.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")
    seen = []

    class R:
        returncode = 0
        stderr = ""

    def fake_run(cmd, *args, **kwargs):
        seen.extend(cmd)
        Path(cmd[-1]).write_bytes(b"mp4")
        return R()
    monkeypatch.setattr(subtitle, "_run_ffmpeg_progress", fake_run)
    assert subtitle.burn_subtitle(str(src), str(srt), {"subtitles": {"burn_crf": 23}}, 0)
    assert seen[seen.index("-crf") + 1] == "23"


def test_failed_dub_mix_removes_partial_output(tmp_path, monkeypatch):
    import numpy as np
    video = tmp_path / "video_sub.mp4"
    video.write_bytes(b"source")
    out = tmp_path / "video_dub.mp4"
    monkeypatch.setattr(dubbing, "_has_audio", lambda _: False)

    class R:
        returncode = 1
        stderr = "mix boom"

    def fake_run(cmd, **kwargs):
        out.write_bytes(b"partial")
        return R()
    monkeypatch.setattr(dubbing.subprocess, "run", fake_run)
    assert dubbing._mix(str(video), np.zeros(160, dtype=np.float32), str(out), 0.1) is False
    assert not out.exists()
    assert not (tmp_path / "narr.pcm").exists()


def test_pre_spawn_mix_error_preserves_existing_output(tmp_path, monkeypatch):
    import numpy as np
    video = tmp_path / "video_sub.mp4"
    video.write_bytes(b"source")
    out = tmp_path / "video_dub.mp4"
    out.write_bytes(b"good")
    monkeypatch.setattr(dubbing, "_has_audio", lambda _: False)

    def fake_run(cmd, **kwargs):
        raise OSError("ffmpeg missing")
    monkeypatch.setattr(dubbing.subprocess, "run", fake_run)
    with pytest.raises(OSError):
        dubbing._mix(str(video), np.zeros(160, dtype=np.float32), str(out), 0.1)
    assert out.read_bytes() == b"good"
    assert not (tmp_path / "narr.pcm").exists()


def test_maybe_dub_guard(tmp_path):
    cfg = {"dub": {"enabled": True}}
    # 已配过的 video_dub.mp4 不再叠配音
    v = tmp_path / "video_dub.mp4"
    v.write_bytes(b"x")
    assert dubbing.maybe_dub({"file_path": str(v), "id": 1}, cfg) == {}
    # 无字幕稿 → {}
    v2 = tmp_path / "video.mp4"
    v2.write_bytes(b"x")
    assert dubbing.maybe_dub({"file_path": str(v2), "id": 2}, cfg) == {}


# ---- douyin_src ----

def test_douyin_url_detect():
    assert douyin_src.is_douyin_url("https://www.douyin.com/video/123")
    assert douyin_src.is_douyin_url("https://v.douyin.com/abcd/")
    assert douyin_src.is_douyin_url("http://iesdouyin.com/share/video/1")
    assert not douyin_src.is_douyin_url("https://youtube.com/watch?v=x")
    assert not douyin_src.is_douyin_url("")


def test_profile_url_detect():
    assert douyin_src.is_profile_url("https://www.douyin.com/user/MS4wLjAB")
    assert not douyin_src.is_profile_url("https://www.douyin.com/video/123")


def test_dub_subtitle_mode_needs_translated_srt(tmp_path, monkeypatch):
    """subtitle 模式只认译出的 video.zh.srt: 只有原文稿(中文原片/翻译失败)不配音。"""
    v = tmp_path / "video.mp4"
    v.write_bytes(b"x")
    (tmp_path / "video.orig.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8")
    called = []
    monkeypatch.setattr(dubbing, "_tts_backend", lambda cfg: called.append(1))
    assert dubbing.maybe_dub({"file_path": str(v), "id": 3},
                             {"dub": {"enabled": True, "mode": "subtitle"}}) == {}
    assert called == []                       # 没走到 TTS 后端


_DENSE_SRT = "".join(
    f"{i+1}\n00:{i*3//60:02d}:{i*3%60:02d},000 --> 00:{(i*3+2)//60:02d}:{(i*3+2)%60:02d},000\n完整的一句中文口播内容\n\n"
    for i in range(20))          # 60s 素材, ~220字口播, 覆盖率 2/3


def test_dub_policy_item_override():
    """dub_policy: off 一票否决; on 盖过内容线开关与 local 缺省; 空跟随线。"""
    cfg = {"dub": {"enabled": True}}
    assert not dubbing.enabled_for({"dub_policy": "off"}, cfg)
    assert dubbing.enabled_for({"dub_policy": "on", "platform": "local"}, cfg)
    assert dubbing.enabled_for({"dub_policy": "on", "line": "x"},
                               {"dub": {"enabled": True, "lines": {"x": False}}})
    assert not dubbing.enabled_for({"platform": "local"}, cfg)         # local 缺省关
    assert dubbing.enabled_for({"line": "x"},
                               {"dub": {"enabled": True, "lines": {"x": True}}})


def test_dub_suitability(tmp_path):
    """自动适配性: 纯音乐/无口播/太短的素材不适合配音。"""
    m = tmp_path / "music.srt"
    m.write_text("1\n00:00:01,000 --> 00:00:30,000\n♪♪♪ [Music]\n\n", encoding="utf-8")
    ok, why = dubbing.suitability(str(m), 60.0)
    assert not ok and "口播" in why
    ok, _ = dubbing.suitability(str(m), 5.0)
    assert not ok                                    # 太短
    n = tmp_path / "n.srt"
    n.write_text(_DENSE_SRT, encoding="utf-8")
    ok, why = dubbing.suitability(str(n), 60.0)
    assert ok, why


def test_maybe_dub_skips_low_speech_material(tmp_path, monkeypatch):
    """素材口播太少自动跳过; dub_policy=on 点名则阈值让位照常配。"""
    import numpy as np
    v = tmp_path / "video_sub.mp4"
    v.write_bytes(b"x")
    (tmp_path / "video.zh.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n♪\n", encoding="utf-8")
    monkeypatch.setattr(dubbing, "_tts_backend", lambda cfg: lambda t, o: True)
    monkeypatch.setattr(dubbing, "_video_duration", lambda p: 60.0)
    monkeypatch.setattr(dubbing, "_decode_mono", lambda p: np.ones(100, dtype=np.float32))
    monkeypatch.setattr(dubbing, "_mix", lambda *a: True)
    cfg = {"dub": {"enabled": True}}
    assert dubbing.maybe_dub({"file_path": str(v), "id": 9}, cfg) == {}
    r = dubbing.maybe_dub({"file_path": str(v), "id": 9, "dub_policy": "on"}, cfg)
    assert r["file_path"].endswith("video_dub.mp4")          # on 放行


def test_dub_bg_volume_zero_respected(tmp_path, monkeypatch):
    """bg_volume=0 是合法值(原声全静), 不能被 `or 0.10` 吞掉。"""
    import numpy as np
    v = tmp_path / "video_sub.mp4"
    v.write_bytes(b"x")
    (tmp_path / "video.zh.srt").write_text(_DENSE_SRT, encoding="utf-8")
    monkeypatch.setattr(dubbing, "_tts_backend", lambda cfg: lambda text, out: True)
    monkeypatch.setattr(dubbing, "_video_duration", lambda p: 10.0)
    monkeypatch.setattr(dubbing, "_decode_mono", lambda p: np.ones(100, dtype=np.float32))
    seen = {}
    monkeypatch.setattr(dubbing, "_mix",
                        lambda video, narr, out, bg: seen.update(bg=bg) or True)
    r = dubbing.maybe_dub({"file_path": str(v), "id": 0},
                          {"dub": {"enabled": True, "bg_volume": 0}})
    assert seen["bg"] == 0.0
    assert r["file_path"].endswith("video_dub.mp4") and r["_dub_old"] == str(v)
    assert not (tmp_path / ".dubwork").exists()        # 工作目录收尾清掉


def test_narration_slot_respects_next_cue():
    """配音超出字幕间隙: 压进下一条起点之前, 不盖到下一句。"""
    import numpy as np
    sr = dubbing._SR
    segs = [{"t": 0.0, "audio": np.ones(int(sr * 1.5), dtype=np.float32)},
            {"t": 1.0, "audio": np.full(sr // 2, 0.5, dtype=np.float32)}]
    track = dubbing._build_narration(segs, 4.0, {"dub": {"max_speed": 1.6}})
    assert track[sr - 1] == 1.0 and track[sr] == 0.5   # 第一句在 1.0s 处让位
    assert track[int(sr * 1.6)] == 0.0


def test_llm_timeout_override_passthrough(monkeypatch):
    """gen_json(timeout=) 覆盖 llm.timeout: 解说稿这类长输出不能再吃默认 120s。"""
    import subprocess as sp
    from pipeline import llm
    seen = {}
    class P:
        returncode = 0
        stdout = '{"structured_output": {"x": 1}}'
        stderr = ""
    monkeypatch.setattr(sp, "run", lambda *a, **k: seen.update(timeout=k.get("timeout")) or P())
    cfg = {"llm": {"backend": "kscc", "timeout": 120}}
    llm.gen_json(cfg, "s", "u", timeout=300)
    assert seen["timeout"] == 300
    llm.gen_json(cfg, "s", "u")
    assert seen["timeout"] == 120                      # 不传仍吃配置值


def test_whisper_profile_mapping():
    from pipeline import subtitle
    assert subtitle._whisper_profile({"subtitles": {"whisper_profile": "eco"}})["nice"] == 19
    assert subtitle._whisper_profile({})["cpu_ratio"] == 0.5
    assert subtitle._whisper_profile({"subtitles": {"whisper_profile": "??"}})["cpu_ratio"] == 0.5


def test_douyin_poll_single_link_no_cookie():
    """单条视频链接源: 不需要 cookie/f2, 每轮只入队该条且去重。"""
    class FakeDB:
        def __init__(self): self.rows = {}
        def insert_item(self, it):
            if it["source_id"] in self.rows:
                return None
            self.rows[it["source_id"]] = it
            return len(self.rows)
        def find_source(self, platform, sid): return self.rows.get(sid)
        def dup_title_exists(self, uploader, title): return False
    db = FakeDB()
    src = {"name": "dy1", "url": "https://www.douyin.com/video/7300000000000000000",
           "line": "vlog", "tid": 21}
    s1 = douyin_src.poll(src, {"settings": {}}, db)
    s2 = douyin_src.poll(src, {"settings": {}}, db)
    assert (s1["new"], s2["new"], s1["error"]) == (1, 0, "")
    row = next(iter(db.rows.values()))
    assert row["platform"] == "douyin" and row["line"] == "vlog" and row["source_url"] == src["url"]


def test_douyin_profile_without_cookie_reports_error(monkeypatch):
    monkeypatch.delenv("DOUYIN_COOKIE", raising=False)
    s = douyin_src.poll({"name": "dy2", "url": "https://www.douyin.com/user/MS4wLjAB"},
                        {"settings": {}}, None)
    assert s["new"] == 0 and "cookie" in s["error"]


# ---- speech_check cpm 回归: 短于3分钟的片子不能按窗口时长稀释 ----

def _fake_speech(monkeypatch, dur_secs, texts):
    import numpy as np
    from pipeline import subtitle

    class Seg:
        def __init__(self, t): self.text = t

    class Mdl:
        def transcribe(self, audio, beam_size=3, vad_filter=True):
            return [Seg(t) for t in texts], None

    monkeypatch.setattr(subtitle, "_load_audio",
                        lambda *a, **k: np.zeros(int(dur_secs * 16000), dtype=np.float32))
    monkeypatch.setattr(subtitle, "_model", lambda cfg: Mdl())
    return subtitle


def test_speech_check_short_video_not_diluted(monkeypatch):
    """16s 中文密集口播(70字): 旧逻辑按3分钟窗口算 cpm=23 误判无语音。"""
    sub = _fake_speech(monkeypatch, 16, ["大家好这次我拍的是雨后山里的一处竹林"
                                         "我花了三个小时搭的这间小竹屋屋顶用芭蕉叶"
                                         "过程很辛苦但是特别治愈"])
    chk = sub.speech_check("x.mp4", {})
    assert chk["speech"] is True and chk["cpm"] > 60


def test_speech_check_long_video_noise_still_false(monkeypatch):
    sub = _fake_speech(monkeypatch, 180, [""])
    assert sub.speech_check("x.mp4", {})["speech"] is False


def test_speech_check_tiny_clip_floor(monkeypatch):
    """2s 极短样本: 5s 下限防分母过小人为放大 cpm(幻觉两字不应判有语音)。"""
    sub = _fake_speech(monkeypatch, 2, ["谢谢"])
    assert sub.speech_check("x.mp4", {})["speech"] is False


# ---- 重跑守卫: video_dub/video_sub 不得二次烧录 ----

def _burn_guard_setup(tmp_path, monkeypatch, stem):
    from pipeline import subtitle
    d = tmp_path
    video = d / f"{stem}.mp4"
    video.write_bytes(b"x")
    zh = d / "video.zh.srt"
    zh.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好世界\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(subtitle, "burn_subtitle",
                        lambda *a, **k: (calls.append(a), None)[1])
    item = {"id": 1, "file_path": str(video), "subtitle_path": str(zh), "line": "relax"}
    # policy 无所谓: existing 已是中文字幕直接命中第一分支
    cfg = {"subtitles": {"enabled": True, "burn": True, "policy": {"relax": "auto"}}}
    return subtitle, item, cfg, calls


def test_reburn_guard_video_dub(tmp_path, monkeypatch):
    sub, item, cfg, calls = _burn_guard_setup(tmp_path, monkeypatch, "video_dub")
    out = sub.ensure_zh_subtitle(item, cfg)
    assert calls == [] and "file_path" not in out


def test_reburn_guard_video_sub(tmp_path, monkeypatch):
    sub, item, cfg, calls = _burn_guard_setup(tmp_path, monkeypatch, "video_sub")
    out = sub.ensure_zh_subtitle(item, cfg)
    assert calls == [] and "file_path" not in out


def test_burn_runs_on_plain_video(tmp_path, monkeypatch):
    sub, item, cfg, calls = _burn_guard_setup(tmp_path, monkeypatch, "video")
    sub.ensure_zh_subtitle(item, cfg)
    assert len(calls) == 1


# ---- commentary 音字一致: 推迟烧录判定 / 回落补烧 / 解说稿srt ----

def _comm_cfg(**dub_kw):
    dub = {"enabled": True, "mode": "commentary", "backend": "edge"}
    dub.update(dub_kw)
    return {"dub": dub, "subtitles": {"enabled": True, "burn": True, "policy": {}}}


def _srt_file(tmp_path, cues=6, chars_per=12):
    body = "\n".join(
        f"{i}\n00:00:{i*5:02d},000 --> 00:00:{i*5+4:02d},000\n" + "字" * chars_per + "\n"
        for i in range(cues))
    p = tmp_path / "video.zh.srt"
    p.write_text(body, encoding="utf-8")
    return str(p)


def test_will_commentary_dub_true(tmp_path):
    from pipeline import dubbing
    srt = _srt_file(tmp_path)
    item = {"id": 1, "line": "relax", "platform": "youtube"}
    assert dubbing.will_commentary_dub(item, _comm_cfg(), srt, 40.0) is True


def test_will_commentary_dub_off_when_line_disabled(tmp_path):
    from pipeline import dubbing
    srt = _srt_file(tmp_path)
    item = {"id": 1, "line": "music", "platform": "youtube"}
    cfg = _comm_cfg(lines={"music": False})
    assert dubbing.will_commentary_dub(item, cfg, srt, 40.0) is False


def test_will_commentary_dub_off_when_unsuitable(tmp_path):
    from pipeline import dubbing
    srt = _srt_file(tmp_path, cues=1, chars_per=5)   # 口播太少
    item = {"id": 1, "line": "relax", "platform": "youtube"}
    assert dubbing.will_commentary_dub(item, _comm_cfg(), srt, 40.0) is False
    # 但 dub_policy=on 强制的, 阈值让位仍然配
    item2 = {**item, "dub_policy": "on"}
    assert dubbing.will_commentary_dub(item2, _comm_cfg(), srt, 40.0) is True


def test_will_commentary_dub_off_in_subtitle_mode(tmp_path):
    from pipeline import dubbing
    srt = _srt_file(tmp_path)
    item = {"id": 1, "line": "relax", "platform": "youtube"}
    assert dubbing.will_commentary_dub(item, _comm_cfg(mode="subtitle"), srt, 40.0) is False


def test_commentary_srt_timing():
    from pipeline import dubbing
    segs = [{"t": 0.0, "text": "第一句"}, {"t": 10.0, "text": "第二句"}]
    out = dubbing._commentary_srt(segs, 20.0)
    assert "00:00:00,000 --> 00:00:09,850" in out      # 段间 0.15s 微缝
    assert "00:00:10,000 --> 00:00:19,850" in out
    assert "第一句" in out and "第二句" in out


def test_fallback_burn_only_when_unburned(tmp_path, monkeypatch):
    from pipeline import dubbing, subtitle
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    zh = tmp_path / "video.zh.srt"
    zh.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好世界\n", encoding="utf-8")
    burned = tmp_path / "video_sub.mp4"
    monkeypatch.setattr(subtitle, "burn_subtitle",
                        lambda *a, **k: (burned.write_bytes(b"y"), str(burned))[1])
    item = {"id": 1, "file_path": str(video), "subtitle_path": str(zh)}
    out = dubbing._fallback_transcript_burn(item, _comm_cfg())
    assert out.get("file_path") == str(burned)
    assert not video.exists()                        # 原件删除与字幕步一致
    # 已烧录/已配音的不再补
    item2 = {"id": 1, "file_path": str(tmp_path / "video_dub.mp4"), "subtitle_path": str(zh)}
    (tmp_path / "video_dub.mp4").write_bytes(b"z")
    assert dubbing._fallback_transcript_burn(item2, _comm_cfg()) == {}


def test_defer_burn_when_commentary_will_dub(tmp_path, monkeypatch):
    """字幕步: 预测 commentary 会配音时不烧转写稿(等配音步烧解说稿)。"""
    from pipeline import subtitle
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    zh = tmp_path / "video.zh.srt"
    zh.write_text("1\n00:00:00,000 --> 00:00:05,000\n" + "字" * 40 + "\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(subtitle, "burn_subtitle",
                        lambda *a, **k: (calls.append(a), None)[1])
    monkeypatch.setattr(subtitle, "_video_duration", lambda p: 30.0)
    monkeypatch.setattr(subtitle, "_policy", lambda item, cfg: "auto")
    item = {"id": 1, "file_path": str(video), "subtitle_path": str(zh), "line": "relax",
            "platform": "youtube"}
    out = subtitle.ensure_zh_subtitle(item, _comm_cfg())
    assert calls == []                               # 推迟了
    assert "file_path" not in out
    # 关掉配音总开关: 不再推迟, 正常烧
    out2 = subtitle.ensure_zh_subtitle(item, _comm_cfg(enabled=False))
    assert len(calls) == 1


def test_commentary_burn_skipped_when_input_already_burned():
    """输入已是 video_sub(转写稿已焊进画面): 不再烧解说稿, 防双重字幕。"""
    # 静态保证: 调用点有 stem==video 守卫
    import inspect
    from pipeline import dubbing
    src = inspect.getsource(dubbing._maybe_dub_impl)
    assert 'Path(video).stem == "video"' in src


# ---- 烧录 PNG 固定画布 + ASS 残留清洗 ----

def test_render_cue_png_fixed_canvas():
    """长短文本的 cue PNG 尺寸必须一致——混合尺寸进单条 image2 流会让
    ffmpeg 帧索引错乱, 表现为字幕错位/成片缺失(对话密集视频全灭)。"""
    from pipeline import subtitle
    font = subtitle._font(60)
    short = subtitle._render_cue_png("短句", 1920, font, 60, 6)
    long_ = subtitle._render_cue_png(
        "这是一条足够长的测试字幕内容它一定会换行成为两行显示的效果因为实在是太长了",
        1920, font, 60, 6)
    assert short is not None and long_ is not None
    assert short.size == long_.size                     # 宽×高完全一致
    # 两行长文本的非透明像素必须比单行短句多(画布不是纯空白)
    import numpy as np
    alpha_short = np.array(short)[:, :, 3]
    alpha_long = np.array(long_)[:, :, 3]
    assert alpha_long.sum() > alpha_short.sum() > 0


def test_render_cue_png_bottom_anchored():
    """底部对齐: 单行与两行文本(同字号, 不触发缩字)的底边应在同一高度。"""
    import numpy as np
    from pipeline import subtitle
    font = subtitle._font(60)
    one_line = np.array(subtitle._render_cue_png("短句", 1920, font, 60, 6))[:, :, 3]
    two_line = np.array(subtitle._render_cue_png("长" * 40, 1920, font, 60, 6))[:, :, 3]
    def bottom_row(a):
        rows = np.nonzero(a.any(axis=1))[0]
        return rows.max() if len(rows) else -1
    # 40字在1766px宽内正好两行, 不触发缩字号; 底边差不超过描边抖动
    assert abs(bottom_row(one_line) - bottom_row(two_line)) <= 4
    # 且两行文本顶部更高(向上生长而非向下漂移)
    def top_row(a):
        rows = np.nonzero(a.any(axis=1))[0]
        return rows.min() if len(rows) else -1
    assert top_row(two_line) < top_row(one_line)


def test_reuse_existing_transcript(tmp_path, monkeypatch):
    """半成品续跑: video.orig.srt 存在且可解析就不重跑整片转写(重启续跑关键路径)。"""
    from pipeline import subtitle
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    orig = tmp_path / "video.orig.srt"
    orig.write_text("1\n00:00:00,000 --> 00:00:02,000\nhello world\n", encoding="utf-8")
    monkeypatch.setattr(subtitle, "_transcribe_full",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应重转")))
    assert subtitle._reuse_or_transcribe(str(video), {}) == str(orig)
    # 空壳/不存在则真转写
    orig.write_text("", encoding="utf-8")
    monkeypatch.setattr(subtitle, "_transcribe_full", lambda *a, **k: "fresh")
    assert subtitle._reuse_or_transcribe(str(video), {}) == "fresh"
    orig.unlink()
    assert subtitle._reuse_or_transcribe(str(video), {}) == "fresh"


def _probe(font):
    from PIL import Image, ImageDraw
    return ImageDraw.Draw(Image.new("RGBA", (8, 8)))


def test_layout_lines_no_punct_at_line_start():
    """换行禁则: 闭标点(，。、)永远不许出现在行首。"""
    from pipeline import subtitle
    font = subtitle._font(60)
    probe = _probe(font)
    # 构造: 逗号恰好落在硬断行位置的文本
    txt = "我刚装好了梦想中的动力锻锤，它可真大，但我的锻造车间只是勉强够用。"
    lines = subtitle._layout_lines(txt, 1100, font, probe)
    assert lines and len(lines) == 2
    assert lines[1][0] not in "，。、！？；："     # 行首无闭标点
    assert lines[0][-1] not in "“（《「"          # 行尾无开标点


def test_layout_lines_latin_word_atomic():
    """拉丁词原子: Deadlock 不许断成 Deadl+ock。"""
    from pipeline import subtitle
    font = subtitle._font(60)
    probe = _probe(font)
    txt = "Deadlock 是 Valve 最新的 Deadlock 项目 Deadlock 3D MOBA Deadlock"
    lines = subtitle._layout_lines(txt, 1100, font, probe)
    assert lines and len(lines) == 2
    for ln in lines:
        assert "Deadl" not in ln or "Deadlock" in ln
    joined = lines[0] + lines[1]
    assert joined.count("Deadlock") == 4          # 词完整保留


def test_layout_lines_prefers_punct_break():
    """断行优先落在标点边界(短语边界), 即使两行略失衡。"""
    from pipeline import subtitle
    font = subtitle._font(60)
    probe = _probe(font)
    txt = "先听我说完事，然后再来讨论细节安排"
    lines = subtitle._layout_lines(txt, 660, font, probe)
    assert len(lines) == 2
    assert lines[0].endswith("，")


def test_layout_lines_single_line_when_fits():
    from pipeline import subtitle
    font = subtitle._font(60)
    probe = _probe(font)
    assert subtitle._layout_lines("短句", 1766, font, probe) == ["短句"]


def test_resegment_words_sentence_units():
    """重分句: 按句末标点断, 不再腰斩句子。"""
    from pipeline import subtitle
    # 模拟 whisper 词流: 句边界清楚(各句时长都>1s, 不触发碎句合并)
    ws = []
    t = 0.0
    for w in "Hi there my friend. This is a long one, we keep going. Bye.".split():
        ws.append((t, t + 0.4, " " + w))
        t += 0.4
    cues = subtitle._resegment_words(ws)
    texts = [c[2] for c in cues]
    assert any(tx.endswith("friend.") for tx in texts)   # 第一句独立
    assert not any(tx.endswith("going") and not tx.endswith("going.") for tx in texts)
    # 时间戳单调
    assert all(cues[i][1] <= cues[i+1][0] + 0.01 for i in range(len(cues)-1))


def test_resegment_words_merges_tiny():
    """碎句闪屏(<1s)向后合并。"""
    from pipeline import subtitle
    ws = [(0.0, 0.3, " Yes."), (0.4, 0.7, " I"), (0.7, 1.1, " think"),
          (1.1, 1.5, " so."), (1.6, 2.2, " Really"), (2.2, 3.0, " now.")]
    cues = subtitle._resegment_words(ws)
    durs = [c[1] - c[0] for c in cues]
    assert len(cues) < 3                      # 碎句被并掉了
    assert all(d >= 0.5 for d in durs)


def test_resegment_words_splits_long():
    """超长句按子句标点二分, 不产生 10s+ 的巨型 cue。"""
    from pipeline import subtitle
    ws = []
    t = 0.0
    words = ("one two three four, five six seven eight, nine ten eleven twelve, "
             "thirteen fourteen fifteen sixteen.").split()
    for w in words:
        ws.append((t, t + 1.0, " " + w))
        t += 1.0
    cues = subtitle._resegment_words(ws, max_chars=60, max_dur=5.0)
    assert len(cues) > 1
    assert all(c[1] - c[0] <= 8.5 for c in cues)   # 都控制在可范围(二分粒度允许余量)
    assert all(c[2] for c in cues)


def test_parse_blocks_strips_ass_artifacts():
    """ASS 压制源字幕(油管原样吐出)的 \\h 硬空格/{\\an8}覆写块/\\N 硬换行必须洗掉,
    否则会烧进画面并喂给翻译。"""
    from pipeline import subtitle
    srt = ("1\n00:00:01,000 --> 00:00:03,000\n"
           "{\\an8}Hello\\h\\h World \\h again\n"
           "\n"
           "2\n00:00:04,000 --> 00:00:06,000\n"
           "line one\\Nline two\n")
    blocks = subtitle._parse_blocks(srt)
    assert len(blocks) == 2
    assert blocks[0][2] == "Hello World again"
    assert "\\h" not in blocks[0][2] and "\\N" not in blocks[1][2]
    assert blocks[1][2] == "line one\nline two"


def test_tencent_declare_original_env_matrix(monkeypatch):
    """视频号声明原创环境变量: auto 仅 local 勾; always 恒勾; never 恒不勾; 搬运默认不勾。"""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from pipeline import multipub
    import subprocess

    seen = []

    def fake_run(cmd, cwd=None, env=None, timeout=None):
        seen.append((env or {}).get("SAU_TENCENT_DECLARE_ORIGINAL"))
        return (0, "ok\n", False)

    monkeypatch.setattr(multipub, "_run_sau", fake_run)
    monkeypatch.setattr(multipub, "_sau_py", lambda c: "python")
    monkeypatch.setattr(multipub, "_account", lambda c, p: "main")

    base_item = {"id": 1, "title": "t", "tags": [], "description": "d", "file_path": "/tmp/x.mp4"}
    cfg = {"settings": {}, "extra_platforms": {"tencent": {}}}

    # auto + 搬运 → 不勾
    multipub.publish_to("tencent", dict(base_item, platform="youtube"), cfg)
    assert seen[-1] is None
    # auto + local → 勾
    multipub.publish_to("tencent", dict(base_item, platform="local"), cfg)
    assert seen[-1] == "1"
    # always + 搬运 → 勾(用户显式选择)
    cfg2 = {"settings": {}, "extra_platforms": {"tencent": {"declare_original": "always"}}}
    multipub.publish_to("tencent", dict(base_item, platform="youtube"), cfg2)
    assert seen[-1] == "1"
    # never + local → 不勾
    cfg3 = {"settings": {}, "extra_platforms": {"tencent": {"declare_original": "never"}}}
    multipub.publish_to("tencent", dict(base_item, platform="local"), cfg3)
    assert seen[-1] is None


# ---- 烧录产出时间线完整性: 收尾垫不得把坏帧烧进成片 ----

@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
def test_burn_output_pts_within_duration(tmp_path):
    """43200s 收尾垫的 concat 兜底帧(pts=末cue+12h)曾被 overlay framesync 吐进输出:
    抖音按包时间戳扫描算出 747min>60min 拒收, 而 ffprobe/chromium 读容器时长看不出来。
    修复后成片任一包 pts 不得超过源时长+余量。"""
    from pipeline import subtitle
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=20",
                    "-f", "lavfi", "-i", "sine=frequency=800:sample_rate=44100",
                    "-t", "8", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)],
                   capture_output=True, check=True)
    srt = tmp_path / "zh.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\n你好世界测试\n", encoding="utf-8")
    out = subtitle.burn_subtitle(str(src), str(srt), {"subtitles": {}}, 0)
    assert out, "烧录未产出"
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "packet=pts_time", "-of", "csv=p=0", out],
                           capture_output=True, text=True)
    pts = [float(l) for l in probe.stdout.splitlines() if l.strip()]
    assert pts, "无视频包"
    assert max(pts) < 12.0, f"坏帧混入成片: max pts {max(pts):.1f}s 远超 8s 源长"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
def test_failed_burn_removes_partial_output(tmp_path, monkeypatch):
    """烧录失败时 video_sub 半截文件不是续跑资产: 原件还在, 半成品必须回收,
    否则一次失败就把目录占用翻倍。"""
    from pipeline import subtitle
    src = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                   capture_output=True, check=True)
    srt = tmp_path / "video.zh.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")

    class R:
        returncode = 1
        stderr = "boom"

    def fake_run(cmd, *args, **kwargs):
        Path(cmd[-1]).write_bytes(b"partial")
        return R()
    monkeypatch.setattr(subtitle, "_run_ffmpeg_progress", fake_run)
    assert subtitle.burn_subtitle(str(src), str(srt), {"subtitles": {}}, 0) is None
    assert not (tmp_path / "video_sub.mp4").exists()
    assert src.exists()


def test_commentary_prompt_uses_line_glossary(tmp_path, monkeypatch):
    """解说稿生成必须拿到内容线术语表与专名约束——体育/电竞人名武器名翻错会直接伤质量。"""
    from pipeline import dubbing, llm
    srt = tmp_path / "v.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nhe hits the clutch with AWP\n", encoding="utf-8")
    seen = {}

    def fake_gen(cfg, system, user, schema=None, timeout=None):
        seen["system"] = system
        seen["user"] = user
        return {"segments": [{"t": 1, "text": "这波残局太狠了"}]}

    monkeypatch.setattr(llm, "gen_json", fake_gen)
    cfg = {"llm": {"line_glossaries": {"cs2": "clutch=残局; AWP=AWP狙击枪"}}}
    out = dubbing._commentary_segs({"line": "cs2", "title": "CS2高光"}, str(srt), 30, cfg)
    assert out and "clutch=残局" in seen["user"] and "AWP狙击枪" in seen["user"]
    assert "不能当成人名" in seen["system"]
