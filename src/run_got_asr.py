# -*- coding: utf-8 -*-
import os, json, subprocess, time
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
OUT = r"C:\rea-sub\out\got"
WAV = os.path.join(OUT, "got_600_900.wav")
subprocess.run([FFM,"-y","-v","error","-ss","600","-t","300","-i",SRC,"-vn","-map","0:a:0",
                "-ac","1","-ar","16000","-c:a","pcm_s16le",WAV], check=True)
print("wav %.1f MB" % (os.path.getsize(WAV)/1048576))

from faster_whisper import WhisperModel
m = WhisperModel(r"C:\AI\whisper_models\faster-whisper-large-v3", device="cuda", compute_type="float16")
t=time.time()
segs, info = m.transcribe(WAV, language="en", beam_size=5, vad_filter=False,
                          condition_on_previous_text=False, word_timestamps=True,
                          no_speech_threshold=0.6)
segs = list(segs)
print("lang=%s(%.3f) dur=%.1f segs=%d  %.1fs (%.1fx realtime)" % (info.language, info.language_probability, info.duration, len(segs), time.time()-t, 300/(time.time()-t)))
out=[]
for s in segs:
    out.append(dict(start=round(s.start+600,3), end=round(s.end+600,3), text=s.text.strip(),
                    nsp=round(s.no_speech_prob,3),
                    words=[dict(w=w.word, s=round(w.start+600,3), e=round(w.end+600,3), p=round(w.probability,3)) for w in (s.words or [])]))
    print("[%7.2f-%7.2f] nsp=%.2f %s" % (s.start+600, s.end+600, s.no_speech_prob, s.text.strip()))
json.dump(out, open(os.path.join(OUT,"asr_got.json"),"w",encoding="utf-8"), ensure_ascii=False, indent=1)

# 挑 3 个对白密集的时刻抽帧，核实是否有硬字幕
picks=[]
for s in out:
    if s["nsp"]<0.3 and len(s["text"])>25:
        picks.append((s["start"]+s["end"])//2)
    if len(picks)>=3: break
for i,p in enumerate(picks):
    f = os.path.join(OUT, "sub_check_%d_%d.jpg" % (i, p))
    subprocess.run([FFM,"-y","-v","error","-ss",str(p),"-i",SRC,"-frames:v","1","-vf","scale=760:-1","-q:v","3",f], check=True)
    print("FRAME", f)
