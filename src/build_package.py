# -*- coding: utf-8 -*-
"""
build_package.py —— 组装「外文字幕助手」绿色包（解压即用）

★ 设计原则：
  1. **同构布局**：包内目录结构与开发时的源码树一致（src/ net/ deps/ bin/ ...），
     这样 net_sub.py / realtime_sub.py 里那些基于 __file__ 推路径的代码不用改，
     改动最小、风险最低。
  2. **路径不写死**：所有外部依赖由 subpipe_paths 解析（见该文件说明）。
  3. **能砍的都砍**：venv 里 12.6GB 的 site-packages 只取真正用得到的；
     ctranslate2 自带的 torch 四件套（1.5GB）实测可以跳过加载 → 一起砍掉。
  4. **模型不进包**：模型由朋友自己跑一条命令下载（download-model.bat）。

用法：
    python build_package.py            # 组装 + 打包 zip
    python build_package.py --no-zip   # 只组装，不打包
    python build_package.py --stage X  # 指定输出目录
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile

WS = r"C:\rea-sub"
VENV_SP = r"C:\AI\whisper_venv\Lib\site-packages"
SYS_SP = (r"C:\AppData\Local\Programs\Python"
          r"\Python312\Lib\site-packages")
VENV_BIN = r"C:\AI\whisper_venv\Scripts"
LLAMA_BIN = r"C:\AI\llama.cpp\llama.cpp-master\build\bin\Release"
FFMPEG_BIN = r"C:\AI\ffmpeg-8.1.1-full_build\bin"
DEPS_DIR = os.path.join(WS, "deps")
DL_CACHE = os.path.join(WS, "out", "dl_cache")

PKG_NAME = "VideoSubTool"

# ---- 要进包的 .py --------------------------------------------------------
APP_PY = [
    "subpipe_core.py", "subpipe_llm.py", "subpipe_paths.py",
    "run_subpipe.py", "make_srt.py", "get_clip.py", "kill_our_llm.py",
    "realtime_sub.py",
]
NET_PY = ["net_sub.py"]

# ---- site-packages 白名单 ------------------------------------------------
# faster-whisper 的真实依赖（实测自 faster_whisper/*.py 的 import）：
#   av ctranslate2 numpy huggingface_hub onnxruntime tokenizers tqdm
# huggingface_hub 再带：filelock fsspec packaging pyyaml requests certifi ...
SP_DIRS = [
    "ctranslate2", "faster_whisper", "numpy", "numpy.libs", "av", "av.libs",
    "tokenizers", "huggingface_hub", "onnxruntime", "tqdm", "regex",
    "requests", "certifi", "charset_normalizer", "idna", "urllib3",
    "filelock", "fsspec", "packaging", "yaml", "click", "jinja2",
    "markupsafe", "colorama", "safetensors", "typing_extensions",
    "annotated_types", "mpv.py", "_distutils_hack",
]
SP_GLOBS = [
    "faster_whisper-*.dist-info", "numpy-*.dist-info", "av-*.dist-info",
    "tokenizers-*.dist-info", "huggingface_hub-*.dist-info",
    "onnxruntime-*.dist-info", "requests-*.dist-info", "certifi-*.dist-info",
    "tqdm-*.dist-info", "regex-*.dist-info", "filelock-*.dist-info",
    "fsspec-*.dist-info", "packaging-*.dist-info", "PyYAML-*.dist-info",
    "click-*.dist-info", "Jinja2-*.dist-info", "MarkupSafe-*.dist-info",
    "colorama-*.dist-info", "safetensors-*.dist-info",
    "typing_extensions-*.dist-info", "python_mpv-*.dist-info",
    "ctranslate2-*.dist-info",
]

# ---- ctranslate2 里要删掉的 torch 残骸 -----------------------------------
# 实测：ctranslate2/__init__.py 会 glob 整个包目录把每个 dll 都 CDLL 加载一遍，
# 于是 torch_cuda.dll(1250MB)+torch_cpu.dll(240MB)+torch_python.dll(16MB) 被
# 硬生生拖进来。跳过加载它们之后 GPU large-v3 转写完全正常（已实测）。
CT2_DROP = {"torch_cuda.dll", "torch_cpu.dll", "torch_python.dll",
             "torch.dll", "torch_global_deps.dll", "shm.dll"}
CT2_PATCH_FILE = "__init__.py"

# ---- llama-server 需要的文件 --------------------------------------------
LLAMA_FILES = [
    "llama-server.exe", "llama-server-impl.dll", "llama-common.dll",
    "llama.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll",
    "ggml-cuda.dll", "mtmd.dll",
]


def log(*a):
    print(*a, flush=True)


def dir_size(path):
    total = 0
    for dp, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def mb(n):
    return "%.1f MB" % (n / 1048576.0)


def rm_tree(path):
    """删目录。优先 shutil.rmtree，失败就报出来，不做别的花招。"""
    if not os.path.isdir(path):
        return
    try:
        shutil.rmtree(path)
        log("   清理旧目录:", path)
    except Exception as e:
        log("   [警告] 无法清理", path, str(e)[:120])


def copy_tree(src, dst, skip_names=(), hardlink=True, real_copy=()):
    """拷贝目录。hardlink=True 时用硬链接（秒级）；
    real_copy 里的文件强制真拷贝（要改内容的必须是真拷贝，
    否则改的是硬链接 → 会连带改掉 venv 里的原文件）。"""
    os.makedirs(dst, exist_ok=True)
    n = 0
    for dp, dns, files in os.walk(src):
        rel = os.path.relpath(dp, src)
        outdir = os.path.join(dst, rel) if rel != "." else dst
        os.makedirs(outdir, exist_ok=True)
        dns[:] = [d for d in dns if d != "__pycache__"]
        for fn in files:
            if fn in skip_names:
                continue
            s = os.path.join(dp, fn)
            t = os.path.join(outdir, fn)
            if os.path.exists(t):
                continue
            try:
                if fn in real_copy:
                    shutil.copy2(s, t)
                elif hardlink:
                    os.link(s, t)
                else:
                    shutil.copy2(s, t)
                n += 1
            except OSError:
                shutil.copy2(s, t)
                n += 1
    return n


def write_text(path, text, encoding="utf-8", newline="\n", bom=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = text.replace("\n", newline).encode(encoding)
    if bom:
        data = b"\xef\xbb\xbf" + data
    with open(path, "wb") as f:
        f.write(data)


# ======================================================================
# 1. 应用代码
# ======================================================================
def build_app(root):
    log("[1/7] 应用代码")
    src = os.path.join(root, "src")
    net = os.path.join(root, "net")
    os.makedirs(src, exist_ok=True)
    os.makedirs(net, exist_ok=True)
    for fn in APP_PY:
        s = os.path.join(WS, "src", fn)
        if not os.path.isfile(s):
            raise SystemExit("缺文件: " + s)
        shutil.copy2(s, os.path.join(src, fn))
    for fn in NET_PY:
        s = os.path.join(WS, "net", fn)
        shutil.copy2(s, os.path.join(net, fn))
    log("   src=%d 个, net=%d 个" % (len(APP_PY), len(NET_PY)))


# ======================================================================
# 2. 便携 Python
# ======================================================================
def build_runtime(root):
    log("[2/7] 便携 Python 3.12.10 (embeddable)")
    zip_path = os.path.join(DL_CACHE, "python-3.12.10-embed-amd64.zip")
    if not os.path.isfile(zip_path):
        raise SystemExit("缺少 %s（先跑一次下载）" % zip_path)
    py_dir = os.path.join(root, "runtime", "python")
    rm_tree(py_dir)
    os.makedirs(py_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(py_dir)

    sp = os.path.join(py_dir, "Lib", "site-packages")
    os.makedirs(sp, exist_ok=True)

    # embeddable 默认的 ._pth 把 site 注释掉了，且不含 site-packages
    pth = os.path.join(py_dir, "python312._pth")
    write_text(pth,
               "python312.zip\n.\nLib\\site-packages\nimport site\n",
               encoding="utf-8", newline="\r\n")
    log("   runtime/python 就绪（含 site-packages 挂载）")


# ======================================================================
# 3. site-packages（裁剪版）
# ======================================================================
def build_site_packages(root):
    log("[3/7] site-packages（裁剪）")
    sp = os.path.join(root, "runtime", "python", "Lib", "site-packages")
    os.makedirs(sp, exist_ok=True)

    missing = []
    for name in SP_DIRS:
        s = os.path.join(VENV_SP, name)
        if not os.path.exists(s):
            # venv 里没有的，去系统 Python 的 site-packages 找
            alt = os.path.join(SYS_SP, name)
            if os.path.exists(alt):
                s = alt
            else:
                missing.append(name)
                continue
        d = os.path.join(sp, name)
        if os.path.isdir(s):
            copy_tree(s, d, skip_names=(".pyc",), hardlink=True,
                      real_copy=(CT2_PATCH_FILE,) if name == "ctranslate2" else ())
        else:
            shutil.copy2(s, d)

    import glob as _glob
    for pat in SP_GLOBS:
        for s in _glob.glob(os.path.join(VENV_SP, pat)):
            d = os.path.join(sp, os.path.basename(s))
            if os.path.isdir(s) and not os.path.exists(d):
                copy_tree(s, d, skip_names=(".pyc",), hardlink=True)

    if missing:
        log("   [警告] venv 里没有这些包:", ", ".join(missing))

    # ctranslate2 瘦身
    ct2 = os.path.join(sp, "ctranslate2")
    dropped = []
    for fn in sorted(CT2_DROP):
        p = os.path.join(ct2, fn)
        if os.path.isfile(p):
            os.remove(p)
            dropped.append(fn)
    log("   ctranslate2 删掉 %d 个 torch 残骸: %s" % (len(dropped), ", ".join(dropped)))

    # 打补丁：跳过加载 torch 那几个 dll
    init = os.path.join(ct2, CT2_PATCH_FILE)
    with open(init, "r", encoding="utf-8") as f:
        txt = f.read()
    old = ('    for library in glob.glob(os.path.join(package_dir, "*.dll")):\n'
           "        ctypes.CDLL(library)\n")
    new = ('    # [VideoSubTool patch] 跳过 torch 系 dll：它们占 1.5GB，\n'
           "    # 但推理链路根本不碰 torch（实测 GPU large-v3 转写正常）。\n"
           '    _SKIP_DLL = {"shm.dll", "torch_python.dll", "torch_cuda.dll",\n'
           '                 "torch_cpu.dll", "torch.dll", "torch_global_deps.dll"}\n'
           '    for library in glob.glob(os.path.join(package_dir, "*.dll")):\n'
           "        if os.path.basename(library).lower() in _SKIP_DLL:\n"
           "            continue\n"
           "        ctypes.CDLL(library)\n")
    if old not in txt:
        raise SystemExit("ctranslate2/__init__.py 补丁锚点没找到")
    txt = txt.replace(old, new)
    with open(init, "w", encoding="utf-8") as f:
        f.write(txt)
    log("   ctranslate2/__init__.py 已打补丁")


# ======================================================================
# 4. bin / deps
# ======================================================================
def build_bin(root):
    log("[4/7] bin/ 与 deps/")
    bin_dir = os.path.join(root, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    for fn in LLAMA_FILES:
        s = os.path.join(LLAMA_BIN, fn)
        if not os.path.isfile(s):
            raise SystemExit("缺 llama-server 文件: " + s)
        shutil.copy2(s, os.path.join(bin_dir, fn))
    for fn in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(os.path.join(FFMPEG_BIN, fn), os.path.join(bin_dir, fn))

    deps = os.path.join(root, "deps")
    os.makedirs(deps, exist_ok=True)
    shutil.copy2(os.path.join(DEPS_DIR, "libmpv-2.dll"),
                 os.path.join(deps, "libmpv-2.dll"))

    # CA bundle：给 libmpv(OpenSSL) 用。没有它 HTTPS 源一个都播不了。
    import certifi
    shutil.copy2(certifi.where(), os.path.join(deps, "ca-bundle.crt"))

    for d in ("models", "models/asr", "logs", "out", "tools"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    log("   bin=%s  deps=%s" % (mb(dir_size(bin_dir)), mb(dir_size(deps))))


# ======================================================================
# 5. 启动器 / 工具 / 说明
# ======================================================================
BAT_PRE = """@echo off
chcp 65001 >nul
title {title}
setlocal

