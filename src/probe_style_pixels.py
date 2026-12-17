# -*- coding: utf-8 -*-
"""扫描目录里所有 PNG，统计字幕区有没有 黄边 / 青蓝 / 纯红。

用于判定「ffmpeg 的 ass 滤镜到底渲没渲上字」——
光比 MD5 不可靠：滤镜链变了就会重编码，MD5 也会变，但字可能根本没画上去。
必须按颜色数像素。

跑法：python src\\probe_style_pixels.py [目录]
"""
import os
import sys

import numpy as np
from PIL import Image

DEFAULT_DIR = r"C:\rea-sub\out\style_compare"


def scan(path):
    im = Image.open(path).convert("RGB")
    a = np.asarray(im).astype(int)
    h, w, _ = a.shape
    band = a[int(h * 0.60):int(h * 0.97), :, :]
    r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
    red = (r > 150) & (g < 90) & (b < 90)
    yellow = (r > 180) & (g > 180) & (b < 120)
    teal = (r < 120) & (g > 170) & (b > 140)
    white = (r > 200) & (g > 200) & (b > 200)
    return dict(size="%dx%d" % (w, h), red=int(red.sum()), yellow=int(yellow.sum()),
                teal=int(teal.sum()), white=int(white.sum()))


def main():
    d = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DIR
    if not os.path.isdir(d):
        print("目录不存在:", d)
        return 1
    print("%-30s %-10s %8s %8s %8s %8s" % ("文件", "尺寸", "纯红", "黄边", "青蓝", "纯白"))
    for fn in sorted(os.listdir(d)):
        if not fn.lower().endswith(".png"):
            continue
        st = scan(os.path.join(d, fn))
        print("%-30s %-10s %8d %8d %8d %8d"
              % (fn, st["size"], st["red"], st["yellow"], st["teal"], st["white"]))
    print()
    print("判读：")
    print("  纯红 > 0        → 红色的测试字幕确实渲上去了")
    print("  黄边 > 0        → 黄色描边生效（新配色）")
    print("  青蓝 > 0        → 旧配色的青蓝色中文")
    return 0


if __name__ == "__main__":
    sys.exit(main())
