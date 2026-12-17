# -*- coding: utf-8 -*-
"""片源体检工具 —— 判断一个在线视频链接能不能被我们的字幕流水线处理。

★ 定位：这是**只读的诊断工具**，不碰任何业务代码。
  先用它把「你的片源属于哪一类、缺什么」摸清楚，再决定怎么做。

用法：
  python src\\probe_source_doctor.py <url>
  python src\\probe_source_doctor.py <url> --headers "User-Agent: Mozilla/5.0|Origin: https://x.com"
  python src\\probe_source_doctor.py <url> --probe-seek      # 额外测 seek（会多拉几个片段）
  python src\\probe_source_doctor.py --self                 # 用公开测试流自检

输出六项体检指标 + 一句结论。
"""
import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import subpipe_core as C   # noqa: E402

FFPROBE = C.FFPROBE
FFMPEG = C.FFMPEG

# 常见的「被防盗链挡」特征
BLOCK_HINTS = ("403", "Forbidden", "401", "Unauthorized", "404", "Not Found")


def parse_headers(s):
    """'A: 1|B: 2' → ['A: 1', 'B: 2']"""
    if not s:
        return []
    return [x.strip() for x in s.split("|") if x.strip()]


def fetch_text(url, headers, timeout=15):
    """抓 playlist 文本（HLS 的 m3u8 是纯文本，能直接看出加密方式）。"""
    req = urllib.request.Request(url)
    default_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
    ua = default_ua
    for h in headers:
        parts = h.split(":", 1)
        if len(parts) == 2:
            name, val = parts[0].strip(), parts[1].strip()
            if name.lower() == "user-agent":
                ua = val
            else:
                req.add_header(name, val)
    req.add_header("User-Agent", ua)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(400000).decode("utf-8", "replace"), r.status, None
    except urllib.error.HTTPError as e:
        return "", e.code, str(e.reason)
    except ssl.SSLError as e:
        # ★ 本机 Python 的 CA 链不认这个站（ffmpeg 用 gnutls，自带 CA，不受影响）。
        #   体检工具只需要「看到 playlist 文本」，所以这里降级为不校验证书，
        #   并且**必须在输出里标明**——只用于诊断，不要把这个模式用到下载链路。
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return (r.read(400000).decode("utf-8", "replace"), r.status,
                        "SSL 证书未通过校验（已降级跳过校验，仅用于诊断）")
        except Exception as e2:
            return "", None, "SSL 失败且降级也失败: %s" % str(e2)[:120]
    except Exception as e:
        return "", None, str(e)[:200]


def probe_format(url, headers):
    """ffprobe 读流信息。返回 (ok, info, err)。"""
    cmd = [FFPROBE, "-v", "error"]
    for h in headers:
        cmd += ["-headers", h + "\r\n"]
    cmd += ["-user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "-show_entries",
            "format=format_name,duration,bit_rate,size:"
            "stream=index,codec_type,codec_name,channels,sample_rate,width,height",
            "-of", "json", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=60)
        if r.returncode != 0:
            return False, None, r.stderr.decode("utf-8", "replace").strip()[:300]
        return True, json.loads(r.stdout.decode("utf-8", "replace")), None
    except Exception as e:
        return False, None, str(e)[:200]


def check_encryption(url, headers):
    """看 m3u8 里的加密标签。返回 (kind, detail)。"""
    txt, code, err = fetch_text(url, headers)
    if not txt:
        return None, ("HTTP %s %s" % (code, err or "")) if code else ("拉不到 playlist: %s" % err)
    if "#EXTM3U" not in txt[:200]:
        return None, "不是 HLS playlist（无 #EXTM3U）"
    keys = re.findall(r"#EXT-X-KEY:([^\r\n]+)", txt)
    sess = re.findall(r"#EXT-X-SESSION-KEY:([^\r\n]+)", txt)
    if sess:
        return "DRM", "发现 #EXT-X-SESSION-KEY（DRM 级，如 Widevine/FairPlay）—— ffmpeg 无解"
    if keys:
        methods = set()
        for k in keys:
            m = re.search(r"METHOD=([^,:]+)", k)
            if m:
                methods.add(m.group(1))
        if methods == {"AES-128"}:
            return "AES-128", "标准 AES-128，ffmpeg 会自动取 key 并解密（key 需公开可访问）"
        return "OTHER", "加密方式 = %s" % ",".join(sorted(methods))
    return "NONE", "无加密"


