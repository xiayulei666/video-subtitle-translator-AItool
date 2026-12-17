# -*- coding: utf-8 -*-
"""
download_model.py —— 让朋友自己下载模型（包内不含模型）

用法：
    python download_model.py list     列出可选模型
    python download_model.py asr      语音识别模型 faster-whisper-large-v3 (2.9GB)
    python download_model.py 9b       翻译模型 Qwen3.8-9B Q4_K_M (5.4GB)
    python download_model.py 26b      翻译模型 Gemma4-26B IQ4_XS (12.6GB)

★ 特性：
  · 断点续传（.part 临时文件，中断再敲一次同一条命令即可继续）
  · SHA256 校验（对不上会自动删掉重下一遍）
  · 自动走系统代理（Windows 代理开着但 urllib 不读它是已知坑）
  · 下载源 hf-mirror.com，国内可直连
"""
import hashlib
import os
import shutil
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MODELS_DIR = os.path.join(ROOT, "models")
MIRROR = "https://hf-mirror.com"

# ---------------------------------------------------------------- 模型表
MODELS = {
    "asr": {
        "name": "语音识别模型 (ASR) faster-whisper-large-v3",
        "size": "2.9 GB",
        "repo": "Systran/faster-whisper-large-v3",
        "dest": os.path.join(MODELS_DIR, "asr", "faster-whisper-large-v3"),
        "files": [
            ("config.json", 2394, None),
            ("model.bin", 3087284237,
             "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"),
            ("preprocessor_config.json", 340, None),
            ("tokenizer.json", 2480617, None),
            ("vocabulary.json", 1068114, None),
        ],
        "note": "必需。语音识别（听写）用的模型。",
    },
    "9b": {
        "name": "翻译模型 Qwen3.8-9B-Distill (Q4_K_M)",
        "size": "5.4 GB",
        "repo": "ge525/Qwen3.8-9B-Distill-uncensored-heretic-Q4_K_M-GGUF",
        "dest": MODELS_DIR,
        "files": [
            ("qwen3.8-9b-distill-uncensored-heretic-q4_k_m.gguf", 5780090624,
             "694cd96557f5b68cd00f0759ef26b75a67f275d717b5d124e8252d15c8eeb58c"),
        ],
        "note": "推荐。12GB 显存的显卡就够用。",
    },
    "26b": {
        "name": "翻译模型 Gemma4-26B-A4B (IQ4_XS)",
        "size": "13.0 GB",
        "repo": "HauhauCS/Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced",
        "dest": MODELS_DIR,
        "files": [
            ("Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced-IQ4_XS.gguf",
             13917726048,
             "61b277f4dde555fc6c04c9024a9580ef8c83f2f19504f3989a15f95684257426"),
        ],
        "note": "译文质量最好，但需要 16GB 显存，跑得也慢 3 倍。",
    },
}


def log(*a):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print(*a, flush=True)


# ---------------------------------------------------------------- 代理
def system_proxy():
    """读 Windows 系统代理（urllib 不会自己读）。失败返回 ''。"""
    for env in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        v = os.environ.get(env, "").strip()
        if v:
            return v
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        val, _ = winreg.QueryValueEx(key, "ProxyEnable")
        if val:
            srv, _ = winreg.QueryValueEx(key, "ProxyServer")
            return "http://" + srv
    except Exception:
        pass
    return ""


def make_opener():
    p = system_proxy()
    if p:
        log("   [网络] 使用代理:", p)
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": p, "https": p}))
    log("   [网络] 直连")
    return urllib.request.build_opener()


OPENER = None


def human(n):
    return "%.1f MB" % (n / 1048576.0)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 22), b""):
            h.update(blk)
    return h.hexdigest()


