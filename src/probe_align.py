# -*- coding: utf-8 -*-
"""验证 align_onset：吸附前后，每句起点跟「实测发声点」的偏差变化。

用法: python probe_align.py <wav> [语种]
"""
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C      # noqa: E402
from align_onset import snap_to_audio, _load_wav_mono, _frames  # noqa: E402


def onset_of(mask, t_arr, ft, t_start, back=2.5, fwd=0.6):
    """独立于 align_onset 的复核：找句起点附近最后一个「静音→人声」上升沿。"""
    k0 = max(0, int((t_start - back) / ft))
    k1 = min(len(mask), int((t_start + fwd) / ft))
    for j in range(k1 - 1, k0, -1):
        if mask[j] and not mask[j - 1]:
            w = int(0.5 / ft)
            seg = mask[j:min(len(mask), j + w)]
            if len(seg) and seg.mean() > 0.35:
                return t_arr[j]
    return None


def main():
    wav = sys.argv[1]
    lang = sys.argv[2] if len(sys.argv) > 2 else "en"

    raw, meta = C.transcribe(wav, lang)
    segs = [C.Seg(start=s.start, end=s.end, text=s.text.strip(),
                  nsp=getattr(s, "nsp", 0.0), alp=getattr(s, "alp", 0.0),
                  words=list(s.words or []))
            for s in raw]

    a, sr = _load_wav_mono(wav)
    rms, hop = _frames(a, sr)
    db = np.where(rms > 0, 20 * np.log10(rms), -999.0)
    floor = float(np.percentile(db[db > -900], 20))
    mask = db > floor + 12.0
    ft = hop / float(sr)
    t_arr = np.arange(len(mask)) * ft

    # 吸附前
    before = []
    for s in segs:
        o = onset_of(mask, t_arr, ft, s.start)
        if o is not None:
            before.append(s.start - o)
    # 吸附
    segs2, stats = snap_to_audio(segs, wav)
    after = []
    for s in segs2:
        o = onset_of(mask, t_arr, ft, s.start)
        if o is not None:
            after.append(s.start - o)

    def stat(name, arr):
        if not arr:
            print("%s: 无数据" % name)
            return
        a2 = np.array(arr)
        print("%s: 中位数 %+.2fs  平均 %+.2f  最小 %+.2f  最大 %+.2f  |偏差|>0.8s 的有 %d/%d"
              % (name, np.median(a2), a2.mean(), a2.min(), a2.max(),
                 int((np.abs(a2) > 0.8).sum()), len(a2)))

    print("本底 %.1f dB" % floor)
    stat("吸附前 start 与实测发声点的偏差", before)
    stat("吸附后 start 与实测发声点的偏差", after)
    print()
    print("%-4s %-30s %-14s %-14s %-8s %-8s" % ("#", "文本", "原始区间", "吸附后", "Δstart", "Δend"))
    for i, st in enumerate(stats):
        print("%-4d %-30s %-14s %-14s %+-8.2f %+-8.2f"
              % (i, st["text"][:28], "%.2f-%.2f" % (st["old_s"], st["old_e"]),
                 "%.2f-%.2f" % (st["new_s"], st["new_e"]), st["ds"], st["de"]))


if __name__ == "__main__":
    main()
