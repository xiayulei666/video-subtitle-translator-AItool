# -*- coding: utf-8 -*-
"""诊断 mpv 的 IPC server 为什么起不来。

跑法：python src\\probe_mpv_ipc.py
"""
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["PATH"] = os.path.join(os.path.dirname(HERE), "deps") + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402


def try_connect(port, timeout=3):
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout)
        s.sendall(b'{"command":["get_property","time-pos"]}\n')
        time.sleep(0.4)
        data = s.recv(300)
        s.close()
        return "连上了，回包=%s" % data[:120]
    except Exception as e:
        return "失败: %s" % str(e)[:80]


def main():
    print("== 1. python-mpv 带 input_ipc_server ==")
    h = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="warn",
                input_ipc_server="tcp://127.0.0.1:6792")
    time.sleep(1.5)
    for k in ("input-ipc-server", "input-ipc-server-local-only"):
        try:
            print("   options/%s = %r" % (k, h["options/" + k]))
        except Exception as e:
            print("   options/%s -> %s" % (k, str(e)[:70]))
    try:
        print("   属性 input-ipc-server =", repr(h.get_property("input-ipc-server")))
    except Exception as e:
        print("   属性读不到:", str(e)[:70])
    print("   连 6792:", try_connect(6792))
    h.terminate()

    print("\n== 2. 单独跑 mpv.exe（如果系统里有）==")
    exe = None
    for cand in (r"C:\Program Files\mpv\mpv.exe", r"C:\AI\mpv\mpv.exe",
                 r"C:\Program Files (x86)\mpv\mpv.exe"):
        if os.path.isfile(cand):
            exe = cand
            break
    if not exe:
        import glob
        hits = glob.glob(r"C:\**\mpv.exe", recursive=False)
        exe = hits[0] if hits else None
    if not exe:
        print("   系统里没有独立的 mpv.exe（只有 libmpv-2.dll）→ 只能走 libmpv")
    else:
        print("   用", exe)
        p = subprocess.Popen([exe, "--no-video", "--idle=yes",
                              "--input-ipc-server=tcp://127.0.0.1:6793"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)
        print("   连 6793:", try_connect(6793))
        p.kill()

    print("\n== 3. 改用 named pipe（Windows 上另一条路）==")
    pipe = r"\\.\pipe\net_sub_test"
    h2 = mpv.MPV(vo="null", ao="null", keep_open="yes", loglevel="warn",
                 input_ipc_server=pipe)
    time.sleep(1.5)
    try:
        f = open(pipe, "r+b", buffering=0)
        f.write(b'{"command":["get_property","time-pos"]}\n')
        time.sleep(0.4)
        print("   named pipe 回包:", f.read(200)[:120])
        f.close()
    except Exception as e:
        print("   named pipe 失败:", str(e)[:90])
    h2.terminate()


if __name__ == "__main__":
    main()
