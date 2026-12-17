# -*- coding: utf-8 -*-
"""
exp_temp.py —— 翻译层「稳定性 / 采样温度 / 定稿字数上限」实验台

★ 为什么需要这个台子（2026-12-12 实测）：
  新管线跑 3 次，28 句里只有 **2 句完全一致（7%）**。
  → 之前所有"单次跑出来更好/更差"的结论都不可信。
  → 必须把 ASR 固定（缓存），只换翻译层的少数变量，重复跑多次看**逐条共识**。

  可调变量：
    temp      —— LLM 采样温度（当前生产默认 0.3 = 随机采样）
    adapt_cap —— 定稿阶段提示词里的单行字数上限（当前默认 30）
    ctx       —— 是否带上下文
    gloss     —— 是否注入专名表
    nocut     —— 是否不截断

用法：
  python exp_temp.py --glossary          # 只生成并缓存专名表
  python exp_temp.py --run <变体> <N次>   # 跑某个变体 N 次
  python exp_temp.py --all                # 跑全部变体
  python exp_temp.py --report             # 汇总
"""
import argparse
import json
import os
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C          # noqa: E402
import subpipe_llm as L           # noqa: E402

WS = os.path.dirname(HERE)
OUT = os.path.join(WS, "out", "exp_temp")
CACHE = os.path.join(os.path.dirname(HERE), "out", "exp_tr", "segs_cache.json")
GLOSS_CACHE = os.path.join(OUT, "glossary.json")
MODEL = r"C:\AI\llama.cpp\model\qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf"

# 变体定义：只动翻译层的这几个旋钮
# ★ 2026-12-12 改成**单因子**设计（上一版 old/new 对照把三个改动混在一起，
#   结论无效）：
#     专名表 gloss  —— 锁死译名
#     上下文   ctx  —— 前后各 1 句
#     温度     temp —— 0.3 采样 / 0 贪心
#   固定项：不截断(nocut)、三步链、三批粒度 max_n=6（与生产一致）
VARIANTS = {
    # 专名表，不带上下文，采样温度 0.3（= 老语义 + 专名表）
    "G03":      dict(temp=0.3, adapt_cap=None, ctx=False, gloss=True,  nocut=True),
    # 专名表 + 上下文，采样温度 0.3（= 上一轮"新管线"）
    "GC03":     dict(temp=0.3, adapt_cap=None, ctx=True,  gloss=True,  nocut=True),
    # 专名表，不带上下文，贪心解码
    "G00":      dict(temp=0.0, adapt_cap=None, ctx=False, gloss=True,  nocut=True),
    # 专名表 + 上下文，贪心解码
    "GC00":     dict(temp=0.0, adapt_cap=None, ctx=True,  gloss=True,  nocut=True),
    # 什么都不加，贪心解码（≈ 老语义 + 贪心）
    "B00":      dict(temp=0.0, adapt_cap=None, ctx=False, gloss=False, nocut=True),
    # 贪心 + 上下文 + 专名表 + 定稿上限放宽到 120
    "GC00cap":  dict(temp=0.0, adapt_cap=120,   ctx=True,  gloss=True,  nocut=True),
}


def load_segs():
    with open(CACHE, encoding="utf-8") as f:
        data = json.load(f)["segs"]
    return [C.Seg(start=s["start"], end=s["end"], text=s["text"]) for s in data]


def build_glossary_cached(llm, segs):
    if os.path.isfile(GLOSS_CACHE):
        with open(GLOSS_CACHE, encoding="utf-8") as f:
            return json.load(f)
    from glossary import build_glossary
    g = build_glossary(llm, segs)
    os.makedirs(OUT, exist_ok=True)
    with open(GLOSS_CACHE, "w", encoding="utf-8") as f:
        json.dump(g, f, ensure_ascii=False, indent=1)
    print("  专名表已缓存: %d 条" % len(g))
    return g


def pack(segs, n_max=6):
    """按生产口径分批（run_subpipe.pack_batches max_n=6）。"""
    return [segs[i:i + n_max] for i in range(0, len(segs), n_max)]


