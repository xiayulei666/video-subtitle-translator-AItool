# -*- coding: utf-8 -*-
import os, json, time
OUT = r"C:\rea-sub\out"
WAV = os.path.join(OUT, "xyj01_0_300.wav")
MD  = r"C:\AI\whisper_models\faster-whisper-large-v3"
from faster_whisper import WhisperModel
m = WhisperModel(MD, device="cuda", compute_type="float16")
t=time.time()
segs, info = m.transcribe(WAV, language="zh", beam_size=5,
                          vad_filter=False, condition_on_previous_text=False,
                          word_timestamps=True)
out=[]
for s in segs:
    out.append(dict(start=round(s.start,3), end=round(s.end,3), text=s.text.strip(),
                    nsp=round(s.no_speech_prob,3),
                    words=[dict(w=w.word, s=round(w.start,3), e=round(w.end,3), p=round(w.probability,3)) for w in (s.words or [])]))
print("BEST CONFIG: %d segs in %.1fs (%.1fx realtime)" % (len(out), time.time()-t, 300/(time.time()-t)))
for s in out: print("[%7.2f-%7.2f] nsp=%.2f %s" % (s["start"], s["end"], s["nsp"], s["text"]))
json.dump(out, open(os.path.join(OUT,"asr_best.json"),"w",encoding="utf-8"), ensure_ascii=False, indent=1)
