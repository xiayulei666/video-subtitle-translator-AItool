# -*- coding: utf-8 -*-
"""安全清场：只关**我们自己的** llama-server。

★★ 为什么不能按进程名杀：
  `llama-server.exe` 这个可执行文件**不是我们独占的**。
  本机至少还有：
    · AI Mate 的 Gemma4-12B 服务（--port 1324，0.0.0.0）
    · 其它任何用 llama.cpp 的应用
  一句 `Get-Process llama-server | Stop-Process -Force` 会把它们**全部一起杀掉**。
  （2026-10-20 就这么误杀过用户的 AI Mate 服务，教训记在这里。）

★ 本工具的做法：
  1. 只看**监听我们固定端口 8081** 的进程（我们启动时固定用 8081）
  2. 打印它的完整命令行，先看清楚是什么再决定
  3. 默认 dry-run，要加 --yes 才真杀

用法：
  python src\\kill_our_llm.py            # 只看，不杀
  python src\\kill_our_llm.py --yes      # 真杀（只限 8081 端口）
"""
import os
import subprocess
import sys

OUR_PORT = 8081


def listeners(port):
    """返回监听该端口的进程 (pid, 命令行)。"""
    out = []
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-NetTCPConnection -State Listen -LocalPort %d -ErrorAction "
             "SilentlyContinue) | ForEach-Object { $_.OwningProcess }" % port],
            capture_output=True, text=True, timeout=30)
        for line in r.stdout.split():
            line = line.strip()
            if line.isdigit():
                out.append(int(line))
    except Exception as e:
        print("查端口失败: %s" % e)
    res = []
    for pid in out:
        try:
            r2 = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_Process -Filter \"ProcessId=%d\").CommandLine" % pid],
                capture_output=True, text=True, timeout=20)
            res.append((pid, r2.stdout.strip()))
        except Exception:
            res.append((pid, ""))
    return res


def main():
    kill = "--yes" in sys.argv
    print("目标端口: %d（我们自己的 llama-server 固定用这个）" % OUR_PORT)
    ls = listeners(OUR_PORT)
    if not ls:
        print("端口 %d 上没有监听进程，无需清理。" % OUR_PORT)
        return 0
    for pid, cmd in ls:
        print("\n  PID %d" % pid)
        print("  命令行: %s" % (cmd[:200] or "(读不到)"))
        # 安全闸：命令行里必须出现我们的模型路径特征，否则不碰
        if "Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf" not in cmd:
            print("  ★ 命令行里没有我们的模型 → 不动它（可能不是我们启的）")
            continue
        if kill:
            try:
                os.kill(pid, 9)
                print("  → 已结束")
            except Exception as e:
                print("  → 结束失败: %s" % e)
        else:
            print("  → 确认是我们的，加 --yes 才真杀")
    return 0


if __name__ == "__main__":
    sys.exit(main())
