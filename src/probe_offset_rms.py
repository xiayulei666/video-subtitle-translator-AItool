# -*- coding: utf-8 -*-
"""实测：Whisper 的原始时间戳到底偏早还是偏准？

做法：算出每 20ms 帧的 RMS，用阈值把「人声」和「背景音/静音」分开，
     然后对每一句，找出它**实际发声起点**（该句开始前最后一个高能量帧），
     和 Whisper 给的 start 比较。
     → 差值就是真实需要的 offset。

用法: python probe_offset_rms.py <wav> [语种] [阈值dB]
"""
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C   # noqa: E402


def frame_rms(a, sr, hop_ms=20):
    hop = int(sr * hop_ms / 1000)
    n = len(a) // hop
    if n == 0:
        return [], hop
    m = a[: n * hop].reshape(n, hop)
    rms = np.sqrt((m ** 2).mean(axis=1))
    db = np.where(rms > 0, 20 * np.log10(rms), -999.0)
    return db, hop


def main():
    wav = sys.argv[1]
    lang = sys.argv[2] if len(sys.argv) > 2 else "en"
    thr = float(sys.argv[3]) if len(sys.argv) > 3 else -36.0

    with wave.open(wav, "rb") as w:
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
        ch = w.getnchannels()
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    db, hop = frame_rms(a, sr)
    t = np.arange(len(db)) * hop / sr

    segs, meta = C.transcribe(wav, lang)
    print("人声阈值 %.1f dB   帧长 %dms" % (thr, hop * 1000 // sr))
    print("%-4s %-32s %-14s %-14s %-8s" % ("#", "文本", "Whisper start", "实测发声点", "偏差"))
    deltas = []
    for i, s in enumerate(segs):
        k = int(s.start * sr / hop)
        back = int(3.0 * sr / hop)
        lo = max(0, k - back)
        idx = None
        for j in range(k - 1, lo - 1, -1):
            if db[j] > thr:
                idx = j
                break
        if idx is None:
            print("%-4d %-32s %-14.2f %-14s" % (i, s.text[:30], s.start, "没找到"))
            continue
        onset = t[idx]
        d = s.start - onset
        deltas.append(d)
        print("%-4d %-32s %-14.2f %-14.2f %+-7.2f%s"
              % (i, s.text[:30], s.start, onset, d,
                 "   <<< 偏早" if d > 0.8 else ""))
    if deltas:
        ds = np.array(deltas)
        print()
        print("偏差统计: 中位数 %+.2fs  平均 %+.2fs  最小 %+.2f  最大 %+.2f"
              % (np.median(ds), ds.mean(), ds.min(), ds.max()))
        print("→ 需要的 offset 中位数 = %+.2fs（正数=Whisper 偏早，要往后推）"
              % np.median(ds))


if __name__ == "__main__":
    main()
