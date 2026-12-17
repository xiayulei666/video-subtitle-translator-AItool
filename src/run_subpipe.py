#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
subpipe —— 外文影音自动中文字幕 · 一体化入口

用法：
  python run_subpipe.py <视频> --start 600 --dur 300 --lang en --target zh
  python run_subpipe.py <视频> --out D:\\out --offset 0.55
  python run_subpipe.py <视频> --play            # 出完字幕直接拉起播放器
  python run_subpipe.py <视频> --no-llm          # 只跑 ASR，不翻译（调试用）

流程：
  ffmpeg 抽音 → faster-whisper 转写 → 清洗 → LLM 三步翻译 → SRT/ASS
  → （可选）libmpv 播放验证

设计原则：
  · 每步产物都落盘，任何一步崩了不用从头跑
  · 参数一律有实测依据，见 ASR验证报告.md
  · LLM 服务由本进程管理，finally 必定关掉，不留显存占用
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import subpipe_core as C          # noqa: E402
import subpipe_llm as L           # noqa: E402

log = C.log

# ==========================================================================
# 预处理专用默认翻译模型
# ==========================================================================
# ★ 为什么单独定义、而不是改 subpipe_llm.DEFAULT_MODEL：
#   DEFAULT_MODEL 是**实时版** net_sub.py 的默认（`model=self.model or
#   L.DEFAULT_MODEL`）。改它会把实时版也切成大模型，而实时版 ASR 模型
#   常驻 4.0GB + 大模型 → 16.3GB 显存装不下 → OOM。
#   预处理版不播放、可以在翻译前释放 ASR 模型，所以能用更大的模型。
#   两者必须分开，各自独立。
#
# ★ 实测（2026-12-04，GoT 300-420s 同素材对比；峰值显存 / 译文完整性 / 速度）：
#     9B  Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K
#         ctx8192  峰值 9223 MiB   28/28 段  3.6x 实时
#         质量基线，但会整句错译（例："Knows all about where the Crows are
#         and what they're planning." → "他在打什么算盘？"）
#     26B Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced-IQ4_XS
#         ctx8192  峰值 15902 MiB（**仅余 401 MiB，危险**） 28/28 段  0.5x 实时  242字
#         ctx4096  峰值 15384 MiB（余量 919 MiB）             28/28 段  8.1x 实时  238字
#         ctx2048  峰值 14938 MiB（余量 1365 MiB）            28/28 段  8.6x 实时  224字
#         质量最好（"Lord of Bones" → "骨王大人"；"The half-hand" → "半手"）
#         ★ ctx8192 vs ctx4096 逐条 diff：28 段全齐，0 条明显变短，
#           总字数 281 vs 276（差 1.8%）→ **context 变短没有造成截断**
#         ★ 但 ctx2048 总字数掉到 224（-7.4%）→ 再降就开始截断，不采用
#         → 选 ctx4096
#         ⚠ 使用条件：翻译阶段峰值 15384 MiB，**跑预处理时不要同时开别的本地
#           LLM**（尤其 AI Mate 的 1324，它自己也占 6~9GB）→ 会 OOM。
#           需要留余量就显式 --llm-ctx 2048，或改用 9B（峰值 9223 MiB）。
#     27B Qwen3.8-27B-Uncensored-noMTP-IQ4_XS
#         ctx8192  峰值 15978 MiB  28/28 段  0.2x 实时（比 26B 还慢）
#         **未做 ctx4096 复测**
#     27B Qwen3.8-27B-RVN-IQ3_M-multilingual
#         ctx8192  峰值 15400 MiB 后 HTTP 500
#         ctx4096  峰值 13716 MiB（余量 2587 MiB）**仍然 HTTP 500**
#         → 实证**不是显存问题**：llama-server 原文是
#           "Failed to parse input at pos 41: /ajax_..."（chat template/tokenizer
#           解析不了输入）。原始日志：logs\llm_Qwen3.8-27B-RVN-IQ3_M-multil.log
# ★ 2026-12-08：路径改走 subpipe_paths。
#   绿色包模式下默认翻译模型 = 9B Q4_K_M（paul 拍板：固定 9B，26B 要 16GB 卡）；
#   开发模式下仍是 26B（2026-12-04 实测落地的那一版）。
try:
    from subpipe_paths import MODEL_DIR, TRANSLATE_MODEL_DEFAULT as PRE_DEFAULT_MODEL
