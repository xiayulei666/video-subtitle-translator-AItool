# -*- coding: utf-8 -*-
import os, time, difflib
OUT = r"C:\rea-sub\out"
MD  = r"C:\AI\whisper_models\faster-whisper-large-v3"
WAV = os.path.join(OUT,"xyj01_0_300.wav")
from faster_whisper import WhisperModel
m = WhisperModel(MD, device="cuda", compute_type="float16")

REF = "下界何声响臣等不知千里眼顺风耳臣在速去察看明白遵旨陛下臣等奉旨观听原来下界山峰崩裂化出一个石猴为此响震天宇哦是个石猴啊不必管它"

PROMPTS = {
 "A_无提示": None,
 "B_通用剧集提示": "以下是电视剧《西游记》的普通话对白字幕。",
 "C_提示+热词表": "以下是电视剧《西游记》的普通话对白字幕。注意用词：石猴、猴王、千里眼、顺风耳、察看、花果山、水帘洞、造化、菩提祖师。",
}
for tag, ip in PROMPTS.items():
    t=time.time()
    segs,_ = m.transcribe(WAV, language="zh", beam_size=5, vad_filter=False,
                          condition_on_previous_text=False, initial_prompt=ip,
                          no_speech_threshold=0.6, word_timestamps=False)
    segs = list(segs)
    kept=[]; drop=0
    for s in segs:
        if s.no_speech_prob >= 0.6: drop+=1; continue
        kept.append(s)
    hyp = "".join(s.text.strip() for s in kept if s.start>=84 and s.start<=145)
    sm = difflib.SequenceMatcher(None, REF, hyp, autojunk=False)
    S=D=I=0
    for tg,i1,i2,j1,j2 in sm.get_opcodes():
        if tg=="replace": S+=max(i2-i1,j2-j1); D+=max(0,i2-i1-j2); I+=max(0,j2-j1-i2)
        elif tg=="delete": D+=i2-i1
        elif tg=="insert": I+=j2-j1
    print("%-18s 原始%d段 保留%d段 丢弃%d段(高nsp) CER=%5.2f%%  %.1fs" % (tag, len(segs), len(kept), drop, (S+D+I)/len(REF)*100, time.time()-t))
    print("      -> %s" % hyp)