set "ROOT=%~dp0"
set "PY=%ROOT%runtime\\python\\python.exe"

if not exist "%PY%" goto NOPY
if not exist "%ROOT%src\\make_srt.py" goto NOSCRIPT

"%PY%" "%ROOT%src\\make_srt.py" {args}%*
if errorlevel 1 goto FAIL

echo.
echo Done. Subtitle files are next to the video:
echo   <name>_bi.srt   original + Chinese
echo   <name>_zh.srt   Chinese only
pause
exit /b 0

:NOPY
echo.
echo ERROR: portable python not found: %PY%
pause
exit /b 1

:NOSCRIPT
echo.
echo ERROR: make_srt.py not found under %ROOT%src
pause
exit /b 1

:FAIL
echo.
echo FAILED - read the messages above.
pause
exit /b 1
"""

BAT_RT = """@echo off
chcp 65001 >nul
title {title}
setlocal

set "ROOT=%~dp0"
set "PY=%ROOT%runtime\\python\\python.exe"
set "SCRIPT=%ROOT%src\\realtime_sub.py"

if not exist "%PY%" goto NOPY
if not exist "%SCRIPT%" goto NOSCRIPT

"%PY%" "%SCRIPT%" %*
if errorlevel 1 goto FAIL

echo.
echo Exited.
pause
exit /b 0

