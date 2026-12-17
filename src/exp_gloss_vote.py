# -*- coding: utf-8 -*-
"""
exp_gloss_vote.py —— 专名表「多次生成投票」实验

★ 动机（2026-12-12 实测）：
  glossary.build_glossary() 是**一次 LLM 调用**出来的，同样带采样随机性。
  实测同一份原文、同一模型，两次生成的表不一样：
      第 1 次：Winterfell→临冬城, Lord of Bones→骸骨之主
      第 2 次：Winterfell→冬堡  , Lord of Bones→骸骨之王
  → "冬堡" 这种不自然/不统一的译名会直接进提示词，把整片字幕带偏。

★ 要验的假设：
  同一个词在 N 次独立生成里，**多数票**的译名比单次生成更稳定、更接近公认译法。

用法：python exp_gloss_vote.py [次数]
"""
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C          # noqa: E402
import subpipe_llm as L           # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "out", "exp_temp")
CACHE = os.path.join(os.path.dirname(HERE), "out", "exp_tr", "segs_cache.json")
MODEL = r"C:\AI\llama.cpp\model\qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf"


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    with open(CACHE, encoding="utf-8") as f:
        data = json.load(f)["segs"]
    segs = [C.Seg(start=s["start"], end=s["end"], text=s["text"]) for s in data]

    from glossary import build_glossary
    own, proc = L.start_server(model=MODEL, url=L.DEFAULT_URL)
    try:
        llm = L.LLM(url=L.DEFAULT_URL)
        tables = []
        for i in range(n):
            g = build_glossary(llm, segs)
            tables.append(g)
            print("第 %d 次: %s" % (i + 1, ", ".join("%s→%s" % kv for kv in g.items())))
    finally:
        L.stop_server(proc)

    print()
    keys = sorted({k for t in tables for k in t})
    print("%-18s %s" % ("词", "各次生成（次数）"))
    vote = {}
    for k in keys:
        c = Counter(t.get(k, "") for t in tables if t.get(k))
        if not c:
            continue
        top, cnt = c.most_common(1)[0]
        vote[k] = top
        print("%-18s %-40s → 多数票 %s (%d/%d)"
              % (k, " | ".join("%s×%d" % (kk[:12], vv) for kk, vv in c.most_common()),
                 top, cnt, n))
    # 一致性：两个词在所有次里译名都一样的比例
    same = sum(1 for k in keys
               if len({t.get(k, "") for t in tables if t.get(k)}) == 1)
    print()
    print("全 %d 次完全一致的词: %d/%d" % (n, same, len(keys)))
    with open(os.path.join(OUT, "gloss_vote.json"), "w", encoding="utf-8") as f:
        json.dump(dict(tables=tables, vote=vote), f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
