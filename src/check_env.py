# -*- coding: utf-8 -*-
"""
check_env.py —— 环境自检（朋友装好后先跑这个）

检查项：
  1. 便携 Python 能不能跑、版本对不对
  2. 依赖库（ctranslate2 / faster_whisper / av / mpv）能不能 import
  3. ffmpeg / ffprobe / llama-server 在不在
  4. libmpv 在不在
  5. ASR 模型在不在、完不完整
  6. 翻译模型（.gguf）在不在
  7. NVIDIA 显卡 + 驱动版本 + 显存
最后给一句总评：能不能用、缺什么。
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

OK = "  [OK]   "
NO = "  [缺失] "
WR = "  [注意] "

problems = []
notes = []


def log(*a):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print(*a, flush=True)


def head(t):
    log("")
    log("== " + t + " " + "=" * max(4, 56 - len(t)))


def check_python():
    head("Python 运行时")
    log("%s %s" % (OK, sys.version.split()[0]))
    log("       %s" % sys.executable)
    if sys.version_info < (3, 10):
        problems.append("Python 版本过旧（需要 3.10+）")


def check_imports():
    head("依赖库")
    # ★ libmpv 是靠 %PATH% 找的（deps\libmpv-2.dll），先加进 PATH 再 import
    deps = os.path.join(ROOT, "deps")
    if os.path.isdir(deps):
        os.environ["PATH"] = deps + os.pathsep + os.environ.get("PATH", "")
    for mod in ("ctranslate2", "faster_whisper", "numpy", "av", "tokenizers",
                "onnxruntime", "huggingface_hub", "mpv"):
        try:
            __import__(mod)
            ver = ""
            if mod == "ctranslate2":
                import ctranslate2
                ver = " " + ctranslate2.__version__
            log("%s import %-16s%s" % (OK, mod, ver))
        except Exception as e:
            log("%s import %-16s  %s" % (NO, mod, str(e)[:70]))
            problems.append("依赖库 %s 不可用" % mod)

    # ★ CUDA 能不能真的用起来（比 nvidia-smi 更直接）
    try:
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
        if n > 0:
            log("%s CUDA 设备数 %d  （ctranslate2 能用 GPU）" % (OK, n))
        else:
            log("%s ctranslate2 看不到 CUDA 设备 —— 检查显卡驱动" % NO)
            problems.append("ctranslate2 检测不到 CUDA 设备")
    except Exception as e:
        log("%s CUDA 检测失败: %s" % (NO, str(e)[:70]))
        problems.append("CUDA 检测失败")


def check_bin():
    head("外部程序")
    items = [
        ("bin\\ffmpeg.exe", "抽音轨"),
        ("bin\\ffprobe.exe", "读媒体信息"),
        ("bin\\llama-server.exe", "跑翻译模型"),
        ("deps\\libmpv-2.dll", "播放器内核（实时版用）"),
    ]
    for rel, why in items:
        p = os.path.join(ROOT, rel)
        if os.path.isfile(p):
            log("%s %-26s %8.1f MB   (%s)"
                % (OK, rel, os.path.getsize(p) / 1048576.0, why))
        else:
            log("%s %-26s (%s)" % (NO, rel, why))
            problems.append("缺 %s" % rel)


def check_models():
    head("模型")
    asr = os.path.join(ROOT, "models", "asr", "faster-whisper-large-v3")
    mb = os.path.join(asr, "model.bin")
    if os.path.isfile(mb):
        sz = os.path.getsize(mb)
        log("%s models\\asr\\faster-whisper-large-v3   model.bin %.1f MB"
            % (OK, sz / 1048576.0))
        if sz < 2_000_000_000:
            notes.append("ASR 模型文件偏小，可能没下完")
    else:
        log("%s ASR 模型没下 —— 运行  download-model.bat asr" % NO)
        problems.append("缺 ASR 模型")

    md = os.path.join(ROOT, "models")
    ggufs = []
    if os.path.isdir(md):
        for fn in os.listdir(md):
            if fn.lower().endswith(".gguf"):
                ggufs.append((fn, os.path.getsize(os.path.join(md, fn))))
    if ggufs:
        for fn, sz in sorted(ggufs, key=lambda x: -x[1]):
            log("%s models\\%-58s %6.1f MB" % (OK, fn, sz / 1048576.0))
    else:
        log("%s 翻译模型没下 —— 运行  download-model.bat 9b" % NO)
        problems.append("缺翻译模型")


def check_gpu():
    head("显卡")
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                        "System32", "nvidia-smi.exe")
    if not os.path.isfile(exe):
        log("%s 找不到 nvidia-smi —— 这台机器可能没有 NVIDIA 显卡" % NO)
        problems.append("没检测到 NVIDIA 显卡")
        return
    try:
        r = subprocess.run([exe], capture_output=True, timeout=30)
        txt = r.stdout.decode("utf-8", "replace")
    except Exception as e:
        log("%s nvidia-smi 执行失败: %s" % (NO, str(e)[:60]))
        problems.append("nvidia-smi 执行失败")
        return
    m = re.search(r"Driver Version:\s*([\d.]+)", txt) or \
        re.search(r"KMD Version:\s*([\d.]+)", txt) or \
        re.search(r"NVIDIA-SMI\s+([\d.]+)", txt)
    if m:
        log("%s 驱动版本 %s" % (OK, m.group(1)))
    else:
        log("%s 没读到驱动版本" % WR)
    # 显存总量：表格里是 "596MiB / 16303MiB"，取第二个数
    m = re.search(r"(\d+)\s*MiB\s*/\s*(\d+)\s*MiB", txt)
    vram = None
    if m:
        vram = int(m.group(2))
    else:
        all_m = [int(x) for x in re.findall(r"(\d+)\s*MiB", txt)]
        if all_m:
            vram = max(all_m)
    if vram:
        log("%s 显存 %d MiB (%.1f GB)" % (OK, vram, vram / 1024.0))
        if vram < 9000:
            notes.append("显存不到 9GB：预处理版要关掉别的占显存的程序；"
                         "实时版可能装不下")
        elif vram < 12000:
            notes.append("显存 9~12GB：能用 9B 翻译模型，实时版要留意占用")
    else:
        log("%s 没读到显存信息" % WR)
    m = re.search(r"CUDA (?:UMD )?Version:\s*([\d.]+)", txt)
    if m:
        log("       驱动支持的 CUDA 版本: %s" % m.group(1))


def main():
    log("=" * 62)
    log("  外文字幕助手 · 环境自检")
    log("  包目录: %s" % ROOT)
    log("=" * 62)
    check_python()
    check_imports()
    check_bin()
    check_models()
    check_gpu()

    log("")
    log("=" * 62)
    if problems:
        log("  结论：还差东西，不能直接用。")
        for p in problems:
            log("    - " + p)
    else:
        log("  结论：环境齐了，可以开始用。")
    for n in notes:
        log("  注意: " + n)
    log("=" * 62)


if __name__ == "__main__":
    main()
