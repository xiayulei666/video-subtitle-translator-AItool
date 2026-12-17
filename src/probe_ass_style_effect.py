# -*- coding: utf-8 -*-
"""决定性实验：ffmpeg 的 ass 滤镜到底认不认 [V4+ Styles] 里的样式。

做法：把同一段对白渲染成三种样式
  A. 默认样式（完全不带 Style 行）
  B. 刺眼红字 + 10px 黑边
  C. 正常的黄边白字
三张图的 MD5 必须两两不同 —— 如果相同，说明样式根本没生效。

跑法：python src\\probe_ass_style_effect.py
"""
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402

SHOTS = r"C:\rea-sub\out\style_compare"
VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"

HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

RED = "Style: Z,Microsoft YaHei,60,&H000000FF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,10,0,2,60,60,60,1"
YEL = "Style: Z,Microsoft YaHei,60,&H00FFFFFF,&H00FFFFFF,&H0000FFFF,&H80000000,0,0,0,0,100,100,0,0,1,2.8,0.8,2,60,60,60,1"
DIAL = "Dialogue: 0,0:10:07.45,0:10:09.17,Z,,0,0,0,,{\\k64}陛下{\\k80}小姐"


def burn(ass_text, name, t=608.05):
    p = os.path.join(SHOTS, name + ".ass")
    with open(p, "w", encoding="utf-8") as f:
        f.write(ass_text)
    png = os.path.join(SHOTS, name + ".png")
    fp = p.replace("\\", "/").replace(":", "\\:")
    cmd = [C.FFMPEG, "-y", "-v", "error", "-ss", "%.3f" % t, "-i", VIDEO,
           "-vf", "ass=filename='%s'" % fp, "-frames:v", "1", png]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        return None, r.stderr.decode("utf-8", "replace")[:400]
    h = hashlib.md5(open(png, "rb").read()).hexdigest()
    return h, None


def main():
    os.makedirs(SHOTS, exist_ok=True)
    cases = [
        ("无样式行", HEAD.format(styles="") + DIAL + "\n"),
        ("刺眼红字", HEAD.format(styles=RED) + DIAL + "\n"),
        ("黄边白字", HEAD.format(styles=YEL) + DIAL + "\n"),
    ]
    hashes = {}
    for label, text in cases:
        h, err = burn(text, "styletest_" + label)
        if h is None:
            print("[%s] 渲染失败: %s" % (label, err))
            continue
        hashes[label] = h
        print("[%s] md5=%s" % (label, h))
    print()
    if len(set(hashes.values())) == len(hashes) and len(hashes) >= 2:
        print("结论: 样式生效（各图 MD5 不同）")
    else:
        print("结论: ★ 样式没生效 —— 同样的 MD5，ffmpeg 忽略了 [V4+ Styles]")


if __name__ == "__main__":
    main()
