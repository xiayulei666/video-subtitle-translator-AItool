# -*- coding: utf-8 -*-
"""网络版「拖动重定位」对照实测。

★ 判定标准（按 paul 的「验证单」）：
  指标量在**最终产物**上 —— 拖动到新位置后，
  「新位置出现字幕」用了多少秒（不是内部计时，是日志里真实的上屏事件）。

★ 做**对照实验**：同一个动作，开/关重定位各跑一次。
  · 开重定位 → 字幕流跳到新位置，空白 ≈ 一块的处理时间
  · 关重定位 → 字幕流从旧位置一路跳过去，空白 ≈ 距离 / 吞吐

跑法：python src\\probe_net_drag.py
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = r"C:\AI\whisper_venv\Scripts\python.exe"
VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
PORT = 6789
HOST = "127.0.0.1"
SEEK_TO = 1800.0          # 拖到 30 分钟处（起点 600s，差 1200s）

EV = re.compile(r"\[块(\d+)\]\s+([\d.]+)-\s*([\d.]+)s.*上屏.*播放=([\d.]+)s.*就位余量=([+\-][\d.]+)s")


def ipc_cmd(cmd, pipe_path):
    """Windows named pipe 版的 mpv IPC。

    ★ 这个 libmpv-2.dll 是旧版本，**Windows 上只支持 named pipe**，
      `tcp://` 形式不认（options/input-ipc-server 属性压根不存在）。
    """
    f = open(pipe_path, "r+b", buffering=0)
    try:
        f.write((json.dumps({"command": cmd}) + "\n").encode("utf-8"))
        time.sleep(0.3)
    finally:
        f.close()


def run_mode(label, extra_args, wait_first=120, wait_new=240):
    """跑一次，返回 (新位置字幕出现的秒数, 事件列表)。"""
    events = []
    lock = threading.Lock()
    # 每个实例用独立 pipe 名，避免互相占用
    pipe_path = r"\\.\pipe\net_sub_%d" % (7000 + len(extra_args) + (1 if extra_args else 0))

    args = [PY, os.path.join(ROOT, "net", "net_sub.py"), VIDEO,
            "--lang", "auto", "--offset", "0.55", "--chunk", "20",
            "--playhead", "600", "--stop-at", "2400",
            "--no-audio", "--seconds", "260",
            "--ipc", pipe_path] + extra_args
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=ROOT, bufsize=1)

    def reader():
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            m = EV.search(line)
            if m:
                with lock:
                    events.append(dict(t=time.time(), chunk=int(m.group(1)),
                                       a=float(m.group(2)), b=float(m.group(3)),
                                       player=float(m.group(4)),
                                       margin=float(m.group(5))))
            elif ("重定位" in line or "拖动" in line or "no-retarget" in line):
                print("    | %s" % line.strip())
    threading.Thread(target=reader, daemon=True).start()

    print("\n" + "=" * 66)
    print("模式: %s" % label)
    print("=" * 66)

    # 1) 等第一块上屏
    t0 = time.time()
    while time.time() - t0 < wait_first:
        with lock:
            if any("a" in e for e in events):
                break
        time.sleep(0.4)
    with lock:
        first = next((e for e in events if "a" in e), None)
    if not first:
        print("  ✗ %d 秒内没有字幕上屏，放弃" % wait_first)
        proc.kill()
        return None, events
    print("  ✓ 第一块上屏：%d-%ds，播放位置 %.1fs" % (first["a"], first["b"], first["player"]))

    # 2) 拖动
    time.sleep(6)
    print("  >>> 模拟拖动到 %.0fs（距当前已铺位置约 %.0fs）" % (SEEK_TO, SEEK_TO - first["b"]))
    t_seek = time.time()
    try:
        ipc_cmd(["seek", SEEK_TO, "absolute"], pipe_path)
    except Exception as e:
        print("  ✗ IPC 发送失败: %s" % e)
        proc.kill()
        return None, events
    print("  已发 seek")

    # 3) 等新位置的字幕
    got = None
    t0 = time.time()
    while time.time() - t0 < wait_new:
        with lock:
            cands = [e for e in events if "a" in e and e["t"] > t_seek
                     and e["a"] >= SEEK_TO - 25]
        if cands:
            got = cands[0]
            break
        time.sleep(0.4)
    proc.kill()
    if not got:
        print("  ✗ 拖动后 %d 秒内新位置仍无字幕" % wait_new)
        with lock:
            for e in events[-6:]:
                print("      ", e)
        return None, events
    dt = got["t"] - t_seek
    print("  ✓ 新位置（%d-%ds）字幕上屏，用了 %.1f 秒" % (got["a"], got["b"], dt))
    print("    播放位置 %.1fs，就位余量 %+.1fs" % (got["player"], got["margin"]))
    return dt, events


def main():
    print("拖动重定位 · 对照实测")
    print("拖动目标 %.0fs" % SEEK_TO)

    on, ev_on = run_mode("开启重定位（网络版默认）", [])
    off, ev_off = run_mode("关闭重定位（--no-retarget，本地版行为）", ["--no-retarget"])

    print("\n" + "=" * 66)
    print("对比结果")
    print("=" * 66)
    if on is not None:
        print("  开启重定位：拖动后 %.1f 秒有新字幕" % on)
    if off is not None:
        print("  关闭重定位：拖动后 %.1f 秒有新字幕" % off)
    if on is not None and off is not None:
        print("  → 提速 %.1f 倍" % (off / max(on, 0.01)))
    print("=" * 66)
    return 0 if on is not None else 1


if __name__ == "__main__":
    sys.exit(main())
