#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
realtime_sub —— 实时字幕流播放器

原理：实时不等于「边播边算」，而是「**跑赢播放**」。
  · 播放器播放视频
  · 一个后台线程按块处理音频：抽音 → ASR → 清洗 → 三步翻译 → 写 ASS
  · 每块处理完立刻 sub-add 推给播放器
  · 只要处理速度 > 播放速度，字幕永远提前就位，看起来就是「实时的」

实测处理速度 2.7x 实时（300s 素材），所以块长 20s 时，
处理第 N 块的时间远早于播放到第 N 块的时刻，字幕始终提前 ~40s 以上。

用法：
  python realtime_sub.py <视频> --lang en --chunk 20 --playhead 0
  # --playhead: 从视频的第几秒开始播（配合 --start 抽音范围外的场景）

生产模式（默认）：
  播放 → 后台逐块生成字幕 → 动态加载 → 用户实时看到中文字幕
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# ★ python-mpv 靠 %PATH% 找 libmpv-2.dll，必须在 import mpv 之前设置
# ★ 2026-12-08：deps 目录改由 subpipe_paths 决定（绿色包里是 <root>\deps）
try:
    from subpipe_paths import MPV_DEPS, LOGS_DIR
except ImportError:                                    # pragma: no cover
    MPV_DEPS = r"C:\rea-sub\deps"
    LOGS_DIR = os.path.join(HERE, "..", "logs")
os.environ["PATH"] = MPV_DEPS + os.pathsep + os.environ["PATH"]

import subpipe_core as C   # noqa: E402
import subpipe_llm as L    # noqa: E402
import mpv                  # noqa: E402

log = C.log


def _pid_alive(pid):
    """进程还活着吗（Windows 用 OpenProcess 查，其他平台用 signal 0）。"""
    if pid is None or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = ctypes.c_void_p
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            k32.CloseHandle(ctypes.c_void_p(h))
            return True
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def acquire_run_dir(base_dir, tag="run"):
    """独占一个输出目录，避免两个实例互相覆盖 live.ass / rt_chunk_NN.ass。

    ★ 为什么要这个：输出目录里是**固定文件名**（live.ass、rt_chunk_NN.ass），
      两个进程同时跑（用户在播，agent 在测）会互相覆盖：
      正在播的那边的字幕轨会被换成对方的块。
      实测差点撞上（agent 的回归测试和用户的实跑只差 44 秒）。
      （好消息：覆盖不致命 —— 播放方的内容在内存里，下一块会整份重写回来。）

    做法：在目录里放一个 run.lock（写 PID）。
      · 锁不存在 → 原子创建，抢到
      · 锁存在但 PID 已死 → 是上次崩溃留下的陈旧锁，删掉重抢
      · 锁存在且 PID 还活着 → 说明有别的实例在跑，本次自动退到 base_dir_2 / _3 …
    返回 (实际使用的目录, 锁文件路径)。退出时调 release_run_dir。
    """
    attempt = 0
    while attempt < 64:
        d = base_dir if attempt == 0 else "%s_%d" % (base_dir, attempt + 1)
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            attempt += 1
            continue
        lock = os.path.join(d, "run.lock")
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            # 已有锁：看是活实例还是陈旧锁
            pid = -1
            try:
                with open(lock, "r", encoding="utf-8") as f:
                    pid = int(f.read().split()[0])
            except Exception:
                pass
            if _pid_alive(pid):
                log("  [输出] %s 正被 pid=%d 占用，本次改用 %s"
                    % (d, pid, "%s_%d" % (base_dir, attempt + 2)))
                attempt += 1
                continue
            # 陈旧锁（上次崩溃留下的）→ 清掉后**重试同一个目录**，不要往后跳
            try:
                os.remove(lock)
            except Exception:
                time.sleep(0.2)
            continue
        try:
            os.write(fd, ("%d %s %s\n" % (os.getpid(), tag,
                                          datetime.datetime.now().isoformat())).encode("utf-8"))
        finally:
            os.close(fd)
        return d, lock
    return base_dir, os.path.join(base_dir, "run.lock")


def release_run_dir(lock_path):
    """释放运行锁（只删自己那份，别人的锁别碰）。"""
    try:
        with open(lock_path, "r", encoding="utf-8") as f:
            pid = int(f.read().split()[0])
        if pid == os.getpid():
            os.remove(lock_path)
    except Exception:
        pass



