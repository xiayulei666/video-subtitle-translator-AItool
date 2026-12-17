# -*- coding: utf-8 -*-
"""端到端验收：真实跑实时字幕流，并在播放过程中逐点检查「画面上真正显示的字幕」。

为什么必须查 sub-text 而不是看日志：
  原来的 bug 就是「日志一路显示已加载(sid=N)，但画面上几乎没有字幕」——
  日志只证明文件写出来了，不证明 mpv 渲染出来了。
  sub-text 是 libmpv 此刻实际渲染的那一行，才是播放器真正给用户看到的东西。
"""
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WD = os.path.dirname(HERE)
DEPS = os.path.join(WD, "deps")
os.environ["PATH"] = DEPS + os.pathsep + os.environ["PATH"]
sys.path.insert(0, HERE)

import mpv            # noqa: E402
import realtime_sub as R   # noqa: E402

VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
OUT = os.path.join(WD, "out", "rt_verify")
LOG = os.path.join(WD, "logs", "rt_verify.log")

os.makedirs(OUT, exist_ok=True)
_f = open(LOG, "w", encoding="utf-8")


def log(s):
    _f.write(s + "\n")
    _f.flush()


R.log = log

# 关掉 OSC，免得没人在旁边时控制条自己弹出干扰
player = R.Player(VIDEO, start_at=600.0, audio=True)
player.p.command("set", "osc", "no")
player.live_ass = os.path.join(OUT, "live.ass")
log("播放器就绪 pos=%.1f" % player.pos)

t_wait = time.time()
while time.time() - t_wait < 15 and player.pos <= 0.5:
    time.sleep(0.3)
log("开始推进 pos=%.1f" % player.pos)

stream = R.SubtitleStream(VIDEO, OUT, "en", 20.0, R.C.DEFAULT_OFFSET, 20.0,
                          start_at=600.0, stop_at=700.0)
stream.set_player(player)
threading.Thread(target=stream.run, daemon=True).start()

PROBES = []
DEADLINE = time.time() + 95
while time.time() < DEADLINE:
    time.sleep(2.5)
    if stream.n_chunks >= 4:
        break
time.sleep(2)

# 抽样：覆盖块00~块04 的全部时段
# ★ 每点连读 3 次取非空：第一版只读一次、只等 0.8s，把「画面还没解出来」
#   误判成「字幕缺失」，t=638 / t=678 两个明明有台词的点被误报为空。
for t in (608, 612, 618, 625, 632, 638, 645, 652, 658, 665, 672, 678, 685, 693):
    player.p.command("seek", str(t), "absolute")
    time.sleep(0.4)
    txt = player.p.sub_text or ""
    if not txt:
        time.sleep(0.6)
        txt = player.p.sub_text or ""
    if not txt:
        time.sleep(0.8)
        txt = player.p.sub_text or ""
    PROBES.append((t, txt))
    log("  t=%3ds  %-4s %r" % (t, "有" if txt else "★无", txt[:56]))

hit = sum(1 for _, x in PROBES if x)
log("")
log("命中率 %d/%d" % (hit, len(PROBES)))
log("字幕轨数=%d sid=%s 累积行数=%d"
    % (len([t for t in player.p.track_list if t.get("type") == "sub"]),
       player._sid, player.n_sub_lines))
log("就位余量: %s" % [x["margin_sec"] for x in stream.latency_log])

stream.stop()
player.close()
_f.close()
print("命中率 %d/%d" % (hit, len(PROBES)))
