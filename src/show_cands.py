# -*- coding: utf-8 -*-
"""打印专名候选抽取结果（看有没有漏/多）"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from glossary import collect_candidates   # noqa: E402

CACHE = os.path.join(os.path.dirname(HERE), "out", "exp_tr", "segs_cache.json")
with open(CACHE, encoding="utf-8") as f:
    texts = [s["text"] for s in json.load(f)["segs"]]
for c in collect_candidates(texts):
    print(" -", c)
