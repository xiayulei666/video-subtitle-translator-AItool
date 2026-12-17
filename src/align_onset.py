# -*- coding: utf-8 -*-
"""
align_onset.py —— 按音频能量把每句字幕的起止时间吸附到真实发声点

★ 为什么需要这一层（2026-12-12 实测结论）：
  Whisper 给的时间戳**偏早**，而且偏差**不是常数**：
      GoT 300-420s 素材，30 句的实测偏差
        中位数 +0.74s   平均 +0.98s   最小 +0.02   最大 +2.68
      前半段（0-65s）偏早 1.5~2.7s，后半段（69-114s）只偏早 0.1~0.8s。
  现有代码用一个常数 DEFAULT_OFFSET=0.55 补偿 → 前半段还是早，后半段反而晚。
  词级时间戳跟段级一致（±0.24s），所以换用词级**解决不了**。
  → 只能从**音频侧**校正：把每句的起止点吸附到真实的人声边界。

原理：
  1. 20ms 一帧算 RMS
  2. 用「相对本底噪声的阈值」判人声（自���应配乐/安静场景，不写死 dB）
  3. 每个 ASR 段：在 [start-2.5s, start+0.6s] 里找**最后一个语音上升沿**作为新 start；
     在 [end-0.6s, end+2.5s] 里找**最后一个语音结束点**作为新 end
  4. 找不到明确边界就**保持原值**（保守，宁可不动也不搞错）

用法:
  from align_onset import snap_to_audio
  segs = snap_to_audio(segs, wav_path)
"""
import wave

import numpy as np


def _load_wav_mono(path):
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
        ch = w.getnchannels()
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def _frames(a, sr, hop_ms=20):
    hop = int(sr * hop_ms / 1000)
    n = len(a) // hop
    if n == 0:
        return np.array([]), hop
    m = a[: n * hop].reshape(n, hop)
    rms = np.sqrt((m ** 2).mean(axis=1))
    return rms, hop


def _speech_mask(db, floor_db):
    """高于本底 12dB 算人声。"""
    return db > floor_db + 12.0


def snap_to_audio(segs, wav_path, floor_db=None, hop_ms=20,
                  back=2.5, fwd=0.6, tail=2.5, tail_back=0.6,
                  dry=False):
    """把每句的 start/end 吸附到真实发声点。segs 需有 .start/.end/.text。

    返回 (segs, stats)；stats 里有每句的调整量，便于验收。
    """
    a, sr = _load_wav_mono(wav_path)
    rms, hop = _frames(a, sr, hop_ms)
    if len(rms) == 0:
        return segs, []
    db = np.where(rms > 0, 20 * np.log10(rms), -999.0)
    if floor_db is None:
        # 本底：用 20 分位数近似（安静段/配乐段的中位能量）
        floor_db = float(np.percentile(db[db > -900], 20))
    mask = _speech_mask(db, floor_db)
    ft = hop / float(sr)

    stats = []
    for s in segs:
        old_s, old_e = s.start, s.end
        new_s, new_e = old_s, old_e

        # ---- start：往前找最后一个「上升沿」 ----
        k0 = max(0, int((old_s - back) / ft))
        k1 = min(len(mask), int((old_s + fwd) / ft))
        if k1 > k0:
            # 找最后一个 静音→人声 的跃变
            edge = None
            for j in range(k1 - 1, k0, -1):
                if mask[j] and not mask[j - 1]:
                    edge = j
                    break
            if edge is not None:
                cand = edge * ft
                # 只接受「在原起点之前 2.5s 内、且之后一直有人声」的候选
                if cand <= old_s + fwd:
                    # 确认往后 0.5s 内人声占比够高（避免误吸到一串噪声）
                    w = int(0.5 / ft)
                    seg = mask[edge:min(len(mask), edge + w)]
                    if len(seg) and seg.mean() > 0.35:
                        new_s = cand

        # ---- end：往后找最后一个「人声结束点」 ----
        j1 = max(0, int((old_e - tail_back) / ft))
        j2 = min(len(mask), int((old_e + tail) / ft))
        if j2 > j1:
            end_edge = None
            for j in range(j1, j2 - 1):
                if mask[j] and not mask[j + 1]:
                    end_edge = j
            if end_edge is not None:
                cand = (end_edge + 1) * ft
                # 确认这之前 0.5s 是连着的人声
                w = int(0.5 / ft)
                seg = mask[max(0, end_edge - w + 1):end_edge + 1]
                if len(seg) and seg.mean() > 0.35:
                    new_e = max(new_s + 0.15, cand)

        s.start = round(new_s, 3)
        s.end = round(max(new_e, new_s + 0.12), 3)
        stats.append(dict(text=s.text, old_s=old_s, old_e=old_e,
                          new_s=s.start, new_e=s.end,
                          ds=round(new_s - old_s, 3),
                          de=round(new_e - old_e, 3)))
    if not dry:
        pass
    return segs, stats
