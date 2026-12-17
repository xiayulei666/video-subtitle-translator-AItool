# -*- coding: utf-8 -*-
import urllib.request, json, time, difflib

REF = "下界何声响臣等不知千里眼顺风耳臣在速去察看明白遵旨陛下臣等奉旨观听原来下界山峰崩裂化出一个石猴为此响震天宇哦是个石猴啊不必管它"
NOISY = "下界是何声响 臣等不迟 千里眼 顺逢儿 臣在 速去查看 明白 遵旨 陛下 臣等奉旨观听 原来下界山峰崩裂 化出一个狮猴 为此响阵天雨 是个狮猴 不必管他"

SYS = "你是中文字幕校对员。用户会给你语音识别(ASR)自动转写的影视对白，其中混有同音错字和识别错误。\n规则：\n1. 只修正明显的识别错误（同音字、形近字、漏字、词序颠倒）。\n2. 绝不改写、润色、扩写或精简原文，绝不补充原文没有的信息。\n3. 保持原有换行，一条对白一行。\n4. 如果某行是幻觉垃圾（与画面无关的胡话），输出 [幻听] 标记该行。"

def ask(user, sys=SYS, temp=0.1):
    body = dict(model="q", messages=[dict(role="system", content=sys), dict(role="user", content=user)],
                temperature=temp, max_tokens=600,
                chat_template_kwargs=dict(enable_thinking=False))
    req = urllib.request.Request("http://127.0.0.1:8081/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.loads(r.read().decode("utf-8"))
    return d["choices"][0]["message"]["content"]

def cer(ref, hyp):
    hyp = "".join(c for c in hyp if not c.isspace())
    ref = "".join(c for c in ref if not c.isspace())
    sm = difflib.SequenceMatcher(None, ref, hyp, autojunk=False)
    S=D=I=0
    for tg,i1,i2,j1,j2 in sm.get_opcodes():
        if tg=="replace": S+=max(i2-i1,j2-j1); D+=max(0,i2-i1-j2); I+=max(0,j2-j1-i2)
        elif tg=="delete": D+=i2-i1
        elif tg=="insert": I+=j2-j1
    return (S+D+I)/len(ref)*100

t=time.time()
out1 = ask("请校对以下对白：\n" + NOISY)
print("=== 测试1：同音字纠正 ===")
print(out1)
print("CER 纠正前 %.2f%%  ->  纠正后 %.2f%%   (%.1fs)" % (cer(REF,NOISY), cer(REF,out1), time.time()-t))

print("\n=== 测试2：幻觉与复读检测 ===")
sample = """中文字幕志愿者 杨栋梁
好
小蜘蛛
李翘
李翘
他來了
快走
快走
快走
你
你
你
你
你
你"""
out2 = ask("请校对以下对白，逐行判断哪些是幻觉垃圾：\n" + sample)
print(out2)

print("\n=== 测试3：整段真实 ASR 文本（含复读）===")
real = """老棕毛猴：它来啦，它来啦。你瞧。
孙悟空：快走啊。
老棕毛猴：好宝贝，谁敢进去？
孙悟空：我敢进去。
猴子们：你敢去？你敢去？
老棕毛猴：你要能进得去出得来，我们就拜你为王。"""
out3 = ask("请校对以下对白：\n" + real)
print(out3)
