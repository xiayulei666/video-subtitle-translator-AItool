# -*- coding: utf-8 -*-
"""
probe_timeline_ab.py —— 时间轴 A/B：老逻辑 vs 新逻辑

判定指标（用最终产物上的东西）：
  每句字幕的 start 相对「实测人声起点」的偏差分布
    老逻辑：部分段被往前拉 3~7 秒 → 偏差巨大负值（字幕早于声音）
    新逻辑：保持真实时间轴 + 小间隙填充 → 偏差应该很小

用法: python probe_timeline_ab.py
"""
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
    dict(name="中文 零号追杀", video=r"D:\百度网盘\115download\零号追杀.国粤双语.2023.HD2160P.DDP2.0.H265.CHS.BT世界网.[www.btsj6.com].mkv",
         start=300, dur=120, lang="zh"),
]

OUT = os.path.join(os.path.dirname(HERE), "out", "timeline_ab")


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
    return db > floor + 12.0, hop / float(sr)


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


def stats(name, devs):
    if not devs:
        print("    %-8s 无数据" % name)
        return
    d = np.array(devs)
    bad = int((np.abs(d) > 0.8).sum())
    print("    %-8s 中位数 %+.2f  平均 %+.2f  最小 %+.2f  最大 %+.2f  |偏差|>0.8s: %d/%d"
          % (name, np.median(d), d.mean(), d.min(), d.max(), bad, len(d)))


def main():
    os.makedirs(OUT, exist_ok=True)
    all_legacy, all_fixed = [], []
    for clip in CLIPS:
        if not os.path.isfile(clip["video"]):
            print("!! 缺素材:", clip["name"])
            continue
        print("=" * 70)
        print(clip["name"])
        wav = os.path.join(OUT, "clip.wav")
        C.extract_audio(clip["video"], wav, start=clip["start"], duration=clip["dur"])
        a, sr = load_mono(wav)
        mask, ft = build_mask(a, sr)
        raw, meta = C.transcribe(wav, clip["lang"])

        # 老逻辑：SUBT_TIMELINE=legacy + 原来的 +0.55
        os.environ["SUBT_TIMELINE"] = "legacy"
        segs_l, _ = C.clean([C.Seg(start=s.start, end=s.end, text=s.text.strip(),
                                    nsp=s.nsp, alp=s.alp, words=list(s.words or []))
                              for s in raw], offset=0.55, verbose=False)
        # 新逻辑：fixed + 同样的 +0.55（只改时间轴修bug，别的都不动）
        os.environ["SUBT_TIMELINE"] = "fixed"
        segs_f, _ = C.clean([C.Seg(start=s.start, end=s.end, text=s.text.strip(),
                                    nsp=s.nsp, alp=s.alp, words=list(s.words or []))
                              for s in raw], offset=0.55, verbose=False)

        dl, df = [], []
        for s in segs_l:
            o = onset_of(mask, ft, s.start)
            if o is not None:
                dl.append(s.start - o)
        for s in segs_f:
            o = onset_of(mask, ft, s.start)
            if o is not None:
                df.append(s.start - o)
        stats("老逻辑", dl)
        stats("新逻辑", df)
        all_legacy += dl
        all_fixed += df

        # 最离谱的几句
        worst = sorted(zip(segs_l, dl), key=lambda x: x[1])[:3]
        for s, d in worst:
            print("      老逻辑最离谱: %-30s start=%.2f 偏差 %+.2f"
                  % (s.text[:28], s.start, d))
    print("=" * 70)
    print("合计 (%d 句)" % len(all_legacy))
    stats("老逻辑", all_legacy)
    stats("新逻辑", all_fixed)


if __name__ == "__main__":
    main()
