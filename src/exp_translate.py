# -*- coding: utf-8 -*-
"""
exp_translate.py —— 翻译质量/时间轴 实验台

★ 为什么要单独搭这个：
  打包时把默认翻译模型从 26B 换成 9B（为了 12GB 显存的机器也能用），
  paul 反馈"翻译不太准确，包括持续时间"。要定位到底是
  「模型不行」还是「提示词/上下文不行」还是「截断+时长策略不行」，
  就得能固定 ASR 结果、只换翻译层反复对比。

设计：
  1. ASR 只跑一次 → 缓存成 segs.json（所有变体复用同一批原文和时间戳）
  2. 每个变体 = (模型, 翻译策略, 显示时长策略) 三者组合
  3. 每个变体产出一个 SRT + 一个 JSON，并算出可比的指标

用法：
  python exp_translate.py --build-cache                 # 只跑 ASR，生成缓存
  python exp_translate.py --run <变体名> [...]           # 跑指定变体
  python exp_translate.py --all                         # 跑全部变体
  python exp_translate.py --report                      # 汇总对比
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C          # noqa: E402
import subpipe_llm as L            # noqa: E402

WS = os.path.dirname(HERE)
OUT = os.path.join(WS, "out", "exp_tr")
CACHE = os.path.join(OUT, "segs_cache.json")
VIDEO = r"D:\samples\权力的游戏.H265.1080P.SE02.08.mkv"

M_DIR = r"C:\AI\llama.cpp\model"
MODELS = {
    "9b_q4km": os.path.join(M_DIR, "qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf"),
    "9b_q6k": os.path.join(M_DIR, "Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf"),
    "g4_12b_q4km": os.path.join(M_DIR, "Gemma4-12B-QAT-Uncensored-HauhauCS-Balanced-Q4_K_M.gguf"),
    "g4_26b_iq4xs": os.path.join(M_DIR, "Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced-IQ4_XS.gguf"),
    "qwythos_9b_q5km": os.path.join(M_DIR, "Qwythos-9B-Claude-Mythos-5-1M-uncensored-heretic-Q5_K_M.gguf"),
}

# ======================================================================
# 变体定义
# ======================================================================
# str: 翻译策略   dur: 显示时长策略
VARIANTS = {
    # —— 基线：现状（9B Q4_K_M，批量孤立翻译，硬截到 dur*4.5，时长=ASR）
    "V0_baseline": dict(model="9b_q4km", strat="iso", dur="asr", cut=True),
    # —— 只改「不截断 + 时长自适应」，模型/提示词/上下文都不动
    "V1_nocut_fit": dict(model="9b_q4km", strat="iso", dur="fit", cut=False),
    # —— 只加上下文
    "V2_ctx": dict(model="9b_q4km", strat="ctx", dur="fit", cut=False),
    # —— 上下文 + 提示词优化
    "V3_ctx_prompt": dict(model="9b_q4km", strat="ctx2", dur="fit", cut=False),
    # —— 换模型（12B，跟 9B 同体积）
    "V4_g4_12b": dict(model="g4_12b_q4km", strat="ctx2", dur="fit", cut=False),
    # —— 12B + 批量孤立（看上下文到底贡献多少）
    "V5_g4_12b_iso": dict(model="g4_12b_q4km", strat="iso", dur="fit", cut=False),
    # —— 质量天花板参考（16GB 卡才跑得了）
    "V6_g4_26b": dict(model="g4_26b_iq4xs", strat="ctx2", dur="fit", cut=False),
    # —— 26B + 孤立（对照）
    "V7_g4_26b_iso": dict(model="g4_26b_iq4xs", strat="iso", dur="fit", cut=False),
    # —— 9B 高量化
    "V8_9b_q6k": dict(model="9b_q6k", strat="ctx2", dur="fit", cut=False),
}


# ======================================================================
# 1. ASR 缓存
# ======================================================================
def build_cache(start=300.0, dur=120.0):
    os.makedirs(OUT, exist_ok=True)
    wav = os.path.join(OUT, "chunk.wav")
    C.extract_audio(VIDEO, wav, start=start, duration=dur)
    segs, meta = C.transcribe(wav, "en")
    segs, cstat = C.clean(segs, offset=C.DEFAULT_OFFSET, verbose=False)
    data = []
    for s in segs:
        data.append(dict(start=s.start, end=s.end, text=s.text))
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(dict(video=VIDEO, start=start, dur=dur, meta=meta,
                       clean=cstat, segs=data), f, ensure_ascii=False, indent=1)
    print("ASR 缓存: %d 段 → %s" % (len(data), CACHE))
    return data


def load_cache():
    with open(CACHE, encoding="utf-8") as f:
        return json.load(f)["segs"]


# ======================================================================
# 2. 翻译策略
# ======================================================================
# 现状提示词（原样照搬，用于基线）
SYS_BASE = L.SYS_T

# 优化版提示词：加"专名/称号保留""结合上下文""不许漏译"
SYS_CTX = (
    '你是专业的影视字幕翻译。把外语对白译成自然口语化的中文。\n'
    '规则：\n'
    '1. 专有名词、称号、绰号（如 Lord of Bones、the half-hand）要按中文影视惯例处理，'
    '保留其"专名感"，不要翻译成普通名词。\n'
    '2. 给出【上文】【下文】只是为了让你理解代词和说话人关系，**不要翻译它们**。\n'
    '3. 译文要完整：原文说了什么就译什么，不要漏译，也不要添加原文没有的意思。\n'
    '4. 口语、简洁，不要书面语，不要翻译腔。\n'
    '5. 只输出【待译】部分的译文，每行一句，编号与待译行对应。'
)


def _numbered(lines, start=1):
    out = []
    for i, t in enumerate(lines):
        out.append("%d. %s" % (start + i, t))
    return "\n".join(out)


def _ctx_pack(all_segs, idxs, before=1, after=1):
    """给一批目标句拼上下文（上下文用 · 标记，目标是数字编号）。"""
    pre, post = [], []
    for k in range(before, 0, -1):
        i = idxs[0] - k
        if i >= 0:
            pre.append(all_segs[i]["text"])
    for k in range(1, after + 1):
        i = idxs[-1] + k
        if i < len(all_segs):
            post.append(all_segs[i]["text"])
    return pre, post


def tr_iso(llm, all_segs, idxs, prompt=SYS_BASE, ctx=0):
    """现状：批量孤立翻译。"""
    src = _numbered([all_segs[i]["text"] for i in idxs])
    n = len(idxs)
    out = llm.chat(prompt, "把下面 %d 句对白译成中文，每行一句，编号对应：\n\n%s" % (n, src))
    cand, ok = L._parse_numbered(out, n)
    if ok:
        return cand, "iso"
    out2 = llm.chat(L._strict_sys(n),
                    "把下面 %d 行对白逐行译成中文，**必须恰好输出 %d 行**，编号 1 到 %d：\n\n%s"
                    % (n, n, n, src))
    cand2, ok2 = L._parse_numbered(out2, n)
    if ok2:
        return cand2, "iso-retry"
    # 逐句兜底
    res = []
    for i in idxs:
        try:
            res.append(llm.chat(L.SYS_T_ONE, all_segs[i]["text"], max_tokens=120) or "")
        except Exception:
            res.append("")
    return res, "iso-fallback"


def tr_ctx(llm, all_segs, idxs, prompt=SYS_CTX, before=1, after=1):
    """带上下文：每批仍多句，但附上文/下文；上下文用 · 标记，只译数字行。"""
    pre, post = _ctx_pack(all_segs, idxs, before, after)
    n = len(idxs)
    parts = []
    if pre:
        parts.append("【上文（仅供理解，不要翻译）】\n" +
                     "\n".join("· " + t for t in pre))
    parts.append("【待译】\n" + _numbered([all_segs[i]["text"] for i in idxs]))
    if post:
        parts.append("【下文（仅供理解，不要翻译）】\n" +
                     "\n".join("· " + t for t in post))
    body = "\n\n".join(parts)
    out = llm.chat(prompt, body)
    cand, ok = L._parse_numbered(out, n)
    if ok:
        return cand, "ctx"
    out2 = llm.chat(prompt + "\n★必须恰好输出 %d 行，只输出【待译】部分的译文。" % n, body)
    cand2, ok2 = L._parse_numbered(out2, n)
    if ok2:
        return cand2, "ctx-retry"
    res = []
    for i in idxs:
        try:
            res.append(llm.chat(L.SYS_T_ONE, all_segs[i]["text"], max_tokens=120) or "")
        except Exception:
            res.append("")
    return res, "ctx-fallback"


def tr_ctx2(llm, all_segs, idxs, prompt=SYS_CTX, before=1, after=1):
    """带上下文 + 小批量（每批 3 句），上下文更准、对齐风险更低。"""
    return tr_ctx(llm, all_segs, idxs, prompt, before, after)


# ======================================================================
# 3. 时间轴 / 写产物
# ======================================================================
def zh_len(t):
    return len([c for c in t if not c.isspace()])


def apply_duration(segs, mode):
    """按显示时长策略算出每句的显示区间。

    asr : [start, end]（现状）
    fit : [start, max(end, start + 中文字数/语速 + 缓冲)]，但不超过下一句开始
    """
    n = len(segs)
    for i, s in enumerate(segs):
        s["disp_start"] = s["start"]
        s["disp_end"] = s["end"]
    if mode == "asr":
        return
    for i, s in enumerate(segs):
        zl = zh_len(s.get("zh") or "")
        need = zl / L.ZH_RATE + 0.3          # 读完中文所需时间 + 缓冲
        e = max(s["end"], s["start"] + need)
        if i + 1 < n:
            e = min(e, max(s["start"] + 0.5, segs[i + 1]["start"] - 0.05))
        s["disp_end"] = max(s["disp_start"] + 0.4, e)


def write_srt(segs, path, bilingual=True):
    with open(path, "w", encoding="utf-8") as f:
        for i, s in enumerate(segs):
            head = "%d\n%s --> %s\n" % (i + 1, C.ts_srt(s["disp_start"]),
                                        C.ts_srt(s["disp_end"]))
            zh = s.get("zh") or ""
            body = (zh + "\n" + s["text"]) if (bilingual and zh) else (zh or s["text"])
            f.write(head + body + "\n\n")


# ======================================================================
# 4. 跑一个变体
# ======================================================================
def run_variant(name, cfg, all_segs):
    model = MODELS[cfg["model"]]
    if not os.path.isfile(model):
        print("!! 缺模型:", model)
        return
    d = os.path.join(OUT, name)
    os.makedirs(d, exist_ok=True)

    # 分批：iso 用大批判（跟现状一致），ctx 用小批
    if cfg["strat"] == "iso":
        idx_groups = [list(range(i, min(i + 12, len(all_segs))))
                      for i in range(0, len(all_segs), 12)]
    else:
        idx_groups = [list(range(i, min(i + 3, len(all_segs))))
                      for i in range(0, len(all_segs), 3)]

    segs = [dict(s) for s in all_segs]
    t0 = time.time()
    own, proc = L.start_server(model=model, url=L.DEFAULT_URL)
    try:
        llm = L.LLM(url=L.DEFAULT_URL)
        for gi, idxs in enumerate(idx_groups):
            if cfg["strat"] == "iso":
                cand, how = tr_iso(llm, all_segs, idxs)
            else:
                cand, how = tr_ctx(llm, all_segs, idxs)
            for j, i in enumerate(idxs):
                segs[i]["zh"] = (cand[j] if j < len(cand) else "") or ""
                segs[i]["how"] = how
    finally:
        L.stop_server(proc)
    trans_t = time.time() - t0

    # 截断策略
    n_cut = 0
    if cfg["cut"]:
        for s in segs:
            dur = max(0.5, s["end"] - s["start"])
            cap = int(min(L.MAX_ZH_CHARS, max(L.MIN_CAP_ZH, dur * L.ZH_RATE)))
            fixed = L._trim_to_budget(s.get("zh") or "", cap)
            if fixed != (s.get("zh") or ""):
                n_cut += 1
            s["zh"] = fixed
    apply_duration(segs, cfg["dur"])

    write_srt(segs, os.path.join(d, name + ".srt"))
    with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
        json.dump(dict(variant=name, cfg=cfg, trans_secs=round(trans_t, 1),
                       segs=segs), f, ensure_ascii=False, indent=1)
    print("  %-16s 用时 %5.1fs  截断 %d" % (name, trans_t, n_cut))


# ======================================================================
# 5. 汇总报告
# ======================================================================
def report():
    rows = []
    for name in sorted(VARIANTS):
        p = os.path.join(OUT, name, name + ".json")
        if not os.path.isfile(p):
            continue
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        segs = d["segs"]
        zl = [zh_len(s.get("zh") or "") for s in segs]
        voice = sum(s["end"] - s["start"] for s in segs)
        disp = sum(s["disp_end"] - s["disp_start"] for s in segs)
        # 读速：字数 / 显示时长
        rates = []
        for s in segs:
            du = s["disp_end"] - s["disp_start"]
            if du > 0:
                rates.append(zh_len(s.get("zh") or "") / du)
        # 与上一句的重叠
        ov = 0
        for i in range(len(segs) - 1):
            if segs[i]["disp_end"] > segs[i + 1]["disp_start"] + 0.01:
                ov += 1
        short = sum(1 for r in rates if r < 1.2)   # 中文太短（念完就没了）
        long_ = sum(1 for r in rates if r > 8.0)   # 中文太长（一屏塞不下）
        rows.append((name, len(segs), sum(zl), round(d["trans_secs"], 1),
                     round(sum(rates) / len(rates), 2),
                     round(min(rates), 2), round(max(rates), 2),
                     ov, short, long_, voice, disp))
    print()
    print("%-16s %4s %6s %7s %8s %8s %8s %5s %5s %5s %8s %8s"
          % ("变体", "段", "总字", "翻译s", "均字/秒", "最小", "最大",
             "重叠", "过短", "过长", "语音s", "显示s"))
    for r in rows:
        print("%-16s %4d %6d %7.1f %8.2f %8.2f %8.2f %5d %5d %5d %8.1f %8.1f"
              % r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-cache", action="store_true")
    ap.add_argument("--run", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()

    if a.build_cache:
        build_cache()
        return
    if a.report:
        report()
        return
    names = list(VARIANTS) if a.all else (a.run or [])
    if not names:
        print("指定 --build-cache / --run / --all / --report")
        return
    all_segs = load_cache()
    for name in names:
        if name not in VARIANTS:
            print("未知变体:", name)
            continue
        print("== %s ==" % name)
        run_variant(name, VARIANTS[name], all_segs)
    report()


if __name__ == "__main__":
    main()
