# -*- coding: utf-8 -*-
"""把多个变体的译文并排打印出来，逐条对比。

用法: python compare_variants.py <变体名> [<变体名> ...] [--only 0,3,7]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "out", "exp_tr")


def load(name):
    p = os.path.join(OUT, name, name + ".json")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)["segs"]


def main():
    args = [a for a in sys.argv[1:]]
    only = None
    if "--only" in args:
        i = args.index("--only")
        only = set(int(x) for x in args[i + 1].split(","))
        args = args[:i]
    vs = [(n, load(n)) for n in args]
    vs = [(n, s) for n, s in vs if s]
    if not vs:
        print("没有可比的变体")
        return
    n_seg = len(vs[0][1])
    for i in range(n_seg):
        if only is not None and i not in only:
            continue
        st = vs[0][1][i]["start"]
        en = vs[0][1][i]["end"]
        print("[%02d] %.2f-%.2f (%.1fs)" % (i, st, en, en - st))
        print("  EN: %s" % vs[0][1][i]["text"])
        for n, s in vs:
            z = s[i].get("zh") or ""
            d = s[i]["disp_end"] - s[i]["disp_start"]
            print("  %-18s %-42s [显示 %.1fs]" % (n, z, d))
        print()


if __name__ == "__main__":
    main()
