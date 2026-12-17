# -*- coding: utf-8 -*-
import os, subprocess
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
ASS = r"C:\rea-sub\out\a.ass"
OUT = r"C:\rea-sub\out\got"
vf = "ass=filename='" + ASS.replace("\\","/").replace(":","\\:") + "'"
print("filter:", vf)
for tag, t in [("proof_a", "611.6"), ("proof_b", "706.5")]:
    p = os.path.join(OUT, tag + ".jpg")
    r = subprocess.run([FFM,"-y","-v","error","-ss",t,"-i",SRC,"-vf",vf,"-frames:v","1","-q:v","2",p],
                       capture_output=True, encoding="utf-8", errors="replace")
    print(tag, "rc=", r.returncode, os.path.getsize(p) if os.path.exists(p) else "MISSING", r.stderr[:200])
