# -*- coding: utf-8 -*-
"""
subpipe_paths —— 路径解析（开发模式 / 绿色包模式）

★ 为什么要有这一层：整条工具链原来把 ffmpeg / llama-server / 模型 / libmpv
  的绝对路径写死成 C:\\AI\\...，只在这台机器上能跑。打成绿色包发给朋友时，
  路径必须全部改成**相对于包根目录**，否则换个机器就全断。
  改法不是"把硬编码换成另一组硬编码"，而是加一层解析：
      包根 = 环境变量 SUBT_ROOT  >  按目录结构自动推断  >  None（开发模式）

★ 开发模式 = 直接在源码树里跑（当前这台机器），行为与打���前**完全一致**，
  走 C:\\AI\\... 那套老路径；绿色包模式 = 解压后双击 bat 就能用。

绿色包布局（刻意与开发时的源码树保持同构，改动最小、风险最低）：
    <root>\\
        src\\       *.py（本模块与各功能脚本）
        net\\       net_sub.py（网络实时版）
        deps\\      libmpv-2.dll / ca-bundle.crt
        bin\\       ffmpeg.exe / ffprobe.exe / llama-server.exe(+8 个 dll)
        models\\    asr\\faster-whisper-large-v3\\   +  *.gguf
        runtime\\   python-3.12.10-embed\\python.exe + Lib\\site-packages\\
        logs\\      运行日志
        tools\\     download_model.py 等辅助工具
        out\\       中间产物
"""
import os

APP_DIR = os.path.dirname(os.path.abspath(__file__))

# ---- 开发模式下的老路径（与打包装甲前的源码保持一致） --------------------
_DEV_FFMPEG_DIR = r"C:\AI\ffmpeg-8.1.1-full_build\bin"
_DEV_WS_ROOT = r"C:\rea-sub"
_DEV_LLAMA_BIN = r"C:\AI\llama.cpp\llama.cpp-master\build\bin\Release"
_DEV_MODEL_DIR = r"C:\AI\llama.cpp\model"


def _detect_root():
    """猜包根目录。返回 None = 开发模式。

    判定规则：APP_DIR 的上一级里同时具备 bin/ 或 models/ 或 runtime/ 之一，
    视为绿色包根目录。开发树的上一级是 rea-sub/（只有 src net deps out logs），
    不会误判。
    """
    env = os.environ.get("SUBT_ROOT", "").strip()
    if env:
        return os.path.abspath(env)
    root = os.path.dirname(APP_DIR)
    for marker in ("bin", "models", "runtime"):
        if os.path.isdir(os.path.join(root, marker)):
            return root
    return None


PKG_ROOT = _detect_root()
PACKAGED = PKG_ROOT is not None

if PACKAGED:
    BIN_DIR = os.path.join(PKG_ROOT, "bin")
    LIBS_DIR = os.path.join(PKG_ROOT, "deps")
    MODELS_DIR = os.path.join(PKG_ROOT, "models")
    LOGS_DIR = os.path.join(PKG_ROOT, "logs")
    TOOLS_DIR = os.path.join(PKG_ROOT, "tools")
    RUNTIME_DIR = os.path.join(PKG_ROOT, "runtime")

    FFMPEG = os.path.join(BIN_DIR, "ffmpeg.exe")
    FFPROBE = os.path.join(BIN_DIR, "ffprobe.exe")
    LLAMA_SERVER = os.path.join(BIN_DIR, "llama-server.exe")
    MPV_DEPS = LIBS_DIR
    CA_BUNDLE = os.path.join(LIBS_DIR, "ca-bundle.crt")
    WHISPER_MODEL = os.path.join(MODELS_DIR, "asr", "faster-whisper-large-v3")
    MODEL_DIR = MODELS_DIR
    DEFAULT_MODEL_9B = os.path.join(
        MODELS_DIR, "qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf")
    DEFAULT_MODEL_26B = os.path.join(
        MODELS_DIR, "Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced-IQ4_XS.gguf")
    # ★ 绿色包默认翻译模型 = 9B Q4_K_M（paul 2026-12-08 拍板：固定 9B）。
    #   26B 需要 16GB 显卡（实测峰值 15384 MiB），9B 只要 12GB 卡就够。
    TRANSLATE_MODEL_DEFAULT = DEFAULT_MODEL_9B
