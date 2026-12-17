# -*- coding: utf-8 -*-
"""诊断：字幕大量缺失到底是不是 sid 切换造成的。

怀疑：realtime_sub 每处理完一块就 sub-add 成一条独立字幕轨，然后把 sid 切到最新那条。
      mpv 同一时刻只显示 sid 指向的那一条轨，所以
      播放到 610s（属于块00）时 sid 已经指向块03（660-680s）→ 查不到任何字幕。

验证方式：查 libmpv 的 sub-text 属性，它就是「此刻实际渲染出来的那行字幕」。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEPS = r"C:\rea-sub\deps"
os.environ["PATH"] = DEPS + os.pathsep + os.environ["PATH"]

import mpv  # noqa: E402

VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
ASSDIR = r"C:\rea-sub\out\rt_osc3"
CHUNKS = ["rt_chunk_00.ass", "rt_chunk_01.ass", "rt_chunk_02.ass", "rt_chunk_03.ass"]
PROBES = [608, 612, 625, 632, 645, 652, 665, 672]

h = mpv.MPV(hwdec="auto-safe", loglevel="warn", pause="yes", osc="no")
h.loadfile(VIDEO, "replace", start="600.000")
time.sleep(3)
print("播放器就绪  time-pos=%r  当前 sid=%r" % (h.time_pos, h.sid))

for f in CHUNKS:
    before = len([t for t in h.track_list if t.get("type") == "sub"])
    h.command("sub-add", os.path.join(ASSDIR, f).replace("\\", "/"))
    after = [t for t in h.track_list if t.get("type") == "sub"]
    if len(after) > before:
        h.command("set", "sid", str(after[-1]["id"]))
        print("  载入 %s -> sid=%d（累计 %d 条字幕轨）"
              % (f, after[-1]["id"], len(after)))

print("\n=== 逐点查「此刻画面上真正显示的字幕」 ===")
for t in PROBES:
    h.command("seek", str(t), "absolute")
    time.sleep(0.9)
    txt = h.sub_text
    pos = h.time_pos
    flag = "有" if txt else "★ 无（缺失）"
    print("  t=%3ds  pos=%6.1f  sub-text=%-6s %r"
          % (t, pos, flag, (txt or "")[:60]))

print("\n=== 对照：把 sid 钉死在块00 再查 610s ===")
h.command("set", "sid", "1")
time.sleep(0.5)
h.command("seek", "610", "absolute")
time.sleep(0.9)
print("  sid=1  t=610s  sub-text=%r" % ((h.sub_text or "")[:60]))

h.terminate()
