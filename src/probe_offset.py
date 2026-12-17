# -*- coding: utf-8 -*-
import os, subprocess
from PIL import Image, ImageDraw
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
OUT = r"C:\rea-sub\out\got"
tmp = os.path.join(OUT,"_off"); os.makedirs(tmp, exist_ok=True)

# ASR 说这句是 702.36-704.54；在 701.0~705.6 以 0.2s 步长找字幕首次出现
times = [701.0 + 0.2*i for i in range(24)]
imgs=[]; labels=[]
for i,t in enumerate(times):
    f = os.path.join(tmp, "o%02d.jpg" % i)
    subprocess.run([FFM,"-y","-v","error","-ss","%.2f"%t,"-i",SRC,"-frames:v","1",
                    "-vf","scale=900:-1,crop=900:96:0:ih-108","-q:v","2",f], check=True)
    im = Image.open(f).convert("RGB")
    d = ImageDraw.Draw(im); d.rectangle([0,0,86,20], fill=(255,255,0))
    d.text((4,5), "%.1f" % t, fill=(0,0,0))
    imgs.append(im); labels.append(t)
w = max(i.width for i in imgs); h = sum(i.height+4 for i in imgs)
c = Image.new("RGB",(w,h),(255,255,255)); y=0
for im in imgs:
    c.paste(im,(0,y)); y += im.height+4
p = os.path.join(OUT,"offset_probe.png"); c.save(p)
print("saved", p, "帧数", len(imgs), "时间范围 %.1f-%.1f" % (min(times), max(times)))