except ImportError:                                    # pragma: no cover
    MODEL_DIR = r"C:\AI\llama.cpp\model"
    PRE_DEFAULT_MODEL = os.path.join(
        MODEL_DIR, "Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced-IQ4_XS.gguf")


def auto_ctx(model_path, ctx_override=None):
    """按模型大小自动选 llama-server 的 context 长度。

    ★ 为什么必须自动：桌面启动器「字幕预处理-*.bat」只透传 `%*`，
      不会带 --llm-ctx。如果大模型还按默认 8192 跑，实测峰值
      15902 MiB / 16303 MiB → **只剩 401 MiB 余量**，
      日常随便哪个程序占几百 MB 显存就会中途 OOM。
      实测同一个 Gemma4-26B：ctx8192 峰值 15902 MiB（0.5x 实时）、
      ctx4096 峰值 15384 MiB（8.1x 实时），译文质量逐条 diff 无截断。

    规则：权重 ≥ 10GB（大模型）→ 4096；否则 → 8192（保持原行为）。
    用户显式传 --llm-ctx 时以用户为准。
    """
    if ctx_override:
        return int(ctx_override)
    try:
        size_gb = os.path.getsize(model_path) / (1024.0 ** 3)
    except Exception:
        return 8192
    if size_gb >= 10.0:
        return 4096
    return 8192


def banner(t):
    log("")
    log("=" * 70)
    log("  " + t)
    log("=" * 70)


def stage_audio(src, workdir, start, dur, stream):
    banner("步骤 1/5  抽音轨")
    wav = os.path.join(workdir, "audio.wav")
    t0 = time.time()
    C.extract_audio(src, wav, start=start, duration=dur, stream=stream)
    mb = os.path.getsize(wav) / 1048576
    log(f"  音频: {wav}  ({mb:.1f} MB, 16kHz mono)  {time.time()-t0:.1f}s")
    return wav


def stage_asr(wav, lang, device):
    banner("步骤 2/5  语音转写")
    log("  参数: " + json.dumps(C.ASR_KW, ensure_ascii=False))
    segs, meta = C.transcribe(wav, lang, device=device)
    log(f"  语言={meta['lang']}({meta['lang_prob']})  段数={meta['n']}  "
        f"耗时={meta['secs']}s  速度={meta['realtime']}x 实时")
    if not segs:
        raise RuntimeError("ASR 零输出——检查音轨是否选对（--astream）")
    return segs, meta


def stage_clean(segs, offset, legacy_nsp=False):
    banner("步骤 3/5  清洗 + 时间轴对齐")
    segs, stat = C.clean(segs, offset=offset, legacy_nsp=legacy_nsp)
    dur = sum(s.end - s.start for s in segs)
    log(f"  保留 {len(segs)} 段，覆盖 {dur:.1f}s，偏移 {offset:+.2f}s")
    return segs, stat


def vram_used_mib():
    """当前专用显存占用（MiB）。取不到就返回 -1。"""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return -1


def wait_vram_drop(target_mib, timeout=30.0):
    """等显存回落到 target_mib 以下（等 CTranslate2 把权重真正还给系统）。

    ★ 为什么必须等：core 改成「ASR 模型常驻」后，翻译阶段 ASR 的 ~4.0GB
      一直占着。27B 翻译模型要 11.7~14GB → 4.0 + 14 = 18GB > 16.3GB 上限
      → 必然 OOM。所以翻译前必须释放 ASR 模型。
    ★ 而且释放**不是瞬时的**：实测「刚 release 完立刻采样」显存还没降
      （4557 → 4688 MiB，不降反升），要过几秒才回落，所以这里轮询等待。
    """
    t0 = time.time()
    while time.time() - t0 < timeout:
        cur = vram_used_mib()
        if cur < 0 or cur <= target_mib:
            return cur, time.time() - t0
        time.sleep(1.0)
    return vram_used_mib(), time.time() - t0


