# -*- coding: utf-8 -*-
"""看 Whisper 的「段边界」和「词级时间戳」差多少 —— 时间轴到底该信谁。

用法: python probe_wordtime.py <wav> <语种>
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C   # noqa: E402


def main():
    wav = sys.argv[1]
    lang = sys.argv[2] if len(sys.argv) > 2 else "en"
    segs, meta = C.transcribe(wav, lang)
    print("%-4s %-34s %-16s %-16s %s" % ("#", "文本", "段边界", "词级(首→末)", "差"))
    for i, s in enumerate(segs):
        ws = [w for w in (s.words or []) if w.get("w", "").strip()]
        if not ws:
            print("%-4d %-34s %-16s %-16s" % (i, s.text[:32], "无词级", "-"))
            continue
        w0, w1 = ws[0].get("s"), ws[-1].get("e")
        d0 = w0 - s.start
        d1 = w1 - s.end
        flag = ""
        if abs(d0) > 1.0 or abs(d1) > 1.0:
            flag = "  <<< 偏差大"
        print("%-4d %-34s %-16s %-16s %s%s"
              % (i, s.text[:32],
                 "%.2f-%.2f" % (s.start, s.end),
                 "%.2f-%.2f" % (w0, w1),
                 "%+.2f/%+.2f" % (d0, d1), flag))
        if flag:
            for w in ws:
                print("        %-18s %.2f-%.2f" % (w["w"], w["s"], w["e"]))


if __name__ == "__main__":
    main()
