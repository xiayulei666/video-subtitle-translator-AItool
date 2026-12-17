# -*- coding: utf-8 -*-
"""字幕配色对比验证（干净版）。

★ 之前那版踩的坑，列在这里免得再踩：
  1. 用 GoT 那部片做对比 —— **那片子本身有硬字幕**（中英双语烧在画面里），
     肉眼看「有字幕」会被硬字幕骗过去。必须用没有硬字幕的素材。
  2. 文件名带中文 + ffmpeg `-v error` —— ass 滤镜打开失败时的警告被吞掉，
     表现就是「渲出来和原帧一模一样」，还以为是滤镜不生效。
     这版：文件名全 ASCII、警告级别调到 warning、失败直接报错。
  3. 比 MD5 不可靠 —— 滤镜链变了就会重编码，MD5 必变，但字可能压根没画上去。
     判定必须按**颜色数像素**。

产出：
  合成测试视频（纯色背景，无硬字幕）
  → ffmpeg 烧旧配色 / 新配色各一张 → 上下拼图 + 字幕区放大图
  → 像素统计：黄边像素数 / 青蓝像素数

跑法：python src\\make_style_compare.py
"""
import hashlib
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402

SHOTS = os.path.join(C.WS_ROOT, "out", "style_compare2")
FFMPEG = C.FFMPEG

# 旧配色（paul 说的那抹青蓝）
OLD_STYLES = """Style: EN,Arial,{ES},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,52,1
Style: ZH,Microsoft YaHei,{ZS},&H00D7FF00,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,110,1"""

# 当前定稿配色（2026-10-20：青蓝中文，试过黄边白字，paul 认为观感不如原样，已回退）
NEW_STYLES = """Style: SRC,Microsoft YaHei,{ES},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,52,1
Style: ZH,Microsoft YaHei,{ZS},&H00D7FF00,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,110,1"""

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
Dialogue: 0,0:00:01.00,0:00:05.00,SRC,,0,0,0,,Your Grace, milady!
Dialogue: 0,0:00:01.00,0:00:05.00,ZH,,0,0,0,,陛下，小姐
"""

TEXT = "Your Grace, milady!|陛下，小姐"


def sh(*a):
    return subprocess.run(a, capture_output=True)


def make_test_video(path):
    """纯色渐变背景的 6 秒测试视频（无任何硬字幕干扰）。"""
    if os.path.isfile(path):
        return True
    vf = ("drawbox=x=0:y=0:w=1920:h=1080:color=0x3A4A5A:t=fill,"
          "drawbox=x=0:y=900:w=1920:h=180:color=0x1A1A1A:t=fill")
    cmd = [FFMPEG, "-y", "-v", "warning", "-f", "lavfi",
           "-i", "color=c=0x3A4A5A:s=1920x1080:d=6:r=25",
           "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", path]
    r = sh(*cmd)
    if r.returncode != 0:
        print("测试视频生成失败:", r.stderr.decode("utf-8", "replace")[:400])
        return False
    return True


def write_ass(path, styles, es=52, zs=46):
    txt = HEAD.format(styles=styles.replace("{ES}", str(es)).replace("{ZS}", str(zs)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)


def burn(ass_path, png, t=3.0):
    # ★★ -ss 必须放在 -i 后面（输出端 seek），这样输出的 PTS 保持原片时间轴。
    #   放 -i 前面（输入端 seek）会把输出时间戳重置成 0，
    #   而我们的 ASS 用的是**绝对时间戳**（600-660s）→ 字幕不在渲染范围内，
    #   渲出来跟原帧一模一样，还以为 ass 滤镜坏了。（实测踩过）
    fp = ass_path.replace("\\", "/").replace(":", "\\:")
    cmd = [FFMPEG, "-y", "-v", "warning", "-i", VIDEO,
           "-ss", "%.3f" % t, "-vf", "ass=filename='%s'" % fp,
           "-frames:v", "1", png]
    r = sh(*cmd)
    err = r.stderr.decode("utf-8", "replace").strip()
    if r.returncode != 0:
        print("  烧字幕失败 rc=%d: %s" % (r.returncode, err[:400]))
        return False
    if err:
        print("  ffmpeg 警告: " + err[:300].replace("\n", " | "))
    return os.path.isfile(png)


def pixels(png):
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(png).convert("RGB")).astype(int)
    band = a[int(a.shape[0] * 0.60):int(a.shape[0] * 0.97), :, :]
    r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
    return dict(
        yellow=int(((r > 180) & (g > 180) & (b < 120)).sum()),
        teal=int(((r < 120) & (g > 170) & (b > 140)).sum()),
        white=int(((r > 200) & (g > 200) & (b > 200)).sum()))


if __name__ == "__main__":
    os.makedirs(SHOTS, exist_ok=True)
    VIDEO = os.path.join(SHOTS, "test_bg.mp4")
    if not make_test_video(VIDEO):
        sys.exit(1)
    print("测试视频:", VIDEO)

    old_ass = os.path.join(SHOTS, "old.ass")
    new_ass = os.path.join(SHOTS, "new.ass")
    write_ass(old_ass, OLD_STYLES)
    write_ass(new_ass, NEW_STYLES)
    # 旧样式的英文行样式名叫 EN，Dialogue 也要跟着改成 EN，
    # 否则 libass 会报 "no style named 'SRC' found" 然后整行退回 Default。
    t_old = open(old_ass, encoding="utf-8").read().replace(",SRC,,0,0,0,,", ",EN,,0,0,0,,")
    with open(old_ass, "w", encoding="utf-8") as f:
        f.write(t_old)

    png_old = os.path.join(SHOTS, "old.png")
    png_new = os.path.join(SHOTS, "new.png")
    print("烧旧配色…")
    if not burn(old_ass, png_old):
        sys.exit(2)
    print("烧新配色…")
    if not burn(new_ass, png_new):
        sys.exit(3)

    po, pn = pixels(png_old), pixels(png_new)
    print()
    print("像素统计（字幕区）")
    print("  旧: 黄边=%-6d 青蓝=%-6d 纯白=%d" % (po["yellow"], po["teal"], po["white"]))
    print("  新: 黄边=%-6d 青蓝=%-6d 纯白=%d" % (pn["yellow"], pn["teal"], pn["white"]))
    if po == pn:
        print("\n★ 两张图像素完全一致 → 样式没生效，检查 ass 滤镜")
        sys.exit(4)
    print("\n✓ 像素有差异 → 样式确实生效")

    # 拼图
    cmp_png = os.path.join(SHOTS, "style_compare.png")
    cmd = [FFMPEG, "-y", "-v", "warning", "-i", png_old, "-i", png_new,
           "-filter_complex", "[0:v][1:v]vstack=inputs=2", cmp_png]
    sh(*cmd)
    print("对比图:", cmp_png)

    # 字幕区放大
    zoom = os.path.join(SHOTS, "style_zoom.png")
    vf2 = ("[0:v]crop=1920:260:0:790,scale=1920:260[v0];"
           "[1:v]crop=1920:260:0:790,scale=1920:260[v1];"
           "[v0][v1]vstack=inputs=2")
    cmd = [FFMPEG, "-y", "-v", "warning", "-i", png_old, "-i", png_new,
           "-filter_complex", vf2, zoom]
    sh(*cmd)
    print("放大图:", zoom)