def stage_translate(segs, llm_url, model_name, batch_secs, no_three_step,
                    model=None, ctx=8192, ngl=99, log_tag="",
                    use_context=True, use_glossary=True, no_cut=True,
                    temp=0.3, glossary_votes=1):
    banner("步骤 4/5  三步翻译")
    batches = L.pack_batches(segs, max_secs=batch_secs)
    log(f"  分 {len(batches)} 批（每批 ≤ {batch_secs}s 对白）")

    # ★ 2026-12-04：起翻译模型之前，先把常驻的 ASR 模型释放掉。
    #   原因：core 改成模型常驻后 ASR 占 ~4.0GB 不走；
    #   27B 翻译模型 11.7~14GB → 合计 15.7~18GB，超过 16.3GB 显存上限 → OOM。
    #   9B（默认）不受影响（4.0 + 6.9 = 10.9GB），但这里统一释放，
    #   好处是翻译阶段显存干净、27B 也能跑。
    # ★ pre 必须在**释放之前**采：释放后显存已经回落了，
    #   再采就只剩回落后的值，算出来的目标会小到永远等不到（空等超时）。
    pre = vram_used_mib()
    if C.release_model():
        log("  [显存] 已释放常驻 ASR 模型，等显存回落后再起翻译模型"
            "（释放前 %d MiB）" % pre)
        cur, waited = wait_vram_drop(max(0, pre - 3000), timeout=30.0)
        log("  [显存] 等待 %.1fs 后回到 %d MiB" % (waited, cur))

    # ★ llm-server 的日志**按模型分文件**：start_server 用 "w" 模式打开，
    #   下一轮会把上一轮的原始报错冲掉（实测 27B 的 out of memory 原文就是这样
    #   丢的，结论只剩推断）。分文件才能留住每次尝试的原始报错。
    _tag = log_tag or os.path.splitext(os.path.basename(
        model or PRE_DEFAULT_MODEL))[0][:28]
    own, proc = L.start_server(model=model or PRE_DEFAULT_MODEL, url=llm_url,
                               ctx=ctx, ngl=ngl,
                               logfile=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "logs",
        "llm_%s.log" % _tag))
    stats = dict(batches=len(batches))
    try:
        llm = L.LLM(url=llm_url, model_name=model_name, temperature=temp)

        # ★ 2026-12-12：先生成本片专名对照表（一次 LLM 调用）。
        #   动机（实测）：换模型/加上下文/改提示词都救不了专名，每个模型翻得还不一样
        #     the half-hand  → 9B「半手」/ 9B+上下文「断手」/ 12B「半手」/ 26B「独臂手」
        #     Winterfell     → 12B 干脆照抄英文「温特fell」
        #   显式给表才能锁死译名。失败不影响主流程（返回空表）。
        glossary = {}
        if use_glossary:
            try:
                from glossary import build_glossary
                glossary = build_glossary(llm, segs, votes=glossary_votes)
                if glossary:
                    log(f"  专名表 {len(glossary)} 条: " +
                        ", ".join("%s→%s" % (k, v) for k, v in list(glossary.items())[:8]))
                else:
                    log("  专名表为空（LLM 没给出可用条目），继续")
            except Exception as e:
                log("  专名表生成失败（不影响翻译）: %s" % str(e)[:80])

        t0 = time.time()
        for i, b in enumerate(batches, 1):
            L.translate_batch(llm, b, three_step=not no_three_step,
                               use_context=use_context, all_segs=segs,
                               glossary=glossary or None, no_cut=no_cut)
            log(f"    [{i}/{len(batches)}] {len(b)} 段 → 已译")
        stats["secs"] = round(time.time() - t0, 1)
        stats["llm_calls"] = llm.calls
        stats["glossary"] = len(glossary)
    finally:
        L.stop_server(proc)

    zh = sum(1 for s in segs if s.zh)
    src_dur = sum(s.end - s.start for s in segs)
    zh_chars = sum(C.zh_chars(s.zh) for s in segs)
    ratio = (zh_chars / C.ZH_RATE) / max(0.1, src_dur)
    stats.update(translated=zh, total=len(segs), zh_chars=zh_chars,
                 zh_over_src=round(ratio, 2),
                 realtime=round(src_dur / max(0.1, stats["secs"]), 1))
    log(f"  译文 {zh}/{len(segs)} 段，{zh_chars} 字，字幕时长比 {ratio:.2f}x")
    log(f"  翻译速度 {stats['realtime']}x 实时，LLM 调用 {llm.calls} 次")
    if ratio > 1.0:
        log(f"  ⚠ 字幕比原声长 {ratio:.2f}x，会有溢出——建议调小 --batch 或换更强的字数约束")
    return stats