:NOPY
echo.
echo ERROR: portable python not found: %PY%
pause
exit /b 1

:NOSCRIPT
echo.
echo ERROR: realtime_sub.py not found: %SCRIPT%
pause
exit /b 1

:FAIL
echo.
echo FAILED - read the messages above.
pause
exit /b 1
"""

BAT_NET = """@echo off
chcp 65001 >nul
title {title}
setlocal

set "ROOT=%~dp0"
set "PY=%ROOT%runtime\\python\\python.exe"
set "SCRIPT=%ROOT%net\\net_sub.py"

if not exist "%PY%" goto NOPY
if not exist "%SCRIPT%" goto NOSCRIPT

"%PY%" "%SCRIPT%" %*
if errorlevel 1 goto FAIL

echo.
echo Exited.
pause
exit /b 0

:NOPY
echo.
echo ERROR: portable python not found: %PY%
pause
exit /b 1

:NOSCRIPT
echo.
echo ERROR: net_sub.py not found: %SCRIPT%
pause
exit /b 1

:FAIL
echo.
echo FAILED - read the messages above.
pause
exit /b 1
"""

BAT_DL = """@echo off
chcp 65001 >nul
title Download Models
setlocal

set "ROOT=%~dp0"
set "PY=%ROOT%runtime\\python\\python.exe"

