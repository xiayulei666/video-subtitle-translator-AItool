# -*- coding: utf-8 -*-
"""用真实播放器 libmpv 验证字幕样式（ffmpeg 用的是 libass，播放器也是 libass，
但播放器才是 paul 实际用的东西，必须单独验）。

产出：
  mpv_old.png / mpv_new.png   —— 播放器实拍（新旧配色）
  mpv_zhonly.png              —— 中文源片模式（只出中文一行）

跑法：python src\\probe_mpv_style.py
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402

DEPS = C.MPV_DEPS
os.environ["PATH"] = DEPS + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

SHOTS = os.path.join(C.WS_ROOT, "out", "style_compare2")
VIDEO = os.path.join(SHOTS, "test_bg.mp4")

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
{events}
"""

OLD_STYLES = ("Style: EN,Arial,52,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,52,1\n"
               "Style: ZH,Microsoft YaHei,46,&H00D7FF00,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,110,1")
NEW_STYLES = ("Style: SRC,Microsoft YaHei,52,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,52,1\n"
               "Style: ZH,Microsoft YaHei,46,&H00D7FF00,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,110,1")

EV_BOTH = ("Dialogue: 0,0:00:01.00,0:00:05.00,SRC,,0,0,0,,Your Grace, milady!\n"
           "Dialogue: 0,0:00:01.00,0:00:05.00,ZH,,0,0,0,,陛下，小姐")
EV_ZHONLY = "Dialogue: 0,0:00:01.00,0:00:05.00,ZH,,0,0,0,,陛下，小姐"
EV_OLD = EV_BOTH.replace(",SRC,,", ",EN,,")


def shoot(name, styles, events, t=2.0):
    ass = os.path.join(SHOTS, "mpv_%s.ass" % name)
    with open(ass, "w", encoding="utf-8") as f:
        f.write(HEAD.format(styles=styles, events=events))
    png = os.path.join(SHOTS, "mpv_%s.png" % name)
    if os.path.isfile(png):
        os.remove(png)
    h = mpv.MPV(vo="gpu", keep_open="yes", hwdec="no", loglevel="warn")
    try:
        h.loadfile(VIDEO, "replace")
        time.sleep(1.0)
        h.command("sub-add", ass.replace("\\", "/"))
        time.sleep(0.5)
        h.command("seek", "%.3f" % t, "absolute")
        time.sleep(1.2)
        # 截图：mpv 0.41 的签名是 screenshot-to-file <file> [flags]，
        # 老的 screenshot <flags> <file> 在某些版本会报 -4。
        # 逐个降级，subtitles 模式只要字幕层（带 alpha），不受画面干扰。
        for attempt in (("screenshot-to-file", png, "subtitles"),
                        ("screenshot-to-file", png),
                        ("screenshot", "subtitles", png),
                        ("screenshot", "window", png)):
            try:
                h.command(*attempt)
                if os.path.isfile(png):
                    break
            except Exception as e:
                print("  截图尝试失败 %s: %s" % (attempt[0], str(e)[:80]))
        time.sleep(0.8)
    finally:
        try:
            h.terminate()
        except Exception:
            pass
    return png if os.path.isfile(png) else None


def px(png):
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(png).convert("RGB")).astype(int)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    return dict(yellow=int(((r > 180) & (g > 180) & (b < 120)).sum()),
                teal=int(((r < 120) & (g > 170) & (b > 140)).sum()),
                alpha=int((np.asarray(Image.open(png).convert("RGBA"))[:, :, 3] > 0).sum()))


if __name__ == "__main__":
    os.makedirs(SHOTS, exist_ok=True)
    jobs = [("old", OLD_STYLES, EV_OLD), ("new", NEW_STYLES, EV_BOTH),
            ("zhonly", NEW_STYLES, EV_ZHONLY)]
    for name, styles, events in jobs:
        png = shoot(name, styles, events)
        if not png:
            print("[%s] 截图失败" % name)
            continue
        st = px(png)
        print("[%-7s] %s  黄边=%-6d 青蓝=%-6d 非透明像素=%d"
              % (name, os.path.basename(png), st["yellow"], st["teal"], st["alpha"]))

    # 拼三张
    outs = [os.path.join(SHOTS, "mpv_%s.png" % n) for n in ("old", "new", "zhonly")]
    outs = [p for p in outs if os.path.isfile(p)]
    if len(outs) >= 2:
        combo = os.path.join(SHOTS, "mpv_style_all.png")
        args = []
        for p in outs:
            args += ["-i", p]
        fc = "".join("[%d:v]" % i for i in range(len(outs)))
        fc += "vstack=inputs=%d" % len(outs)
        cmd = [C.FFMPEG, "-y", "-v", "warning"] + args + ["-filter_complex", fc, combo]
        subprocess.run(cmd, capture_output=True)
        print("\n拼图:", combo)