def stage_subs(segs, outdir, base_name, w, h, zh_only, karaoke, split_long=True):
    banner("步骤 5/5  生成字幕文件")
    srt = os.path.join(outdir, base_name + ".srt")
    ass = os.path.join(outdir, base_name + ".ass")
    # ★ 2026-12-12：翻译层不再硬截译文，长句在显示层切行（内容不丢）
    n1 = C.write_srt(segs, srt, bilingual=not zh_only, zh_only=zh_only,
                      split_long=split_long)
    n2 = C.write_ass(segs, ass, width=w, height=h, bilingual=not zh_only,
                     karaoke=karaoke, zh_only=zh_only)
    log(f"  SRT: {srt}  ({n1} 段)")
    log(f"  ASS: {ass}  ({n2} 条事件，含逐词高亮)")
    return srt, ass


def stage_play(video, ass, offset):
    banner("附加  播放验证")
    # ★ python-mpv 在 Windows 上靠 %PATH% 找 libmpv-2.dll，必须在 import 之前设置
    os.environ["PATH"] = C.MPV_DEPS + os.pathsep + os.environ["PATH"]
    import mpv
    # ★ 这个 python-mpv 版本：除 log_handler/loglevel/start_event_thread 外，
    #   所有 kwargs 都会被当 mpv 选项，且 vid/audio 是轨道 ID 不是开关。
    #   带值的选项一律用 kwargs 下划线形式。
    p = mpv.MPV(keep_open='yes', hwdec='auto-safe', loglevel='warn')
    p.command("loadfile", video.replace("\\", "/"), "replace")
    time.sleep(2.5)
    p.command("sub-add", ass.replace("\\", "/"))
    p.command("set", "sub-delay", str(-offset))    # mpv 用 sub-delay 正数表示字幕提前
    time.sleep(1.0)
    subs = [t for t in p.track_list if t.get("type") == "sub"]
    log(f"  字幕轨数: {len(subs)}，已设置 sub-delay={-offset}")
    log("  播放器窗口已打开，Ctrl+C 关闭")
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        p.terminate()
        log("  已关闭播放器")


