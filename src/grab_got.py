# -*- coding: utf-8 -*-
import os, subprocess
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
OUT = r"C:\rea-sub\out\got"
os.makedirs(OUT, exist_ok=True)
for t in [120, 600]:
    p = os.path.join(OUT, "f%05d.jpg" % t)
    subprocess.run([FFM,"-y","-v","error","-ss",str(t),"-i",SRC,"-frames:v","1","-vf","scale=760:-1","-q:v","3",p], check=True)
    print(p, os.path.getsize(p))
