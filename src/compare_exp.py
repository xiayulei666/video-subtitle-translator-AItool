# -*- coding: utf-8 -*-
"""
compare_exp.py —— 多变体逐条并排对比（读 exp_temp/*_runs.json）

用法：python compare_exp.py G03 GC03 G00 ...
"""
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
OUT = os.path.join(os.path.dirname(HERE), "out", "exp_temp")
CACHE = os.path.join(os.path.dirname(HERE), "out", "exp_tr", "segs_cache.json")


def load_src():
    with open(CACHE, encoding="utf-8") as f:
        return [s["text"] for s in json.load(f)["segs"]]


def main():
    names = sys.argv[1:]
    runs = {}
    for nm in names:
        p = os.path.join(OUT, nm, nm + "_runs.json")
        if not os.path.isfile(p):
            print("缺:", p)
            continue
        with open(p, encoding="utf-8") as f:
            runs[nm] = json.load(f)
    if not runs:
        return
    src = load_src()
    n = min(len(r) for nm in runs for r in runs[nm])

    print("%-14s %-8s %-8s %s" % ("变体", "次数", "稳定率", "总字数(均)"))
    for nm, rs in runs.items():
        same = sum(1 for i in range(n) if len({r[i] for r in rs}) == 1)
        avg = sum(len(r[i]) for r in rs for i in range(n)) / max(1, len(rs))
        print("%-14s %-8d %-8s %.0f" % (nm, len(rs),
                                       "%d/%d" % (same, n), avg))
    print()
    labels = list(runs.keys())
    hdr = "%-4s %-30s" % ("#", "原文")
    for lb in labels:
        hdr += " | %-32s" % lb
    print(hdr)
    for i in range(n):
        row = "%-4d %-30s" % (i, src[i][:28])
        for nm in labels:
            c = Counter(r[i] for r in runs[nm])
            top, cnt = c.most_common(1)[0]
            flag = "" if cnt == len(runs[nm]) else "*"
            row += " | %-32s" % (top.replace("\n", "/")[:30] + flag)
        print(row)
    print()
    print("* = 该变体内部多次运行不一致（标出的是最常见的那次）")


if __name__ == "__main__":
    main()
