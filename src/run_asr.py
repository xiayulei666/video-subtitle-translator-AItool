# -*- coding: utf-8 -*-
import os, json, time, wave, array, math, statistics
OUT = r"C:\rea-sub\out"
WAV = os.path.join(OUT, "xyj01_0_300.wav")

# ---- 独立参考 VAD：ffmpeg silencedetect（与 ASR 解码器完全独立）----
import subprocess
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
r = subprocess.run([FFM,"-v","info","-i",WAV,"-af","silencedetect=noise=-35dB:d=0.4","-f","null","-"],
                   capture_output=True, encoding="utf-8", errors="replace")
log = r.stderr
import re
sils, cur = [], None
for line in log.splitlines():
    m1 = re.search(r"silence_start:\s*(-?[0-9.eE+]+)", line)
    m2 = re.search(r"silence_end:\s*(-?[0-9.eE+]+)", line)
    if m1: cur = float(m1.group(1))
    elif m2 and cur is not None:
        sils.append((cur, float(m2.group(1)))); cur = None
DUR = 300.0
speech = []; p = 0.0
for a,b in sils:
    if a > p: speech.append((round(p,3), round(a,3)))
    p = b
if p < DUR: speech.append((round(p,3), DUR))
sils = [(round(a,3), round(b,3)) for a,b in sils]
voiced = sum(b-a for a,b in speech)
print("[ffmpeg silencedetect -35dB] silence=%d spans, speech=%d spans, voiced=%.1fs (%.1f%%)"
      % (len(sils), len(speech), voiced, voiced/3.0))
print("  speech spans (first 15):", [(round(a,2),round(b,2)) for a,b in speech[:15]])
json.dump({"speech":speech,"silence":sils}, open(os.path.join(OUT,"vad_ffmpeg.json"),"w"))

# ---- faster-whisper 转录 ----
t0 = time.time()
from faster_whisper import WhisperModel
MODEL_DIR = r"C:\AI\whisper_models\faster-whisper-large-v3"
model = WhisperModel(MODEL_DIR, device="cuda", compute_type="float16")
print("[load] %.1fs" % (time.time()-t0))

def run(lang):
    t = time.time()
    segs, info = model.transcribe(WAV, language=lang, task="transcribe",
                                  beam_size=5, word_timestamps=True,
                                  vad_filter=True, vad_parameters=dict(min_silence_duration_ms=400))
    out = []
    for s in segs:
        out.append(dict(start=round(s.start,3), end=round(s.end,3), text=s.text.strip(),
                        no_speech=s.no_speech_prob,
                        words=[dict(w=w.word, s=round(w.start,3), e=round(w.end,3),
                                    p=round(w.probability,3)) for w in (s.words or [])]))
    return info, out, time.time()-t

info_a, out_a, dt_a = run(None)
print("\n=== A. 自动语言识别 (language=None) ===")
print("detected=%s prob=%.3f dur=%s  time=%.1fs (%.1fx realtime)" % (info_a.language, info_a.language_probability, round(info_a.duration,1), dt_a, 300/dt_a))
print("segments=%d" % len(out_a))
for s in out_a[:12]: print("  [%7.2f-%7.2f] %s" % (s["start"], s["end"], s["text"]))

info_z, out_z, dt_z = run("zh")
print("\n=== B. 强制中文 (language=zh) ===")
print("segments=%d  time=%.1fs" % (len(out_z), dt_z))
for s in out_z[:12]: print("  [%7.2f-%7.2f] %s" % (s["start"], s["end"], s["text"]))

json.dump(dict(auto=dict(info=dict(language=info_a.language, prob=info_a.language_probability, dur=info_a.duration), segs=out_a),
               zh=dict(segs=out_z)), open(os.path.join(OUT,"asr_xyj01.json"),"w",encoding="utf-8"), ensure_ascii=False, indent=1)
print("\nsaved asr_xyj01.json")