if not exist "%PY%" goto NOPY

"%PY%" "%ROOT%tools\\download_model.py" %*
if errorlevel 1 goto FAIL

pause
exit /b 0

:NOPY
echo.
echo ERROR: portable python not found: %PY%
pause
exit /b 1

:FAIL
echo.
echo FAILED - read the messages above.
pause
exit /b 1
"""

BAT_CHECK = """@echo off
chcp 65001 >nul
title Environment Check
setlocal

set "ROOT=%~dp0"
set "PY=%ROOT%runtime\\python\\python.exe"

if not exist "%PY%" goto NOPY

"%PY%" "%ROOT%tools\\check_env.py"
pause
exit /b 0

:NOPY
echo.
echo ERROR: portable python not found: %PY%
pause
exit /b 1
"""


def build_launchers(root):
    log("[5/7] 启动器与工具")
    def wb(name, text):
        write_text(os.path.join(root, name), text, encoding="ascii",
                   newline="\r\n")

    wb("1-Preprocess-Bilingual.bat",
       BAT_PRE.format(title="Subtitle - Preprocess (Bilingual SRT)",
                      args=" "))
    wb("2-Preprocess-Chinese.bat",
       BAT_PRE.format(title="Subtitle - Preprocess (Chinese only SRT)",
                      args="--zh-only "))
    wb("3-Realtime-Local.bat",
       BAT_RT.format(title="Subtitle - Real-time player (local file)"))
    wb("4-Realtime-Network.bat",
       BAT_NET.format(title="Subtitle - Real-time player (network source)"))
    wb("download-model.bat", BAT_DL)
    wb("check-env.bat", BAT_CHECK)

    tools = os.path.join(root, "tools")
    os.makedirs(tools, exist_ok=True)
    for fn in ("download_model.py", "check_env.py"):
        s = os.path.join(WS, "src", fn)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(tools, fn))
    log("   6 个 bat + tools/ 就绪")


# ======================================================================
# 6. 说明文档
# ======================================================================
README = """外文字幕助手 (VideoSubTool)  v1.0
============================================================