def _download_once(url, dest, expect_size, attempt):
    """下载一段（可能是续传的一段）。成功返回 True。"""
    global OPENER
    if OPENER is None:
        OPENER = make_opener()

    part = dest + ".part"
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if expect_size and have > expect_size:
        have = 0
    headers = {}
    if have:
        headers["Range"] = "bytes=%d-" % have

    req = urllib.request.Request(url, headers=headers)
    # ★ 30 秒超时是"断流检测"：连接挂着但不发数据时必须能超时，
    #   否则会一直卡着（实测过一次，1.6GB 处挂住不动）。
    resp = OPENER.open(req, timeout=30)

    mode = "wb"
    if resp.status == 206 and have:
        mode = "ab"
        log("   [第%d次] 续传，从 %s 开始" % (attempt, human(have)))
    else:
        have = 0
        log("   [第%d次] 从头下载 (%s)" % (attempt, human(expect_size or 0)))

    total = expect_size or 0
    try:
        clen = resp.headers.get("Content-Length")
        if clen:
            total = have + int(clen)
    except Exception:
        pass

    t0 = time.time()
    last = 0
    with open(part, mode) as f:
        while True:
            buf = resp.read(1 << 20)
            if not buf:
                break
            f.write(buf)
            have += len(buf)
            now = time.time()
            if now - last >= 2:
                last = now
                sp = (have / max(now - t0, 1e-6)) / 1048576.0
                pct = (have * 100.0 / total) if total else 0
                eta = ((total - have) / max(have / max(now - t0, 1e-6), 1)) if total else 0
                log("     %6.2f%%  %8s / %8s  %5.1f MB/s  剩余 %d 秒"
                    % (pct, human(have), human(total), sp, int(eta)))
    resp.close()
    return True


def download(url, dest, expect_size=None, expect_sha=None, max_try=30):
    """断点续传下载 + 断流自动重试。返回 True=成功。"""
    part = dest + ".part"
    for attempt in range(1, max_try + 1):
        try:
            _download_once(url, dest, expect_size, attempt)
            break
        except Exception as e:
            got = os.path.getsize(part) if os.path.isfile(part) else 0
            log("   [断流] %s —— 已下 %s，3 秒后续传"
                % (str(e)[:90], human(got)))
            time.sleep(3)
    else:
        log("   [失败] 重试 %d 次仍不通" % max_try)
        return False

    got = os.path.getsize(part)
    if expect_size and got != expect_size:
        log("   [错误] 大小不符: 期望 %d 实际 %d" % (expect_size, got))
        return False
    if expect_sha:
        log("   校验 SHA256 ...")
        got_sha = sha256_of(part)
        if got_sha != expect_sha:
            log("   [错误] SHA256 不符，删除重下")
            os.remove(part)
            return False
        log("   SHA256 OK")
    shutil.move(part, dest)
    return True


def do_model(key):
    m = MODELS[key]
    log("")
    log("=" * 62)
    log("  %s" % m["name"])
    log("  大小约 %s   %s" % (m["size"], m["note"]))
    log("=" * 62)
    os.makedirs(m["dest"], exist_ok=True)

    for fn, size, sha in m["files"]:
        dest = os.path.join(m["dest"], fn)
        if os.path.isfile(dest) and (size is None or os.path.getsize(dest) == size):
            log("   [已存在] %s  跳过" % fn)
            continue
        url = "%s/%s/resolve/main/%s" % (MIRROR, m["repo"], fn)
        log("   下载 %s" % fn)
        if not download(url, dest, size, sha):
            log("   [失败] %s —— 网络问题的话重敲一次同一条命令，会从断点继续" % fn)
            return False
        log("   完成 %s" % fn)
    log("")
    log("   全部下载完成。")
    return True


def list_models():
    log("")
    log("可下载的模型：")
    log("-" * 62)
    for k, m in MODELS.items():
        log("  %-6s %-46s %s" % (k, m["name"], m["size"]))
    log("-" * 62)
    log("用法： download-model.bat 9b")
    log("")


def main():
    args = [a.lower() for a in sys.argv[1:]]
    if not args or args[0] in ("list", "-l", "--list", "/?"):
        list_models()
        return
    key = args[0]
    if key not in MODELS:
        log("未知选项: %s" % key)
        list_models()
        sys.exit(1)
    ok = do_model(key)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
