# -*- coding: utf-8 -*-
"""VRAM 探针：报告 GPU 占用 + 所有沾显存的进程。

为什么要专门写：
  nvidia-smi 在 Windows WDDM 下对多数图形进程的 used_gpu_memory 显示 [N/A]，
  只有「计算类」进程（llama-server / python 走 CUDA）才有数值。
  所以判断显存释放不能只看进程列表，要看 memory.used 的总量变化。
"""
import subprocess
import sys
import re


def gpu_mb():
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=20).stdout.strip()
    used, total = [int(x) for x in out.splitlines()[0].split(",")]
    return used, total


def gpu_procs():
    out = subprocess.run(
        ["nvidia-smi", "--query-compute-apps=pid,process_name,used_gpu_memory",
         "--format=csv,noheader"], capture_output=True, text=True, timeout=20).stdout
    rows = []
    for ln in out.splitlines():
        parts = [x.strip() for x in ln.split(",")]
        if len(parts) >= 3 and parts[2] not in ("[N/A]", ""):
            rows.append((int(parts[0]), parts[1], int(parts[2])))
    return rows


if __name__ == "__main__":
    used, total = gpu_mb()
    print("显存 %d / %d MiB (%.1f%%)" % (used, total, 100.0 * used / total))
    rows = gpu_procs()
    if not rows:
        print("计算进程：无")
    for pid, name, mb in sorted(rows, key=lambda r: -r[2]):
        print("  pid=%-7d %6d MiB  %s" % (pid, mb, name))
    if len(sys.argv) > 1:
        print("\n结论：" + (" ".join(sys.argv[1:])))
