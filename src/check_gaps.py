# -*- coding: utf-8 -*-
"""核对：抽样时空的 3 个时间点，是真实无人说话，还是又一个显示 bug。

方法：解析累积 live.ass，算出每条字幕的 [start,end]，看空点是否落在所有字幕的间隙里。
"""
import re

ASS = r"C:\rea-sub\out\rt_verify\live.ass"

def ts(s):
    h, m, rest = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)

spans = []
with open(ASS, encoding="utf-8") as f:
    for ln in f:
        if not ln.startswith("Dialogue:"):
            continue
        p = ln.split(",", 9)
        spans.append((ts(p[1]), ts(p[2]), p[3]))

# 合并重叠（双语两行时间戳相同）
spans.sort()
merged = []
for a, b, _ in spans:
    if merged and a <= merged[-1][1] + 0.01:
        merged[-1][1] = max(merged[-1][1], b)
    else:
        merged.append([a, b])

covered = sum(b - a for a, b in merged)
print("字幕行 %d 行 -> %d 段时间区间" % (len(spans), len(merged)))
print("有台词的总时长 %.1fs" % covered)
print()
for t in (608, 612, 618, 625, 632, 638, 645, 652, 658, 665, 672, 678):
    inside = any(a <= t <= b for a, b in merged)
    near = [(a, b) for a, b in merged if a - 3 <= t <= b + 3]
    print("  t=%3ds %-6s 附近区间: %s"
          % (t, "有" if inside else "空",
             ", ".join("%.2f-%.2f" % (a, b) for a, b in near) or "（±3s 内完全没有字幕）"))

print()
print("=== 全片覆盖 ===")
lo = min(a for a, _ in merged)
hi = max(b for _, b in merged)
print("范围 %.1f - %.1f (%.1fs)" % (lo, hi, hi - lo))
print("有台词 %.1fs / 总 %.1fs = %.1f%%" % (covered, hi - lo, 100.0 * covered / (hi - lo)))