def split_ass(path):
    """把 ASS 拆成 (文件头, Dialogue 行列表)。

    ★ 断点必须用「第一行 Dialogue:」来找，不能去找 [Events] 段的 Format 行 ——
      那行的内容是 "Format: Layer, Start, End, ... Text"，里面根本没有 "Dialogue" 字样，
      按它判断会永远匹配不上，body 恒为空。（实测踩过，症状是「累计 0 条」，
      看起来像累积方案没生效，其实是解析器写错了。）
    """
    with open(path, "r", encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    idx = next((i for i, ln in enumerate(lines) if ln.startswith("Dialogue:")), None)
    if idx is None:
        raise ValueError("no Dialogue line in %s" % path)
    return lines[:idx], lines[idx:]


# ==========================================================================
# 播放器线程封装
# ==========================================================================
class Player:
    """libmpv 封装。只负责播放和接收字幕，不做处理。"""

    def __init__(self, video, start_at=0.0, audio=True):
        # ★ 这个 python-mpv 版本：kwargs 全被当 mpv 选项，vid/audio 是轨道ID不是开关
        # ★ 交互全部交给 mpv 内置能力，不自研 UI：
        #   osc                    → 鼠标控制条（拖进度/音量/暂停/全屏）
        #   input_default_bindings → 键盘快捷键（空格/←→/↑↓/F）
        #   input_cursor           → 让 libmpv 窗口显示鼠标指针
        #   osd_level              → 音量/暂停等操作的状态反馈文字
        #   input_vo_keyboard      → 非活动时也保留按键响应
        kw = dict(
            keep_open="yes",
            hwdec="auto-safe",
            loglevel="warn",
            osc="yes",
            osd_level=2,
            input_cursor="yes",
            input_default_bindings="yes",
            input_vo_keyboard="yes",
        )
        if not audio:
            # 无声调试模式：vo=null 没有窗口，OSC 无处显示
            kw["vo"] = "null"
            kw["osc"] = "no"
        self.p = mpv.MPV(**kw)
        # ★ 必须用 loadfile 的 start 选项带起点，不能 loadfile 后再 seek()：
        #   那一刻文件还没解码就绪，mpv 会报 Error running mpv command (-12)。
        opts = {"start": "%.3f" % start_at} if start_at > 0 else {}
        self.p.loadfile(video, "replace", **opts)
        self.sub_count = 0
        # 累积字幕轨的状态：整个播放过程只有一条字幕轨，靠 sub-reload 更新内容
        self.live_ass = None      # 由 main() 在开流前指定
        self._head = None         # ASS 文件头（含 [Events] 的 Format 行）
        self._body = []           # 累积的所有 Dialogue 行
        self._sid = None          # 唯一的字幕轨 id，建轨后固定不变
        # 自检：确认这些交互选项真的被 mpv 接收了（名字写错会被 mpv 静默忽略）
        #   self.p[k] 读的是 options/ 下的选项值，所以用连字符名
        try:
            got = {k: self.p[k] for k in
                   ("osc", "input-cursor", "input-default-bindings",
                    "input-vo-keyboard", "osd-level")}
            log("  [播放器] 交互选项已生效: %s" % json.dumps(got, ensure_ascii=False))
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
        """播放器是否还在（用户关窗口 / 按 Q / quit 之后会变 False）。
        ★ 有 OSC 后用户能直接关窗口，主循环必须跟着退出，
          否则窗口没了、黑窗还在、后台线程还在白算字幕。
        ★ 用 python-mpv 的 core_shutdown 标志位，不要去读属性：
          它由事件线程在 MPV_EVENT_SHUTDOWN 时置位，纯内存读、无 IPC、无跨线程竞态；
          实测读 osd_level 属性会被后台线程的并发属性读误判成「已关闭」，
          导致播放到一半自己退出（--seconds 都没来得及触发）。"""
        try:
            return not self.p.core_shutdown
        except AttributeError:
            return True          # 老版本 python-mpv 没这个属性，退回只看窗口

    @property
    def n_sub_lines(self):
        """累积字幕轨里现有的 Dialogue 行数（中文单语时约等于段数）。"""
        return len(self._body)

    def _write_live(self):
        """把累积内容原子写回 live.ass。

        ★ 先写 .writing 再 os.replace：mpv 可能在任何时刻读这个文件，
          直接覆盖会让它读到半截文件导致整轨解析失败（字幕整块消失）。
          os.replace 在 Windows 上是原子替换，mpv 始终只能看到完整版本。
        """
        tmp = self.live_ass + ".writing"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(self._head + self._body) + "\n")
        os.replace(tmp, self.live_ass)

    def add_sub(self, ass_path, sub_delay=0.0):
        """把一块字幕并入**唯一**的累积字幕轨。返回 sid（失败/已关闭 None）。

        ★★ 这里曾经是个大坑：原来每块都 sub-add 成一条**新轨**，然后把 sid 切过去。
           mpv 同一时刻只渲染 sid 指向的那一条，于是
             播放到 610s（属块00）时，sid 已指向块03（660-680s）→ 查不到任何字幕
           表现就是「后台日志一直在刷 已加载，播放器却几乎全程没字幕」，
           而且和你看的是男声还是女声毫无关系，纯粹是被 sid 抢走了。

           现在改成：所有块累积进同一个 live.ass，用 sub-reload 重载同一条轨，
           sid 恒定不变，全时段连续可读。实测（logs\\probe_live2.log）：
           4 块累积后 8/8 个时间点都有字幕，字幕轨始终为 1。
        """
        if not self.live_ass:
            raise RuntimeError("live_ass not set")
        # 播放器可能已被关闭（--seconds 到时 / 用户关窗口），
        # 此时后台线程还在推字幕会抛 ShutdownError —— 必须吞掉，否则整轮崩。
        try:
            head, body = split_ass(ass_path)
            if self._head is None:
                self._head = head
            self._body.extend(body)
            self._write_live()

            if self._sid is None:
                # 首块：建立唯一字幕轨
                before = len([t for t in self.p.track_list if t.get("type") == "sub"])
                self.p.command("sub-add", self.live_ass.replace("\\", "/"))
                after = [t for t in self.p.track_list if t.get("type") == "sub"]
                if len(after) <= before:
                    return None
                self._sid = after[-1]["id"]
                self.p.command("set", "sid", str(self._sid))
                if sub_delay:
                    # mpv 的 sub-delay 正数=字幕提前显示；我们 ASR 偏早所以字幕要往后 → 负数
                    self.p.command("set", "sub-delay", str(-sub_delay))
            else:
                # 后续块：只重载，不再新增轨、不再动 sid
                self.p.command("sub-reload", str(self._sid))
            self.sub_count = 1
            return self._sid
        except Exception:
            return None

    def close(self):
        try:
            self.p.terminate()
        except Exception:
            pass


