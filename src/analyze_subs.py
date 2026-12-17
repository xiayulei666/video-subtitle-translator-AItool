# -*- coding: utf-8 -*-
"""分析字幕产物：截断率、字数/时长比、时间轴。

用法: python analyze_subs.py <目录...>
"""
import glob
import json
import os
import sys


def zh_len(t):
    return len([c for c in t if not c.isspace()])


def main():
    for d in sys.argv[1:]:
        print("=" * 70)
        print(d)
        js = glob.glob(os.path.join(d, "*.json"))
        if not js:
            print("  没有 json")
            continue
        with open(js[0], encoding="utf-8") as f:
            data = json.load(f)
        segs = data.get("segs") or data.get("segments") or []
        print("  段数 %d  src_lang=%s  zh_only=%s"
              % (len(segs), data.get("src_lang"), data.get("zh_only")))
        cut = 0
        fb = 0
        rows = []
        for s in segs:
            tr = s.get("zh_tr") or ""
            dur = s.get("end", 0) - s.get("start", 0)
            zl = zh_len(s.get("zh") or "")
            rate = zl / dur if dur > 0 else 0
            if "budget_cut" in tr:
                cut += 1
            if "fallback" in tr:
                fb += 1
            rows.append((s.get("start"), dur, zl, rate, tr, s.get("text"), s.get("zh")))
        print("  被预算截断: %d / %d   翻译失败回退原文: %d" % (cut, len(segs), fb))
        print("  %-8s %-7s %-6s %-7s %s" % ("start", "dur", "字数", "字/秒", "标记"))
        for st, dur, zl, rate, tr, en, zh in rows:
            flag = "TRUNC" if "budget_cut" in tr else ""
            if "fallback" in tr:
                flag = "FALLBACK"
            print("  %-8.2f %-7.2f %-6d %-7.2f %s" % (st, dur, zl, rate, flag))
        # 覆盖率：中文显示总时长 / 语音总时长
        tot_voice = sum(r[1] for r in rows)
        print("  语音总时长 %.1fs" % tot_voice)


if __name__ == "__main__":
    main()
