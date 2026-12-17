#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
net_sub —— 网络版实时字幕播放器

和本地版（src\\realtime_sub.py）的关系：
  **本地版一个字节都没动。** 本文件是独立的新程序，只复用 core/llm 里的基础能力。

网络版和本地版的差异：

  ┌──────────────┬─────────────────────────┬──────────────────────────────┐
  │              │ 本地版                   │ 网络版                        │
  ├──────────────┼─────────────────────────┼──────────────────────────────┤
  │ 源            │ 本地文件路径             │ URL（m3u8/直链/网盘302）或路径  │
  │ 谁来播        │ 我们自己用 mpv 播        │ 我们自己用 mpv 播（时间轴精确）│
  │ 字幕上屏延迟  │ 3~5 秒（三步翻译串行）    │ 0.5~1.5 秒（快译先上屏+后台润色）│
  │ 长句          │ 硬截 30 字（丢 40~55%）   │ 完整保留，显示层切成多条        │
  │ 拖动进度      │ 从旧位置一路跳到新位置    │ **立即重定位**（空白 4.7 分→10秒）│
  │ 字幕轨        │ 累积追加                  │ 分块管理 + 写锁 + 支持行替换   │
  └──────────────┴─────────────────────────┴──────────────────────────────┘

★ 为什么网络版也是「我们自己播」而不是「外挂到平台播放器上」：
  外挂方案（截流平台播放器的音频 + 透明窗口叠字幕）有两个硬伤：
    ① 只有音频 → 不知道画面进度 → 中途打开播放器时字幕与画面差几十分钟
    ② 摘录出来的音频没有时间轴，只能靠指纹对齐去猜当前位置
  我们自己播源，字幕时间戳就是源的绝对时间，拖动时字幕自动跟随，
  同步问题**根本不存在**。

用法：
  python net_sub.py <url或路径> --lang auto --offset 0.55 --chunk 20
  python net_sub.py "https://xxx/master.m3u8" --playhead 600 --stop-at 900