# ==========================================================================
# 后台处理线程
# ==========================================================================
class SubtitleStream(threading.Thread):
    """
    逐块处理音频并推送字幕。daemon=True，播放器关掉它跟着死。
    """

    def __init__(self, video, outdir, lang, chunk, offset, batch_secs,
                 audio_start=0.0, zh_only=False, start_at=0.0, stop_at=None,
                 overlap=2.0, temp=0.3):
        super().__init__(daemon=True)
        self.video = video
        self.outdir = outdir
        # ★ lang 可以是具体语种（en/it/ja…）或 "auto"（自动检测）
        self.lang = lang
        self.src_lang = None          # 实际使用的源语种（检测或指定后确定）
        self.lang_prob = 0.0
        self.zh_only = zh_only        # True = 只出中文一行；False = 源语言 + 中文
        self.chunk = chunk
        self.offset = offset
        self.batch_secs = batch_secs
        self.audio_start = audio_start
        self.zh_only = zh_only
        self.start_at = start_at
        self.stop_at = stop_at          # 处理到该时间就停（None=整片）
        self.stop_flag = threading.Event()
        self.player = None
        self.loaded_until = 0.0        # 已生成字幕覆盖到的时间（视频绝对秒）
        self.n_chunks = 0
        self.n_segs = 0
        self.latency_log = []          # 每块：处理完成时播放器位置 vs 该块起点
        # ★ 2026-12-04 与网络版（net_sub.py）同步修复，两个根因：
        #   ① 块边界硬切 → overlap（单向重叠 + 起点归属 + 跨块文本去重）
        #   ② 迟到整块丢弃 → 无条件上屏（完整优先）
        #   网络版的实测依据见 net_sub.py 里的同款注释与
        #   Desktop\AI输出\rea-sub\net版\验证记录\ 下的 A/B 数据。
        self.overlap = overlap          # 块尾额外多取的秒数
        self._last_texts = set()        # 上一块末尾几句的规范化文本（跨块去重用）
        self.temp = temp                # 翻译采样温度（0 = 贪心解码，更稳）

    def set_player(self, p):
        self.player = p

    def stop(self):
        self.stop_flag.set()

    def run(self):
        wav_dir = os.path.join(self.outdir, "rt_wav")
        os.makedirs(wav_dir, exist_ok=True)

        # ★ 第 0 步：定语种。整片必须用同一个语种（逐块各自检测会一半一半）。
        #   中文源片 → 只出中文（不翻译，ASR 出的就是中文）。
        #   其他语种   → 源语言原文 + 中文翻译。
        if (self.lang or "auto").lower() in ("auto", ""):
            t_det = time.time()
            self.src_lang, self.lang_prob, det = C.detect_lang_from_video(
                self.video, samples=2, seg_seconds=30.0,
                workdir=os.path.join(self.outdir, "langdetect"))
            top3 = det.get("top3", []) if isinstance(det, dict) else []
            log("  [语种] 检测 = %s %s（%.0f%%，耗时 %.1fs）  候选: %s"
                % (self.src_lang, C.lang_name(self.src_lang),
                   self.lang_prob * 100, time.time() - t_det,
                   " ".join("%s:%.0f%%" % (t["lang"], t["prob"] * 100) for t in top3)))
            if not self.src_lang:
                log("  [语种] 检测失败，退回 en（可用 --lang 手动指定）")
                self.src_lang = "en"
            if self.lang_prob < 0.5:
                log("  [语种] ⚠ 置信度偏低（%.0f%%），可能误判。"
                    "如字幕语言不对，请用 --lang 手动指定。" % (self.lang_prob * 100))
        else:
            self.src_lang = self.lang.lower()
            log("  [语种] 手动指定 = %s %s" % (self.src_lang, C.lang_name(self.src_lang)))
        # 中文源片 → 只要中文；--zh-only 也能强制单语
        self.zh_only = bool(self.zh_only) or C.is_zh(self.src_lang)
        if self.zh_only:
            log("  [语种] 输出形态 = 只出中文（源语言就是中文，不需要再翻）")
        else:
            log("  [语种] 输出形态 = %s + 中文 双语" % C.lang_name(self.src_lang))

        # ★ 中文源片根本不需要 LLM：ASR 出的就是中文。
        #   不启动 llama-server 能省 4.5s 启动时间和 8GB 显存。
        own, proc = (None, None)
        if not self.zh_only:
            own, proc = L.start_server(logfile=os.path.join(LOGS_DIR, "rt_llm.log"))
        try:
            llm = L.LLM(model_name="rt", temperature=self.temp) if not self.zh_only else None
            info = C.media_info(self.video)
            total = info["duration"]

            # 从播放器播放头开始铺块
            t0 = self.start_at
            while not self.stop_flag.is_set():
                block_end = t0 + self.chunk
                if block_end > total:
                    break
                if self.stop_at is not None and t0 >= self.stop_at:
                    log("  [流] 到达 --stop-at=%.0fs，处理结束" % self.stop_at)
                    break

                # ★ 不等待，连续处理。
                #   实测吞吐 2.11x 实时 > 播放 1.0x，字幕天然跑在播放前面。
                #   主动等待反而会让线程空转、拖慢铺设速度。处理完再判断赶没赶上。
                if self.stop_flag.is_set():
                    break

                # ★ 拖动进度条 / 起播点靠后 → 跳过播放器已经播过的块，
                #   否则会白算一堆没人看的字幕，越拖越落后。
                if self.player is not None and self.player.pos > block_end:
                    log("  [块%02d] 已在播放位置之后(播放=%.1fs > 块尾=%.1fs)，跳过"
                        % (self.n_chunks, self.player.pos, block_end))
                    self.n_chunks += 1
                    t0 = block_end
                    continue

                # ★ 2026-12-04：块重叠取样（overlap），与网络版保持一致。
                #   原来硬切：start=块起点, duration=chunk，零重叠。
                #   跨在 20s 边界上的句子（快速说话最容易跨）会被切成两半 →
                #   实测目标句 318.41s 开始，字幕却从 320.55s 才出现，前 2.2 秒空白。
                #
                # ★★ 实现踩过的坑（第一版「双向 overlap + 中点归属」已作废）：
                #   两个块各自把同一句切成不同形状 → 中点归属拦不住 → 出现重复；
                #   块长变 24s 后 Whisper 把多句并成一大段（12 段 → 6 段）。
                #   现在改成**单向重叠 + 起点归属**：
                #     · 只在**块尾**多取 overlap 秒（下一块不从上一块尾部往前取）
                #     · 句子按**起点**归块 → 跨边界句子在块1 里被完整识别，
                #       块2 的音频里根本不包含它 → 天然不会重复
                blk_start = block_end - self.chunk
                blk_end = block_end
                a_start = blk_start
                a_dur = self.chunk + self.overlap
                # 抽这块音频
                wav = os.path.join(wav_dir, "chunk_%d.wav" % self.n_chunks)
                C.extract_audio(self.video, wav, start=a_start, duration=a_dur)
                # ASR（时间戳是块内相对，需平移到视频绝对时间）
                segs, _ = C.transcribe(wav, self.src_lang)
                segs, _stat = C.clean(segs, offset=self.offset, verbose=False)  # clean 返回 (segs, stat)
                # ★ 平移用 a_start（含 overlap 的实际抽音起点），不是 blk_start
                for s in segs:
                    s.start += a_start
                    s.end += a_start
                    for w in s.words:
                        w["s"] += a_start
                        w["e"] += a_start
                # ★ 起点归属：只保留**起点**落在本块核心区间 [blk_start, blk_end) 的段
                _before = len(segs)
                segs = [s for s in segs if blk_start <= s.start < blk_end]
                if _before != len(segs):
                    log("  [块%02d] overlap 起点归属: %d → %d 段"
                        % (self.n_chunks, _before, len(segs)))
                # ★ 跨块文本去重：Whisper 的起点标注会漂移，块2 可能把块1 尾部那句
                #   标成「起点 ≥ 边界」→ 起点归属拦不住 → 同一句上屏两次。
                #   用上一块末尾文本做精确去重。
                if self._last_texts and segs:
                    _dedup = []
                    for s in segs:
                        key = " ".join(C._norm_tokens(s.text))
                        if key and key in self._last_texts:
                            log("  [块%02d] 跨块重复丢弃: %r" % (self.n_chunks, s.text[:40]))
                            continue
                        _dedup.append(s)
                    segs = _dedup
                if segs:
                    self._last_texts = {" ".join(C._norm_tokens(s.text)) for s in segs[-3:]}

                if segs:
                    if self.zh_only:
                        # 源语言就是中文 → 不翻译，ASR 原文直接当中文行
                        for s in segs:
                            s.zh = s.text
                            s.zh_tr = "source_zh"
                    else:
                        # 三步翻译
                        for b in L.pack_batches(segs, max_secs=self.batch_secs):
                            L.translate_batch(llm, b)
                    # 写 ASS（时间轴已是绝对）
                    ass = os.path.join(self.outdir, "rt_chunk_%02d.ass" % self.n_chunks)
                    C.write_ass(segs, ass, bilingual=not self.zh_only,
                                karaoke=True, zh_only=self.zh_only)

                    # ★ 播放器已关闭（用户关窗口 / 按 Q / 到时退出）就立刻收手。
                    #   此时 Player.pos 会把异常吞成 0.0，若还照常算，
                    #   就位余量会变成假的 +680s（实测踩到过），核心指标直接被污染。
                    if self.player is not None and not self.player.alive:
                        log("  [流] 播放器已关闭，放弃第 %02d 块，不再白算" % self.n_chunks)
                        break

                    # 处理完成时的「字幕就位余量」→ 实时性的核心指标
                    if self.player is not None:
                        pp = self.player.pos
                        # ★ 定义：块尾 - 播放器位置。
                        #   正值 = 字幕已备好但播放器还没播到 → 提前就位（实时成立）
                        #   负值 = 播放器已播过块尾 → 追不上（需提速/缩短块）
                        #   （早期版本误写成「播放位置 - 块起点」，符号反了）
                        margin = block_end - pp
                        self.latency_log.append(
                            dict(chunk=self.n_chunks,
                                 span=[round(blk_start, 1), round(block_end, 1)],
                                 player_at_done=round(pp, 1),
                                 margin_sec=round(margin, 1),
                                 segs=len(segs)))
                        # ★ 2026-12-04：迟到**也上屏**（与网络版一致，完整优先）。
                        #   老逻辑是 `if margin > 0` 才 add_sub —— 块处理完时播放器已经
                        #   播过块尾，整块字幕就永远不上屏（这就是「字幕缺失」的真根因之一）。
                        #   现在无条件上屏：迟到的字幕当下看不到，
                        #   但回拖/暂停时能看到完整字幕。
                        sid = self.player.add_sub(ass, sub_delay=self.offset)
                        tag = "就位(余量%+.1fs)" % margin if margin > 0 \
                            else "迟到%.1fs" % (-margin)
                        log("  [块%02d] %6.1f-%6.1fs %d段 并入字幕轨(sid=%s, 累计%d条) "
                            "播放=%.1fs %s"
                            % (self.n_chunks, blk_start, block_end,
                               len(segs), sid, self.player.n_sub_lines,
                               pp, tag))
                    self.n_segs += len(segs)
                self.loaded_until = block_end
                self.n_chunks += 1
                t0 = block_end
        finally:
            L.stop_server(proc)
            log("  [流] 处理线程结束：%d 块 / %d 段" % (self.n_chunks, self.n_segs))


