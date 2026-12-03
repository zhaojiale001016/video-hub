"""precheck 标题相似度: 归一化 + bigram 抗重排。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import precheck  # noqa: E402


def test_norm_strips_decoration():
    assert precheck._norm("【精选】示例视频！✨") == precheck._norm("精选示例视频")


def test_sim_identical_after_norm():
    assert precheck._sim("✨高压清洗设备 全过程", "高压清洗设备全过程") > 0.9


def test_sim_reorder_caught():
    # 语序重排: 纯编辑距离会低, bigram Jaccard 兜住
    s = precheck._sim("示例视频完整过程", "完整过程示例视频")
    assert s > 0.6


def test_sim_unrelated_low():
    assert precheck._sim("示例短视频", "完全无关的另一主题") < 0.4


def test_sim_empty():
    assert precheck._sim("", "x") == 0.0
    assert precheck._sim("x", "") == 0.0


# ---------- 集数感知撞稿 ----------

def test_episode_extract():
    assert precheck._episode_no("GTA 6 FAILS - #6 (GTA 6 Funny Moments)") == 6
    assert precheck._episode_no("Jaw-Dropping Skills #34") == 34
    assert precheck._episode_no("解压合集 第12期") == 12
    assert precheck._episode_no("Satisfying Compilation Vol. 7") == 7
    assert precheck._episode_no("EP 3 Big Moments") == 3
    assert precheck._episode_no("TORNADOES of 2025") is None      # 年份不是集数
    assert precheck._episode_no("Top 10 NBA Plays") is None       # top10不是集数


def test_different_episodes_not_collision():
    """真实事故还原: 挖掘机#1 vs #34 文本98%相似但不算撞稿。"""
    a = "Jaw-Dropping Excavator Operator Skills So Crazy You'd Think They're Fake! #1"
    b = "Jaw-Dropping Excavator Operator Skills So Crazy You'd Think They're Fake! #34"
    assert precheck._sim(a, b) > 0.9                  # 纯文本确实高相似
    assert precheck._collision_sim(a, b) == 0.0       # 但语义上不同集=不撞


def test_same_episode_still_collision():
    a = "GTA 6 FAILS - #6 (GTA 6 Funny Moments)"
    b = "✨GTA 6 FAILS #6 GTA6 Funny Moments 爆笑集锦"
    assert precheck._collision_sim(a, b) > 0.5        # 同集高相似仍撞


def test_chinese_episode_not_collision():
    assert precheck._collision_sim("沉浸式洗地毯解压合集 第6期", "沉浸式洗地毯解压合集 第9期") == 0.0


def test_one_side_no_episode_falls_back_to_text():
    """只有一边有集数 → 无法证明不同集, 退回文本相似度。"""
    a = "GTA 6 FAILS - #6 Funny Moments"
    b = "GTA 6 FAILS Funny Moments 爆笑合集"
    assert precheck._collision_sim(a, b) == precheck._sim(a, b)


def test_unrelated_episode_numbers_irrelevant():
    """完全不同主题即使都有集数, 本来也撞不上。"""
    assert precheck._collision_sim("篮球集锦 第3期", "美食教程 第5期") < 0.5


def test_resolution_tag_not_episode():
    assert precheck._episode_no("SAFARI WILDLIFE 60FPS 4K ULTRA HD #4K #ANIMALS") is None
    assert precheck._episode_no("Nature Film #8K HDR") is None
    assert precheck._episode_no("Satisfying Compilation 109") == 109
    assert precheck._episode_no("Funny Moments #12") == 12        # 正常集数不受清晰度排除影响


def test_compilation_bare_number_not_collision():
    a = "Very Satisfying and Relaxing Compilation 109 Kinetic Sand ASMR"
    b = "Very Satisfying and Relaxing Compilation 386 Kinetic Sand ASMR"
    assert precheck._collision_sim(a, b) == 0.0
