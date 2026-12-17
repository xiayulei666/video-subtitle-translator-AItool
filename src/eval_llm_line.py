# -*- coding: utf-8 -*-
import os, json, urllib.request, time, difflib, subprocess
OUT = r"C:\rea-sub\out"
B = "http://127.0.0.1:8081/v1/chat/completions"
def ask(u, temp=0.0, max_tokens=120):
    body = dict(model="q", messages=[dict(role="user", content=u)], temperature=temp,
                max_tokens=max_tokens, chat_template_kwargs=dict(enable_thinking=False))
    req = urllib.request.Request(B, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()

# ---- 逐句同音字纠正 ----
segs = json.load(open(os.path.join(OUT,"asr_best.json"), encoding="utf-8"))
real = [s for s in segs if 84 <= s["start"] <= 145]
print("待纠正 %d 句（天庭对话场）\n" % len(real))
fixed = []
t0=time.time()
for s in real:
    q = ("这是一句由语音识别自动转写的中文影视对白，可能含同音错字。\n"
         "请只输出修正后的这一句，不要解释、不要加引号、不要增删信息：\n" + s["text"])
    a = ask(q).replace("「","").replace("」","").strip()
    fixed.append((s, a))
    print("  %-26s -> %s" % (s["text"], a))
print("逐句耗时 %.1fs (%.2fs/句)" % (time.time()-t0, (time.time()-t0)/len(real)))

REF = "下界何声响臣等不知千里眼顺风耳臣在速去察看明白遵旨陛下臣等奉旨观听原来下界山峰崩裂化出一个石猴为此响震天宇哦是个石猴啊不必管它"
def cer(ref, hyp):
    ref="".join(c for c in ref if not c.isspace()); hyp="".join(c for c in hyp if not c.isspace())
    sm=difflib.SequenceMatcher(None, ref, hyp, autojunk=False); S=D=I=0
    for tg,i1,i2,j1,j2 in sm.get_opcodes():
        if tg=="replace": S+=max(i2-i1,j2-j1); D+=max(0,i2-i1-j2); I+=max(0,j2-j1-i2)
        elif tg=="delete": D+=i2-i1
        elif tg=="insert": I+=j2-j1
    return (S+D+I)/len(ref)*100
before = "".join(s["text"] for s in real)
after  = "".join(a for _,a in fixed)
print("\nCER 纠正前 %.2f%%  ->  纠正后 %.2f%%" % (cer(REF,before), cer(REF,after)))
print("纠正后全文: %s" % after)

# ---- 核实「字幕志愿者」是不是真配音 ----
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\百度网盘\115download\[蚂蚁仔www.mayizai.com][86版西游记-CCTV4.Journey.To.The.West][25全集][28GB][720P]\[蚂蚁仔www.mayizai.com]CCTV4.Journey.To.The.West.E01.720p.HDTV.x264-MYZ.mkv"
for tsec in [11, 39]:
    p = os.path.join(OUT,"frames","credit%02d.jpg" % tsec)
    subprocess.run([FFM,"-y","-v","error","-ss",str(tsec),"-i",SRC,"-frames:v","1","-vf","scale=560:-1","-q:v","3",p], check=True)
    print("frame ->", p)
