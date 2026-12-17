# -*- coding: utf-8 -*-
r"""
analyze_dur2.py —— 字幕「显示时长 vs 真实语音时长」体检（不自证）

★ 为什么重写 analyze_dur.py：
  旧版从 SRT 里同时取「语音」和「显示」两个时间 —— 同一组时间戳，
  比值永远是 1.00x，**循环论证**，不能用来证明时间轴修好了。
  正确做法：**真实语音时长**必须来自 ASR 的原始时间戳
  （out\exp_tr\segs_cache.json 或 run_subpipe 产出的 .json），
  **显示时长**来自最终 SRT，两边独立取。

用法：
  python analyze_dur2.py --asr <segs_cache.json> --srt <a.srt> [--srt <b.srt> ...]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from analyze_dur import parse_srt, zh_len   # noqa: E402


def asr_speech(path):
    """从 ASR 缓存/产物里取真实语音总时长与每句区间。"""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    segs = d["segs"] if isinstance(d, dict) and "segs" in d else d
    out = []
    for s in segs:
        st = s.get("start", s.get("disp_start"))
        en = s.get("end", s.get("disp_end"))
        out.append((float(st), float(en)))
    return out


def report(asr_path, srt_path):
    ref = asr_speech(asr_path)
    speech_total = sum(e - s for s, e in ref)
    rows = parse_srt(srt_path)
    disp_total = sum(r["end"] - r["start"] for r in rows)
    rates = []
    for r in rows:
        du = r["end"] - r["start"]
        zh = r.get("text") or ""
        if du > 0:
            rates.append(zh_len(zh) / du)
    ov = sum(1 for i in range(len(rows) - 1)
             if rows[i]["end"] > rows[i + 1]["start"] + 0.01)
    print("== %s" % os.path.basename(srt_path))
    print("   ASR 真实语音总时长 %.1fs（来源 %s）" % (speech_total, os.path.basename(asr_path)))
    print("   字幕显示总时长   %.1fs  → 倍数 %.2fx"
          % (disp_total, disp_total / speech_total if speech_total else 0))
    if rates:
        rs = sorted(rates)
        print("   中文读速 中位 %.2f 字/秒 (min %.2f / max %.2f) | 过短(<1.2) %d 句 | 过长(>8) %d 句"
              % (rs[len(rs) // 2], rs[0], rs[-1],
                 sum(1 for x in rs if x < 1.2), sum(1 for x in rs if x > 8)))
    print("   相邻字幕重叠 %d 处 | 段数 %d" % (ov, len(rows)))
    return dict(speech=speech_total, disp=disp_total)


def main():
    asr_path = None
    srt_paths = []
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--asr":
            asr_path = args[i + 1]
            i += 2
        elif args[i].startswith("--srt="):
            srt_paths.append(args[i][6:])
            i += 1
        elif args[i] == "--srt":
            srt_paths.append(args[i + 1])
            i += 2
        else:
            srt_paths.append(args[i])
            i += 1
    if not asr_path or not srt_paths:
        print("用法: python analyze_dur2.py --asr <segs_cache.json> --srt <a.srt> [...]")
        return
    for p in srt_paths:
        report(asr_path, p)
        print()


if __name__ == "__main__":
    main()
