# -*- coding: utf-8 -*-
import os, json, time, difflib, re
OUT = r"C:\rea-sub\out"
MD  = r"C:\AI\whisper_models\faster-whisper-large-v3"
from faster_whisper import WhisperModel
m = WhisperModel(MD, device="cuda", compute_type="float16")

print("### 1. 141-241s 强制解码（no_speech_threshold=1.0, 温度回退）")
segs,_ = m.transcribe(os.path.join(OUT,"xyj01_141_241.wav"), language="zh", beam_size=5,
                      vad_filter=False, condition_on_previous_text=False,
                      no_speech_threshold=1.0, temperature=[0.0,0.4,0.8,1.0],
                      log_prob_threshold=-2.0, compression_ratio_threshold=100.0)
n=0
for s in segs:
    n+=1
    if n<=12: print("   [%6.2f-%6.2f] nsp=%.2f %s" % (s.start,s.end,s.no_speech_prob,s.text.strip()))
print("   -> 共 %d 段" % n)

print("\n### 2. 85-141s 天庭对话：CER 对齐评分")
REF = "下界何声响臣等不知千里眼顺风耳臣在速去察看明白遵旨陛下臣等奉旨观听原来下界山峰崩裂化出一个石猴为此响震天宇哦是个石猴啊不必管它"
HYP = "下界是何声响臣等不迟千里眼顺逢儿臣在速去查看明白遵旨陛下臣等奉旨观听原来下界山峰崩裂化出一个狮猴为此响阵天雨是个狮猴不必管他"
sm = difflib.SequenceMatcher(None, REF, HYP, autojunk=False)
S=D=I=0; errs=[]
for tag,i1,i2,j1,j2 in sm.get_opcodes():
    if tag=="equal": pass
    elif tag=="replace":
        S+=max(i2-i1,j2-j1); D+=max(0,i2-i1-j2); I+=max(0,j2-j1-i2)
        errs.append(("替换", REF[i1:i2], HYP[j1:j2]))
    elif tag=="delete": D+=i2-i1; errs.append(("漏字", REF[i1:i2], ""))
    elif tag=="insert": I+=j2-j1; errs.append(("多字", "", HYP[j1:j2]))
N=len(REF)
print("   参考 %d 字 / 识别 %d 字" % (N, len(HYP)))
print("   替换=%d 漏=%d 多=%d  编辑距离=%d" % (S,D,I,S+D+I))
print("   CER = %.2f%%" % ((S+D+I)/N*100))
for e in errs: print("     %-4s 参考=%-8s 识别=%s" % e)
