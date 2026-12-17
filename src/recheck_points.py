# -*- coding: utf-8 -*-
"""定点复测 t=638 / t=678：上一轮这两个点判为「无」，但字幕文件里明明有台词。

两种可能：
  A) 真的有 bug —— 字幕在文件里但渲染不出来
  B) 探针读早了 —— seek 之后画面还没解出来，或者正好赶上 sub-reload 的瞬间

做法：加载已经完整的 live.ass（5 块），静止不流，逐点 seek 后给足沉降时间，
      并且每个点连读 3 次，看是「一直空」还是「要等一下才有」。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WD = os.path.dirname(HERE)
os.environ["PATH"] = os.path.join(WD, "deps") + os.pathsep + os.environ["PATH"]

import mpv  # noqa: E402

VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
LIVE = os.path.join(WD, "out", "rt_verify", "live.ass")

h = mpv.MPV(hwdec="auto-safe", loglevel="warn", pause="yes", osc="no")
h.loadfile(VIDEO, "replace", start="600.000")
# ★ loadfile 之后文件还没解码就绪，直接 sub-add 会报 Error running mpv command (-12)
t0 = time.time()
while time.time() - t0 < 20 and h.time_pos is None:
    time.sleep(0.3)
print("time_pos = %r" % h.time_pos)

before = len([t for t in h.track_list if t.get("type") == "sub"])
h.command("sub-add", LIVE.replace("\\", "/"))
subs = [t for t in h.track_list if t.get("type") == "sub"]
SID = subs[-1]["id"]
h.command("set", "sid", str(SID))
time.sleep(0.5)
print("单轨 sid=%d (新增 %d 条)" % (SID, len(subs) - before))

for t in (618, 638, 678, 608, 612, 625, 632, 645, 652, 658, 665, 672):
    h.command("seek", str(t), "absolute")
    time.sleep(0.4)
    a = h.sub_text or ""
    time.sleep(0.6)
    b = h.sub_text or ""
    time.sleep(0.8)
    c = h.sub_text or ""
    got = a or b or c
    tags = "".join(x if x else "." for x in (a, b, c))
    print("  t=%3ds %-4s [%s] %r" % (t, "有" if got else "空", tags, got[:52]))

h.terminate()
