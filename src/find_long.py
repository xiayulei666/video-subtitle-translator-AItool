# -*- coding: utf-8 -*-
"""列出字幕里「读速过快」的句子（中文太长塞不下）"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from analyze_dur import parse_srt, zh_len   # noqa: E402

for p in sys.argv[1:]:
    print("==", os.path.basename(p))
    for r in parse_srt(p):
        du = r["end"] - r["start"]
        zh = r.get("zh") or r.get("text") or ""
        rate = zh_len(zh) / du if du > 0 else 0
        if rate > 6.0 or zh_len(zh) > 30:
            print("   %5.2fs  %4d字  %5.2f字/秒  %s" % (du, zh_len(zh), rate, zh.replace("\n", "/")))
