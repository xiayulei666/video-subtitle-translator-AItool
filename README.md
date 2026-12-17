# video-subtitle-translator-AItool

外文字幕助手（VideoSubTool）：Windows + NVIDIA GPU 上**本地运行**的「外语音视频 → 中文字幕」工具。
一条链路做三件事：**语音识别（ASR）→ 本地大模型翻译 → 生成字幕 / 边播边出实时字幕**，全程不把音视频上传到任何服务器。

> 本仓库是**核心包**：源码 + 使用说明 + 实测报告。**不含**模型权重（约 8GB）与运行库二进制（ffmpeg / llama-server / libmpv / 便携 Python）。
> 给最终用户用的绿色包（约 2.5GB 的 `VideoSubTool-v1.zip`）不随仓库分发，可按 [绿色包怎么来](#绿色包怎么来) 自行构建。

---

## 这是什么

```
视频 / 音频（mkv mp4 mov avi ts …）
        │  ffmpeg 抽音（16k 单声道）
        ▼
faster-whisper large-v3（CUDA fp16，逐词时间戳）
        │  清洗：幻听过滤(nsp≥0.6) · 复读循环 · 相邻重复 · 断句合并 · 时间轴修整 · 整体偏移 +0.55s
        ▼
本地翻译：llama.cpp llama-server + GGUF 模型（默认 Qwen3.8-9B Q4_K_M）
        │  三步翻译链：Translate → Reflect → Adaptation
        │  逐句字数预算（中文字幕不溢出）、专名对照表 glossary.py、分批行数对齐校验
        ▼
SRT（双语/纯中文） + ASS（逐词高亮 \k） + JSON（段级/词级时间戳 + nsp + 译文过程）
        │
        └─（可选）libmpv 实时字幕播放器：后台按 20s 一块持续「铺设」字幕，跑赢播放
```

### 四种用法

| 模式 | 入口 | 说明 |
|---|---|---|
| 预处理·双语 | `src/make_srt.py` | 拖入视频或文件夹 → 视频旁生成 `<名>_bi.srt / .ass / .json`（源语言 + 中文） |
| 预处理·纯中文 | `src/make_srt.py --zh-only` | 只出中文字幕（配音场景） |
| 实时字幕·本地文件 | `src/realtime_sub.py` | libmpv 播放本地视频，后台线程边算边推字幕 |
| 实时字幕·网络/直链 | `net/net_sub.py` | 播放 m3u8 / 直链 / 网盘 302 源，快译先上屏 + 后台润色（0.5~1.5s 上屏） |

另有内核 CLI `src/run_subpipe.py`（参数最全，适合调参与验证）。

### 实测数据

本机：Windows 11 / i5-13600 / RTX 5070 Ti 16GB / Python 3.12 / CUDA fp16，2026-10 实测（详见 `docs/`）。

| 项目 | 实测 | 条件 |
|---|---|---|
| 英文 ASR 质量 | WER ≈ **0.9%**（35 条对白 33 条与字幕完全一致） | 英语片段，faster-whisper large-v3 |
| 中文 ASR 质量 | CER 19.05%（10 处错误中 8 处是同音字） | 中文片段；同音字不能靠 prompt 或逐句 LLM 修 |
| ASR 速度 | 英文 **14.5×** 实时 / 中文 **33.9×** 实时 | beam=5 + 词级时间戳 |
| 全链路（ASR→清洗→翻译→字幕） | 短片段（40s）**2.4×** 实时；压力测试（300s）**>1.5×** 实时 | 85 段译文全部 1:1 对齐 |
| 翻译速度 | 4.3× 实时 | 40s 片段，9B 模型 |
| 实时版后台吞吐 | **2.11×** 实时（块长 20s，每块约 9s） | 300s 素材 / 15 块 / 75 句 |
| 实时版字幕就位余量 | 平均 **+122.7s**，最小 **+4.6s**，12/12 块全部赶上 | `out/rt/latency.json` |
| 实时版字幕覆盖率 | 抽样 14 个时间点 13 个有字幕（唯一空点为真实无人说话），台词覆盖率 **88.6%** | 重载闪烁 0 次（2s 内 40 次采样） |
| 字幕偏移 | **+0.55s**（两次独立测量 0.54 / 0.56） | ASR 时间戳偏早，数量为可调参数 `--offset` |

---

## 目录结构

```
video-subtitle-translator-AItool/
├─ src/
│  ├─ run_subpipe.py      内核入口：ASR → 清洗 → 翻译 → 字幕（CLI，参数最全）
│  ├─ make_srt.py         预处理封装：批量、产物落在视频旁（双语 / 纯中文）
│  ├─ realtime_sub.py     实时字幕播放器（本地文件）
│  ├─ subpipe_core.py     ffmpeg / faster-whisper ASR / 清洗 / SRT·ASS 生成（无 LLM 依赖）
│  ├─ subpipe_llm.py      llama-server 生命周期 + 三步翻译 + 分批 + 对齐校验
│  ├─ subpipe_paths.py    路径解析：开发模式（本机绝对路径）/ 绿色包模式（相对包根目录）
│  ├─ glossary.py         自动生成专名对照表并注入翻译提示词
│  ├─ download_model.py   模型下载器（hf-mirror.com，断点续传 + SHA256 校验）
│  ├─ check_env.py        环境自检（Python / 依赖 / ffmpeg / llama-server / libmpv / 模型 / 显卡）
│  ├─ build_package.py    组装绿色包（便携 Python + 裁剪 site-packages + bat + 说明）
│  ├─ ProcessLoopbackRecorder.cs  进程级音频捕获（Windows Process Loopback API，csc 编译）
│  └─ probe_* diag_* exp_* eval_* verify_*  开发期探针 / 实验 / 验证脚本（记录实测证据用，非运行时必需）
├─ net/
│  ├─ net_sub.py          网络版实时字幕播放器
│  └─ net_launcher.bat    网络版启动器（开发模式路径）
├─ docs/
│  ├─ subpipe使用说明.md      预处理流水线：用法、参数、踩坑、架构、已知限制
│  ├─ realtime_sub使用说明.md 实时字幕播放器：原理、实测、五个坑
│  ├─ ASR验证报告.md          faster-whisper large-v3 质量与参数实测
│  └─ 绿色包使用说明.md       绿色包（VideoSubTool）最终用户说明
├─ requirements.txt       Python 依赖（实测版本）
├─ LICENSE                MIT
```

---

## 环境要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 / 11 x64 |
| 显卡 | NVIDIA（CUDA 12 驱动），显存 **12GB 以上可用，推荐 16GB** |
| Python（源码运行） | 3.12 x64 |
| 外部程序 | `ffmpeg.exe` / `ffprobe.exe`、llama.cpp 的 `llama-server.exe`（+ 其 DLL）、`libmpv-2.dll`（mpv-dev 包） |
| 模型（自行下载） | ASR：`faster-whisper-large-v3`（2.9GB）<br>翻译：`Qwen3.8-9B-Distill Q4_K_M`（5.4GB，默认/推荐）或 `Gemma4-26B IQ4_XS`（12.6GB，质量更好，需 16GB 显存） |
| 磁盘 | 程序约 3.9GB + 模型约 8.3GB，至少留 15GB |

说明：识别与翻译都在本机完成、不上传音视频；但**下载模型**需联网访问 `hf-mirror.com`，**网络版实时字幕**会联网播放你给定的视频源 URL。

---

## 快速开始（源码模式）

```powershell
# 1. 依赖
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 2. 外部程序
#   ffmpeg.exe / ffprobe.exe          放 PATH 或改了 src/subpipe_paths.py 的 _DEV_FFMPEG_DIR
#   llama-server.exe（llama.cpp 构建） 改了 src/subpipe_paths.py 的 _DEV_LLAMA_BIN
#   libmpv-2.dll                      放 deps\ 或 PATH（mpv-dev 包里有）
#   （仅网络版音频截流用）csc /nologo /out:ProcessLoopbackRecorder.exe src\ProcessLoopbackRecorder.cs

# 3. 模型（只需要下载一次，自动断点续传）
python src/download_model.py list
python src/download_model.py asr      # 2.9GB faster-whisper-large-v3
python src/download_model.py 9b       # 5.4GB 翻译模型（推荐）

# 4. 预处理：拖一个视频或文件夹
python src/make_srt.py "D:\video.mkv"              # 双语（源语言 + 中文）
python src/make_srt.py "D:\video.mkv" --zh-only    # 纯中文

# 5. 内核 CLI（片段试跑 + 出完直接播放）
python src/run_subpipe.py "D:\video.mkv" --start 600 --dur 300 --play
python src/run_subpipe.py "D:\video.mkv" --no-llm --start 0 --dur 60   # 只跑 ASR

# 6. 实时字幕播放器
python src/realtime_sub.py "D:\video.mkv" --playhead 600
python net/net_sub.py "https://example.com/video/master.m3u8" --playhead 600
```

**关于路径**：`src/subpipe_paths.py` 顶部的 `_DEV_*` 常量是作者开发机的路径（`C:\AI\...` / `C:\rea-sub\...`），换机器请改成本机实际路径。绿色包模式下这些会改走包根目录相对路径。

---

## 绿色包怎么来

绿色包 `VideoSubTool/`（解压即用，不需要装 Python / CUDA Toolkit）由 `src/build_package.py` 组装：

```
python src/build_package.py            # 组装 + 打包 zip 到 out/pkg_v1/
python src/build_package.py --no-zip   # 只组装
```

包内布局（`out/pkg_v1/VideoSubTool/`）：

```
src/  net/  deps/  bin/(ffmpeg/llama-server)  runtime/(便携 Python 3.12.10 + 裁剪依赖)
models/(自己下载)  logs/  out/  tools/
1-Preprocess-Bilingual.bat  2-Preprocess-Chinese.bat
3-Realtime-Local.bat        4-Realtime-Network.bat
check-env.bat               download-model.bat        README-使用说明.txt
```

构建前需在本机备齐：`src/build_package.py` 顶部常量指向的 venv、ffmpeg、llama-server 与 `deps\`（`libmpv-2.dll`、`ca-bundle.crt`），以及 `out\dl_cache\python-3.12.10-embed-amd64.zip`。打包时用 tar/zip 排除顶层 `out/ logs/ models/` 并补空目录。

最终用户的三步：`check-env.bat` 自检 → `download-model.bat asr` / `9b` 下载模型 → 把视频拖到 4 个 bat 上（详见 `docs/绿色包使用说明.md`）。

---

## 已知限制

1. **中文同音字 ASR 无解**：用 prompt 热词表与逐句 LLM 纠错都试过，均无改善甚至更差（见 `docs/ASR验证报告.md`）。外语片翻中文字幕的主场景不受影响。
2. **9B 模型术语偶有偏差**：如 Kingslayer → 「杀国王」；`glossary.py` 会自动抽专名对照表注入提示词缓解，换 26B 模型更准但更慢、更占显存。
3. **LLM 服务由主进程拉起并负责关掉**：每次启动约 3.5s；若 8081 端口已有正确的 llama-server 实例会自动复用。每次跑完都会收掉进程，不留显存占用。
4. **实时版首块有 4.6~12s 窗口余量**：起播瞬间字幕尚未铺完。拖动进度条后旧字幕轨仍在（回看仍可见）；`[` `]` 可实时微调字幕偏移。
5. **实时版显存**：ASR（约 3~4GB）+ LLM（9B 约 6GB）+ 硬解同时占用，16GB 实测够用；8GB 建议只用预处理版 + 9B 模型。
6. **ASS 在 PotPlayer 的渲染未验证**（libmpv 已验证）；`--offset` 默认 0.55s 含广播字幕固有显示滞后，不同片源需自行微调。
7. **改造要点（踩坑记录都在文档里）**：`condition_on_previous_text=False` 必须关（否则复读幻觉循环）、`vad_filter=False`、实时版每块 `sub-add` 必须用同一字幕轨累积（不能每块新轨切 `sid`）。

---

## 文档

- [docs/subpipe使用说明.md](docs/subpipe使用说明.md) — 预处理流水线用法、参数、可行性测试、架构、已知限制、ASR 参数
- [docs/realtime_sub使用说明.md](docs/realtime_sub使用说明.md) — 实时字幕播放器原理、实测、五个坑、排查顺序
- [docs/ASR验证报告.md](docs/ASR验证报告.md) — faster-whisper large-v3 质量/速度/参数对照
- [docs/绿色包使用说明.md](docs/绿色包使用说明.md) — 绿色包最终用户说明（先决条件、三步开始、FAQ）

> `src/` 里的 `probe_*` / `diag_*` / `exp_*` / `eval_*` / `verify_*` 是开发期一次性探针与验证脚本，仅作实测证据留存，不参与运行时；其中本地路径已脱敏为示例路径。

---

## 第三方组件与许可

本仓库只包含本项目源码，以 **MIT License** 发布（见 [LICENSE](LICENSE)）。运行所需但**不随仓库分发**的第三方组件：

| 组件 | 用途 | 许可提示 |
|---|---|---|
| faster-whisper / CTranslate2 | 语音识别 | 遵循各自原始许可（MIT） |
| FFmpeg | 抽音 / 混流 | LGPL / GPL（取决于构建） |
| libmpv / mpv | 实时字幕播放内核 | GPLv2+ / LGPL（取决于构建） |
| llama.cpp / llama-server | 本地 GGUF 翻译推理 | MIT |
| python-mpv | libmpv 的 Python 绑定 | 遵循其原始许可 |
| 各 GGUF / faster-whisper 模型 | 权重 | 遵循各模型卡许可，请自行确认 |

三步翻译链（Translate → Reflect → Adaptation）的思路参考自开源项目 VideoLingo。
