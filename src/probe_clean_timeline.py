# -*- coding: utf-8 -*-
"""定位 clean() 到底把时间轴改成了什么样：清洗前 vs 清洗后，逐段对比。

用法: python probe_clean_timeline.py <wav> [语种]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C   # noqa: E402


def main():
    wav = sys.argv[1]
    lang = sys.argv[2] if len(sys.argv) > 2 else "en"
    raw, meta = C.transcribe(wav, lang)
    print("原始 %d 段" % len(raw))
    print("%-4s %-34s %-16s" % ("#", "文本", "原始区间"))
    for i, s in enumerate(raw):
        print("%-4d %-34s %-16s" % (i, s.text[:32], "%.2f-%.2f" % (s.start, s.end)))
    print()
    cleaned, cstat = C.clean(raw, offset=C.DEFAULT_OFFSET, verbose=False)
    print("清洗后 %d 段（clean 统计: %s）" % (len(cleaned), cstat))
    print("%-4s %-34s %-16s %-10s %s" % ("#", "文本", "清洗后区间", "start偏移", "end偏移"))
    # 清洗后可能合并了段，按文本首词对齐到原始段
    for i, s in enumerate(cleaned):
        # 找原始里最像的一段
        best = None
        for r in raw:
            if r.text.strip()[:12] and r.text.strip()[:12] in s.text:
                best = r
                break
        if best is None:
            print("%-4d %-34s %-16s" % (i, s.text[:32], "%.2f-%.2f" % (s.start, s.end)))
            continue
        d0 = s.start - (best.start + C.DEFAULT_OFFSET)
        d1 = s.end - (best.end + C.DEFAULT_OFFSET)
        flag = ""
        if abs(d0) > 0.3 or abs(d1) > 0.3:
            flag = "   <<<< 被改动"
        print("%-4d %-34s %-16s %-10.2f %+.2f%s"
              % (i, s.text[:32], "%.2f-%.2f" % (s.start, s.end), d0, d1, flag))


if __name__ == "__main__":
    main()
