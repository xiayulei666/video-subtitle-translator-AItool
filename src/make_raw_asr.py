# -*- coding: utf-8 -*-
"""
make_raw_asr.py —— 生成「ASR 原始时间戳」基准（不过 clean，不修时间轴）

★ 为什么必须有这个：
  out\exp_tr\segs_cache.json 里的时间是**过了 clean()** 的（legacy 补间隙逻辑），
  拿它当「真实语音时长」会自证（自己跟自己比）。
  时间轴到底修没修好，要拿 **Whisper 原始时间戳**当地面真值（ground truth）。

用法：python make_raw_asr.py
产物：out\exp_tr\raw_asr.json
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C          # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "out", "exp_tr")
WAV = os.path.join(OUT, "chunk.wav")
PATH = os.path.join(OUT, "raw_asr.json")

if not os.path.isfile(WAV):
    print("缺少音频:", WAV)
    sys.exit(1)

segs, meta = C.transcribe(WAV, "en")
data = [dict(start=round(s.start, 3), end=round(s.end, 3), text=s.text) for s in segs]
total = sum(s["end"] - s["start"] for s in data)
with open(PATH, "w", encoding="utf-8") as f:
    json.dump(dict(meta=meta, segs=data, speech_total=round(total, 2)), f,
              ensure_ascii=False, indent=1)
print("原始 ASR: %d 段，语音总时长 %.2fs → %s" % (len(data), total, PATH))
