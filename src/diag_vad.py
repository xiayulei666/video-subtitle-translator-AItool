# -*- coding: utf-8 -*-
import os, time, wave, array, math
OUT = r"C:\rea-sub\out"
WAV = os.path.join(OUT, "xyj01_0_300.wav")
MD  = r"C:\AI\whisper_models\faster-whisper-large-v3"

# 1) 音频本身在 141-300s 有没有能量
w = wave.open(WAV,"rb"); n=w.getnframes(); sr=w.getframerate()
d = array.array("h"); d.frombytes(w.readframes(n)); w.close()
print("[audio] %d frames @ %d Hz" % (n, sr))
for lo,hi in [(0,50),(50,101),(101,141),(141,200),(200,250),(250,300)]:
    a,b = int(lo*sr), int(hi*sr)
    seg = d[a:b]; acc = sum(v*v for v in seg); rms = math.sqrt(acc/max(1,len(seg)))
    pk = max(abs(v) for v in seg)
    print("  %3d-%3ds  rms=%7.1f  peak=%5d" % (lo,hi,rms,pk))

from faster_whisper import WhisperModel
m = WhisperModel(MD, device="cuda", compute_type="float16")

def go(tag, **kw):
    t=time.time()
    segs,info = m.transcribe(WAV, language="zh", beam_size=5, **kw)
    out=[(round(s.start,2), round(s.end,2), s.text.strip()) for s in segs]
    print("\n=== %s : %d segs, %.1fs ===" % (tag, len(out), time.time()-t))
    for o in out[:14]: print("   [%7.2f-%7.2f] %s" % o)
    return out

a1 = go("vad=True (default)", vad_filter=True, word_timestamps=True)
a2 = go("vad=False", vad_filter=False, word_timestamps=True)
a3 = go("vad=False + no cond_prev", vad_filter=False, condition_on_previous_text=False)
