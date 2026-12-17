# -*- coding: utf-8 -*-
"""
probe_offset_calib.py —— 重新标定字幕时间偏移量

★ 背景（2026-12-12）：
  老代码用常数 DEFAULT_OFFSET=+0.55 把字幕整体往后推，注释写"实测 ASR 偏早"。
  但现在发现：
    1. clean() 里的"补间隙"bug 会把**后面几段**的 start 往前拉 3~7 秒，
       目视标定时看到的"字幕偏早"很可能就是**这个 bug 造成的**，
       于是 +0.55 其实是在补偿 bug，而不是补偿 ASR。
    2. 修掉 bug 后，Whisper 原始 start 相对"实测人声起点"的中位偏差只有 -0.48s
       （即原始时间戳只偏晚 0.48s），用 +0.55 去补等于**又晚了 1 秒**。

本脚本：跨多段素材，用自适应 VAD 找每句的真实发声点，统计原始 start 的偏差中位数。

用法: python probe_offset_calib.py
"""
import json
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C   # noqa: E402

CLIPS = [
    dict(name="GoT 300-420s", video=r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv",
         start=300, dur=120, lang="en"),
    dict(name="GoT 700-820s", video=r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv",
         start=700, dur=120, lang="en"),
    dict(name="日语样片", video=r"D:\samples\sample_ja.mp4",
         start=300, dur=120, lang="ja"),
    dict(name="中文 零号追杀", video=r"D:\百度网盘\115download\零号追杀.国粤双语.2023.HD2160P.DDP2.0.H265.CHS.BT世界网.[www.btsj6.com].mkv",
         start=300, dur=120, lang="zh"),
]

OUT = os.path.join(os.path.dirname(HERE), "out", "offset_calib")


def load_mono(path):
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
        ch = w.getnchannels()
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def build_mask(a, sr):
    hop = int(sr * 0.02)
    n = len(a) // hop
    m = a[: n * hop].reshape(n, hop)
    rms = np.sqrt((m ** 2).mean(axis=1))
    db = np.where(rms > 0, 20 * np.log10(rms), -999.0)
    floor = float(np.percentile(db[db > -900], 20))
    return db > floor + 12.0, hop / float(sr), floor


def onset_of(mask, ft, t_start, back=2.5, fwd=0.6):
    k0 = max(0, int((t_start - back) / ft))
    k1 = min(len(mask), int((t_start + fwd) / ft))
    for j in range(k1 - 1, k0, -1):
        if mask[j] and not mask[j - 1]:
            w = int(0.5 / ft)
            seg = mask[j:min(len(mask), j + w)]
            if len(seg) and seg.mean() > 0.35:
                return j * ft
    return None


def main():
    os.makedirs(OUT, exist_ok=True)
    all_dev = []
    for clip in CLIPS:
        if not os.path.isfile(clip["video"]):
            print("!! 缺素材:", clip["name"], clip["video"])
            continue
        print("=" * 68)
        print(clip["name"])
        wav = os.path.join(OUT, "clip.wav")
        C.extract_audio(clip["video"], wav, start=clip["start"], duration=clip["dur"])
        a, sr = load_mono(wav)
        mask, ft, floor = build_mask(a, sr)
        segs, meta = C.transcribe(wav, clip["lang"])
        devs = []
        for s in segs:
            o = onset_of(mask, ft, s.start)
            if o is not None:
                devs.append(s.start - o)
        if not devs:
            print("  没测到")
            continue
        d = np.array(devs)
        all_dev += list(d)
        print("  段数 %d   本底 %.1f dB" % (len(segs), floor))
        print("  原始 start - 实测发声点:  中位数 %+.2fs  平均 %+.2f  最小 %+.2f  最大 %+.2f"
              % (np.median(d), d.mean(), d.min(), d.max()))
        print("  → 这段素材需要的 offset = %+.2fs" % np.median(d))
    if all_dev:
        d = np.array(all_dev)
        print("=" * 68)
        print("全部素材合计 (%d 句): 中位数 %+.2fs  平均 %+.2f  最小 %+.2f  最大 %+.2f"
              % (len(d), np.median(d), d.mean(), d.min(), d.max()))
        print("→ 全局推荐 offset = %+.2fs" % np.median(d))


if __name__ == "__main__":
    main()
