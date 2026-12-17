# -*- coding: utf-8 -*-
"""长句延迟 + 截断 的构造性实验。

回答两个问题：
  Q1 一句话说完 → 字幕上屏，要等多久？
  Q2 长句会不会被字数上限截断 / 翻译跑偏？

做法：拿真实的长英文段，逐条单独走完整三步翻译，记录
  · 每一步耗时
  · 输出字数 / 是否触到 MAX_ZH_CHARS
  · 译文与原文的语义完整性（人工看输出）

跑法：python src\\probe_long_sentence.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402
import subpipe_llm as L    # noqa: E402

# 真实的长句样本（来自 GoT 实跑，时长=说话长度）
SAMPLES = [
    ("20s 短句", "I don't know what to do.", 20.0),
    ("20s 长句", "You have to understand that everything that has happened "
                 "to me since the day I left Winterfell has been a part of "
                 "this, and I need you to know that I am not doing this "
                 "because I want something from you.", 20.0),
    ("30s 超长句", "I am not going to sit here and listen to you tell me "
                   "that I am not a part of this anymore, because we have "
                   "all been a part of it, and you know it, and I know it, "
                   "and if you do not know it then you are a fool, and I "
                   "will not be part of your war anymore.", 30.0),
]


def main():
    print("=" * 70)
    print("长句延迟 / 截断 实验")
    print("=" * 70)
    print("MAX_ZH_CHARS = %d   ZH_RATE = %s 字/秒   MIN_CAP_ZH = %d"
          % (L.MAX_ZH_CHARS, L.ZH_RATE, L.MIN_CAP_ZH))

    own, proc = L.start_server(logfile=os.path.join(HERE, "..", "logs", "probe_long.log"))
    try:
        llm = L.LLM(model_name="probe")
        for label, text, dur in SAMPLES:
            nwords = len(text.split())
            cap_time = int(dur * L.ZH_RATE)
            cap = min(L.MAX_ZH_CHARS, max(L.MIN_CAP_ZH, cap_time))
            print("\n" + "-" * 70)
            print("[%s]  %d 词 / 约 %.0fs" % (label, nwords, dur))
            print("  原文: %s" % text)
            print("  理论字数预算: 时长×%.1f = %d 字，受 MAX_ZH_CHARS 硬顶 → cap = %d"
                  % (L.ZH_RATE, cap_time, cap))

            # 逐步计时
            t0 = time.time()
            t1 = llm.chat(L.SYS_T, "把下面 1 句对白译成中文，每行一句，编号对应：\n\n1. %s" % text)
            t_translate = time.time() - t0
            draft, ok = L._parse_numbered(t1, 1)
            zh0 = draft[0] if draft else ""
            n_zh0 = len(L._zh_only(zh0))

            t0 = time.time()
            reflect = ""
            try:
                reflect = llm.chat(L.SYS_R, "原文：\n1. %s\n\n译文：\n%s" % (text, L._numbered(draft)))
            except Exception:
                pass
            t_reflect = time.time() - t0

            t0 = time.time()
            out3 = llm.chat(L.SYS_A.format(cap=cap),
                            "原文：\n1. %s\n\n审校意见：\n%s\n\n初译：\n%s"
                            % (text, reflect, L._numbered(draft)))
            t_adapt = time.time() - t0
            cand3, ok3 = L._parse_numbered(out3, 1)
            zh = cand3[0] if cand3 else zh0
            n_zh = len(L._zh_only(zh))

            print("  ── 分步耗时 ──")
            print("     Translate   %6.2fs  → %2d 字" % (t_translate, n_zh0))
            print("     Reflect    %6.2fs" % t_reflect)
            print("     Adaptation %6.2fs  → %2d 字" % (t_adapt, n_zh))
            print("     合计       %6.2fs" % (t_translate + t_reflect + t_adapt))
            print("  ── 结果 ──")
            print("     初译: %s" % zh0)
            print("     定稿: %s" % zh)
            flags = []
            if n_zh >= L.MAX_ZH_CHARS:
                flags.append("★ 触到 %d 字硬顶（可能被截）" % L.MAX_ZH_CHARS)
            if n_zh < n_zh0:
                flags.append("★ 定稿比初译短（Adaptation 改写/丢失）")
            if not zh.endswith(("。", "！", "？", ".", "!", "?")):
                flags.append("★ 结尾不完整")
            print("     标记: " + ("；".join(flags) if flags else "正常"))
    finally:
        L.stop_server(proc)


if __name__ == "__main__":
    main()
