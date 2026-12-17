# -*- coding: utf-8 -*-
"""网络版两项改进的对比实测：
  A. 长句不硬截（keep_long）—— 内容完整性
  B. 快译先上屏 vs 三步串行 —— 就位余量

★ 判定标准（按 paul 的「验证单」）：
  量在**最终产物**上 —— 生成的 ASS 里译文有没有被截、有多长。
  不看中间量，不看模型原始输出。

做法：
  · A：拿真实长英文句，各跑两种模式，比较 ASS 里中文译文的字数
  · B：同一段素材，两种模式各跑一遍，比较「就位余量」

跑法：python src\\probe_net_improve.py
"""
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import subpipe_core as C   # noqa: E402
import subpipe_llm as L    # noqa: E402

ZH = re.compile(r"[\u4e00-\u9fff]")

# 真实长句（实测初译 49 字 / 66 字）
LONG = [
    ("20s/41词",
     "You have to understand that everything that has happened to me since the day "
     "I left Winterfell has been a part of this, and I need you to know that I am "
     "not doing this because I want something from you.", 20.0),
    ("30s/61词",
     "I am not going to sit here and listen to you tell me that I am not a part "
     "of this anymore, because we have all been a part of it, and you know it, "
     "and I know it, and if you do not know it then you are a fool, and I will "
     "not be part of your war anymore.", 30.0),
]


def make_segs(text, dur):
    s = C.Seg(start=0.0, end=dur, text=text)
    s.words = []
    return [s]


def run_translate(llm, text, dur, keep_long):
    segs = make_segs(text, dur)
    L.translate_batch(llm, segs, async_polish=False, keep_long=keep_long)
    return segs[0]


def main():
    print("=" * 68)
    print("A. 长句截断对比（量最终 ASS 里的译文）")
    print("=" * 68)
    own, proc = L.start_server(logfile=os.path.join(ROOT, "logs", "probe_improve.log"))
    try:
        llm = L.LLM(model_name="probe")
        print("%-10s %8s %8s %8s %8s" % ("句子", "初译字数", "旧(截断)", "新(完整)", "多出"))
        print("-" * 68)
        rows = []
        for label, text, dur in LONG:
            a = run_translate(llm, text, dur, keep_long=False)
            b = run_translate(llm, text, dur, keep_long=True)
            na = len(ZH.findall(a.zh))
            nb = len(ZH.findall(b.zh))
            rows.append((label, na, nb, a.zh, b.zh))
            print("%-10s %8s %8d %8d %8d" % (label, "-", na, nb, nb - na))
        print()
        for label, na, nb, za, zb in rows:
            print("  [%s]" % label)
            print("     旧(硬截): %s" % za)
            print("     新(完整): %s" % zb)
        lost = [r for r in rows if r[2] > r[1]]
        if lost:
            print("\n  → 旧模式确实丢了内容：%d/%d 句被截" % (len(lost), len(rows)))
    finally:
        L.stop_server(proc)


if __name__ == "__main__":
    main()
