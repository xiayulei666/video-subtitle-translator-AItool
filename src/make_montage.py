# -*- coding: utf-8 -*-
import os, json, subprocess
from PIL import Image, ImageDraw
FFM = r"C:\AI\ffmpeg-8.1.1-full_build\bin\ffmpeg.exe"
SRC = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
OUT = r"C:\rea-sub\out\got"
segs = json.load(open(os.path.join(OUT,"asr_got.json"), encoding="utf-8"))
tmp = os.path.join(OUT,"_tmp"); os.makedirs(tmp, exist_ok=True)

def strip(t, idx):
    f = os.path.join(tmp, "s%03d.jpg" % idx)
    subprocess.run([FFM,"-y","-v","error","-ss",str(t),"-i",SRC,"-frames:v","1",
                    "-vf","scale=1000:-1,crop=1000:92:0:ih-106","-q:v","2",f], check=True)
    return Image.open(f).convert("RGB")

sel = [s for s in segs if s["nsp"] < 0.5 and len(s["text"]) > 8]
print("可核对片段: %d" % len(sel))
BATCH, PER = 12, 36
batches = [sel[i:i+BATCH] for i in range(0, min(len(sel), PER*BATCH), BATCH)]
for bi, batch in enumerate(batches):
    imgs = [strip((s["start"]+s["end"])/2.0, bi*100+i) for i,s in enumerate(batch)]
    w = max(im.width for im in imgs); h = sum(im.height+6 for im in imgs)
    canvas = Image.new("RGB", (w, h), (255,255,255))
    d = ImageDraw.Draw(canvas); y = 0
    for i, im in enumerate(imgs):
        canvas.paste(im, (0, y))
        d.rectangle([0,y,w,y+im.height-1], outline=(0,0,0))
        y += im.height + 6
    p = os.path.join(OUT, "montage_%d.png" % bi)
    canvas.save(p)
    print("montage_%d.png  %d 条  %s" % (bi, len(batch), p))
json.dump([[s["start"], s["end"], s["text"]] for b in batches for s in b],
          open(os.path.join(OUT,"montage_ref.json"),"w",encoding="utf-8"), ensure_ascii=False, indent=1)