这个工具做一件事：把外语音频/视频变成带中文字幕的 SRT 字幕文件，
或者在播放时实时显示中文字幕。全部离线运行，不联网、不上传任何东西。

------------------------------------------------------------
一、先决条件
------------------------------------------------------------
* Windows 10 / 11，64 位
* NVIDIA 显卡（必须有！工具用的是 CUDA 加速，不支持纯 CPU）
  - 12GB 显存以上可用（推荐 16GB）
  - 驱动版本要支持 CUDA 12：运行 check-env.bat 会帮你检查
* 不需要装 Python，不需要装 CUDA Toolkit（运行库都在包里）
* 磁盘：程序约 3.9GB + 模型约 8.3GB = 至少留 15GB

------------------------------------------------------------
二、三步开始用
------------------------------------------------------------
第 1 步：双击 check-env.bat
        它会检查显卡、驱动、Python、模型是否齐全，并告诉你缺什么。

第 2 步：下载模型（只需要做一次）
        双击 download-model.bat，命令行里输入：

            asr      下载语音识别模型 (2.9GB)
            9b       下载翻译模型 Qwen3.8-9B Q4_K_M (5.4GB)  <- 推荐
            26b      下载翻译模型 Gemma4-26B IQ4_XS (12.6GB) <- 质量更好，要16GB显卡
            list    看全部可选

        也可以在命令行直接敲：
            download-model.bat 9b

        下载源是 hf-mirror.com（国内可直连），支持断点续传，
        中断了再敲一次同样的命令就行，不会从头下。

第 3 步：开始用
        把视频文件拖到下面任意一个 bat 上：

        1-Preprocess-Bilingual.bat   预处理：输出 原音+中文 双语字幕
        2-Preprocess-Chinese.bat     预处理：输出 纯中文字幕
        3-Realtime-Local.bat         实时：边播边出字（本地视频）
        4-Realtime-Network.bat       实时：边播边出字（网络地址）

------------------------------------------------------------
三、产物在哪
------------------------------------------------------------
预处理版：产物在**视频旁边**
        xxx.mkv            原视频
        xxx_bi.srt         原音 + 中文字幕
        xxx_zh.srt         只有中文
        xxx_bi.ass         逐词高亮版（播放器里更醒目）
        xxx_bi.json        结构化数据
        work_xxx_bi/       中间产物（audio.wav 等）

实时版：字幕实时显示在播放器窗口上，同时存到 out\\net\\ 或 out\\rt\\

------------------------------------------------------------
四、跑多久
------------------------------------------------------------
实测（RTX 5070 Ti 16GB，1080p 视频）：
    预处理全链路  约 2.5 倍实时   （60 秒片子约 24 秒出结果）
    翻译环节      约 7 倍实时
    实时版        边播边出，首句字幕约 3~8 秒后出现

翻译模型换 26b 会慢 3 倍左右，但译文更准。

------------------------------------------------------------
五、常见问题
------------------------------------------------------------
Q: 提示找不到模型？
A: 没下模型。按上面「第 2 步」下载。也可以把 .gguf 文件自己复制到
   models\\ 目录下。

Q: 显卡报 CUDA 错误 / 显存不足？
A: 先关掉别的占显存的程序（尤其是本地跑大模型的软件）。
   实时版比预处理版更吃显存：语音模型常驻约 4GB + 翻译模型。
   显存只有 8GB 的话，请用 2-Preprocess-Chinese.bat（预处理），
   并考虑只下载 9b 模型。

Q: 实时版字幕比声音慢？
A: 实时版会提前把字幕铺在前面，跑起来很快。机器越慢越明显。
   实时版按 20 秒一块切分，切块处可能出现轻微延迟。

Q: 视频有中文，工具会不会又翻译一遍？
A: 会自动检测语言。检测到中文就只输出中文字幕，不重复翻译。

Q: 支持哪些格式？
A: ffmpeg full build 的所有格式，mkv/mp4/mov/avi/ts 等通吃。

