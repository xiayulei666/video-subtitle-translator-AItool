# -*- coding: utf-8 -*-
"""
analyze_dur.py —— 字幕产物「持续时间」体检

判定标准（针对 paul 说的"持续时间不对"）：
  1. 字幕显示时长 vs 真实语音时长（ASR 段长）：比值接近 1 = 准；明显 >1 = 凭空多出
  2. 中文读速（字/秒）：正常口语 3~6 字/秒；<1.2 = 念完还空一大截；
     >8 = 一屏塞不下
  3. 相邻字幕重叠数 / 空隙数
  4. 单行字数（可读性上限 30 字）

用法：python analyze_dur.py <srt 或 json> [更多文件...]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _ts(s):
    s = s.strip().replace(",", ".")
    h, m, rest = s.split(":")
    sec, ms = rest.split(".")
    return int(h) * 3600 + int(m) * 60 + int(sec) + float("0." + ms)


def parse_srt(path):
    with open(path, encoding="utf-8-sig") as f:
        txt = f.read()
    out = []
    for block in txt.replace("\r\n", "\n").strip().split("\n\n"):
        lines = [x for x in block.split("\n") if x.strip()]
        if len(lines) < 2 or "-->" not in lines[1]:
            continue
        a, b = lines[1].split("-->")
        out.append(dict(start=_ts(a.strip()), end=_ts(b.strip()),
                        text="\n".join(lines[2:])))
    return out


def zh_len(t):
    return len([c for c in t if "\u4e00" <= c <= "\u9fff"])


def analyze(path):
    if path.endswith(".json"):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        segs = d["segs"]
        rows = []
        for s in segs:
            zh = s.get("zh") or ""
            rows.append(dict(start=s.get("start", s.get("disp_start")),
                             end=s.get("end", s.get("disp_end")),
                             disp_start=s.get("disp_start", s.get("start")),
                             disp_end=s.get("disp_end", s.get("end")),
                             zh=zh, src=s.get("text", "")))
    else:
        rows = parse_srt(path)
        for r in rows:
            r["disp_start"], r["disp_end"] = r["start"], r["end"]
            r["zh"] = r["text"]

    n = len(rows)
    voice = sum(r["end"] - r["start"] for r in rows)
    disp = sum(r["disp_end"] - r["disp_start"] for r in rows)
    rates = []
    over_long = 0
    for r in rows:
        du = r["disp_end"] - r["disp_start"]
        if du > 0:
            rates.append(zh_len(r["zh"]) / du)
        for line in (r["zh"].split("\n") if r["zh"] else []):
            if zh_len(line) > 30:
                over_long += 1
    ov = sum(1 for i in range(n - 1) if rows[i]["disp_end"] > rows[i + 1]["disp_start"] + 0.01)
    gap = sum(1 for i in range(n - 1) if rows[i + 1]["disp_start"] - rows[i]["disp_end"] > 0.6)
    ratio = disp / voice if voice else 0
    print("== %s" % os.path.basename(path))
    print("   段数 %d | 语音 %.1fs | 显示 %.1fs | 时长比 %.2fx"
          % (n, voice, disp, ratio))
    print("   中文读速 中位 %.2f 字/秒 (min %.2f / max %.2f) | 过短(<1.2) %d 句 | 过长(>8) %d 句"
          % (sorted(rates)[len(rates) // 2], min(rates), max(rates),
             sum(1 for x in rates if x < 1.2), sum(1 for x in rates if x > 8)))
    print("   相邻重叠 %d 处 | 大空隙(>0.6s) %d 处 | 超 30 字的行 %d"
          % (ov, gap, over_long))
    return dict(ratio=ratio, rates=sorted(rates), ov=ov)


if __name__ == "__main__":
    for p in sys.argv[1:]:
        analyze(p)
        print()
