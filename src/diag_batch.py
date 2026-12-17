# -*- coding: utf-8 -*-
"""诊断：抓三步链的原始 LLM 输出，定位行错位是真解析 bug 还是模型本身跑偏。"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C
import subpipe_llm as L

log = C.log

SEG_EN = [
    "you for a fool you've weakened our position you brought discord into our",
    "camp and you did it all behind my back",
    "make sure she's guarded day and night Rob how many men did we send a pursuit",
    "of the Kingslayer 40 your grace send another 40 with our fastest horses Rob",
]
DUR = [5.48, 2.90, 8.28, 5.64]

segs = [C.Seg(start=0, end=d, text=t, nsp=0.1) for t, d in zip(SEG_EN, DUR)]

own, proc = L.start_server(logfile=os.path.join(HERE, "..", "logs", "diag_llm.log"))
try:
    llm = L.LLM(model_name="diag")
    n = len(segs)
    src = L._numbered([s.text for s in segs])
    log("原文:\n" + src)

    log("\n" + "=" * 60 + "\n[步骤1] Translate 原始输出\n" + "=" * 60)
    t1 = llm.chat(L.SYS_T, "把下面 %d 句对白译成中文，每行一句，编号对应：\n\n%s" % (n, src))
    log(repr(t1))
    d1, ok1 = L._parse_numbered(t1, n)
    log("\n-- 解析结果 ok=%s --" % ok1)
    for i, x in enumerate(d1, 1):
        log("  %d. %s" % (i, x))

    log("\n" + "=" * 60 + "\n[步骤2] Reflect 原始输出\n" + "=" * 60)
    t2 = llm.chat(L.SYS_R, "原文：\n%s\n\n译文：\n%s" % (src, L._numbered(d1)))
    log(t2[:800])

    log("\n" + "=" * 60 + "\n[步骤3] Adaptation 原始输出\n" + "=" * 60)
    t3 = llm.chat(L.SYS_A.format(cap=L.MAX_ZH_CHARS),
                  "原文：\n%s\n\n审校意见：\n%s\n\n初译：\n%s" % (src, t2, L._numbered(d1)))
    log(repr(t3))
    d3, ok3 = L._parse_numbered(t3, n)
    log("\n-- 解析结果 ok=%s --" % ok3)
    for i, x in enumerate(d3, 1):
        log("  %d. %s" % (i, x))
finally:
    L.stop_server(proc)