Q: 能换别的翻译模型吗？
A: 能。把任意 llama.cpp 格式（GGUF）的模型文件丢进 models\\ 目录，
   然后运行：
       1-Preprocess-Bilingual.bat --model models\\你的模型.gguf
   注意：必须是 GGUF，量化等级别低于 Q4_K_M，context 别低于 4096，
   否则会解析失败（这是实测踩过的坑）。

------------------------------------------------------------
六、目录说明
------------------------------------------------------------
src\\        程序代码
net\\        网络实时版
bin\\        ffmpeg / ffprobe / llama-server
deps\\       libmpv（播放器内核）+ ca-bundle（HTTPS 证书）
models\\     模型（自己下载）
runtime\\    便携 Python + 依赖库
logs\\       运行日志（出问题时看这里）
tools\\      下载模型 / 环境自检
out\\        实时版的产物

------------------------------------------------------------
七、卸载
------------------------------------------------------------
直接删掉整个 VideoSubTool 文件夹即可，没有注册表、没有系统服务。
唯一要注意的是别在跑的时候删（llama-server 会占用模型文件）。
"""


def build_docs(root):
    log("[6/7] 使用说明")
    write_text(os.path.join(root, "README-使用说明.txt"), README,
               encoding="utf-8", newline="\r\n", bom=True)


# ======================================================================
# 7. 打包
# ======================================================================
ZIP_EXCLUDE_DIRS = ("out", "logs", "models")


def make_zip(root, out_zip):
    """打 zip。排除 out/ logs/ models/（运行期产生 + 模型由朋友自己下载）。"""
    log("[7/7] 打包 zip")
    if os.path.exists(out_zip):
        os.remove(out_zip)
    parent = os.path.dirname(root)
    base = os.path.basename(root)

    def keep(rel):
        # ★ 只排除**顶层**的 out/ logs/ models/。
        #   踩过的坑：早先写成了"路径里含 models 就排除"，
        #   结果把 site-packages 里的 ctranslate2/models/ 和 tokenizers/models/
        #   一起排掉了 → 解压后 import ctranslate2 直接报
        #   "cannot import name 'models' from partially initialized module"。
        top = rel.split(os.sep)[0]
        return top not in ZIP_EXCLUDE_DIRS

    # tar.exe 是 C 实现的，比 python zipfile 快很多
    tar = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                       "System32", "tar.exe")
    if os.path.isfile(tar):
        # tar 不好排除子目录，改用 zipfile（要排除）
        pass
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        n = 0
        # ★ 空目录要显式写进 zip：logs\ / models\ / out\ 里没有文件，
        #   但程序运行时要用（写日志、放大模型）。少了会直接 FileNotFoundError。
        for d in ZIP_EXCLUDE_DIRS:
            z.writestr(os.path.join(base, d) + "/", b"")
        for dp, dns, files in os.walk(root):
            dns[:] = [d for d in dns if d != "__pycache__"]
            for fn in files:
                s = os.path.join(dp, fn)
                rel = os.path.relpath(s, root)
                if not keep(rel):
                    continue
                z.write(s, os.path.join(base, rel))
                n += 1
    log("   %d 个文件，zip 大小: %s" % (n, mb(os.path.getsize(out_zip))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default=os.path.join(WS, "out", "pkg_v1"))
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--keep", action="store_true", help="不清理已有 stage")
    a = ap.parse_args()

    root = os.path.join(a.stage, PKG_NAME)
    if not a.keep:
        rm_tree(a.stage)
    os.makedirs(root, exist_ok=True)

    t0 = time.time()
    build_app(root)
    build_runtime(root)
    build_site_packages(root)
    build_bin(root)
    build_launchers(root)
    build_docs(root)

    total = dir_size(root)
    log("")
    log("   合计 %s   耗时 %.1fs" % (mb(total), time.time() - t0))
    for d in ("src", "net", "bin", "deps", "runtime", "models", "logs", "tools"):
        p = os.path.join(root, d)
        if os.path.isdir(p):
            log("     %-10s %s" % (d, mb(dir_size(p))))

    if not a.no_zip:
        zip_path = os.path.join(a.stage, PKG_NAME + "-v1.zip")
        make_zip(root, zip_path)
        log("   zip: %s" % zip_path)


if __name__ == "__main__":
    main()