else:
    BIN_DIR = _DEV_FFMPEG_DIR
    LIBS_DIR = _DEV_WS_ROOT
    MODELS_DIR = _DEV_MODEL_DIR
    LOGS_DIR = os.path.join(_DEV_WS_ROOT, "logs")
    TOOLS_DIR = os.path.join(_DEV_WS_ROOT, "src")
    RUNTIME_DIR = ""

    FFMPEG = os.path.join(_DEV_FFMPEG_DIR, "ffmpeg.exe")
    FFPROBE = os.path.join(_DEV_FFMPEG_DIR, "ffprobe.exe")
    LLAMA_SERVER = os.path.join(_DEV_LLAMA_BIN, "llama-server.exe")
    MPV_DEPS = os.path.join(_DEV_WS_ROOT, "deps")
    CA_BUNDLE = os.path.join(_DEV_FFMPEG_DIR, "ca-bundle.crt")
    WHISPER_MODEL = r"C:\AI\whisper_models\faster-whisper-large-v3"
    MODEL_DIR = _DEV_MODEL_DIR
    DEFAULT_MODEL_9B = os.path.join(
        _DEV_MODEL_DIR, "qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf")
    DEFAULT_MODEL_26B = os.path.join(
        _DEV_MODEL_DIR, "Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced-IQ4_XS.gguf")
    # ★ 开发模式保持原样：实时版用 9B Q6_K，预处理版用 26B（2026-12-04 实测落地）
    TRANSLATE_MODEL_DEFAULT = DEFAULT_MODEL_26B


def _pick_model(default_path, model_dir):
    """默认模型文件不在时，退回 models\\ 里现有的某个 .gguf。

    ★ 为什么需要：朋友可能只下载了 26b（没下 9b），这时默认路径指向的
      9b 文件并不存在，工具会直接报错说"模型找不到"。这里自动改用
      models\\ 里实际存在的模型，避免他还得自己敲 --model。
    """
    if os.path.isfile(default_path):
        return default_path
    try:
        ggufs = [f for f in os.listdir(model_dir) if f.lower().endswith(".gguf")]
    except OSError:
        ggufs = []
    if not ggufs:
        return default_path
    for pref in ("qwen3.8-9b", "9b", "gemma4-26b", "26b"):
        for g in sorted(ggufs):
            if pref in g.lower():
                return os.path.join(model_dir, g)
    return os.path.join(model_dir, sorted(ggufs)[0])


# 实时版（net_sub / realtime_sub）默认模型：
#   实时版 ASR 模型常驻 4.0GB，再叠一个大模型 → 16GB 卡会 OOM，
#   所以实时版**任何情况下都用 9B**。
REALTIME_MODEL_DEFAULT = (
    _pick_model(DEFAULT_MODEL_9B, MODELS_DIR) if PACKAGED
    else os.path.join(_DEV_MODEL_DIR, "Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf")
)

# 预处理版默认模型
PRE_DEFAULT_MODEL = _pick_model(TRANSLATE_MODEL_DEFAULT, MODEL_DIR)


def ensure_dirs():
    """建好运行时需要写的目录。"""
    dirs = [LOGS_DIR, MODELS_DIR]
    if PACKAGED:
        dirs += [os.path.join(MODELS_DIR, "asr"), os.path.join(PKG_ROOT, "out")]
    for d in dirs:
        if d:
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                pass


def describe():
    """给 README / 自检脚本用的一行摘要。"""
    return {
        "模式": "绿色包" if PACKAGED else "开发模式",
        "包根": PKG_ROOT or _DEV_WS_ROOT,
        "ffmpeg": FFMPEG,
        "llama-server": LLAMA_SERVER,
        "ASR 模型": WHISPER_MODEL,
        "翻译模型默认": TRANSLATE_MODEL_DEFAULT,
    }
