# -*- coding: utf-8 -*-
"""查 libmpv 的 TLS 选项到底认不认，以及 CA 文件要怎么给。

★ 关键线索：错误信息是 "SSL peer certificate or SSH remote key was not OK"
  —— 这是 **OpenSSL** 的报错（不是 gnutls）。
  mpv 用 OpenSSL 时，默认 CA 文件在「mpv 安装目录/etc/tls/cert.pem」。
  我们这个是**裸 libmpv-2.dll**，没有配套的 etc/tls/ → 找不到 CA → 校验必失败。
  所以正解是显式给 tls-ca-file。先确认这个选项被不被接受。

跑法：python src\\probe_mpv_tls2.py
"""
import os
import ssl
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(ROOT, "deps") + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

URL = "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8"
CA = r"C:\AI\whisper_venv\Lib\site-packages\certifi\cacert.pem"

# 用 Windows 证书库导一份 PEM（curl 能用的那种）
WIN_CA = os.path.join(HERE, "_win_ca.pem")
if not os.path.isfile(WIN_CA):
    try:
        import subprocess
        subprocess.run(["certutil", "-f", "-encode", "Root", WIN_CA],
                       capture_output=True, timeout=60)
    except Exception:
        pass


def dump_options(extra, label):
    print("\n== %s ==" % label)
    logs = []
    h = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="info",
                log_handler=lambda l, p, t: logs.append(t))
    try:
        for k in ("tls-ca-file", "tls-verify", "tls-verify-default", "user-agent"):
            try:
                print("   options/%-18s = %r" % (k, h["options/" + k]))
            except Exception as e:
                print("   options/%-18s -> 不存在/读不到" % k)
        h.loadfile(URL, "replace")
        time.sleep(6)
        try:
            print("   playback_time =", h.playback_time)
        except Exception:
            print("   playback_time 读不到")
    finally:
        h.terminate()
    for t in logs:
        if any(k in t for k in ("tls", "TLS", "certificate", "Failed to open", "unknown")):
            print("      LOG:", t[:140])


if __name__ == "__main__":
    print("certifi CA 存在:", os.path.isfile(CA))
    print("Windows 导出的 CA 存在:", os.path.isfile(WIN_CA),
          os.path.getsize(WIN_CA) if os.path.isfile(WIN_CA) else "")
    dump_options({}, "A. 默认")
    dump_options({"tls_ca_file": CA}, "B. tls_ca_file=certifi")
    if os.path.isfile(WIN_CA):
        dump_options({"tls_ca_file": WIN_CA}, "C. tls_ca_file=Windows导出")
    dump_options({"tls_verify": "no"}, "D. tls_verify=no")
