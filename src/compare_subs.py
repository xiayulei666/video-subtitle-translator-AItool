# -*- coding: utf-8 -*-
"""并排对比两个字幕产物的 中文/原文，并标出时长异常。

用法: python compare_subs.py <目录A> <目录B>
"""
import glob
import json
import os
import sys


def load(d):
    js = glob.glob(os.path.join(d, "*.json"))
    if not js:
        return None
    with open(js[0], encoding="utf-8") as f:
        data = json.load(f)
    segs = data.get("segs") or data.get("segments") or []
    out = []
    for s in segs:
        out.append((s.get("start"), s.get("end"), s.get("text") or "", s.get("zh") or "",
                    s.get("zh_tr") or ""))
    return out


def zh_len(t):
    return len([c for c in t if not c.isspace()])


def main():
    a = load(sys.argv[1])
    b = load(sys.argv[2]) if len(sys.argv) > 2 else None
    print("A =", sys.argv[1])
    print("B =", sys.argv[2] if b else "(无)")
    for i in range(len(a)):
        st, en, en_t, zh_t, tr = a[i]
        dur = en - st
        l = zh_len(zh_t)
        rate = l / dur if dur else 0
        flag = ""
        if l and rate < 1.6:
            flag = "  <<< 中文只占 %.0f%% 的说话时长" % (rate * 100)
        if "budget_cut" in tr:
            flag += "  [截断]"
        print("[%02d] %.2f-%.2f (%.1fs) %d字 %.2f字/秒%s" % (i, st, en, dur, l, rate, flag))
        print("     EN: %s" % en_t)
        print("     ZH: %s" % zh_t)
        if b and i < len(b):
            print("     B : %s   (%s)" % (b[i][3], b[i][4]))
        print()


if __name__ == "__main__":
    main()