def main():
    ap = argparse.ArgumentParser(description="实时字幕流播放器")
    ap.add_argument("video")
    ap.add_argument("--lang", default="auto",
                    help="源语言：auto=自动检测（默认）/ en / it / ja / zh …")
    # ★ 2026-12-08：默认输出目录改走包根（绿色包里是 <root>\out\rt）
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", "rt"))
    ap.add_argument("--chunk", type=float, default=20.0, help="每块秒数")
    ap.add_argument("--offset", type=float, default=C.DEFAULT_OFFSET)
    ap.add_argument("--batch-secs", type=float, default=20.0)
    ap.add_argument("--playhead", type=float, default=0.0, help="从第几秒开始播")
    ap.add_argument("--stop-at", type=float, default=None,
                    help="后台流处理到第几秒就停（调试必用，否则会处理整片）")
    ap.add_argument("--seconds", type=float, default=None, help="只播 N 秒（调试）")
    ap.add_argument("--zh-only", action="store_true")
    ap.add_argument("--no-audio", action="store_true", help="静默测试（只要字幕流）")
    ap.add_argument("--dry-run", action="store_true", help="不播，只跑后台流看速度")
    ap.add_argument("--overlap", type=float, default=2.0,
                    help="每块尾部额外多取的秒数（默认 2.0；修跨 20s 边界的句子被切断；"
                         "设 0 关闭）")
    # ★ 2026-12-12 新增：翻译采样温度（0 = 贪心解码，更稳；默认 0.3 = 老行为）
    #   实测（离线管线，同素材重复 3 次）：温度 0 逐条一致率 11/28（39%），
    #   温度 0.3 只有 3/28（11%）。
    ap.add_argument("--temp", type=float, default=0.3,
                    help="LLM 采样温度（0 = 贪心解码，更稳；默认 0.3）")
    a = ap.parse_args()

    # ★ 独占输出目录：另一个实例（用户在播、agent 在测）正在用同名目录时，
    #   自动退到 out\rt_2 / out\rt_3，避免两边互相覆盖 live.ass。
    out_dir, lock_path = acquire_run_dir(a.out, tag=os.path.basename(a.video))
    a.out = out_dir
    log("输出目录: %s" % out_dir)
    info = C.media_info(a.video)
    log("视频: %s" % json.dumps(info, ensure_ascii=False))

    if a.dry_run:
        # 不播，纯测处理流水线吞吐
        log("DRY-RUN：只跑后台字幕流")
        stream = SubtitleStream(a.video, a.out, a.lang, a.chunk, a.offset,
                                a.batch_secs, zh_only=a.zh_only,
                                start_at=a.playhead, stop_at=a.stop_at,
                                overlap=a.overlap, temp=a.temp)
        t0 = time.time()
        stream.player = None
        stream.run()
        dt = time.time() - t0
        span = stream.n_chunks * a.chunk
        log("处理 %d 块(%.0fs 素材) / %d 段，耗时 %.1fs → %.2fx 实时"
            % (stream.n_chunks, span, stream.n_segs, dt, span / dt))
        release_run_dir(lock_path)
        return 0

    log("启动播放器…  块长=%.0fs  播放头=%.0fs  偏移=+%.2fs"
        % (a.chunk, a.playhead, a.offset))
    player = Player(a.video, start_at=a.playhead, audio=not a.no_audio)
    # ★ 累积字幕文件：整场播放只有一条字幕轨，每块生成后追加内容再 sub-reload。
    #   （原来每块 sub-add 成新轨 + 切 sid，导致同一时刻只有最新那块可见，
    #     表现为「后台一直在生成，播放器却几乎全程没字幕」。已修，见 Player.add_sub。）
    player.live_ass = os.path.join(a.out, "live.ass")

    # ★ 等播放器真正开始推进再放字幕流：此时 playback_time 还是 None，
    #   后台线程会把位置当成 0 而误判"已错过窗口"，导致一块都不加载。
    t_wait = time.time()
    while time.time() - t_wait < 15:
        if player.pos > 0.5:
            break
        time.sleep(0.3)
    log("播放器就绪，播放位置 %.1fs" % player.pos)

    stream = SubtitleStream(a.video, a.out, a.lang, a.chunk, a.offset,
                            a.batch_secs, zh_only=a.zh_only,
                            start_at=a.playhead, stop_at=a.stop_at,
                            overlap=a.overlap, temp=a.temp)
    stream.set_player(player)
    stream.start()

    log("")
    log("▶ 播放中，后台实时生成字幕。")
    log("  鼠标：移动到画面底部出现控制条，可拖进度/调音量/暂停/全屏")
    log("  键盘：空格=暂停  ←→=跳转  ↑↓=音量  F=全屏  Q=退出")
    log("─" * 60)
    t_start = time.time()
    try:
        while True:
            time.sleep(1.0)
            if a.seconds and (time.time() - t_start) > a.seconds:
                log("到达 --seconds 上限，退出")
                break
            if not player.alive:
                log("检测到播放器已关闭（关窗口 / 按 Q），退出")
                break
    except KeyboardInterrupt:
        log("\n中断")
    finally:
        stream.stop()
        player.close()
        # ★★ 这里原来只有 time.sleep(2)，是显存泄漏的根因：
        #   每块处理要 ~9s，主线程退出时字幕线程几乎必然还在翻译中，
        #   daemon 线程被解释器强杀，它 finally 里的 stop_server() 根本没机会跑，
        #   留下一个占 8GB 显存的孤儿 llama-server（实测退出后 2228 → 9442 MiB）。
        #   必须 join 到它真正结束，finally 才会执行。
        t_join = time.time()
        stream.join(timeout=40)
        if stream.is_alive():
            log("  [收尾] 字幕线程 40s 内没结束（异常），交由 atexit / Job Object 兜底")
        else:
            log("  [收尾] 字幕线程已收尾（%.1fs）" % (time.time() - t_join))

    log("─" * 60)
    log("统计: %d 块 / %d 段字幕已处理" % (stream.n_chunks, stream.n_segs))
    if stream.latency_log:
        margins = [x["margin_sec"] for x in stream.latency_log]
        ok = [m for m in margins if m > 0]
        log("字幕就位余量: 平均 %+.1fs  最小 %+.1fs  |  赶上的块 %d/%d"
            % (sum(margins) / len(margins), min(margins), len(ok), len(margins)))
        log("  → 正值 = 字幕在播放到达前就位 = 实时成立")
        with open(os.path.join(a.out, "latency.json"), "w", encoding="utf-8") as f:
            json.dump(stream.latency_log, f, ensure_ascii=False, indent=1)
    release_run_dir(lock_path)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