def test_no_headers(url, headers):
    """对比：不带 headers 能不能读。"""
    if not headers:
        return None
    ok, _, err = probe_format(url, [])
    if ok:
        return "不带 headers 也能读 → 防盗链不严"
    return "不带 headers 读失败 → 需要 headers（%s）" % (err or "")[:80]


def test_extract(url, headers, start, dur=3.0, outdir=None):
    """用我们自己的 extract_audio 抽一段，返回 (ok, 说明, 秒数)。"""
    outdir = outdir or os.path.join(C.WS_ROOT, "out", "_doctor")
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, "doctor_%d.wav" % int(start))
    cmd = [FFMPEG, "-y", "-v", "error"]
    for h in headers:
        cmd += ["-headers", h + "\r\n"]
    cmd += ["-user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "-ss", "%.3f" % start, "-i", url, "-t", "%.3f" % dur,
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", out]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        dt = time.time() - t0
    except Exception as e:
        return False, "异常 %s" % str(e)[:100], 0.0
    if r.returncode != 0 or not os.path.isfile(out):
        return False, (r.stderr.decode("utf-8", "replace").strip()[:160] or "ffmpeg 失败"), dt
    kb = os.path.getsize(out) // 1024
    if kb < 5:
        return False, "抽出来是空的（%d KB）" % kb, dt
    return True, "抽到 %d KB（%.1fs 内，%.1fx 实时）" % (kb, dt, dur / max(dt, 0.01)), dt


def detect_115(url):
    """识别 115 直链特征，并给出「实时流能不能用」的判断。"""
    hints = []
    low = url.lower()
    for dom in ("115.com", "115cdn.com", "cdnfhnfile.com", "fhnfile.com",
                "115vod.com", "bdstatic.com", "anxia.com"):
        if dom in low:
            hints.append(dom)
    if not hints:
        return None, ""
    tips = [
        "115 自 2025-12 起强制 referer 防盗链，直链有效期压缩到 120 秒，且绑定 IP",
        "只靠直链做「实时字幕流」撑不到片尾（一部片要 6 分钟以上）",
        "可行用法：先一次性下载（或用 CloudDrive2 挂载成盘符）再处理",
    ]
    return "115", "；".join(tips) + "（命中域名 %s）" % ",".join(hints)


def test_local_path(path, chunk=20.0):
    """本地路径 / 挂载盘 模式：测「读一块音频要多久」，直接决定能否跑赢播放。"""
    print("[本地/挂载盘] %s" % path)
    if not os.path.isfile(path):
        print("    ✗ 路径不存在")
        return None
    size = os.path.getsize(path)
    print("    大小 = %.1f GB" % (size / 1073741824.0))
    out = os.path.join(C.WS_ROOT, "out", "_doctor", "local_chunk.wav")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    t0 = time.time()
    r = subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", "60", "-i", path,
                        "-t", "%.1f" % chunk, "-vn", "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", out], capture_output=True, timeout=180)
    dt = time.time() - t0
    if r.returncode != 0 or not os.path.isfile(out):
        print("    ✗ 抽音频失败:", r.stderr.decode("utf-8", "replace")[:160])
        return None
    kb = os.path.getsize(out) // 1024
    print("    抽 %.0fs 音频耗时 %.1fs（%.2fx 实时）→ %s"
          % (chunk, dt, chunk / max(dt, 0.01),
             "跑得赢播放 ✓" if chunk / max(dt, 0.01) > 1.0 else "跑不赢播放 ✗"))
    return dt


