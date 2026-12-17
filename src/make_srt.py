# -*- coding: utf-8 -*-
"""
make_srt.py —— 预处理版：视频 → SRT/ASS 字幕文件（支持批量）

和 run_subpipe.py 的分工：
  run_subpipe.py = 内核（单片、参数多、输出到工作区）
  make_srt.py    = 封装（拖进去就能用、批量、产物落在视频旁边、双语/单语分开命名）

用法：
  python make_srt.py <视频或文件夹> [选项]

选项：
  --zh-only       只出中文（配音用）。默认双语 = 源语言 + 中文
  --out DIR       输出目录。默认 = 视频所在目录（不可写时自动回落到工作区）
  --lang XX       手动指定源语言（默认自动检测）
  --offset SEC    时间轴偏移秒（默认 0.55，实测 ASR 偏早）
  --start SEC     从第几秒开始（调试用）
  --dur SEC       处理多少秒（调试用）
  --batch-secs N  每批对白秒数（默认 20）
  --no-llm        只跑 ASR 不翻译（只出原文）
  --no-three-step 只做一步翻译（快，质量低）
  --legacy-nsp    退回旧的幻听判定（单 no_speech_prob 阈值），应急用
  --dry-run       只列出会处理什么，不真跑
  --quiet         不逐个打印流水线日志（只出汇总）

★ 为什么输出到视频旁边而不是工作区：
  产物找得到比"统一归档"重要。网盘/下载目录里一眼就能看到 .srt。
  但网盘（CloudDrive 挂载盘）可能只读 → 自动回落到 <工作区>\\out\\presub。

★ 命名规则（不重名不同物）：
  双语 → <片名>_bi.srt / .ass / .json
  单语 → <片名>_zh.srt / .ass / .json
  两种形态各跑一次不会互相覆盖。
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import subpipe_core as C   # noqa: E402

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv", ".ts", ".m4v",
             ".webm", ".mpg", ".mpeg", ".rmvb", ".rm", ".vob", ".3gp", ".ogv",
             ".iso", ".m2ts", ".mts"}
PY = sys.executable
RUNNER = os.path.join(HERE, "run_subpipe.py")
FALLBACK_OUT = os.path.join(WS, "out", "presub")


def find_videos(target):
    """target 可以是文件或文件夹；文件夹递归找视频（按扩展名白名单）。"""
    if os.path.isfile(target):
        return [target]
    out = []
    for root, dirs, files in os.walk(target):
        dirs.sort()
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in VIDEO_EXT:
                out.append(os.path.join(root, fn))
    return out


def writable(dirpath):
    """目录能不能写（网盘挂载盘常常只读）。"""
    try:
        t = os.path.join(dirpath, ".wtest.tmp")
        with open(t, "w") as f:
            f.write("x")
        os.remove(t)
        return True
    except Exception:
        return False


def build_cmd(video, outdir, a):
    cmd = [PY, RUNNER, video, "--out", outdir,
           "--out-suffix", "_zh" if a.zh_only else "_bi"]
    # ★ 2026-12-08 修复：--zh-only 之前**没有**传给 run_subpipe，
    #   只把 "_zh" 后缀传下去了 → 产物文件名是 _zh.srt，内容却还是双语的
    #   （中文 + 原文两行）。只中文版要给配音用，必须真的只留中文一行。
    if a.zh_only:
        cmd.append("--zh-only")
    if a.lang:
        cmd += ["--lang", a.lang]
    if a.offset is not None:
        cmd += ["--offset", str(a.offset)]
    if a.start is not None:
        cmd += ["--start", str(a.start)]
    if a.dur is not None:
        cmd += ["--dur", str(a.dur)]
    if a.batch_secs is not None:
        cmd += ["--batch-secs", str(a.batch_secs)]
    if a.no_llm:
        cmd.append("--no-llm")
    if a.no_three_step:
        cmd.append("--no-three-step")
    if a.legacy_nsp:
        cmd.append("--legacy-nsp")
    # ★ 2026-12-04：透传翻译模型与 llama-server 参数。
    #   桌面启动器用 `%*` 把用户参数原样传进来，如果不认这些参数，
    #   argparse 会直接报 unrecognized arguments → 整条命令跑不起来。
    if a.model:
        cmd += ["--model", a.model]
    if a.llm_ctx is not None:
        cmd += ["--llm-ctx", str(a.llm_ctx)]
    if a.llm_ngl is not None:
        cmd += ["--llm-ngl", str(a.llm_ngl)]
    return cmd


def outdir_for(video, a):
    """输出目录：默认视频旁边；不可写则回落到工作区。"""
    if a.out:
        d = os.path.abspath(a.out)
        os.makedirs(d, exist_ok=True)
        return d, None
    d = os.path.dirname(os.path.abspath(video))
    if writable(d):
        return d, None
    os.makedirs(FALLBACK_OUT, exist_ok=True)
    return FALLBACK_OUT, "视频所在目录不可写，已回落到 %s" % FALLBACK_OUT


def main():
    ap = argparse.ArgumentParser(
        description="预处理：视频 → SRT 字幕（批量）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="*",
                    help="视频文件或文件夹（可多选；留空则从剪贴板取）")
    ap.add_argument("--zh-only", action="store_true", help="只出中文（配音用）")
    ap.add_argument("--out", default=None, help="输出目录，默认视频旁边")
    ap.add_argument("--lang", default=None, help="源语言（默认自动检测）")
    ap.add_argument("--offset", type=float, default=None, help="时间轴偏移秒")
    ap.add_argument("--start", type=float, default=None, help="从第几秒开始")
    ap.add_argument("--dur", type=float, default=None, help="处理多少秒")
    ap.add_argument("--batch-secs", type=float, default=None, help="每批对白秒数")
    ap.add_argument("--no-llm", action="store_true", help="只跑 ASR 不翻译")
    ap.add_argument("--no-three-step", action="store_true", help="只做一步翻译")
    ap.add_argument("--legacy-nsp", action="store_true", help="退回旧幻听判定")
    ap.add_argument("--dry-run", action="store_true", help="只列出会处理什么")
    ap.add_argument("--quiet", action="store_true", help="不打印流水线日志")
    ap.add_argument("--model", default=None,
                    help="翻译模型 gguf 绝对路径（默认 = 预处理默认模型）")
    ap.add_argument("--llm-ctx", type=int, default=None,
                    help="llama-server context 长度（透传；显存不够时调小，如 4096）")
    ap.add_argument("--llm-ngl", type=int, default=None,
                    help="llama-server 上 GPU 层数（透传；默认 99 = 全部）")
    a = ap.parse_args()

    if not a.target:
        # ★ 无参数（双击 bat）→ 从剪贴板取路径。
        #   取源逻辑放在 Python 里，不在 bat 里用 for /f 读输出
        #   （for /f 读 Python 输出会把输出吃掉，变量永远空 —— 踩过的坑）。
        import get_clip
        v = get_clip._pick_line(get_clip.read_clip() or get_clip.read_clip_tk())
        if not v:
            print("没有指定视频，剪贴板里也没找到像路径的内容。")
            print("用法：把视频拖到本 bat 上，或把视频路径复制到剪贴板后再双击。")
            return 2
        a.target = [v]
        print("从剪贴板取到:", v)

    for t in a.target:
        if not os.path.exists(t):
            print("跳过（不存在）:", t)
    videos = []
    for t in a.target:
        if not os.path.exists(t):
            continue
        videos.extend(find_videos(t))
    # 去重但保持顺序
    seen = set()
    videos = [v for v in videos if not (v in seen or seen.add(v))]
    if not videos:
        print("没找到视频文件:", ", ".join(a.target))
        return 3

    form = "只出中文" if a.zh_only else "双语（源语言 + 中文）"
    print("=" * 68)
    print("预处理：%d 个视频 | 输出形态：%s" % (len(videos), form))
    print("=" * 68)

    if a.dry_run:
        for v in videos:
            d, _ = outdir_for(v, a)
            print("  %s\n    → %s" % (v, d))
        return 0

    t0 = time.time()
    done, failed = [], []
    for i, v in enumerate(videos, 1):
        name = os.path.splitext(os.path.basename(v))[0]
        d, fallback = outdir_for(v, a)
        suffix = "_zh" if a.zh_only else "_bi"
        srt = os.path.join(d, name + suffix + ".srt")
        print("\n" + "=" * 68)
        print("[%d/%d] %s" % (i, len(videos), os.path.basename(v)))
        if fallback:
            print("  ⚠ " + fallback)
        print("  输出 → %s" % d)
        print("=" * 68)

        cmd = build_cmd(v, d, a)
        t_run = time.time()
        if a.quiet:
            # 静默模式：仍要落盘日志，否则出错信息会丢
            logdir = os.path.join(WS, "logs")
            os.makedirs(logdir, exist_ok=True)
            lp = os.path.join(logdir, "presub_%d.log" % i)
            with open(lp, "w", encoding="utf-8") as lf:
                rc = subprocess.call(cmd, stdout=lf, stderr=subprocess.STDOUT)
        else:
            rc = subprocess.call(cmd)

        # ★ 不要猜文件名：run_subpipe 在带 --start/--dur 时会额外加 "_300s-45s" 之类后缀。
        #   改成扫目录 + 按修改时间筛，只认本次跑出来的。
        srt = find_product(d, name, suffix, t_run)
        if rc == 0 and srt:
            n = count_cues(srt)
            done.append((os.path.basename(v), srt, n, d))
            print("\n  ✅ %s  (%d 条)" % (srt, n))
        else:
            failed.append((os.path.basename(v), rc))
            print("\n  ❌ 失败 rc=%s%s" % (rc, "" if srt else "（没找到产物）"))

    print("\n" + "=" * 68)
    print("完成：成功 %d / 失败 %d，总耗时 %.1fs" % (len(done), len(failed), time.time() - t0))
    print("=" * 68)
    if done:
        print("产物清单：")
        for name, srt, n, d in done:
            print("  %-46s %4d 条   %s" % (name[:46], n, d))
    if failed:
        print("失败：")
        for name, rc in failed:
            print("  %s  rc=%s" % (name, rc))
    return 0 if not failed else 1


def find_product(outdir, name, suffix, since):
    """在输出目录里找本次跑出来的 SRT。

    ★ 不猜文件名 —— run_subpipe 在带 --start/--dur 时会额外加 "_300s-45s" 这类后缀。
      按「名字前缀 + 形态后缀 + 修改时间在本次运行之后」筛，取最新的那个。

    ★ 不用 glob：片名里可能有 [ ] ( ) 等字符，glob 会当元字符解析导致匹配不到
      （实测《零号追杀...[www.btsj6.com].mkv》就是这样找不到产物）。
      改用 os.listdir + 纯字符串判断，不受任何元字符影响。
    """
    try:
        entries = os.listdir(outdir)
    except OSError:
        return None
    cands = []
    tail = suffix + ".srt"
    for fn in entries:
        if not fn.lower().endswith(".srt"):
            continue
        if not (fn.startswith(name) and fn.endswith(tail)):
            continue
        p = os.path.join(outdir, fn)
        try:
            if os.path.getmtime(p) >= since - 2:
                cands.append(p)
        except OSError:
            pass
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def count_cues(srt_path):
    """数 SRT 的字幕条数（'序号' 开头且下一行是时间轴）。"""
    n = 0
    try:
        with open(srt_path, encoding="utf-8-sig") as f:
            lines = [l.rstrip("\n") for l in f]
        for i, l in enumerate(lines[:-1]):
            if l.strip().isdigit() and "-->" in lines[i + 1]:
                n += 1
    except Exception:
        pass
    return n


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已中断")
        sys.exit(130)
