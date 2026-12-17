# -*- coding: utf-8 -*-
"""在线流可行性探针（只验证能力，不改业务代码）。

验三件事：
  1. ffmpeg 能不能从 HLS URL 抽指定时间段的音频（分块流程的基础）
  2. mpv 能不能播网络流
  3. 能不能往网络流上挂我们的字幕轨并读到 sub-text

跑法：python src\\probe_stream_capability.py [url]
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(os.path.dirname(HERE), "deps") + os.pathsep + os.environ["PATH"]
import subpipe_core as C   # noqa: E402
import mpv                  # noqa: E402

DEFAULT_URL = "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8"
OUT = os.path.join(C.WS_ROOT, "out")


def safe(fn, default=None):
    try:
        return fn()
    except Exception as e:
        return default if default is not None else "ERR:%s" % str(e)[:60]


def test_seek(url):
    print("1) ffmpeg 抽 HLS 指定时间段")
    for start in (0, 60, 120):
        out = os.path.join(OUT, "_cap_seek_%d.wav" % start)
        try:
            C.extract_audio(url, out, start=start, duration=3, stream=0)
            sz = os.path.getsize(out)
            print("   start=%-4d -> %6d KB  %s" % (start, sz // 1024,
                                                    "OK" if sz > 1000 else "空!"))
        except Exception as e:
            print("   start=%-4d -> 失败 %s" % (start, str(e)[:140]))


def test_mpv(url):
    print("\n2) mpv 播网络流 + 挂字幕轨")
    ass = os.path.join(OUT, "rt", "rt_chunk_00.ass")
    if not os.path.isfile(ass):
        print("   没有样例 ASS，先跑一次 realtime_sub")
        return
    h = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="warn")
    try:
        h.loadfile(url, "replace")
        time.sleep(5)
        t = safe(lambda: h.playback_time)
        print("   playback_time =", t)
        tl = safe(lambda: h.track_list, []) or []
        kinds = [x.get("type") for x in tl]
        print("   轨道 =", kinds)
        h.command("sub-add", ass.replace("\\", "/"))
        time.sleep(1.5)
        subs = [x for x in (safe(lambda: h.track_list, []) or []) if x.get("type") == "sub"]
        print("   字幕轨数 =", len(subs))
        print("   sub-text =", repr(safe(lambda: h.get_property("sub-text")))[:70])
    finally:
        try:
            h.terminate()
        except Exception:
            pass


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    print("测试源:", url)
    print("=" * 60)
    test_seek(url)
    test_mpv(url)
