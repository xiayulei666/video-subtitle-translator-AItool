# -*- coding: utf-8 -*-
"""探针：确认 Player.alive 用的属性在「播放器活着」和「已关闭」两种状态下行为一致。

背景：加了 OSC 后玩家能自己关窗口，主循环要靠 alive 判断退出。
第一版 alive 读 p.osd_level（属性），实测主循环提前误判退出，
怀疑 osd-level 只是 option 不是 property，属性读会抛。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEPS = r"C:\rea-sub\deps"
os.environ["PATH"] = DEPS + os.pathsep + os.environ["PATH"]

import mpv  # noqa: E402


def probe(label):
    for name, fn in (
        ("core_shutdown      ", lambda: h.core_shutdown),
        ("property osd-level", lambda: h.osd_level),
        ("property time-pos ", lambda: h.time_pos),
    ):
        try:
            print("  [%s] %-28s -> %r" % (label, name, fn()))
        except Exception as e:
            print("  [%s] %-28s -> RAISED %s: %s"
                  % (label, name, type(e).__name__, str(e)[:80]))


h = mpv.MPV(vo="null", loglevel="warn", keep_open="yes")
print("句柄已创建")
probe("alive")

# 加载真实文件，让 time-pos 有值
video = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
h.loadfile(video, "replace", start="600.000")
time.sleep(3)
print("已 loadfile，time-pos = %r" % h.time_pos)
probe("loaded")

h.terminate()
time.sleep(1.0)
print("已 terminate")
probe("dead")

# ---- 第二段：模拟用户「按 Q / 关窗口」（= mpv 的 quit 命令）----
print("\n--- quit 命令路径 ---")
h2 = mpv.MPV(vo="null", loglevel="warn", keep_open="yes")
h2.command("loadfile", video, "replace")
time.sleep(2.0)
print("  加载后 core_shutdown = %r  time-pos=%r"
      % (h2.core_shutdown, h2.time_pos))
h2.command("quit")                     # 与用户关窗口/按 q 完全同一条路径
time.sleep(1.5)
print("  quit 后 core_shutdown = %r" % h2.core_shutdown)