def run_variant(name, cfg, segs, glossary, reps):
    out_dir = os.path.join(OUT, name)
    os.makedirs(out_dir, exist_ok=True)
    runs = []
    for r in range(1, reps + 1):
        work = [C.Seg(s.start, s.end, s.text) for s in segs]
        llm = L.LLM(url=L.DEFAULT_URL, temperature=cfg["temp"])
        batches = pack(work)
        t0 = time.time()
        for b in batches:
            L.translate_batch(llm, b, three_step=True,
                               use_context=cfg["ctx"], all_segs=work,
                               glossary=glossary if cfg["gloss"] else None,
                               no_cut=cfg["nocut"], adapt_cap=cfg["adapt_cap"])
        runs.append([s.zh for s in work])
        print("  %s #%d 完成 (%.1fs)" % (name, r, time.time() - t0))
    with open(os.path.join(out_dir, name + "_runs.json"), "w", encoding="utf-8") as f:
        json.dump(runs, f, ensure_ascii=False, indent=1)
    # 稳定度统计
    m = min(len(x) for x in runs)
    same = 0
    for i in range(m):
        vs = [x[i] for x in runs]
        if len(set(vs)) == 1:
            same += 1
    print("  → %s: %d/%d 条在 %d 次运行中完全一致 (%.0f%%)"
          % (name, same, m, len(runs), 100.0 * same / m))
    return runs


def consensus_table(all_runs, labels):
    """按变体并排打印每条的共识译文。"""
    n = min(len(r) for r in all_runs)
    print()
    hdr = "%-4s %-38s" % ("#", "原文")
    for lb in labels:
        hdr += " | %-38s" % lb
    print(hdr)
    for i in range(n):
        row = "%-4d %-38s" % (i, segs_src[i][:36])
        for r in all_runs:
            c = Counter(x[i] for x in r)
            top, cnt = c.most_common(1)[0]
            mark = "" if cnt == len(r) else "*"
            row += " | %-38s" % (("%s%s" % (top.replace("\n", "/")[:36], mark)))
        print(row)


segs_src = []


def main():
    global segs_src
    ap = argparse.ArgumentParser()
    ap.add_argument("--glossary", action="store_true")
    ap.add_argument("--run", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()

    if a.glossary:
        segs = load_segs()
        own, proc = L.start_server(model=MODEL, url=L.DEFAULT_URL)
        try:
            llm = L.LLM(url=L.DEFAULT_URL)
            build_glossary_cached(llm, segs)
        finally:
            L.stop_server(proc)
        return

    if a.report:
        report()
        return

    names = list(VARIANTS) if a.all else (a.run or [])
    if not names:
        print("指定 --glossary / --run <变体> [次数] / --all / --report")
        return

    segs = load_segs()
    segs_src = [s.text for s in segs]
    os.makedirs(OUT, exist_ok=True)

    own, proc = L.start_server(model=MODEL, url=L.DEFAULT_URL)
    try:
        llm = L.LLM(url=L.DEFAULT_URL)
        gloss = build_glossary_cached(llm, segs)
        if gloss:
            print("  专名表: " + ", ".join("%s→%s" % kv for kv in list(gloss.items())[:8]))
        all_runs, labels = [], []
        for nm in names:
            reps = 3
            if a.run and nm in a.run and len(a.run) > 1:
                try:
                    reps = int(a.run[a.run.index(nm) + 1])
                except ValueError:
                    reps = 3
            print("== %s ==" % nm)
            all_runs.append(run_variant(nm, VARIANTS[nm], segs, gloss, reps))
            labels.append(nm)
    finally:
        L.stop_server(proc)

    consensus_table(all_runs, labels)


def report():
    for nm in VARIANTS:
        p = os.path.join(OUT, nm, nm + "_runs.json")
        if not os.path.isfile(p):
            continue
        with open(p, encoding="utf-8") as f:
            runs = json.load(f)
        m = min(len(x) for x in runs)
        same = sum(1 for i in range(m) if len(set(x[i] for x in runs)) == 1)
        tot = sum(len(x[i]) for x in runs for i in range(m)) / max(1, len(runs))
        print("%-12s %d次  稳定 %d/%d (%.0f%%)  平均 %d 字"
              % (nm, len(runs), same, m, 100.0 * same / m, tot))


if __name__ == "__main__":
    main()