"""
import argparse
import json
import os
import queue
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                      # rea-sub/
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

# ★ python-mpv 靠 %PATH% 找 libmpv-2.dll，必须在 import mpv 之前设置
os.environ["PATH"] = os.path.join(ROOT, "deps") + os.pathsep + os.environ["PATH"]

import subpipe_core as C    # noqa: E402
import subpipe_llm as L     # noqa: E402
import mpv                  # noqa: E402

log = C.log


def ensure_mpv_ca(verbose=True):
    """★ 给 libmpv 配好 TLS 信任链，否则它一个 HTTPS 源都播不了。

    背景（实测）：
      · 这个 libmpv-2.dll 用 **OpenSSL**（报错是 openssl 的，不是 gnutls 的）
      · mpv 用 OpenSSL 时，默认 CA 文件在「**可执行文件目录**/etc/tls/cert.pem」
      · 我们跑的是裸 DLL，没有配套的 etc/tls/ → 找不到 CA → 所有 HTTPS 源全挂，
        症状是「playback_time 恒等于 duration」，看起来像播完了，其实没播
      · 放好 CA 后立刻能播：apple 的 HLS 测试流 pos 正常推进、0 错误

    做法：从 certifi 取一份完整 CA bundle，放到 <python.exe 所在目录>/etc/tls/cert.pem。
    已经有就不动（不覆盖，避免每次启动都写盘）。
    """
    if os.name != "nt":
        return None
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    except Exception:
        exe_dir = None
    if not exe_dir:
        return None
    target_dir = os.path.join(exe_dir, "etc", "tls")
    target = os.path.join(target_dir, "cert.pem")
    if os.path.isfile(target):
        return target
    cands = []
    try:
        import certifi
        cands.append(certifi.where())
    except Exception:
        pass
    try:
        from subpipe_paths import CA_BUNDLE
        cands.append(CA_BUNDLE)
    except Exception:
        pass
    cands += [
        r"C:\AI\ffmpeg-8.1.1-full_build\bin\ca-bundle.crt",
        r"C:\Windows\System32\curl-ca-bundle.crt",
        r"C:\Program Files\Git\mingw64\ssl\certs\ca-bundle.crt",
    ]
    src = next((c for c in cands if c and os.path.isfile(c)), None)
    if not src:
        if verbose:
            log("  [TLS] 找不到 CA bundle，HTTPS 源可能播不了（装 certifi 或给 --tls-ca）")
        return None
    try:
        os.makedirs(target_dir, exist_ok=True)
        import shutil
        shutil.copyfile(src, target)
        if verbose:
            log("  [TLS] 已安装 CA bundle → %s" % target)
        return target
    except Exception as e:
        if verbose:
            log("  [TLS] CA 安装失败: %s" % str(e)[:80])
        return None


# ==========================================================================
# 字幕轨：分块管理 + 写锁 + 支持行替换
# ==========================================================================
class SubTrack:
    """累积字幕轨。

    ★ 为什么不用「一个 list 无限追加」：
      1) 异步润色要**替换**已经上屏的那一行（不是追加）
      2) 拖动后新旧位置的块会共存，需要按块管理
      3) 多个线程会同时写（字幕线程 + 润色线程）→ 必须有锁
    """

    def __init__(self, player, live_ass):
        self.p = player
        self.live_ass = live_ass
        self.sid = None
        self._lock = threading.RLock()
        self._head = None
        self._chunks = {}          # chunk_no -> dict(lines=[...], t0=, t1=)
        self._max_lines = 4000     # 超了就丢最老的块（防无限膨胀）

    # ---- 内部 ----
    def _rebuild(self):
        """把各块的行合并成 live.ass 并原子写回。调用方必须已持锁。"""
        body = []
        for no in sorted(self._chunks):
            body.extend(self._chunks[no]["lines"])
        if self._head is None:
            return
        tmp = self.live_ass + ".writing"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(self._head + body) + "\n")
        os.replace(tmp, self.live_ass)          # 原子替换，mpv 不会读到半截
        if self.sid is not None:
            try:
                self.p.command("sub-reload", str(self.sid))
            except Exception:
                pass

    # ---- 对外 ----
    def add_chunk(self, no, ass_path):
        """并入一块字幕。返回 (sid, 累计行数)。"""
        head, lines = split_ass(ass_path)
        with self._lock:
            if self._head is None:
                self._head = head
            t0 = t1 = 0.0
            for ln in lines:
                a, b = _parse_span(ln)
                if a is not None:
                    t0, t1 = a, b
                    break
            self._chunks[no] = dict(lines=lines, t0=t0, t1=t1)
            # 行数上限保护：丢了最老的块（回看时可能没字幕，但不至于把 mpv 拖死）
            total = sum(len(v["lines"]) for v in self._chunks.values())
            while total > self._max_lines and len(self._chunks) > 1:
                oldest = min(self._chunks)
                total -= len(self._chunks.pop(oldest)["lines"])
            # ★ 顺序要紧：**先把 live.ass 写出来，再建轨**。
            #   反过来 mpv 会因为文件不存在而报 -12（Error running mpv command）。
            self._rebuild()
            self._ensure_track()
            self._rebuild()      # 建轨后再重写一次，让 sub-reload 生效
            return self.sid, sum(len(v["lines"]) for v in self._chunks.values())

    def replace_lines(self, no, new_lines):
        """整块替换（润色完回写用）。"""
        with self._lock:
            if no not in self._chunks:
                return False
            self._chunks[no]["lines"] = new_lines
            self._rebuild()
            return True

    def _ensure_track(self):
        """建立唯一字幕轨（sid 恒定，全程只有一条轨）。"""
        if self.sid is not None:
            return
        # ★ mpv 核心可能已经 shutdown（用户按 Q / 关窗口 / 播完），
        #   这时任何属性读都会抛 ShutdownError。必须吞掉，
        #   否则字幕线程会崩 → finally 把刚起的 llama-server 也关掉 → 整条链断。
        try:
            before = len([t for t in self.p.track_list if t.get("type") == "sub"])
            self.p.command("sub-add", self.live_ass.replace("\\", "/"))
            after = [t for t in self.p.track_list if t.get("type") == "sub"]
        except Exception as e:
            log("  [轨] 播放器已不可用（%s），放弃建轨" % type(e).__name__)
            return
        if len(after) <= before:
            return
        self.sid = after[-1]["id"]
        try:
            self.p.command("set", "sid", str(self.sid))
        except Exception:
            pass


def split_ass(path):
    """把 ASS 拆成 (文件头, Dialogue 行列表)。

    ★ 断点必须用「第一行 Dialogue:」来找，不能找 [Events] 段的 Format 行 ——
      那行内容是 "Format: Layer, Start, ...", 里面没有 "Dialogue"，
      按它判断会永远匹配不上，body 恒为空（实测踩过）。
    """
    with open(path, "r", encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    idx = next((i for i, ln in enumerate(lines) if ln.startswith("Dialogue:")), None)
    if idx is None:
        raise ValueError("no Dialogue line in %s" % path)
    return lines[:idx], lines[idx:]


def _parse_span(dialogue_line):
    """从 Dialogue 行解析 (start_sec, end_sec)。解析不了返回 (None, None)。"""
    try:
        parts = dialogue_line.split(",", 9)
        return _ts(parts[1]), _ts(parts[2])
    except Exception:
        return None, None


def _ts(s):
    h, m, x = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(x)


# ==========================================================================
# 播放器
# ==========================================================================
class Player:
    def __init__(self, src, start_at=0.0, audio=True, ipc=None, window_mode="fit"):
        kw = dict(
            keep_open="yes",
            hwdec="auto-safe",
            loglevel="warn",
            osc="yes",                      # 鼠标控制条
            osd_level=2,
            input_cursor="yes",
            input_default_bindings="yes",   # 键盘快捷键
            input_vo_keyboard="yes",
        )
        # ★ 2026-12-04 窗口模式（实测结论，勿再凭直觉改）：
        #   本机 libmpv + Windows 125% 缩放下实测（视频 1920x1080，逻辑屏 2048x1152）：
        #     无参数            → 1441x841（占屏 70%x73%，即视频原生 94%）
        #     autofit=90%       → 1448x845（71%x73%）**几乎无效**
        #     geometry=90%:90%  → 1441x841（无效）
        #     window_scale=1.2  → 1441x841（无效）
        #     window_maximized  → 1686x949（82%x82%）**唯一能放大的**
        #   原因：autofit 是「上限」语义（只缩小大窗口），而视频原生尺寸本就小于屏幕，
        #   所以它管不到「放大」；geometry / window_scale 在这套 libmpv 上不生效。
        #   → 想要「铺满屏幕」只能用 window_maximized 或 fullscreen。
        if window_mode == "maximized":
            kw["window_maximized"] = "yes"
        elif window_mode == "fullscreen":
            kw["fullscreen"] = "yes"
        elif window_mode == "fit":
            kw["autofit"] = "90%"     # 实测只多 7 像素，但保留作为上限保护（大分辨率片源会缩）
        # window_mode == "default" → 完全不设，保持 mpv 原生行为
        if ipc:
            # 开 IPC 端点：外部可发命令（测试里用它模拟拖动，将来也能当遥控器）
            kw["input_ipc_server"] = ipc
        if not audio:
            kw["vo"] = "null"
            kw["osc"] = "no"
        self.p = mpv.MPV(**kw)
        opts = {"start": "%.3f" % start_at} if start_at > 0 else {}
        self.p.loadfile(src, "replace", **opts)
        try:
            got = {k: self.p[k] for k in ("osc", "input-cursor",
                                          "input-default-bindings", "osd-level")}
            log("  [播放器] 交互选项: %s" % json.dumps(got, ensure_ascii=False))
        except Exception as e:
            log("  [播放器] 选项自检跳过: %s" % e)

    @property
    def pos(self):
        try:
            return self.p.playback_time or 0.0
        except Exception:
            return 0.0

    @property
    def alive(self):
        """★ 只能用 core_shutdown 判活（纯内存读，无 IPC，无跨线程竞态）。"""
        try:
            return not self.p.core_shutdown
        except AttributeError:
            return True

    @property
    def track_list(self):
        """代理到 mpv 的轨道列表（SubTrack 用它数字幕轨）。

        ★ 核心已 shutdown 时 python-mpv 会抛 ShutdownError，
          这里统一吞掉返回空列表，调用方就不用各自 try。
        """
        try:
            return self.p.track_list
        except Exception:
            return []

    def command(self, *a):
        return self.p.command(*a)

    def set_sub_delay(self, delay):
        try:
            # mpv 的 sub-delay 正数=字幕提前显示；我们 ASR 偏早所以字幕要往后 → 负数
            self.p.command("set", "sub-delay", str(-delay))
        except Exception:
            pass

    def close(self):
        try:
            self.p.terminate()
        except Exception:
            pass


# ==========================================================================
# 字幕流线程
# ==========================================================================
class SubtitleStream(threading.Thread):
    """从「同一个源」抽音 → ASR → 翻译 → 上屏。

    ★ 和本地版的三个关键差异：
      1) 拖动重定位：主线程检测到进度跳变就调 retarget()，
         线程立刻放弃当前位置、跳到新位置重来（本地版是从旧位置一路跳）。
      2) 快译先上屏：translate_batch(async_polish=True) 只做 Translate，
         立刻写 live.ass；Reflect/Adaptation 丢进润色队列后台跑。
      3) 长句不硬截：keep_long=True 保留完整译文，
         write_ass(split_long=True) 在显示层切成多条。
    """

    def __init__(self, src, outdir, lang, chunk, offset, batch_secs,
                 zh_only=False, start_at=0.0, stop_at=None,
                 async_polish=True, keep_long=True,
                 overlap=2.0, model=None, asr_keep="always", asr_idle_secs=600,
                 temp=0.3):
        super().__init__(daemon=True)
        self.src = src
        self.outdir = outdir
        self.lang = lang
        self.src_lang = None
        self.zh_only = zh_only
        self.chunk = chunk
        self.offset = offset
        self.batch_secs = batch_secs
        self.start_at = start_at
        self.stop_at = stop_at
        self.async_polish = async_polish
        self.keep_long = keep_long
        # ★ 2026-12-04 新增
        self.overlap = overlap      # ★ 单向：只在**块尾**多取这么多秒（不是两侧）
        self.model = model          # 翻译模型 gguf 绝对路径（None = 用默认 9B）
        # ★ 2026-12-12：翻译采样温度（0 = 贪心解码，更稳；默认 0.3 = 老行为）
        self.temp = temp
        # ★ 2026-12-04 新增：ASR 模型的使用方式
        #   always —— 模型只加载一次，全程复用（默认）
        #   never  —— 每段都丢弃重建（旧的慢行为，也是「要省显存」的选项）
        #
        # ★ 实测（真实播放链路，GoT 300s 起 60 秒，稳定期 25~60s）：
        #     always  恒定 11997 ~ 12222 MiB，**峰谷差 225 MiB**
        #     never   8113 ~ 12257 MiB，  **峰谷差 4144 MiB**（每 ~4-6 秒一次锯齿）
        #   峰值两者相同（~12.2G），16G 显存下都留有余量，不会 OOM。
        #
        # ★★ 曾有过第三档 idle（停播 N 秒后释放），**实测不成立，已从 CLI 撤掉**。
        #   实测过程与结论（2026-12-04，真实播放 + mpv 命名管道 IPC 暂停）：
        #     · 暂停确实生效：播放位置连续 7 块停在 329.4s 不动
        #     · 但字幕流照旧往前铺块（余量从 +70.6s 一路涨到 +285.3s）
        #     · 「已丢弃模型对象」触发 **0 次**，「模型载入」1 次
        #     · 暂停 30 秒显存 12303 → 12333 MiB，纹丝不动
        #   根因：字幕流是**按块序自己往前冲**的（提前把字幕铺进 ASS 轨道，
        #         保证播放到时字幕已就绪、不缺失），不跟随播放器位置。
        #         播放器暂停它仍在转写 → 不存在空闲期 → idle 永不触发。
        #   ★ 将来要做「暂停即释放那 4.1GB」，第一步是让字幕流跟随播放器位置；
        #     但这与「提前铺字幕保证不缺失」互斥（恢复播放后会出现字幕断档），
        #     属于要你拍板的取舍，别默默改。
        self.asr_keep = asr_keep
        self.asr_idle_secs = asr_idle_secs
        # ★ 跨块文本去重用：上一块末尾几句的规范化文本
        self._last_texts = set()

        self.stop_flag = threading.Event()
        self._target = start_at
        self._gen = 0                    # ★ 世代号：只有 retarget() 被调用才 +1
        self._done = set()               # ★ 已铺过的**绝对块索引**（去重用）
        self._target_lock = threading.Lock()
        self.player = None
        self.track = None
        self.n_chunks = 0
        self.n_segs = 0
        self.latency_log = []
        self._polish_q = queue.Queue()
        self._polish_thread = None

    # ---- 拖动重定位 ----
    def retarget(self, t):
        """主线程检测到用户拖动 → 字幕流立刻跳到新位置。

        ★ 用**世代号**而不是比较 t0：
          早期版本在循环开头写「if target != t0: t0 = target」，
          而 target 恒等于初始播放头 → 每轮都判定「被重定位」，
          永远从初始位置重来（块01 的时间戳还是 600-620）。
          世代号只有 retarget() 被显式调用才变化，不会误判。
        ★ 目标要对齐到块边界：块的绝对索引是 int(起点/chunk)，
          不对齐会让索引算错、_done 去重失效。
        """
        aligned = float(int(t // self.chunk) * self.chunk)
        with self._target_lock:
            self._target = aligned
            self._gen += 1
        log("  [流] 重定位到 %.1fs（放弃当前块）" % aligned)

    def _get_target(self):
        with self._target_lock:
            return self._target

    def _get_gen(self):
        with self._target_lock:
            return self._gen

    def stop(self):
        self.stop_flag.set()

    # ---- 润色线程 ----
    def _polish_loop(self, llm):
        while not self.stop_flag.is_set():
            try:
                item = self._polish_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            no, segs = item
            try:
                n = L.polish_batch(llm, segs)
                if n and self.track is not None:
                    # 重新写这一块的 ASS（用润色后的译文），再并回 live.ass
                    ass = os.path.join(self.outdir, "rt_chunk_%03d.ass" % no)
                    C.write_ass(segs, ass, bilingual=not self.zh_only,
                                karaoke=True, zh_only=self.zh_only,
                                split_long=self.keep_long)
                    head, lines = split_ass(ass)
                    if self.track.replace_lines(no, lines):
                        log("  [润色] 块%03d %d 段已更新" % (no, n))
            except Exception as e:
                log("  [润色] 块%02d 失败: %s" % (no, str(e)[:80]))
            finally:
                self._polish_q.task_done()

    # ---- 主处理 ----
    def run(self):
        wav_dir = os.path.join(self.outdir, "rt_wav")
        os.makedirs(wav_dir, exist_ok=True)

        # ★ 语种：auto 模式下**不单独检测**，而是让第 0 块的 ASR 顺带检测
        #   （faster-whisper 的 language=None 会在转写时顺便判定语种）。
        #   为什么要这样：单独检测要从源里多抽 2 段音频，
        #   在 HLS 上实测要 **33.5 秒**（建连接 + 找分片很慢），
        #   而第 0 块本来就要抽音，转写完顺手就有结果了，**零额外等待**。
        #   而且在真实语音上检测比在无对白的测试图上准得多。
        auto_lang = (self.lang or "auto").lower() in ("auto", "")
        if not auto_lang:
            self.src_lang = self.lang.lower()
            self.zh_only = bool(self.zh_only) or C.is_zh(self.src_lang)
            log("  [语种] 手动指定 %s → %s"
                % (self.src_lang, "只出中文" if self.zh_only
                   else "%s + 中文" % C.lang_name(self.src_lang)))

        own, proc = (None, None)
        llm = None
        first_chunk = True

        try:
            # 起点对齐到块边界（绝对索引 = int(起点/chunk)，不对齐会算错）
            t0 = float(int(self._get_target() // self.chunk) * self.chunk)
            gen = self._get_gen()
            while not self.stop_flag.is_set():
                # ★ 2026-12-04：原 idle 档的检查点。
                #   实测该档在现架构下不会触发（字幕流不跟随播放器位置 → 无空闲期），
                #   CLI 已撤掉这个选项；这里保留调用点，将来若改成「流跟随播放器」
                #   可以直接复用。asr_keep 只有 always / never 两个值。
                if self.asr_keep == "idle":
                    C.release_model_if_idle(self.asr_idle_secs)
                # ★ 只有世代号变了（= 用户真的拖动了）才重定位
                g = self._get_gen()
                if g != gen:
                    gen = g
                    t0 = self._get_target()
                    log("  [流] 目标已变，从 %.1fs 重新开始" % t0)
                    continue
                block_end = t0 + self.chunk
                # ★ 用**绝对块索引**（int(块起点/chunk)）当唯一标识，而不是计数器。
                #   原因：拖动后字幕流会跳到任意位置，计数器无法判断「这块是不是
                #   已经铺过」→ 同一时间段会出现两份字幕（重叠显示）。
                #   用绝对索引 + _done 集合就能精确去重。
                abs_idx = int(round((block_end - self.chunk) / self.chunk))
                if abs_idx in self._done:
                    # 这块铺过了（用户拖回前面）→ 跳过，直接往下一块走
                    self.n_chunks += 1
                    t0 = block_end
                    continue
                info = C.media_info(self.src)
                total = info.get("duration") or 0
                if total and block_end > total:
                    log("  [流] 到达片尾")
                    break
                if self.stop_at is not None and t0 >= self.stop_at:
                    log("  [流] 到达 --stop-at=%.0fs" % self.stop_at)
                    break

                wav = os.path.join(wav_dir, "chunk_%d.wav" % abs_idx)
                # ★ 2026-12-04：块重叠取样（overlap）。
                #   原来硬切：start=块起点, duration=chunk，零重叠。
                #   跨在 20s 边界上的句子（快速说话最容易跨）会被切成两半 → 实测
                #   目标句 318.41s 开始，字幕却从 320.55s 才出现，前 2.2 秒是空白。
                #
                # ★★ 实现踩过的坑（第一版作废）：
                #   第一版是「双向 overlap + 中点归属」，实测**更糟**：
                #     · 出现重复：两个块各自把同一句切成不同形状（'And one night' /
                #       "and one night you just wouldn't shut up screaming li"），中点都落在
                #       各自核心区间 → 两份都保留
                #     · 段数塌陷：块长变 24s 后 Whisper 把多句并成一大段（12 段 → 6 段）
                #   现在改成**单向重叠 + 起点归属**：
                #     · 只在**块尾**多取 overlap 秒（下一块不从上一块尾部往前取）
                #     · 句子按**起点**归块 → 跨边界句子在块1 里被完整识别；
                #       块2 的音频里根本不包含它 → 天然不会重复
                blk_start = block_end - self.chunk
                blk_end = block_end
                a_start = blk_start
                a_dur = self.chunk + self.overlap
                try:
                    C.extract_audio(self.src, wav, start=a_start, duration=a_dur)
                except Exception as e:
                    log("  [流] 抽音失败: %s" % str(e)[:100])
                    break

                # ★ 第 0 块用 language=None 顺带检测语种（省掉单独检测的 33.5 秒）
                if first_chunk and auto_lang:
                    segs, meta = C.transcribe(wav, None)
                    self.src_lang = (meta.get("lang") or "en").lower()
                    self.lang_prob = meta.get("lang_prob", 0.0)
                    self.zh_only = bool(self.zh_only) or C.is_zh(self.src_lang)
                    log("  [语种] 第 0 块顺带检测 = %s %s (%.0f%%) → %s"
                        % (self.src_lang, C.lang_name(self.src_lang),
                           self.lang_prob * 100,
                           "只出中文" if self.zh_only
                           else "%s + 中文" % C.lang_name(self.src_lang)))
                    first_chunk = False
                else:
                    segs, _ = C.transcribe(wav, self.src_lang)

                # ★ 2026-12-08 修复（实测踩到）：手动 --lang en 时
                #   上面那个 auto_lang 分支根本不走 → llm 从头到尾是 None
                #   → 翻译线程抛 "AttributeError: 'NoneType' object has no
                #   attribute 'chat'" → 结果是「0 块 / 0 段」，屏幕上什么字幕都没有，
                #   而且异常只出现在 stderr 的线程里，主流程照常退出，看不出原因。
                #   现在改成：需要翻译而 llm 还没建，就在这里建一个。
                if llm is None and not self.zh_only:
                    own, proc = L.start_server(
                        model=self.model or L.DEFAULT_MODEL,
                        logfile=os.path.join(ROOT, "logs", "net_llm.log"))
                    llm = L.LLM(model_name="net", temperature=self.temp)
                    if self.async_polish:
                        self._polish_thread = threading.Thread(
                            target=self._polish_loop, args=(llm,), daemon=True)
                        self._polish_thread.start()
                segs, _stat = C.clean(segs, offset=self.offset, verbose=False)
                # ★ 2026-12-04：ASR 模型使用策略（--asr-keep）
                #   never 档 = 每段都重建模型对象（旧的慢行为，留作对照）
                #   注意：这只是丢弃 Python 侧的对象，显存仍由 CUDA 上下文持有
                if self.asr_keep == "never":
                    C.release_model()
                # ★ 平移用 a_start（含 overlap 的实际抽音起点），不是 blk_start
                for s in segs:
                    s.start += a_start
                    s.end += a_start
                    for w in s.words:
                        w["s"] += a_start
                        w["e"] += a_start
                # ★ 起点归属：只保留**起点**落在本块核心区间 [blk_start, blk_end) 的段。
                #   配合「单向重叠」，跨边界句子（起点在本块、尾部伸到下一块）在块1 里
                #   被完整识别；块2 的音频不含它 → 不重复。
                _before = len(segs)
                segs = [s for s in segs if blk_start <= s.start < blk_end]
                if _before != len(segs):
                    log("  [块%03d] overlap 起点归属: %d → %d 段"
                        % (abs_idx, _before, len(segs)))
                # ★ 跨块文本去重：Whisper 的起点标注会漂移，块2 可能把块1 尾部那句话
                #   标成「起点 ≥ 边界」→ 起点归属拦不住 → 同一句上屏两次。
                #   （实测 S=310 那组就撞到 1 处）用上一块末尾文本做精确去重。
                if self._last_texts and segs:
                    _dedup = []
                    for s in segs:
                        key = " ".join(C._norm_tokens(s.text))
                        if key and key in self._last_texts:
                            log("  [块%03d] 跨块重复丢弃: %r" % (abs_idx, s.text[:40]))
                            continue
                        _dedup.append(s)
                    segs = _dedup
                if segs:
                    self._last_texts = {" ".join(C._norm_tokens(s.text)) for s in segs[-3:]}

                if segs:
                    if self.zh_only:
                        for s in segs:
                            s.zh = s.text
                            s.zh_tr = "source_zh"
                    else:
                        for b in L.pack_batches(segs, max_secs=self.batch_secs):
                            L.translate_batch(llm, b, async_polish=self.async_polish,
                                              keep_long=self.keep_long)

                    # ★ 拖动检测：这一块算完发现世代号变了 → 丢弃，不上屏
                    if self._get_gen() != gen:
                        log("  [流] 期间被重定位，丢弃第 %d 块" % abs_idx)
                        self.n_chunks += 1
                        gen = self._get_gen()
                        t0 = self._get_target()
                        continue

                    ass = os.path.join(self.outdir, "rt_chunk_%03d.ass" % abs_idx)
                    C.write_ass(segs, ass, bilingual=not self.zh_only, karaoke=True,
                                zh_only=self.zh_only, split_long=self.keep_long)
                    if self.player is not None:
                        pp = self.player.pos
                        margin = block_end - pp
                        self.latency_log.append(
                            dict(chunk=abs_idx,
                                 span=[round(block_end - self.chunk, 1), round(block_end, 1)],
                                 player_at_done=round(pp, 1),
                                 margin_sec=round(margin, 1), segs=len(segs)))
                        # ★ 2026-12-04 paul 决定：**迟到也上屏，完整优先**。
                        #   原来 margin<=0 就整块跳过 → 字幕永久缺失（处理跟不上时尤其明显）。
                        #   现在无条件上屏：迟到的块当前画面看不到，但回拖/暂停时能看到完整字幕。
                        # ★ 上屏失败不能让字幕线程崩掉：
                        #   崩了 → finally 会把刚启动的 llama-server 也关掉 → 整条链断。
                        try:
                            sid, n = self.track.add_chunk(abs_idx, ass)
                        except Exception as e:
                            log("  [块%03d] 上屏失败（%s），跳过该块" % (abs_idx, type(e).__name__))
                            sid, n = self.sid, 0
                        tag = "就位" if margin > 0 else "迟到%.1fs" % (-margin)
                        log("  [块%03d] %6.1f-%6.1fs %d段 上屏(sid=%s, 累计%d条) "
                            "播放=%.1fs %s(余量%+.1fs)"
                            % (abs_idx, block_end - self.chunk, block_end,
                               len(segs), sid, n, pp, tag, margin))
                        if self.async_polish and llm is not None:
                            self._polish_q.put((abs_idx, segs))
                    self.n_segs += len(segs)
                self._done.add(abs_idx)
                self.n_chunks += 1
                t0 = block_end
        finally:
            L.stop_server(proc)
            log("  [流] 处理线程结束：%d 块 / %d 段" % (self.n_chunks, self.n_segs))


# ==========================================================================
# main
# ==========================================================================
def pick_source():
    """没给源时的取源逻辑（放在 Python 里，别在 bat 里用 for /f 折腾）。

    顺序：剪贴板 → 弹输入框让用户粘贴 → 放弃。
    ★ 为什么不用拖拽作为主路径：
      CloudDrive / RaiDrive 这类**用户态虚拟盘**，在资源管理器里把文件拖到
      .bat 上时 Shell 经常**不传参**（拖放数据是虚拟的），表现为「拖了没反应」；
      浏览器里的 m3u8 链接更是拖不动（Windows 只把「文件」当参数传，文本不会）。
      所以主路径是「复制链接 → 双击」，拖拽只作为本地文件的备用方式。
    """
    sys.path.insert(0, HERE)
    try:
        import get_clip
        v = get_clip._pick_line(get_clip.read_clip() or get_clip.read_clip_tk())
        if v:
            log("  [源] 从剪贴板读取: %s" % v)
            return v
        log("  [源] 剪贴板里没有可用的路径/链接")
    except Exception as e:
        log("  [源] 读剪贴板失败: %s" % str(e)[:80])
    try:
        import get_clip
        v = get_clip.pick()
        if v:
            log("  [源] 手动输入: %s" % v)
            return v
    except Exception:
        pass
    return None


def list_models():
    """列出本地可用的 GGUF 模型（--list-models）。"""
    import glob
    d = os.path.dirname(L.DEFAULT_MODEL)
    rows = []
    for p in glob.glob(os.path.join(d, "*.gguf")):
        sz = os.path.getsize(p) / (1024 ** 3)
        if sz < 0.5:            # 跳过 mmproj / vocab 这类小文件
            continue
        rows.append((sz, os.path.basename(p)))
    rows.sort(reverse=True)
    log("本地可用模型（目录 %s）:" % d)
    log("  %-58s %7s" % ("模型", "大小"))
    for sz, name in rows:
        mark = "  ← 当前默认" if name == os.path.basename(L.DEFAULT_MODEL) else ""
        log("  %-58s %6.2fG%s" % (name, sz, mark))
    log("")
    log("用法: --model <gguf 绝对路径>")
    log("  · 实时播放建议保持 9B（27B 会和硬解抢显存）")
    log("  · 预处理（不播放）可用 27B 独占显存，质量上限更高")
    return 0


def main():
    ap = argparse.ArgumentParser(description="网络版实时字幕播放器")
    ap.add_argument("src", nargs="?", default=None,
                    help="视频 URL（m3u8/直链/网盘302）或本地路径；"
                         "省略则读剪贴板")
    ap.add_argument("--lang", default="auto", help="源语言：auto / en / it / ja / zh …")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "net"))
    ap.add_argument("--chunk", type=float, default=20.0)
    ap.add_argument("--offset", type=float, default=C.DEFAULT_OFFSET)
    ap.add_argument("--batch-secs", type=float, default=20.0)
    ap.add_argument("--playhead", type=float, default=0.0)
    ap.add_argument("--stop-at", type=float, default=None)
    ap.add_argument("--seconds", type=float, default=None, help="只播 N 秒（调试）")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--sync-translate", action="store_true",
                    help="用旧的三步串行翻译（对比用；默认是快译+后台润色）")
    ap.add_argument("--no-long-split", action="store_true",
                    help="长句不切多条（对比用；默认切）")
    ap.add_argument("--zh-only", action="store_true")
    ap.add_argument("--ipc", default=None,
                    help="开 mpv IPC 端点，如 tcp://127.0.0.1:6789（测试用，也能当遥控器）")
    ap.add_argument("--no-retarget", action="store_true",
                    help="关掉拖动重定位（对照用：关掉后会从旧位置一路跳到新位置）")
    ap.add_argument("--tls-ca", default=None, help="手动指定 CA bundle（默认自动找）")
    ap.add_argument("--overlap", type=float, default=2.0,
                    help="每块**尾部**额外多取的秒数（默认 2.0；修跨 20s 边界的句子"
                         "被切断；设 0 关闭）。注意是单向——只在块尾多取，"
                         "下一块不从上一块尾部往前取")
    ap.add_argument("--model", default=None,
                    help="翻译模型 gguf 绝对路径（默认 9B；实时版建议保持 9B，"
                         "27B 会和硬解抢显存）")
    ap.add_argument("--list-models", action="store_true",
                    help="列出本地可用的 GGUF 模型后退出")
    ap.add_argument("--window-mode", default="fit",
                    choices=["fit", "maximized", "fullscreen", "default"],
                    help="窗口模式（实测：autofit/geometry/window_scale 在本机都不生效，"
                         "只有 maximized/fullscreen 能放大窗口）")
    ap.add_argument("--asr-keep", default="always",
                    choices=["always", "never"],
                    help="语音识别模型的用法："
                         "always=模型只加载一次，全程复用（默认，显存曲线最平，"
                         "也不会每块白等 4.4 秒重建）；"
                         "never=每段都丢弃重建（慢，每块多等 ~4.4 秒；显存谷值低约 4GB，"
                         "但曲线会重新出现锯齿）")
    ap.add_argument("--asr-idle-secs", type=float, default=600.0,
                    help="（当前未启用）原 idle 档的空闲秒数；实测该档在现架构下"
                         "不会触发——字幕流不跟随播放器位置，不存在空闲期。"
                         "详见 SubtitleStream.__init__ 里的实测记录")
    # ★ 2026-12-12 新增：翻译采样温度。
    #   实测（离线管线，同素材重复 3 次）：温度 0（贪心解码）逐条一致率
    #   11/28（39%），温度 0.3 只有 3/28（11%）→ 贪心更稳。
    #   实时版同样适用（只是流式输出，稳定性一样受益）。
    #   默认 0.3 = 老行为；改成 0 需要显式传参。
    ap.add_argument("--temp", type=float, default=0.3,
                    help="LLM 采样温度（0 = 贪心解码，更稳；默认 0.3）")
    a = ap.parse_args()

    if a.list_models:
        return list_models()

    src = a.src
    if not src:
        src = pick_source()
        if not src:
            log("没有可用的片源，退出。")
            log("  用法：把视频文件或 m3u8 链接复制到剪贴板再运行；")
            log("        或直接把文件拖到本程序上。")
            return 2
    a.src = src

    # ★ 播 HTTPS 源前先把 libmpv 的 TLS 信任链配好
    if a.tls_ca:
        log("  [TLS] 使用指定 CA: %s" % a.tls_ca)
    else:
        ensure_mpv_ca()

    os.makedirs(a.out, exist_ok=True)
    log("源: %s" % a.src)
    try:
        info = C.media_info(a.src)
    except Exception as e:
        log("读源失败: %s" % str(e)[:200])
        return 2
    log("源信息: %s" % json.dumps(info, ensure_ascii=False))
    if not info.get("audio_tracks"):
        log("该源没有音轨")
        return 3
    total_dur = info.get("duration") or 0

    player = Player(a.src, start_at=a.playhead, audio=not a.no_audio, ipc=a.ipc,
                    window_mode=a.window_mode)
    player.set_sub_delay(a.offset)
    live = os.path.join(a.out, "live.ass")

    t_wait = time.time()
    while time.time() - t_wait < 15:
        if player.pos > 0.5:
            break
        time.sleep(0.3)
    log("播放器就绪，位置 %.1fs" % player.pos)

    stream = SubtitleStream(
        a.src, a.out, a.lang, a.chunk, a.offset, a.batch_secs,
        zh_only=a.zh_only, start_at=a.playhead, stop_at=a.stop_at,
        async_polish=not a.sync_translate,
        keep_long=not a.no_long_split,
        overlap=a.overlap, model=a.model,
        asr_keep=a.asr_keep, asr_idle_secs=a.asr_idle_secs,
        temp=a.temp)
    stream.player = player
    stream.track = SubTrack(player, live)
    stream.start()

    log("")
    log("▶ 播放中。鼠标移动到画面底部出现控制条；空格=暂停 ←→=跳转 F=全屏 Q=退出")
    log("─" * 60)
    t_start = time.time()
    last_pos = player.pos
    jump = None             # dict(to=位置) 拖动进行中
    total_dur = None
    try:
        while True:
            time.sleep(0.5)
            if a.seconds and (time.time() - t_start) > a.seconds:
                log("到达 --seconds 上限，退出")
                break
            if not player.alive:
                log("检测到播放器已关闭，退出")
                break
            now = player.pos
            # ★ 拖动检测（2026-10-20 修：之前写错了）
            #   错在哪：要求「连续两次采样停在同一位置」才算拖动。
            #   但用户拖动过程中位置**一直在变**，pending 永远归零 → 一次都不触发。
            #   对的判据：**位置稳定下来** = 拖动结束，此时用最终位置重定位。
            if isinstance(now, (int, float)) and isinstance(last_pos, (int, float)):
                if abs(now - last_pos) > 5.0:
                    # 位置在大幅变化 → 拖动进行中，持续更新目标
                    jump = dict(to=now)
                elif jump is not None:
                    # 位置稳住了 → 拖动结束
                    target_pos = jump["to"]
                    jump = None
                    near_end = (total_dur and abs(target_pos - total_dur) < 3.0)
                    if not near_end:
                        log("检测到拖动 → 目标 %.1fs" % target_pos)
                        if a.no_retarget:
                            log("  （--no-retarget：不重定位）")
                        else:
                            stream.retarget(max(0.0, target_pos))
            last_pos = now
    except KeyboardInterrupt:
        log("\n中断")
    finally:
        stream.stop()
        player.close()
        t_join = time.time()
        stream.join(timeout=40)
        if stream.is_alive():
            log("  [收尾] 字幕线程 40s 内没结束，交由 atexit / Job Object 兜底")
        else:
            log("  [收尾] 字幕线程已收尾（%.1fs）" % (time.time() - t_join))

    log("─" * 60)
    log("统计: %d 块 / %d 段" % (stream.n_chunks, stream.n_segs))
    if stream.latency_log:
        ms = [x["margin_sec"] for x in stream.latency_log]
        ok = [m for m in ms if m > 0]
        log("就位余量: 平均 %+.1fs  最小 %+.1fs  赶上 %d/%d"
            % (sum(ms) / len(ms), min(ms), len(ok), len(ms)))
        with open(os.path.join(a.out, "latency.json"), "w", encoding="utf-8") as f:
            json.dump(stream.latency_log, f, ensure_ascii=False, indent=1)
    log("字幕文件: %s" % live)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
