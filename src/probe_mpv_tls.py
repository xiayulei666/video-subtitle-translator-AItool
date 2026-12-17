# -*- coding: utf-8 -*-
"""给 libmpv 补上 TLS 信任链，让它能播 HTTPS 流。

★ 背景：网络版跑 HLS 时 mpv 报
  「SSL peer certificate or SSH remote key was not OK / TLS certificate verification failed」
  → mpv 打不开分片，playback_time 恒等于 duration（看起来像"播完了"，其实是没播）。
  而 ffmpeg 同一个源能正常抽音 —— ffmpeg 用 gnutls 自带 CA，libmpv 这份 DLL 的 CA 不全。

  对策（按安全性排序）：
    1. tls_ca_file 指向一份完整 CA bundle（保留校验）★ 首选
    2. tls_verify=no（跳过校验，有中间人风险，只在没别的办法时用）

跑法：python src\\probe_mpv_tls.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(ROOT, "deps") + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

CA_CANDIDATES = [
    r"C:\AI\whisper_venv\Lib\site-packages\certifi\cacert.pem",
    r"C:\Program Files\Git\mingw64\ssl\certs\ca-bundle.crt",
    r"C:\Program Files\Git\usr\ssl\certs\ca-bundle.crt",
]
URL = "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8"


def try_play(label, extra):
    print("\n== %s ==" % label)
    logs = []
    h = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="info",
                log_handler=lambda l, p, t: logs.append(t))
    try:
        h.loadfile(URL, "replace")
        t0 = time.time()
        pos = None
        while time.time() - t0 < 12:
            time.sleep(1.0)
            try:
                p = h.playback_time
            except Exception:
                p = None
            if isinstance(p, (int, float)):
                pos = p
            print("   t=%4.1f pos=%s" % (time.time() - t0, p))
    finally:
        h.terminate()
    moved = isinstance(pos, (int, float)) and pos > 1.0
    errs = [t for t in logs if "TLS" in t or "certificate" in t or "Failed to open" in t]
    print("   → 播起来了 =", moved, "  TLS 错误条数 =", len(errs))
    for t in errs[:2]:
        print("      ", t[:120])
    return moved


if __name__ == "__main__":
    ca = next((c for c in CA_CANDIDATES if os.path.isfile(c)), None)
    print("可用的 CA bundle:", ca)
    try_play("A. 默认（无 CA 指定）", {})
    if ca:
        try_play("B. tls_ca_file=%s" % os.path.basename(ca), {"tls_ca_file": ca})
    try_play("C. tls_verify=no（跳过校验）", {"tls_verify": "no"})
