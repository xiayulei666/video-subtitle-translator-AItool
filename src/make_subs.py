# -*- coding: utf-8 -*-
import os, json
OUT = r"C:\rea-sub\out\got"
segs = json.load(open(os.path.join(OUT,"asr_got.json"), encoding="utf-8"))
BASE, OFF, NSP_TH = 600.0, 0.55, 0.6

def ts(t):
    if t < 0: t = 0.0
    h=int(t//3600); m=int((t%3600)//60); s=t%60
    return "%02d:%02d:%06.3f" % (h, m, s)

def kara(words, st_f, en_f):
    """每个词的高亮时长 = 到下一个词的间隔；最后一个词到句末。"""
    ws = [w for w in words if w["w"].strip()]
    if not ws: return ""
    parts = []
    cur = st_f
    for i, w in enumerate(ws):
        a = max(w["s"]-BASE+OFF, cur)
        nxt = (ws[i+1]["s"]-BASE+OFF) if i+1 < len(ws) else en_f
        dur = max(0.01, min(nxt, en_f) - a)
        parts.append("{\\k%d}" % max(1, int(round(dur*100))))
        parts.append(w["w"].strip() + " ")
    return "".join(parts).strip()

with open(os.path.join(OUT,"asr_en.srt"), "w", encoding="utf-8") as f:
    n=0
    for s in segs:
        if s["nsp"] >= NSP_TH: continue
        n+=1
        f.write("%d\n%s --> %s\n%s\n\n" % (n, ts(s["start"]-BASE+OFF), ts(s["end"]-BASE+OFF), s["text"]))

head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: EN,Arial,52,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,52,1
Style: ZH,Microsoft YaHei,44,&H00D7FF00,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2.4,0,2,60,60,110,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
with open(os.path.join(OUT,"asr_en.ass"), "w", encoding="utf-8") as f:
    f.write(head)
    for s in segs:
        if s["nsp"] >= NSP_TH: continue
        st_f = s["start"]-BASE+OFF; en_f = s["end"]-BASE+OFF
        f.write("Dialogue: 0,%s,%s,EN,,0,0,0,,%s\n" % (ts(st_f), ts(en_f), kara(s["words"], st_f, en_f)))
print("ok: %d 段, 已写入 srt/ass" % n)
print("样例:", kara(segs[1]["words"], segs[1]["start"]-BASE+OFF, segs[1]["end"]-BASE+OFF))
