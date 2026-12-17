# -*- coding: utf-8 -*-
import os, subprocess
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\百度网盘\115download\[蚂蚁仔www.mayizai.com][86版西游记-CCTV4.Journey.To.The.West][25全集][28GB][720P]\[蚂蚁仔www.mayizai.com]CCTV4.Journey.To.The.West.E01.720p.HDTV.x264-MYZ.mkv"
OUT = r"C:\rea-sub\out\frames"
os.makedirs(OUT, exist_ok=True)
for t in [145,165,185,205,225,235]:
    p = os.path.join(OUT, "t%03d.jpg" % t)
    subprocess.run([FFM,"-y","-v","error","-ss",str(t),"-i",SRC,"-frames:v","1","-vf","scale=480:-1","-q:v","3",p], check=True)
    print("ok", p)
# 单独抽 141-241 段音频
W = r"C:\rea-sub\out\xyj01_141_241.wav"
subprocess.run([FFM,"-y","-v","error","-ss","141","-t","100","-i",SRC,"-vn","-map","0:a:0","-ac","1","-ar","16000","-c:a","pcm_s16le",W], check=True)
print("wav", os.path.getsize(W))
# 也抽一份中置通道原始信号做对照
W2 = r"C:\rea-sub\out\xyj01_center_141_241.wav"
subprocess.run([FFM,"-y","-v","error","-ss","141","-t","100","-i",SRC,"-vn","-map","0:a:0","-af","pan=mono|c0=c3","-ar","16000","-c:a","pcm_s16le",W2], check=True)
print("center wav", os.path.getsize(W2))
