# -*- coding: utf-8 -*-
"""定位 ffmpeg ass 滤镜为什么不生效。

★ 踩坑记录：拿 GoT 那部片做烧字幕验证时，渲出来的 PNG 和「完全不加滤镜」的
  原始帧 **MD5 一模一样** —— 说明 ass 滤镜一个字都没烧上去。
  原因有两个，得分开验：
    ① GoT 那个 mkv **本身就有硬字幕**（中英双语烧在画面里），
       所以肉眼看「有字幕」会被误导，必须比 MD5 才能发现滤镜没生效。
    ② ass 滤镜本身在 Windows 上的路径转义可能出错。

本脚本在「没有硬字幕」的西游记上烧一个纯红大字来判定。

跑法：python src\\probe_ffmpeg_ass.py
"""
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402

SHOTS = r"C:\rea-sub\out\style_compare"
ZH = (r"D:\百度网盘\115download\[蚂蚁仔www.mayizai.com][86版西游记-CCTV4.Journey.To.The.West]"
     r"[25全集][28GB][720P]\[蚂蚁仔www.mayizai.com]CCTV4.Journey.To.The.West."
     r"E01.720p.HDTV.x264-MYZ.mkv")
GOT = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"

TINY = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Z,Microsoft YaHei,80,&H000000FF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,10,0,2,60,60,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:30.00,Z,,0,0,0,,红色测试字幕
"""


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


def run(tag, video, vf, t=600.0):
    out = os.path.join(SHOTS, "ff_%s.png" % tag)
    cmd = [C.FFMPEG, "-y", "-v", "warning", "-ss", "%.3f" % t, "-i", video,
           "-vf", vf, "-frames:v", "1", out]
    r = subprocess.run(cmd, capture_output=True)
    err = r.stderr.decode("utf-8", "replace").strip()
    ok = os.path.isfile(out)
    print("[%s] rc=%d  输出=%s" % (tag, r.returncode, ok))
    if err:
        print("    stderr: " + err[:300].replace("\n", " | "))
    if ok:
        print("    md5=%s  size=%d" % (md5(out), os.path.getsize(out)))
    return out


def main():
    os.makedirs(SHOTS, exist_ok=True)
    tiny = os.path.join(SHOTS, "tiny.ass")
    with open(tiny, "w", encoding="utf-8") as f:
        f.write(TINY)
    esc = tiny.replace("\\", "/").replace(":", "\\:")

    print("=== 0. 先看西游记原帧有没有硬字幕 ===")
    raw = run("zh_raw", ZH, "null", 600.0)

    print("\n=== 1. 西游记 + ass 滤镜（绝对路径，转义） ===")
    a = run("zh_ass_abs", ZH, "ass=filename='%s'" % esc, 600.0)

    print("\n=== 2. 西游记 + subtitles 滤镜（另一条路径） ===")
    b = run("zh_subs_abs", ZH, "subtitles=filename='%s'" % esc, 600.0)

    print("\n=== 3. GoT 原帧 vs 烧 ass（对照组） ===")
    c = run("got_raw", GOT, "null", 608.05)
    d = run("got_ass", GOT, "ass=filename='%s'" % esc, 608.05)

    print("\n=== 判定 ===")
    def same(p, q):
        return p and q and os.path.isfile(p) and os.path.isfile(q) and md5(p) == md5(q)

    if same(raw, a):
        print("★ 西游记：加 ass 滤镜和不加完全一样 → ass 滤镜在本机不生效")
    else:
        print("西游记：ass 滤镜生效（输出不同）")
    if same(c, d):
        print("★ GoT：加 ass 滤镜和不加完全一样 → ass 滤镜在本机不生效")
    else:
        print("GoT：ass 滤镜生效（输出不同）")
    if same(raw, c):
        print("★ 两部片原帧 MD5 相同 —— 巧合，可忽略")
    print("\n下一步：改用 mpv 自身渲染（播放器才是真家伙），或修 ass 滤镜的路径转义。")


if __name__ == "__main__":
    main()
