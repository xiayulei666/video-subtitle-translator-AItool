# -*- coding: utf-8 -*-
"""
exp_stability.py —— 重复实验：区分「真实改进」和「单次随机波动」

同一个配置跑 N 次，看每条译文是否稳定；再对比两套配置的稳定差异。

用法: python exp_stability.py <标签> <N> <额外参数...>
  例: python exp_stability.py new 3
      python exp_stability.py old 3 --no-context --no-glossary --zh-cut
"""
import json
import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.dirname(HERE)
OUT = os.path.join(WS, "out", "stability")
VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
MODEL = r"C:\AI\llama.cpp\model\qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf"


def run(tag, i, extra):
    d = os.path.join(OUT, "%s_%d" % (tag, i))
    os.makedirs(d, exist_ok=True)
    cmd = [sys.executable, os.path.join(HERE, "run_subpipe.py"), VIDEO,
           "--start", "300", "--dur", "120", "--lang", "en",
           "--out", d, "--model", MODEL, "--out-suffix", "_bi"] + extra
    subprocess.run(cmd, capture_output=True)
    js = [f for f in os.listdir(d) if f.endswith(".json")]
    if not js:
        return None
    with open(os.path.join(d, js[0]), encoding="utf-8") as f:
        return json.load(f).get("segs")


def main():
    tag = sys.argv[1]
    n = int(sys.argv[2])
    extra = sys.argv[3:]
    res = []
    for i in range(1, n + 1):
        segs = run(tag, i, extra)
        if segs:
            res.append([s.get("zh") or "" for s in segs])
            print("  %s #%d 完成" % (tag, i))
    if not res:
        print("没有结果")
        return
    m = min(len(r) for r in res)
    print()
    print("%-4s %-6s %-46s %s" % ("#", "稳定", "最常见译文", "出现次数/变体数"))
    stable_same = 0
    for i in range(m):
        vs = [r[i] for r in res]
        cnt = Counter(vs)
        top, ntop = cnt.most_common(1)[0]
        mark = "✓" if ntop == len(vs) else "✗"
        if ntop == len(vs):
            stable_same += 1
        alts = " | ".join("%s×%d" % (k.replace("\n", "/")[:34], v)
                          for k, v in cnt.most_common(3))
        print("%-4d %-6s %s" % (i, mark, alts))
    print()
    print("%s: %d/%d 条在 %d 次运行里完全一致 (%.0f%%)"
          % (tag, stable_same, m, len(res), 100.0 * stable_same / m))
    with open(os.path.join(OUT, tag + "_runs.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
