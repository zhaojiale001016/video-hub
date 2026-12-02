"""WordBoundary 逐词对齐: edge-tts 合成时吐出的词级时间戳, 经压缩比缩放后
映射到视频时间轴, 解说稿字幕从"整段一 cue"升级为"短语级逐词同步"。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.dubbing import _commentary_srt, _phrase_cues


def _seg(t, words, ratio=1.0, placed=None):
    return {"t": t, "text": "".join(w["text"] for w in words), "words": words,
            "placed_at": t if placed is None else placed, "time_ratio": ratio}


def test_phrase_cues_split_on_punctuation_with_word_timing():
    words = [{"t": 0.0, "dur": 0.3, "text": "大家好"},
             {"t": 0.3, "dur": 0.4, "text": "，"},
             {"t": 0.7, "dur": 0.5, "text": "今天讲"},
             {"t": 1.2, "dur": 0.4, "text": "剪辑。"}]
    seg = _seg(10.0, words)
    cues = _phrase_cues(seg, next_t=20.0, total_s=30.0)
    assert len(cues) == 2                      # 逗号/句号各断一处
    assert cues[0]["start"] == 10.0            # placed_at + 首词 offset
    assert cues[0]["end"] == 10.0 + 0.7        # "，"结尾= offset+dur
    assert cues[1]["start"] == 10.0 + 0.7
    assert abs(cues[1]["end"] - (10.0 + 1.6)) < 1e-6
    assert cues[0]["text"] == "大家好，" and cues[1]["text"] == "今天讲剪辑。"


def test_word_timing_scales_with_compression_ratio():
    """_fit 线性重采样压缩一半 → 词偏移等比缩小, 字幕仍与语音对齐。"""
    words = [{"t": 0.0, "dur": 1.0, "text": "压缩。"}]
    seg = _seg(5.0, words, ratio=0.5)
    cues = _phrase_cues(seg, next_t=8.0, total_s=10.0)
    assert cues[0]["start"] == 5.0
    assert abs(cues[0]["end"] - 5.5) < 1e-6    # 1.0s 词被压成 0.5s


def test_long_phrase_breaks_by_length():
    words = [{"t": float(i) * 0.2, "dur": 0.2, "text": ch} for i, ch in enumerate("这是一段没有任何标点符号的长句子需要按长度断开")]
    seg = _seg(0.0, words)
    cues = _phrase_cues(seg, next_t=30.0, total_s=30.0)
    assert len(cues) >= 2
    assert all(len(c["text"]) <= 18 for c in cues)


def test_commentary_srt_prefers_word_cues_and_falls_back():
    """有 words 的段走短语级; 没有的段(非 edge 后端)保持槽位 cue。"""
    w = [{"t": 0.0, "dur": 0.5, "text": "你好。"}]
    segs = [_seg(2.0, w), {"t": 6.0, "text": "第二段无词"}]
    srt = _commentary_srt(segs, 12.0)
    lines = [l for l in srt.splitlines() if "-->" in l]
    assert lines[0].startswith("00:00:02,000 --> 00:00:02,500")
    assert "第二段无词" in srt                  # 兜底段仍在


def test_cue_never_exceeds_slot_end():
    words = [{"t": 0.0, "dur": 5.0, "text": "超长的。"}]
    seg = _seg(0.0, words)
    cues = _phrase_cues(seg, next_t=3.0, total_s=10.0)
    assert cues[0]["end"] <= 3.0 + 1e-6        # 截断/槽边界硬约束
