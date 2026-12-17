# -*- coding: utf-8 -*-
"""
subpipe_core —— 外文影音自动中文字幕流水线 · 核心层

把四个已验证环节串成一条链路：
    1. ffmpeg 抽音轨
    2. faster-whisper 转写（参数已按实测锁定）
    3. 清洗（幻觉过滤 + 复读检测 + 时间轴规整 + 偏移）
    4. 双语 SRT / ASS 生成

本模块不依赖 LLM，可单独跑；翻译层在 subpipe_llm.py。

★ 所有"看起来像魔法数字"的常量都注明了来源，禁止无验证修改。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, asdict

# --------------------------------------------------------------------------
# 路径常量
# --------------------------------------------------------------------------
# ★ 2026-12-08：全部改走 subpipe_paths。
#   原来这里写死 C:\AI\...，只在这台机器上能跑；打成绿色包发给朋友时
#   必须改成"相对包根目录"。subpipe_paths 负责区分两种模式：
#     开发模式（现在这台机器）→ 走老路径，行为与改之前完全一致
#     绿色包模式（解压即用）  → 走 <root>\bin / <root>\libs / <root>\models
try:
    from subpipe_paths import (FFMPEG, FFPROBE, MPV_DEPS, WHISPER_MODEL,
                                LOGS_DIR, PACKAGED)
    WS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except ImportError:                                    # pragma: no cover
    FFMPEG = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
    FFPROBE = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffprobe.exe"
    WS_ROOT = r"C:\rea-sub"
    MPV_DEPS = os.path.join(WS_ROOT, "deps")
    WHISPER_MODEL = r"C:\AI\whisper_models\faster-whisper-large-v3"
    LOGS_DIR = os.path.join(WS_ROOT, "logs")
    PACKAGED = False

# --------------------------------------------------------------------------
# ★ 实测锁定的参数（每一项都有出处，改动前请先读 ASR验证报告.md）
# --------------------------------------------------------------------------
ASR_KW = dict(
    beam_size=5,
    vad_filter=False,                    # 实测：开着在含配乐的老片上只剩 4 段，全废
    condition_on_previous_text=False,    # 实测：这是最大的坑，不关会复读幻觉
    word_timestamps=True,                # 需要词级时间戳做逐词高亮 + 对齐
    no_speech_threshold=0.6,             # 实测：真实对白 0.01-0.16 / 幻听 0.82-0.97
)

DEFAULT_OFFSET = 0.55   # 实测两次独立测量 0.54 / 0.56（ASR 时间戳偏早），可 --offset 覆盖
NSP_DROP = 0.6          # no_speech_prob 高于此值 **且** avg_logprob 低于 ALP_SILENT 才丢弃
ALP_SILENT = -1.0       # avg_logprob 低于此值 = 模型自己也没底 = 才是幻听
MAX_SEG_SEC = 30.0      # 单段超过 30s 视为切块异常
ZH_RATE = 4.5           # 中文字幕语速 字/秒（实测校准：加字数预算后时长比 0.95x）
FILL_GAP_SEC = 1.0      # 相邻字幕间隙 <= 1s 时把前一段延到下一段开始（避免画面闪空）
                         # ★ 2026-12-12 新增：更大的间隙是真实说话停顿，原样保留


def log(*a):
    """统一日志出口。Windows 控制台默认 GBK，强制 UTF-8 避免中文炸掉。"""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(*a, flush=True)


# ==========================================================================
# 1. 媒体层
# ==========================================================================
def probe(path):
    """ffprobe 取流信息。只留需要的字段。"""
    cmd = [FFPROBE, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", path]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("ffprobe 失败: " + r.stderr.decode("utf-8", "replace")[:400])
    return json.loads(r.stdout.decode("utf-8", "replace"))


def media_info(path):
    """汇总成易读的结构，并挑出主音轨 / 主视频轨。"""
    d = probe(path)
    streams = d.get("streams", [])
    fmt = d.get("format", {})
    vs = [s for s in streams if s.get("codec_type") == "video"
          and s.get("disposition", {}).get("attached_pic") != 1]
    as_ = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    v = vs[0] if vs else None
    a = as_[0] if as_ else None
    return dict(
        path=path,
        size_mb=round(int(fmt.get("size", 0)) / 1048576, 1),
        duration=round(float(fmt.get("duration", 0)), 2),
        video=dict(codec=v.get("codec_name"), w=v.get("width"), h=v.get("height"),
                   fps=eval(v["avg_frame_rate"]) if v and "/" in v.get("avg_frame_rate", "") else None)
        if v else None,
        audio=dict(codec=a.get("codec_name"), ch=a.get("channels"),
                   sr=a.get("sample_rate"), lang=(a.get("tags") or {}).get("language"))
        if a else None,
        audio_tracks=len(as_),
        subtitle_tracks=len(subs),
    )


def extract_audio(src, out_wav, start=None, duration=None, stream=0):
    """
    抽音轨 → 16k 单声道 PCM。Whisper 只吃 16k mono，ffmpeg 重采样最省事。
    start / duration 为 None 表示整片。
    """
    cmd = [FFMPEG, "-y", "-v", "error"]
    if start is not None:
        cmd += ["-ss", "%.3f" % start]
    if duration is not None:
        cmd += ["-t", "%.3f" % duration]
    cmd += ["-i", src, "-vn", "-map", "0:a:%d" % stream,
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", out_wav]
    subprocess.run(cmd, check=True, capture_output=True)
    return out_wav


# ==========================================================================
# 2. ASR
# ==========================================================================
@dataclass
class Seg:
    start: float
    end: float
    text: str
    nsp: float = 0.0
    alp: float = 0.0                             # avg_logprob：模型对这段的平均置信（越高越自信）
    words: list = field(default_factory=list)   # [{w, s, e, p}]
    zh: str = ""                                # 译文（翻译阶段回填）
    zh_tr: str = ""                             # 译文过程记录：raw / budget / final / fallback
    zh_draft: str = ""                          # 未润色、未截断的初译（异步润色的输入）
    merged: bool = False                        # 是否由 merge_broken 合并而来
    tr_flag: str = ""                           # 清洗标记：repeat_loop / adj_dup


# ==========================================================================
# ★ 2026-12-04：ASR 模型常驻（修「显存不停加载/释放」的锯齿）
# ==========================================================================
# 症状：实时字幕播放时，nvidia-smi 显存曲线呈 20 秒周期的锯齿。
# 实测（60 秒采样，正在运行的实例 pid 21212）：
#   基线 9805 MiB → 峰值 15015 MiB，**峰谷差 5210 MiB**
#   波形是尖峰状：0.6 秒内从 9.8G 冲到 13.5~15.0G，再瞬间掉回 9.8G。
#
# 根因：老代码把 `WhisperModel(...)` 写在 transcribe() **函数体内**——
#   每转写一个 20 秒块就新建一次 large-v3，函数一返回局部变量被 GC
#   → cTranslate2 释放显存 → 下一块再加载一遍。
#   实测每次重建要 3~5 秒，纯浪费；峰值还把 16G 显存顶到 15G，接近 OOM。
#
# 修法：模型对象缓存到模块级，只在**进程退出**时随 Python 一起释放。
#   代价：模型权重常驻 ~3.1GB。
#   收益：锯齿消失（恒定 ~13G），**峰值反而比原来低 2G**，每块省 3~5 秒。
#
# ★ 输出不受影响：同一模型、同一参数 → 同一结果，
#   所以 ASR 文本可以逐字对比验证。
_MODEL_CACHE = {}
_MODEL_LAST_USE = 0.0


def get_model(model_dir=WHISPER_MODEL, device="cuda", compute_type="float16"):
    """取常驻的 faster-whisper 模型（没有就建一个，建好就留着）。"""
    global _MODEL_LAST_USE
    key = (model_dir, device, compute_type)
    m = _MODEL_CACHE.get(key)
    if m is None:
        from faster_whisper import WhisperModel
        t0 = time.time()
        m = WhisperModel(model_dir, device=device, compute_type=compute_type)
        _MODEL_CACHE[key] = m
        log("  [ASR] 模型载入 %.1fs（此后常驻显存，不再每块重载）"
            % (time.time() - t0))
    _MODEL_LAST_USE = time.time()
    return m


def release_model():
    """丢弃常驻模型对象，把显存还给系统。返回是否确实丢弃了。

    ★ 实测（2026-12-04，真实播放链路同素材对照，GoT 300s 起 60 秒）：
        never 档（每块丢弃）稳定期显存在 **8113 ↔ 12257 MiB** 之间锯齿；
        always 档（常驻）稳定期恒定在 **11997 ~ 12222 MiB**。
        → 丢弃模型对象确实会把那 ~4.1GB 还给系统，锯齿就是这样来的。

    ⚠ 释放**不是瞬时的**：CUDA 侧的归还要几秒才完成。
      刚调用完立刻采样，会看到旧值（实测 4557 → 4688 MiB，不降反升），
      那是采样时机太早，不是释放失败。
    """
    global _MODEL_LAST_USE
    if not _MODEL_CACHE:
        return False
    n = len(_MODEL_CACHE)
    _MODEL_CACHE.clear()
    _MODEL_LAST_USE = 0.0
    import gc
    gc.collect()
    log("  [ASR] 已丢弃模型对象（%d 个），显存将在数秒内归还系统" % n)
    return True


def release_model_if_idle(idle_secs):
    """空闲超过 idle_secs 秒就释放。返回是否释放了。"""
    if not _MODEL_CACHE or idle_secs <= 0:
        return False
    if (time.time() - _MODEL_LAST_USE) <= idle_secs:
        return False
    return release_model()


def transcribe(wav, language, model_dir=WHISPER_MODEL, device="cuda",
               compute_type="float16", **over):
    """跑 faster-whisper，返回 Seg 列表。参数默认值来自 ASR_KW。"""
    kw = dict(ASR_KW)
    kw.update(over)
    m = get_model(model_dir, device, compute_type)
    t0 = time.time()
    segs, info = m.transcribe(wav, language=language, **kw)
    segs = list(segs)
    dt = time.time() - t0
    out = []
    for s in segs:
        out.append(Seg(
            start=s.start, end=s.end, text=s.text.strip(),
            nsp=round(s.no_speech_prob, 3),
            alp=round(getattr(s, "avg_logprob", 0.0), 3),
            words=[dict(w=w.word, s=round(w.start, 3), e=round(w.end, 3),
                        p=round(w.probability, 3)) for w in (s.words or [])],
        ))
    meta = dict(lang=info.language, lang_prob=round(info.language_probability, 3),
                audio_dur=round(info.duration, 1), n=len(out), secs=round(dt, 1),
                realtime=round(info.duration / dt, 1))
    return out, meta


# ==========================================================================
# 2b. 语种检测 —— 决定「双语」还是「只出中文」
# ==========================================================================
# ★ 规则（源语言决定输出形态）：
#     源语言 == 中文  → 只要中文一行（ASR 出的是中文，再翻一遍是中文译中文）
#     源语言 != 中文  → 源语言原文 + 中文两行
#   所以中文片不显示"英文"，意大利语片显示"意大利语 + 中文"。
#
# ★ Whisper 的语言码：zh 普通话 / yue 粤语 / cmn 官话 / wuu 吴语 / hak 客家 …
ZH_LANGS = {"zh", "yue", "cmn", "wuu", "hak", "nan"}

LANG_CN = {
    "zh": "中文", "yue": "粤语", "en": "英语", "it": "意大利语", "fr": "法语",
    "de": "德语", "es": "西班牙语", "ru": "俄语", "ja": "日语", "ko": "韩语",
    "pt": "葡萄牙语", "nl": "荷兰语", "pl": "波兰语", "tr": "土耳其语",
    "ar": "阿拉伯语", "fa": "波斯语", "hi": "印地语", "th": "泰语",
    "vi": "越南语", "sv": "瑞典语", "no": "挪威语", "da": "丹麦语",
    "fi": "芬兰语", "cs": "捷克语", "el": "希腊语", "he": "希伯来语",
    "hu": "匈牙利语", "id": "印尼语", "ms": "马来语", "ro": "罗马尼亚语",
    "uk": "乌克兰语", "bg": "保加利亚语", "hr": "克罗地亚语",
}


def is_zh(lang):
    """源语言是不是中文（决定要不要跳过翻译）。"""
    return (lang or "").lower() in ZH_LANGS


def lang_name(lang):
    return LANG_CN.get((lang or "").lower(), lang or "未知")


def _wav_windows(wav, n=3, seg_seconds=30.0):
    """把一段 16k mono wav 切成 n 个均匀分布的取样窗口。

    ★ 为什么要切窗：Whisper 的语种检测只看窗口最前面 30 秒，
      而一段电影音频里大片是配乐/音效，语音可能只占一小段。
      切窗后每段都只看自己的 30 秒，命中语音的概率高得多。
    ★ 为什么跳过最前面 10%：片头曲通常没有人说话。
    """
    from faster_whisper.audio import decode_audio
    audio = decode_audio(wav, sampling_rate=16000)
    if audio is None or len(audio) < 8000:
        return []
    total = len(audio) / 16000.0
    n_samples = int(seg_seconds * 16000)
    if total <= seg_seconds:
        return [audio]
    out = []
    for i in range(max(1, n)):
        frac = 0.10 + 0.80 * (i / max(1, n - 1)) if n > 1 else 0.5
        st = int(total * frac) * 16000
        chunk = audio[st:st + n_samples]
        if len(chunk) >= 8000:
            out.append(chunk)
    return out


def detect_lang(wavs, model_dir=WHISPER_MODEL, device="cuda",
                compute_type="float16", seg_seconds=30, windows_per_wav=1):
    """
    对若干段 16k mono wav 做语种检测。返回 (lang, prob, detail)。

    wavs: wav 路径列表（可以多段投票）
    windows_per_wav: 每个 wav 内部再切几个窗口（长音频用，长音频单窗口容易只采到配乐）

    ★ 为什么必须多段投票：Whisper 的语种检测只看窗口最前面 30 秒。
      电影开头常常是片头曲（没有语音），单点检测会把它判成音乐/静音的错误语种。
      多取几段、概率累加再取众数，稳得多。
      实测《西游记》：单窗口 30%，两段异位置采样 72%，两者都指向 zh。

    ★ 为什么必须「一次定死」整片：如果每块各自检测，
      同一片里不同块可能给出不同语种 → 字幕一半意大利语一半英语，没法看。
    """
    m = get_model(model_dir, device, compute_type)
    agg = {}
    detail = []
    for w in wavs:
        chunks = _wav_windows(w, windows_per_wav, seg_seconds)
        if not chunks:
            detail.append(dict(wav=os.path.basename(w), error="音频过短"))
            continue
        for ci, chunk in enumerate(chunks):
            try:
                lang, prob, allp = m.detect_language(
                    chunk, vad_filter=False, language_detection_segments=1)
                detail.append(dict(wav=os.path.basename(w), win=ci,
                                   lang=lang, prob=round(float(prob), 3)))
                for lg, p in allp:
                    agg[lg] = agg.get(lg, 0.0) + float(p)
            except Exception as e:
                detail.append(dict(wav=os.path.basename(w), win=ci, error=str(e)))
    if not agg:
        return None, 0.0, detail
    best, raw = max(agg.items(), key=lambda kv: kv[1])
    n = max(1, len([d for d in detail if "lang" in d]))
    top3 = [{"lang": lg, "prob": round(p / n, 3)}
            for lg, p in sorted(agg.items(), key=lambda kv: -kv[1])[:3]]
    return best, round(min(1.0, raw / n), 3), dict(samples=detail, top3=top3)


def detect_lang_from_video(video, samples=2, seg_seconds=30.0, stream=0,
                           workdir=None, model_dir=WHISPER_MODEL,
                           device="cuda", compute_type="float16"):
    """直接从视频抽几段做语种检测（实时流用这个，省得先抽整段音轨）。"""
    info = media_info(video)
    dur = info.get("duration") or 0.0
    tmpdir = workdir or os.path.join(WS_ROOT, "out", "_langdetect")
    os.makedirs(tmpdir, exist_ok=True)
    wavs = []
    # 取片头偏后 / 中段 / 靠后，避开纯片头曲
    fracs = [0.12, 0.45, 0.75][:max(1, samples)]
    for i, fr in enumerate(fracs):
        w = os.path.join(tmpdir, "lang_%d.wav" % i)
        try:
            extract_audio(video, w, start=max(0.0, dur * fr),
                          duration=seg_seconds, stream=stream)
            wavs.append(w)
        except Exception:
            pass
    return detect_lang(wavs, model_dir=model_dir, device=device,
                       compute_type=compute_type, seg_seconds=seg_seconds)


# ==========================================================================
# 3. 清洗 —— 这是"90% 正确率"能不能守住的关键
# ==========================================================================
_PUNCT = re.compile(r"[\s，。！？、,.!?;:'\"\"''…—\-~·()（）]+")


def _norm_tokens(t):
    return [x for x in _PUNCT.split(t) if x]


def drop_hallucination(segs, th=NSP_DROP, alp_th=ALP_SILENT, legacy=False):
    """
    规则1：幻听判定 = no_speech_prob 高 **且** avg_logprob 低（与 faster-whisper 内部一致）。

    ★ 2026-10-21 修正（真 bug，曾误删 70% 真实对白）：
      原实现只看 no_speech_prob 单阈值（>0.6 就丢）。但 faster-whisper 内部的
      静音判定本来就是 **AND** 条件 —— nsp 高 **且** avg_logprob < -1.0 才算静音。
      我们在外面又用单条件丢一遍 → 重复过滤，而且比引擎本身更激进。

      实测（各 60s 片段，nsp / avg_logprob）：
        EN-GoT 前 7 段真实对白 nsp=0.687 但 alp=-0.195（模型识别出了文字，很自信）
                → 单阈值全丢，AND 规则全留：保留 3/10 → 10/10
        ZH     台标段 nsp=0.836 alp=-0.232 → 同样被单阈值误杀
        JA     nsp 最高 0.553，单阈值本就无影响
      差别是「字幕完整」和「字幕残缺」。

    legacy=True 时退回旧的单阈值行为（应急回退用）。
    """
    if legacy:
        return [s for s in segs if s.nsp < th]
    return [s for s in segs if not (s.nsp > th and s.alp < alp_th)]


def drop_repeat_loop(segs, min_repeat=4, max_tok_len=2):
    """
    规则2：复读循环。实测《西游记》285s 后连出「你 你 你……」×9。
    判据：段内去标点后，某个 token（长度 ≤ max_tok_len）连续或累计出现 ≥ min_repeat 次。
    只打"整段复读"这种，正常的重复（"no no no" 是真对白）不会被误杀——它必须有中文标点或空格分隔才算 token。
    """
    keep = []
    for s in segs:
        toks = _norm_tokens(s.text)
        if not toks:
            keep.append(s)
            continue
        # 短 token 统计
        cnt = {}
        for t in toks:
            if len(t) <= max_tok_len:
                cnt[t] = cnt.get(t, 0) + 1
        worst = max(cnt.values()) if cnt else 0
        # 整段都很短 且 单一 token 刷屏 → 复读
        if worst >= min_repeat and len(set(toks)) <= 2:
            s.tr_flag = "repeat_loop"
            continue
        keep.append(s)
    return keep


def drop_adjacent_dup(segs, sim=0.8):
    """规则3：相邻段几乎重复。ASR 偶发把一句话切两半又重复一遍。"""
    keep = []
    for s in segs:
        if keep:
            prev = keep[-1]
            a = "".join(_norm_tokens(prev.text))
            b = "".join(_norm_tokens(s.text))
            if a and b:
                short = min(len(a), len(b))
                # 前 12 字完全一致 + 总长相近 → 视为重复
                if short >= 6 and a[:12] == b[:12] and abs(len(a) - len(b)) <= 3:
                    s.tr_flag = "adj_dup"
                    continue
        keep.append(s)
    return keep


def fix_timeline(segs, max_seg=MAX_SEG_SEC, min_seg=0.08, gap=0.04,
                 fill_gap=FILL_GAP_SEC, mode=None):
    """
    规则4：时间轴规整。
      - 重叠 → 前一段截断到后一段起点
      - 过短(<80ms) → 并入前一段
      - 超长(>30s) → 按词时间戳等分切开（防呆，正常不该触发）
      - 相邻间隙：见下面的「2026-12-12 修正」

    ★ 2026-12-12 修正（实测发现的真 bug）：
      原来的"补间隙"写的是
          fixed[i + 1].start = min(fixed[i + 1].start, fixed[i].end + gap)
      —— 它把**后一段的开始时间往前拉**，等于凭空给后一段造出好几秒时长。
      实测（GoT 300-420s，28 段）：
          "He runs."              真实 108.63-109.51（0.9s）→ 被改成 101.59-109.51（7.9s）
          "Mance will want him."  真实  92.79- 94.17（1.4s）→ 被改成  89.11- 94.17（5.1s）
      后果：字幕提前 3~7 秒出现，而且一直挂在屏幕上 → 这就是"持续时间不对"的根源。
      Whisper 原始时间戳本身是准的（词级与段级一致，±0.24s），
      所以问题只出在这段后处理上。

      现在的做法：
        · 保持真实时间轴，真实的说话停顿就该留空
        · 小间隙（<= fill_gap 秒）为了让画面不闪，把**前一段的 end 延到下一段开始
          （而不是把下一段提前）；大间隙（真实停顿）原样保留
      mode="legacy" 可以切回旧行为做对照（环境变量 SUBT_TIMELINE=legacy）。
    """
    if mode is None:
        mode = os.environ.get("SUBT_TIMELINE", "fixed").lower()
    segs = [s for s in segs if s.text.strip()]
    segs.sort(key=lambda s: s.start)

    fixed = []
    for s in segs:
        s.end = max(s.end, s.start + min_seg)
        if s.end - s.start > max_seg:
            # 按词边界等分
            n = int((s.end - s.start) // max_seg) + 1
            step = (s.end - s.start) / n
            for i in range(n):
                fixed.append(Seg(start=s.start + i * step,
                                 end=s.start + (i + 1) * step,
                                 text=s.text if n == 1 else "…", nsp=s.nsp))
            continue
        fixed.append(s)

    for i in range(len(fixed) - 1):
        if fixed[i].end > fixed[i + 1].start:      # 重叠
            fixed[i].end = max(fixed[i].start + min_seg, fixed[i + 1].start - gap)
        elif mode == "legacy":
            # 旧行为（保留做对照）：把后一段往前拉 —— 凭空造时长，别用
            fixed[i + 1].start = min(fixed[i + 1].start, fixed[i].end + gap)
        else:
            # 新行为：小间隙把前一段延到下一段开始；大间隙保留真实停顿
            gapnow = fixed[i + 1].start - fixed[i].end
            if 0 < gapnow <= fill_gap:
                fixed[i].end = fixed[i + 1].start - gap
    return [s for s in fixed if s.text.strip() and s.end > s.start]


# 段尾出现这些词 = 句子没说完（下一段是它的后半截），必须合并再翻
_DANGLING = {
    "of", "in", "on", "at", "to", "and", "or", "but", "for", "with", "from",
    "by", "as", "that", "which", "who", "whose", "than", "into", "onto",
    "our", "your", "my", "his", "her", "their", "its", "the", "a", "an",
    "is", "was", "are", "were", "be", "been", "being", "has", "have", "had",
    "do", "does", "did", "will", "would", "can", "could", "should", "if",
    "no", "not", "all", "any", "some", "more", "most", "such", "just", "only",
}


def merge_broken(segs, max_merged_sec=30.0, max_merged_words=60):
    """
    规则5：合并被切断的句子。★ 这是可行期间发现的真 bug。

    Whisper 会从句子中间切段（实测 "…discord into our" + "camp and you did it
    all behind my back" 本是一句）。切断的片段单独翻译必然断错 —— 模型会把
    第 2 段当成独立句子硬翻。

    判据：段尾最后一个词是虚词/介词/连词/代词（`_DANGLING`）→ 句子没说完，
    与下一段合并。合并后若超长上限则放弃合并（宁可断句也不错翻）。
    """
    out = []
    for s in segs:
        if out:
            prev = out[-1]
            toks = _norm_tokens(prev.text)
            last = toks[-1].lower().strip("'\"") if toks else ""
            dur = s.end - prev.start
            nw = len(toks) + len(_norm_tokens(s.text))
            if (last in _DANGLING
                    and dur <= max_merged_sec
                    and nw <= max_merged_words
                    and s.start - prev.end < 1.0):     # 间隙过大就不是同一句
                prev.text = prev.text.rstrip() + " " + s.text.strip()
                prev.end = s.end
                prev.words = list(prev.words or []) + list(s.words or [])
                prev.nsp = max(prev.nsp, s.nsp)
                prev.merged = True
                continue
        out.append(s)
    n_merged = sum(1 for s in out if getattr(s, "merged", False))
    if n_merged:
        log(f"  合并断句: {n_merged} 处（Whisper 从句中切断）")
    return out


def apply_offset(segs, offset):
    """把整个时间轴平移。默认 +0.55（ASR 偏早）。"""
    for s in segs:
        s.start = max(0.0, s.start + offset)
        s.end = max(s.start + 0.05, s.end + offset)
        for w in s.words:
            w["s"] = max(0.0, w["s"] + offset)
            w["e"] = max(w["s"] + 0.01, w["e"] + offset)
    return segs


def clean(segs, offset=DEFAULT_OFFSET, verbose=True, legacy_nsp=False):
    """完整清洗流水线。返回 (清洗后, 统计)。"""
    stat = dict(total=len(segs))
    segs = drop_hallucination(segs, legacy=legacy_nsp)
    stat["after_nsp"] = len(segs)
    segs = drop_repeat_loop(segs)
    stat["after_repeat"] = len(segs)
    segs = drop_adjacent_dup(segs)
    stat["after_adjdup"] = len(segs)
    segs = merge_broken(segs)
    stat["after_merge"] = len(segs)
    segs = fix_timeline(segs)
    stat["after_time"] = len(segs)
    segs = apply_offset(segs, offset)
    stat["offset"] = offset
    stat["kept"] = len(segs)
    stat["drop_rate"] = round(1 - len(segs) / max(1, stat["total"]), 4)
    stat["merged"] = sum(1 for s in segs if getattr(s, "merged", False))
    if verbose:
        log("  清洗统计: " + json.dumps(stat, ensure_ascii=False))
    return segs, stat


# ==========================================================================
# 4. 字幕生成
# ==========================================================================
def ts(t):
    """ASS 时间戳 h:mm:ss.cc（厘秒）。"""
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return "%d:%02d:%05.2f" % (h, m, s)


def ts_srt(t):
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return "%02d:%02d:%06.3f" % (h, m, s)


def kara(words, st_f, en_f):
    """
    ASS 逐词高亮。

    ★ ASS 的 \\k 语义（踩过的坑）：\\k 标注的是它**后面**那段文本，
      时长单位是厘秒（1/100s）。若按「到下一个词的间隔」算并把值挂在前一个词上，
      所有词会整体错位一位。正确做法：每个词自己算「自己起点 → 下一个词起点」。
    """
    ws = [w for w in (words or []) if w["w"].strip()]
    if not ws:
        return ""
    parts = []
    for i, w in enumerate(ws):
        a = max(w["s"], st_f)
        nxt = ws[i + 1]["s"] if i + 1 < len(ws) else en_f
        dur = max(0.01, min(nxt, en_f) - a)
        parts.append("{\\k%d}" % max(1, int(round(dur * 100))))
        parts.append(w["w"].strip() + " ")
    return "".join(parts).strip()


def write_srt(segs, path, bilingual=True, zh_only=False, split_long=False,
              max_chars=30):
    """写 SRT。zh_only=True 时只出中文（配音场景）。

    ★ 2026-12-12 新增 split_long：
      翻译层不再硬截译文之后，长句译文会在**显示层**按字数切成多条，
      时间按字数比例分配 —— 内容不丢，单行宽度也不失控。
    """
    with open(path, "w", encoding="utf-8") as f:
        n = 0
        for s in segs:
            zh = s.zh or s.text
            if split_long and zh_chars(zh) > max_chars:
                pieces = _split_by_chars(zh, max_chars, s.start, s.end)
            else:
                pieces = [(s.start, s.end, zh)]
            for (a, b, piece) in pieces:
                n += 1
                head = "%d\n%s --> %s\n" % (n, ts_srt(a), ts_srt(b))
                if zh_only:
                    body = piece
                elif bilingual and s.zh:
                    body = piece + "\n" + s.text
                else:
                    body = piece
                f.write(head + body + "\n\n")
    return n


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: SRC,Microsoft YaHei,{ES},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,52,1
Style: ZH,Microsoft YaHei,{ZS},&H00D7FF00,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,110,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
# ★ 配色（2026-10-20 定稿）：中文字幕是青蓝色 &H00D7FF00，白字黑边的是源语言行。
#   ASS 颜色格式是 &HAABBGGRR，注意是 **BGR 不是 RGB**：
#   &H00D7FF00 → B=0xD7, G=0xFF, R=0x00 → RGB(0,255,215) 青蓝。
#   （曾试过改成「黄边白字」：填充 &H00FFFFFF + 描边 &H0000FFFF + 描边 2.8 + 阴影 0.8，
#     ffmpeg libass 与 libmpv 双路验证都正常、黄边像素 2481，
#     但实际观感不如原来的青蓝，paul 明确要求恢复原样，故回退。）
#   SRC 行的 SecondaryColour 黄色 = karaoke 逐词高亮「已念到」的部分。
#
# ★ 两处没跟着配色一起回退的（属于「多语种」功能，不属于配色）：
#   1. 源语言行字体 Arial → Microsoft YaHei：
#      源语言可能是意大利语/日语/韩语/阿拉伯语，Arial 缺字形会触发渲染器回退，
#      行高和基线会跳；雅黑覆盖度够。
#   2. 样式名 EN → SRC：源语言已经不一定是英语，EN 这个名字会误导。


def _split_by_chars(text, max_chars, start, end):
    """把一段文本按字数切成多条，并按字数比例分配时间。

    ★ 为什么要在**显示层**切，而不是在翻译层截：
      翻译层硬截（MAX_ZH_CHARS）会**丢内容** —— 实测 20 秒的英文句子初译 49 字，
      截到 30 字就丢了 40%。改成「译文完整保留 + 显示时切多条」，
      内容不丢，单行宽度也不失控。
    ★ 断点优先落在标点上，避免把词切一半。
    """
    n = len(text)
    if n == 0:
        return []
    parts = max(1, (n + max_chars - 1) // max_chars)
    if parts == 1:
        return [(start, end, text)]
    dur = max(0.3, end - start)
    step = n / float(parts)
    bounds, prev = [], 0
    for i in range(1, parts):
        target = int(i * step)
        best = -1
        lo = max(prev, target - max_chars // 2)
        hi = min(n, target + max_chars // 2)
        for j in range(lo, hi):
            if text[j] in "，。！？、,.!? ":
                best = j + 1
        if best <= prev:
            best = target
        bounds.append(best)
        prev = best
    bounds.append(n)
    out, prev = [], 0
    for b in bounds:
        piece = text[prev:b].strip()
        if piece:
            a = start + dur * (prev / float(n))
            e = start + dur * (b / float(n))
            out.append((a, e, piece))
        prev = b
    return out


def _split_by_words(words, start, end, nparts):
    """把词级时间戳切成 nparts 段，让源语言行跟中文行同步显示。"""
    ws = [w for w in (words or []) if w.get("w", "").strip()]
    if not ws or nparts <= 1:
        return [(start, end, ws)]
    total = max(0.001, ws[-1]["e"] - ws[0]["s"])
    per = total / float(nparts)
    out, idx = [], 0
    for i in range(nparts):
        a = ws[0]["s"] + per * i
        e = ws[0]["s"] + per * (i + 1)
        chunk = []
        while idx < len(ws) and ws[idx]["e"] <= e:
            chunk.append(ws[idx])
            idx += 1
        if not chunk and idx < len(ws):
            chunk = [ws[idx]]
            idx += 1
        if not chunk:
            break
        out.append((chunk[0]["s"], chunk[-1]["e"], chunk))
    return out


def write_ass(segs, path, width=1920, height=1080, bilingual=True,
              karaoke=True, zh_only=False, split_long=False, max_chars=30):
    """
    写 ASS。
      bilingual=True  → 上行源语言原文(SRC) + 下行中文(ZH)
      zh_only=True    → 只出中文(ZH)一行
      split_long=True → 译文超长时**切成多条显示**（内容不丢，单行不溢出）
    样式见 ASS_HEAD 后的配色说明：中文 = 青蓝。
    """
    head = ASS_HEAD.format(
        W=width, H=height,
        ES=max(28, int(height * 0.048)),      # 源语言字号随分辨率缩放
        ZS=max(24, int(height * 0.041)),      # 中文略小，符合阅读习惯
    )
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        f.write(head)
        for s in segs:
            if zh_only:
                if split_long:
                    for (a, b, piece) in _split_by_chars(s.zh or s.text, max_chars,
                                                        s.start, s.end):
                        f.write("Dialogue: 0,%s,%s,ZH,,0,0,0,,%s\n" % (ts(a), ts(b), piece))
                        n += 1
                else:
                    f.write("Dialogue: 0,%s,%s,ZH,,0,0,0,,%s\n"
                            % (ts(s.start), ts(s.end), s.zh or s.text))
                    n += 1
                continue
            if s.zh and bilingual and split_long and zh_chars(s.zh) > max_chars:
                zh_pieces = _split_by_chars(s.zh, max_chars, s.start, s.end)
                src_pieces = _split_by_words(s.words, s.start, s.end, len(zh_pieces))
                for i, (a, b, zp) in enumerate(zh_pieces):
                    f.write("Dialogue: 0,%s,%s,ZH,,0,0,0,,%s\n" % (ts(a), ts(b), zp))
                    n += 1
                    if i < len(src_pieces):
                        sa, sb, sw = src_pieces[i]
                        txt = kara(sw, sa, sb) if karaoke else " ".join(
                            w["w"].strip() for w in sw)
                        txt = txt.replace("\n", "\\N")
                        f.write("Dialogue: 0,%s,%s,SRC,,0,0,0,,%s\n" % (ts(sa), ts(sb), txt))
                        n += 1
                continue
            src = kara(s.words, s.start, s.end) if karaoke else s.text
            src = src.replace("\n", "\\N")
            if s.zh and bilingual:
                f.write("Dialogue: 0,%s,%s,ZH,,0,0,0,,%s\n" % (ts(s.start), ts(s.end), s.zh))
                n += 1
            f.write("Dialogue: 0,%s,%s,SRC,,0,0,0,,%s\n" % (ts(s.start), ts(s.end), src))
            n += 1
    # ★ 返回值保持与改动前一致（段数，不是事件数）——本地版行为不能变
    return len(segs)


# ==========================================================================
# 5. 落盘
# ==========================================================================
def save_json(segs, meta, path):
    doc = dict(meta=meta, segs=[asdict(s) for s in segs])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return path


def load_json(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    out = [Seg(**{k: v for k, v in s.items() if k in Seg.__dataclass_fields__})
           for s in d["segs"]]
    return out, d.get("meta", {})


def zh_chars(s):
    return sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