def doctor(url, headers, probe_seek=False):
    print("=" * 68)
    print("链接:", url[:110] + ("..." if len(url) > 110 else ""))
    if headers:
        print("headers:", headers)
    print("=" * 68)

    verdicts = []

    print("\n[1] 读流信息")
    ok, info, err = probe_format(url, headers)
    if not ok:
        print("    ✗ ffprobe 失败:", err)
        verdicts.append("读不到流")
    else:
        fmt = info.get("format", {})
        print("    容器/协议 =", fmt.get("format_name"))
        print("    时长 = %s 秒   码率 = %s" % (fmt.get("duration"), fmt.get("bit_rate")))
        for s in info.get("streams", []):
            if s.get("codec_type") == "audio":
                print("    音频: %s %sch %sHz" % (s.get("codec_name"),
                                                s.get("channels"), s.get("sample_rate")))
            elif s.get("codec_type") == "video":
                print("    视频: %s %sx%s" % (s.get("codec_name"),
                                          s.get("width"), s.get("height")))

    print("\n[2] 加密情况")
    kind, detail = check_encryption(url, headers)
    print("    %s —— %s" % (kind or "N/A", detail))
    if kind == "DRM":
        verdicts.append("DRM 无解")
    elif kind == "AES-128":
        verdicts.append("AES-128（可解，但要确认 key 能取到）")
    elif kind == "NONE":
        verdicts.append("无加密")

    print("\n[2b] 115 特征")
    k115, d115 = detect_115(url)
    if k115:
        print("    " + d115)
        verdicts.append("115 直链")
    else:
        print("    非 115 域名")

    print("\n[3] 防盗链")
    th = test_no_headers(url, headers)
    if th:
        print("   ", th)
        if "失败" in th:
            verdicts.append("需要 headers")

    print("\n[4] 实抽一段音频（用我们自己的 extract_audio 同款命令）")
    ok4, msg4, dt4 = test_extract(url, headers, 0)
    print("    t=0     :", "✓ " + msg4 if ok4 else "✗ " + msg4)
    if ok4:
        verdicts.append("能抽音频")

    if probe_seek:
        print("\n[5] seek 能力（分块流程的前提）")
        dur = 0
        ok, info2, _ = probe_format(url, headers)
        if ok:
            try:
                dur = float(info2.get("format", {}).get("duration") or 0)
            except Exception:
                dur = 0
        for frac in (0.25, 0.6):
            st = dur * frac
            if st < 5:
                continue
            ok5, msg5, _ = test_extract(url, headers, st)
            print("    t=%.0fs : %s" % (st, "✓ " + msg5 if ok5 else "✗ " + msg5))
            if not ok5:
                verdicts.append("seek 失败 → 分块方案不适用")
                break
    else:
        print("\n[5] seek 能力：未测（加 --probe-seek 开启）")

    print("\n" + "=" * 68)
    if not verdicts:
        print("结论: ✗ 这个链接当前不可用")
    elif "DRM 无解" in verdicts:
        print("结论: ✗ DRM 内容 —— 放弃（Widevine/FairPlay 硬件级，ffmpeg/播放器都无解）")
    elif "115 直链" in verdicts:
        print("结论: ⚠ 115 直链 —— 能拉，但「实时字幕流」不可行（120 秒就过期）")
        print("      可行用法：① 先下载整片再处理（现有离线流水线直接用）")
        print("            ② 用 CloudDrive2 挂载成盘符，当普通本地路径处理（零改动）")
    else:
        print("结论: ✓ 这个链接可以直接喂给我们的流水线")
        print("      属于 A 类（直链/HLS）。" +
              ("注意链接会过期，中途断了要重新取。" if "AES-128" in verdicts or "需要 headers" in verdicts else ""))
        if "需要 headers" in verdicts:
            print("      用法: --headers \"User-Agent: xxx|Referer: xxx\"")
    print("=" * 68)
    return verdicts


SELF_URL = "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="在线片源体检")
    ap.add_argument("url", nargs="?", default=SELF_URL)
    ap.add_argument("--headers", default="", help="'User-Agent: xxx|Origin: xxx'")
    ap.add_argument("--probe-seek", action="store_true")
    ap.add_argument("--self", action="store_true", help="用公开测试流自检")
    ap.add_argument("--local", action="store_true",
                    help="把 url 当作本地路径/挂载盘路径，测读速")
    a = ap.parse_args()
    if a.local:
        test_local_path(a.url)
    else:
        url = SELF_URL if a.self else a.url
        doctor(url, parse_headers(a.headers), a.probe_seek)
