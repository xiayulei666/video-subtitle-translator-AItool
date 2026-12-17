# -*- coding: utf-8 -*-
"""语种检测 + 输出形态判定 探针。

跑法：python src\\probe_lang.py
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402

CASES = [
    ("英文片", r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"),
    ("中文片", r"D:\百度网盘\115download\[蚂蚁仔www.mayizai.com][86版西游记-CCTV4.Journey.To.The.West][25全集][28GB][720P]\[蚂蚁仔www.mayizai.com]CCTV4.Journey.To.The.West.E01.720p.HDTV.x264-MYZ.mkv"),
]


def probe(label, video):
    if not os.path.isfile(video):
        print("[%s] 跳过，文件不存在" % label)
        return
    print("[%s] %s" % (label, os.path.basename(video)))
    t0 = time.time()
    lang, prob, det = C.detect_lang_from_video(video, samples=2, seg_seconds=30.0)
    dt = time.time() - t0
    top3 = det.get("top3", []) if isinstance(det, dict) else []
    print("   检测 = %s (%s)  概率 %.0f%%  耗时 %.1fs"
          % (lang, C.lang_name(lang), prob * 100, dt))
    print("   候选: " + " ".join("%s:%.0f%%" % (t["lang"], t["prob"] * 100) for t in top3))
    for s in det.get("samples", []) if isinstance(det, dict) else []:
        print("     样本 %s → %s" % (s.get("wav"), s.get("lang") or s.get("error")))
    zh_only = C.is_zh(lang)
    print("   → 输出形态: %s"
          % ("只出中文（单语）" if zh_only else "%s + 中文（双语）" % C.lang_name(lang)))
    print()


if __name__ == "__main__":
    for label, v in CASES:
        probe(label, v)
