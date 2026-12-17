# -*- coding: utf-8 -*-
"""mpv 到底能不能播 HLS？——三种源对比 + info 日志。

★ 上一轮的误判：看到「playback_time = 634.0」就当成「正常推进」，
  实际那等于 duration —— mpv 根本没在播，位置卡在末尾。
  这次要带 info 日志，看 mpv 自己说什么。

跑法：python src\\probe_mpv_hls_play.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(os.path.dirname(HERE), "deps") + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

SOURCES = [
    ("mux x36xhzz (fmp4)", "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8", None),
    ("mux x36xhzz +start", "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8", 60.0),
    ("apple bipbop", "https://devstreaming-cdn.apple.com/videos/streaming/examples/"
                      "img_bipbop_adv_example_fmp4/master.m3u8", None),
    ("bitdash sintel (ts)", "https://bitdash-a.akamaihd.net/content/sintel/hls/playlist.m3u8", None),
]


def watch(label, url, start, dur=14.0):
    print("\n===== %s =====" % label)
    logs = []
    h = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="info",
                log_handler=lambda lvl, pre, txt: logs.append((pre, txt)))
    try:
        if start:
            h.loadfile(url, "replace", start="%.3f" % start)
        else:
            h.loadfile(url, "replace")
        t0 = time.time()
        while time.time() - t0 < dur:
            time.sleep(1.0)
            try:
                p = h.playback_time
            except Exception:
                p = "ERR"
            try:
                d = h.duration
            except Exception:
                d = "?"
            try:
                core = h.core_shutdown
            except Exception:
                core = "?"
            print("   t=%4.1f pos=%-9s dur=%-9s shutdown=%s" % (time.time() - t0, p, d, core))
    finally:
        h.terminate()
    print("   -- mpv 日志里的异常 --")
    bad = [t for _, t in logs if any(k in t.lower() for k in
          ("error", "fail", "warn", "cannot", "unable", "not supported"))]
    for t in bad[:6]:
        print("      ", t[:150])
    if not bad:
        print("       (无异常日志)")


if __name__ == "__main__":
    for label, u, s in SOURCES:
        watch(label, u, s)