def main():
    ap = argparse.ArgumentParser(description="外文影音自动中文字幕流水线")
    ap.add_argument("video", help="输入视频")
    ap.add_argument("--start", type=float, default=None, help="起始秒")
    ap.add_argument("--dur", type=float, default=None, help="时长秒")
    ap.add_argument("--lang", default="auto",
                    help="源语言：auto=自动检测（默认）/ en / it / ja / zh …")
    ap.add_argument("--target", default="zh", help="目标语言（当前仅 zh）")
    ap.add_argument("--out", default=None, help="输出目录，默认 <工作区>\\out\\subpipe")
    ap.add_argument("--name", default=None, help="输出文件名主干")
    ap.add_argument("--offset", type=float, default=C.DEFAULT_OFFSET,
                    help=f"字幕偏移秒（默认 {C.DEFAULT_OFFSET}，实测 ASR 偏早）")
    ap.add_argument("--batch-secs", type=float, default=20.0, help="每批对白秒数")
    ap.add_argument("--astream", type=int, default=0, help="音轨序号")
    ap.add_argument("--vstream", type=int, default=0, help="视频轨序号（仅用于读分辨率）")
    ap.add_argument("--device", default="cuda", help="cuda / cpu")
    ap.add_argument("--llm-url", default=L.DEFAULT_URL)
    ap.add_argument("--model-name", default=None)
    ap.add_argument("--zh-only", action="store_true", help="只出中文字幕（配音用）")
    ap.add_argument("--no-karaoke", action="store_true", help="ASS 不做逐词高亮")
    ap.add_argument("--no-llm", action="store_true", help="只跑 ASR，不翻译")
    ap.add_argument("--no-three-step", action="store_true", help="只做一步翻译（快，质量低）")
    ap.add_argument("--play", action="store_true", help="结束后拉起播放器")
    ap.add_argument("--out-suffix", default="_zh",
                    help="输出文件名后缀（默认 _zh；双语用 _bi，只中文用 _zh）")
    ap.add_argument("--legacy-nsp", action="store_true",
                    help="退回旧的幻听判定（单 no_speech_prob 阈值），应急用")
    ap.add_argument("--model", default=None,
                    help="翻译模型 gguf 绝对路径（默认 = 预处理专用默认模型，"
                         "见 PRE_DEFAULT_MODEL）")
    # ★ 2026-12-04 新增：llama-server 的 context / 上卡层数可调。
    #   27B 级模型权重 11.7~14GB，ctx=8192 的 KV 缓存还要再吃 1~2GB，
    #   在 16.3GB 显存的机器上会贴顶甚至 OOM（实测 27B_RVN_IQ3M 峰值
    #   15400 MiB 后 HTTP 500）。调小 ctx 是最直接的缓解手段。
    ap.add_argument("--llm-ctx", type=int, default=None,
                    help="llama-server 的 context 长度（默认按模型大小自动："
                         "权重≥10GB 用 4096，否则 8192；可显式指定）")
    ap.add_argument("--llm-ngl", type=int, default=99,
                    help="llama-server 上 GPU 的层数（默认 99 = 全部；"
                         "显存不够时调小）")
    # ★ 2026-12-12 新增：翻译质量三件套的开关（默认全开，可单独关掉回退）
    ap.add_argument("--no-context", action="store_true",
                    help="不给翻译模型上下文（默认给前后各 1 句）")
    ap.add_argument("--no-glossary", action="store_true",
                    help="不生成专名对照表（默认生成）")
    ap.add_argument("--zh-cut", action="store_true",
                    help="把译文硬截到「语音时长×4.5字」（旧行为，会丢内容）")
    # ★ 2026-12-12 新增：采样温度 / 专名表投票次数。
    #   --temp 0（贪心解码）：实测把同一素材重复 3 次的逐条一致率
    #     从 4/28 提到 10/28（14%→36%），翻译内容也更忠实。
    #   --glossary-votes 3：专名表一次生成会飘（Winterfell→临冬城 / 冬堡），
    #     多次生成取多数票更稳。默认 1 = 老行为。
    ap.add_argument("--temp", type=float, default=0.3,
                    help="LLM 采样温度（0 = 贪心解码，最稳；默认 0.3）")
    ap.add_argument("--glossary-votes", type=int, default=1,
                    help="专名表生成次数（>1 时取多数票；默认 1）")
    a = ap.parse_args()

    if not os.path.isfile(a.video):
        print("找不到视频:", a.video)
        return 2

    src = os.path.abspath(a.video)
    base_name = a.name or os.path.splitext(os.path.basename(src))[0]
    suffix = ""
    if a.start is not None:
        suffix = "_%ds" % int(a.start)
        if a.dur:
            suffix += "-%ds" % int(a.dur)
    base_name = base_name + suffix + a.out_suffix

    outdir = a.out or os.path.join(C.WS_ROOT, "out", "subpipe")
    workdir = os.path.join(outdir, "work_" + base_name)
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(workdir, exist_ok=True)

    T0 = time.time()
    banner("素材信息")
    info = C.media_info(src)
    log("  " + json.dumps(info, ensure_ascii=False))
    if a.vstream == 0:
        v = info.get("video") or {}
        W, H = v.get("w") or 1920, v.get("h") or 1080
    else:
        W, H = 1920, 1080
    log(f"  输出分辨率基准: {W}x{H}")
    if info["audio_tracks"] == 0:
        print("该文件没有音轨")
        return 3
    if info["audio_tracks"] > 1:
        log(f"  ⚠ 有 {info['audio_tracks']} 条音轨，当前用 astream={a.astream}")

    wav = stage_audio(src, workdir, a.start, a.dur, a.astream)

    # ★ 语种：决定输出「只出中文」还是「源语言 + 中文」
    #   离线这里已经抽了整段音轨，直接拿它检测，比实时流准得多。
    src_lang = (a.lang or "auto").lower()
    lp = None
    if src_lang in ("auto", ""):
        banner("步骤 1.5/5  语种检测")
        t_det = time.time()
        src_lang, lp, det = C.detect_lang([wav], device=a.device, windows_per_wav=3)
        top3 = det.get("top3", []) if isinstance(det, dict) else []
        log(f"  检测 = {src_lang} {C.lang_name(src_lang)}（{lp*100:.0f}%，"
            f"耗时 {time.time()-t_det:.1f}s）")
        log("  候选: " + " ".join("%s:%.0f%%" % (t["lang"], t["prob"] * 100) for t in top3))
        if not src_lang:
            log("  检测失败，退回 en（可用 --lang 手动指定）")
            src_lang = "en"
        elif lp < 0.5:
            log(f"  ⚠ 置信度偏低（{lp*100:.0f}%），可能误判；"
                "如字幕语言不对请用 --lang 手动指定")
    else:
        log(f"  源语言手动指定: {src_lang} {C.lang_name(src_lang)}")
    # ★ 2026-12-08 修正两个概念被混用的问题：
    #   src_is_zh —— 源语言本来就是中文 → **不用翻译**，ASR 原文直接当中文行
    #   zh_only   —— 输出形态：只出中文一行（配音用），**照常翻译**
    #   之前写成 zh_only = bool(a.zh_only) or C.is_zh(src_lang)，
    #   结果「只中文（配音用）」这个选项被当成了「源语言是中文」→
    #   英文片 + --zh-only 会**跳过翻译**，产出的 _zh.srt 里一行中文都没有，
    #   只有英文原文（实测：桌面的「字幕预处理-只中文.bat」就是这个毛病）。
    src_is_zh = C.is_zh(src_lang)
    zh_only = bool(a.zh_only)
    if src_is_zh:
        log("  输出形态: 只出中文（源语言就是中文，不翻译）")
    elif zh_only:
        log(f"  输出形态: 只出中文（配音用；源语言 {C.lang_name(src_lang)}）")
    else:
        log(f"  输出形态: {C.lang_name(src_lang)} + 中文 双语")

    segs, meta = stage_asr(wav, src_lang, a.device)
    segs, cstat = stage_clean(segs, a.offset, legacy_nsp=a.legacy_nsp)

    tstat = {}
    if src_is_zh:
        # 源语言就是中文 → 不翻译，ASR 原文直接当中文行
        banner("步骤 4/5  跳过翻译（源语言即中文）")
        for s in segs:
            s.zh = s.text
            s.zh_tr = "source_zh"
        tstat = dict(skipped=True, reason="source_is_chinese", total=len(segs))
    elif not a.no_llm:
        _model_path = a.model or PRE_DEFAULT_MODEL
        _ctx = auto_ctx(_model_path, a.llm_ctx)
        if a.llm_ctx is None:
            log("  [llm] 模型 %.1fGB → 自动用 ctx=%d"
                % (os.path.getsize(_model_path) / (1024.0 ** 3), _ctx))
        tstat = stage_translate(segs, a.llm_url, a.model_name, a.batch_secs,
                                a.no_three_step, model=a.model,
                                ctx=_ctx, ngl=a.llm_ngl,
                                use_context=not a.no_context,
                                use_glossary=not a.no_glossary,
                                no_cut=not a.zh_cut,
                                temp=a.temp,
                                glossary_votes=a.glossary_votes)

    srt, ass = stage_subs(segs, outdir, base_name, W, H, zh_only,
                          not a.no_karaoke, split_long=not a.zh_cut)

    final_meta = dict(media=info, asr=meta, clean=cstat, translate=tstat,
                      src_lang=src_lang, lang_prob=lp, zh_only=zh_only,
                      offset=a.offset, segs=len(segs), total_secs=round(time.time() - T0, 1))
    C.save_json(segs, final_meta, os.path.join(outdir, base_name + ".json"))

    banner("完成")
    log(f"  总耗时 {final_meta['total_secs']}s")
    log(f"  产物: {srt}")
    log(f"        {ass}")
    log(f"        {os.path.join(outdir, base_name + '.json')}")
    if not a.no_llm and tstat.get("realtime"):
        src_secs = a.dur or info["duration"]
        log(f"  全链路速度: {src_secs/max(1,final_meta['total_secs']):.1f}x 实时")
        log("  → 字幕处理跑在播放前面，可支撑实时方案")

    if a.play:
        stage_play(src, ass, a.offset)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("\n已中断")
        sys.exit(130)
