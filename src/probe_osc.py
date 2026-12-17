# -*- coding: utf-8 -*-
"""osc 选项到底生效没有 —— 实证探针。

自检读回 options/osc == False，但不确定是「真没开」还是「读回方式不对」。
判定方法：把 mpv 日志开到 verbose，看有没有加载 osc.lua 的记录。
跑法：python src\\probe_osc.py
"""
import json
import os
import sys

DEPS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "deps")
os.environ["PATH"] = DEPS_DIR + os.pathsep + os.environ["PATH"]
import mpv  # noqa: E402

VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"

msgs = []


def handler(level, prefix, text):
    msgs.append((prefix, text))


def probe(label, **kwargs):
    global msgs
    msgs = []
    kw = dict(keep_open="yes", hwdec="auto-safe", loglevel="warn",
              osd_level=2, input_cursor="yes",
              input_default_bindings="yes", input_vo_keyboard="yes")
    kw.update(kwargs)
    h = mpv.MPV(log_handler=handler, **kw)
    try:
        try:
            opt_osc = h["options/osc"]
        except Exception as e:
            opt_osc = "ERR:%s" % e
        try:
            prop_osc = h["osc"]
        except Exception as e:
            prop_osc = "ERR:%s" % e
        print("[%s]" % label)
        print("   options/osc      =", repr(opt_osc))
        print("   osc             =", repr(prop_osc))
    finally:
        try:
            h.terminate()
        except Exception:
            pass

    # 找 osc.lua 加载痕迹
    hits = [m for m in msgs if "osc" in (m[1] or "").lower()]
    if hits:
        print("   日志命中 osc %d 条，前 3 条:" % len(hits))
        for p, t in hits[:3]:
            print("     [%s] %s" % (p, t[:150]))
    else:
        print("   日志里没有 osc 记录（verbose 也可能不打印内部脚本名）")
    return len(hits)


if __name__ == "__main__":
    print("mpv 版本:", end=" ")
    h = mpv.MPV(vo="null", ao="null")
    print(h.mpv_version)
    h.terminate()

    print()
    probe("A. osc='yes'（当前代码写法）", osc="yes")
    print()
    probe("B. 不传 osc（mpv 默认值）")
    print()
    probe("C. osc=True（python bool）", osc=True)

    print()
    print("== 结论判据 ==")
    print("  日志里出现 osc.lua 加载记录 → 真的开了")
    print("  options/osc=False 但日志有加载 → 读回假象，功能正常")
    print("  两边都没有 → OSC 确实没开")
