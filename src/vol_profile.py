# -*- coding: utf-8 -*-
"""看某段时间轴上的音量分布，找 ASR 时间戳异常（长静音 / 语音稀疏）。

用法: python vol_profile.py <wav> <起秒> <止秒> [步长]
"""
import sys
import wave

import numpy as np


def main():
    wav = sys.argv[1]
    t0 = float(sys.argv[2])
    t1 = float(sys.argv[3])
    step = float(sys.argv[4]) if len(sys.argv) > 4 else 0.25
    with wave.open(wav, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if w.getnchannels() > 1:
        a = a.reshape(-1, w.getnchannels()).mean(axis=1)
    print("wav %s  sr=%d  时长=%.2fs" % (wav, sr, len(a) / sr))
    i = int(t0 * sr)
    j = min(len(a), int(t1 * sr))
    print("%-9s %-9s %s" % ("起", "止", "RMS(dB)"))
    while i < j:
        k = min(j, i + int(step * sr))
        seg = a[i:k]
        rms = float(np.sqrt((seg ** 2).mean())) if len(seg) else 0.0
        db = -999.0 if rms <= 0 else 20 * np.log10(rms)
        bar = "#" * max(0, int((db + 60) / 1.2)) if db > -60 else ""
        print("%-9.2f %-9.2f %7.1f  %s" % (i / sr, k / sr, db, bar))
        i = k


if __name__ == "__main__":
    main()
