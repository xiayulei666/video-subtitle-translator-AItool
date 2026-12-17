# -*- coding: utf-8 -*-
"""mpv 播 HLS 时 playback_time 到底怎么走？

★ 为什么要查这个：网络版跑 HLS 时出现
  「检测到拖动：60.0s → 634.0s」——634 是片的总时长，
  说明 mpv 某一刻把 playback_time 报成了 duration。
  如果这是常态，拖动检测就会一直误判成「用户拖到片尾」。

跑法：python src\\probe_mpv_hls_pos.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(os.path.dirname(HERE), "deps") + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

URLS = [
    ("mux x36xhzz", "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8"),
]


def watch(label, url, start=60.0, dur=25.0):
    print("\n== %s ==" % label)
    h = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="warn")
    try:
        h.loadfile(url, "replace", start="%.3f" % start)
        t0 = time.time()
        prev = None
        while time.time() - t0 < dur:
            time.sleep(0.5)
            try:
                p = h.playback_time
            except Exception as e:
                p = "ERR"
            try:
                d = h.duration
            except Exception:
                d = "?"
            flag = ""
            if isinstance(p, (int, float)) and isinstance(prev, (int, float)):
                if abs(p - prev) > 5.0:
                    flag = "  ★ 跳变 %.1f" % (p - prev)
            print("   t=%5.1f  pos=%-10s dur=%-10s%s" % (time.time() - t0, p, d, flag))
            if isinstance(p, (int, float)):
                prev = p
    finally:
        h.terminate()


if __name__ == "__main__":
    for label, u in URLS:
        watch(label, u)
