# -*- coding: utf-8 -*-
import os, json, urllib.request, time, difflib
OUT = r"C:\rea-sub\out"
B = "http://127.0.0.1:8081/v1/chat/completions"
def ask(u, temp=0.0):
    body = dict(model="q", messages=[dict(role="user", content=u)], temperature=temp,
                max_tokens=150, chat_template_kwargs=dict(enable_thinking=False))
    req = urllib.request.Request(B, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()

segs = json.load(open(os.path.join(OUT,"asr_best.json"), encoding="utf-8"))
real = [s["text"] for s in segs if 84 <= s["start"] <= 145]
REF = "下界何声响臣等不知千里眼顺风耳臣在速去察看明白遵旨陛下臣等奉旨观听原来下界山峰崩裂化出一个石猴为此响震天宇哦是个石猴啊不必管它"
def cer(ref, hyp):
    ref="".join(c for c in ref if not c.isspace()); hyp="".join(c for c in hyp if not c.isspace())
    sm=difflib.SequenceMatcher(None, ref, hyp, autojunk=False); S=D=I=0
    for tg,i1,i2,j1,j2 in sm.get_opcodes():
        if tg=="replace": S+=max(i2-i1,j2-j1); D+=max(0,i2-i1-j2); I+=max(0,j2-j1-i2)
        elif tg=="delete": D+=i2-i1
        elif tg=="insert": I+=j2-j1
    return (S+D+I)/len(ref)*100

def run_ctx(win, tag):
    out=[]
    for i,txt in enumerate(real):
        lo,hi = max(0,i-win), min(len(real), i+win+1)
        ctx = "\n".join(("→ " if k==i else "  ")+real[k] for k in range(lo,hi))
        q = ("下面是一段电视剧对白的语音识别结果（→ 标记的是需要你纠错的那句）。\n"
             "这些句子由自动语音识别转写，含同音错字。请依据前后文判断，只纠正【→】标记的那一句。\n"
             "规则：不要改写润色，不要增删信息，只修正同音/形近错字。\n"
             "输出格式：只输出纠正后的那一句本身，不要解释。\n\n" + ctx + "\n\n纠正后的句子：")
        a = ask(q)
        a = a.split("\n")[0].strip().strip("「」\"'“”")
        if a.startswith("→"): a = a[1:].strip()
        out.append(a if a else txt)
        print("  [%s] %-24s -> %s" % (tag, txt, a))
    print("  CER %s = %.2f%%" % (tag, cer(REF, "".join(out))))
    return out

print("原始 CER = %.2f%%\n" % cer(REF, "".join(real)))
o2 = run_ctx(2, "上下文±2")
print()
o3 = run_ctx(3, "上下文±3")
print("\n对照: 正确应为\n  %s" % REF)
