# -*- coding: utf-8 -*-
"""量化 sub-reload 的副作用：每加载一块字幕都会重载一次，
   重载瞬间画面上正在显示的那行字幕会不会消失、消失多久。

用户视角：每 ~10 秒闪一下 vs 完全看不出，是两回事，必须实测。
做法：暂停在一个有台词的时刻 -> 触发一次重载 -> 每 50ms 轮询 sub-text，测空窗时长。
"""
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WD = os.path.dirname(HERE)
os.environ["PATH"] = os.path.join(WD, "deps") + os.pathsep + os.environ["PATH"]

import mpv  # noqa: E402

VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
SRC = os.path.join(WD, "out", "rt_verify", "live.ass")
LIVE = os.path.join(WD, "out", "rt_verify", "_flicker.ass")
shutil.copyfile(SRC, LIVE)

h = mpv.MPV(hwdec="auto-safe", loglevel="warn", pause="yes", osc="no")
h.loadfile(VIDEO, "replace", start="600.000")
t0 = time.time()
while time.time() - t0 < 20 and h.time_pos is None:
    time.sleep(0.3)

before = len([t for t in h.track_list if t.get("type") == "sub"])
h.command("sub-add", LIVE.replace("\\", "/"))
SID = [t for t in h.track_list if t.get("type") == "sub"][-1]["id"]
h.command("set", "sid", str(SID))
time.sleep(0.6)

h.command("seek", "652", "absolute")
time.sleep(1.2)
base = h.sub_text or ""
print("重载前 t=652s: %r" % base[:50])

# 触发一次真实的重载：原子改写 + sub-reload
with open(SRC, encoding="utf-8") as f:
    content = f.read()
tmp = LIVE + ".writing"
with open(tmp, "w", encoding="utf-8") as f:
    f.write(content)          # 内容相同，只为制造一次真实的文件替换 + reload
os.replace(tmp, LIVE)

t_start = time.time()
h.command("sub-reload", str(SID))

samples = []
while time.time() - t_start < 2.0:
    samples.append((round((time.time() - t_start) * 1000), h.sub_text or ""))
    time.sleep(0.05)

empty_ms = sum(1 for _, s in samples if not s)
first_back = next((ms for ms, s in samples if s), None)
last_empty = max((ms for ms, s in samples if not s), default=None)
print("轮询 %d 次 / 2.0s，空的 %d 次" % (len(samples), empty_ms))
print("恢复显示耗时 = %s ms" % first_back)
print("最后一个空采样点 = %s ms" % last_empty)
print("前 12 次采样:")
for ms, s in samples[:12]:
    print("   %4dms  %s" % (ms, repr(s[:40]) if s else "(空)"))

h.terminate()
try:
    os.remove(LIVE)
except OSError:
    pass
