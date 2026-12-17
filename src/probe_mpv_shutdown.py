# -*- coding: utf-8 -*-
"""为什么 mpv 核心会自己 shutdown？

★ 现象：网络版播 7831_danielle.mp4 时，字幕线程调 add_chunk → mpv 报
  ShutdownError: libmpv core has been shutdown
  → 字幕线程死 → finally 把刚起的 llama-server 也关掉 → 整条链断

  两种可能：
    ① mpv 自己退出了（文件播完 / 播不了 / 无头会话 vo 失败）
    ② 主循环还没来得及检测到（每 0.5 秒查一次），字幕线程先撞上了

跑法：python src\\probe_mpv_shutdown.py <文件>
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(ROOT, "deps") + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 else r"D:\samples\7831_danielle.mp4"
dur = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0

logs = []
print("文件:", path)
h = mpv.MPV(vo="gpu", ao="null", keep_open="yes", loglevel="info",
            log_handler=lambda l, p, t: logs.append(t))
h.loadfile(path, "replace")
t0 = time.time()
last = None
while time.time() - t0 < dur:
    time.sleep(1.0)
    try:
        p = h.playback_time
    except Exception as e:
        p = "ERR:%s" % type(e).__name__
    try:
        d = h.duration
    except Exception:
        d = "?"
    try:
        core = h.core_shutdown
    except Exception:
        core = "?"
    try:
        eof = h.get_property("eof-reached")
    except Exception:
        eof = "?"
    print("  t=%5.1f pos=%-10s dur=%-10s shutdown=%-6s eof=%s"
          % (time.time() - t0, p, d, core, eof))
    last = (p, d, core, eof)

print()
print("最后状态:", last)
print()
print("--- mpv 日志尾部 ---")
for t in logs[-12:]:
    print("   ", t[:160])
h.terminate()
