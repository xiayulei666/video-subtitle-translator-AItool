# -*- coding: utf-8 -*-
"""验证修复机制：单轨累积 ASS + sub-reload，取代「每块新轨 + 切 sid」。

已确诊的问题：
  sub-add 成 N 条轨，每加载一块就把 sid 切到最新那条。
  mpv 同一时刻只渲染 sid 指向的那一条 → 播放到 610s（属块00）时
  sid 已指向块03（660-680s）→ 查不到任何字幕。

候选修法：
  维护一个累积 live.ass，每处理完一块把新 Dialogue 追加进去，
  然后 sub-reload 同一条轨。sid 恒定为 1，全时段连续可读。

本探针只验证机制，不跑 ASR：
  1. 载入只有块00 的累积文件 -> t=610 应有字幕
  2. 追加块01/02/03 -> sub-reload -> t=610 仍应有（块00 没被顶掉）
                                -> t=625 应出现块01 的内容
"""
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEPS = r"C:\rea-sub\deps"
os.environ["PATH"] = DEPS + os.pathsep + os.environ["PATH"]

import mpv  # noqa: E402

VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"
ASSDIR = r"C:\rea-sub\out\rt_osc3"
TMP = os.path.join(ASSDIR, "_probe_live.ass")
CHUNKS = ["rt_chunk_00.ass", "rt_chunk_01.ass", "rt_chunk_02.ass", "rt_chunk_03.ass"]


def split_ass(path):
    """拆成 (头部含 Events 表头, Dialogue 行列表)。

    ★ 断点要用「第一行 Dialogue:」来找，不能去找 Events 区的 Format 行 ——
      那行的内容是 "Format: Layer, Start, End, ... Text"，里面没有 "Dialogue"。
      （第一版就是栽在这：body 恒为空，追加了 0 条还以为方案没生效。）
    """
    with open(path, "r", encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    idx = next((i for i, ln in enumerate(lines) if ln.startswith("Dialogue:")), None)
    if idx is None:
        raise ValueError("no Dialogue line in %s" % path)
    return lines[:idx], lines[idx:]


def write_live(head, body):
    """原子写：先写临时文件再 replace，避免 mpv 读到半截文件。"""
    tmp = TMP + ".writing"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(head + body) + "\n")
    os.replace(tmp, TMP)


head, acc = split_ass(os.path.join(ASSDIR, CHUNKS[0]))
write_live(head, acc)

h = mpv.MPV(hwdec="auto-safe", loglevel="warn", pause="yes", osc="no")
h.loadfile(VIDEO, "replace", start="600.000")
time.sleep(3)

h.command("sub-add", TMP.replace("\\", "/"))
subs = [t for t in h.track_list if t.get("type") == "sub"]
SID = subs[-1]["id"]
h.command("set", "sid", str(SID))
time.sleep(0.5)
print("已建立单轨 sid=%d，只含块00" % SID)


def at(t):
    h.command("seek", str(t), "absolute")
    time.sleep(0.7)
    return h.sub_text or ""


print("\n--- 只载入块00 ---")
for t in (608, 612):
    print("  t=%ds -> %r" % (t, at(t)[:50]))

# 逐块追加 + reload
for f in CHUNKS[1:]:
    _, body = split_ass(os.path.join(ASSDIR, f))
    acc.extend(body)
    write_live(head, acc)
    h.command("sub-reload", str(SID))
    time.sleep(0.4)
    print("已追加并 reload: %s（累计 %d 条）" % (f, len(acc)))

print("\n--- 累积到 4 块后 ---")
for t in (608, 612, 625, 632, 645, 652, 665, 672):
    txt = at(t)
    print("  t=%3ds %-4s %r" % (t, "有" if txt else "★无", txt[:50]))

n = len([t for t in h.track_list if t.get("type") == "sub"])
print("\n字幕轨总数 = %d（方案生效的话应始终为 1）" % n)
h.terminate()
try:
    os.remove(TMP)
except OSError:
    pass
