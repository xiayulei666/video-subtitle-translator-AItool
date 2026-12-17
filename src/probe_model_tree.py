"""取 hf-mirror 仓库的文件树（size + lfs sha256）。"""
import json
import os
import urllib.request

PROXY = os.environ.get("XYL_PROXY", "http://127.0.0.1:7897").strip()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))

TARGETS = [
    "Systran/faster-whisper-large-v3",
    "ge525/Qwen3.8-9B-Distill-uncensored-heretic-Q4_K_M-GGUF",
    "mradermacher/Qwen3.8-9B-Distill-uncensored-heretic-GGUF",
    "HauhauCS/Gemma4-26B-A4B-Uncensored-HauhauCS-Balanced",
]


def get(url):
    with opener.open(url, timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))


for repo in TARGETS:
    print("==", repo)
    try:
        tree = get("https://hf-mirror.com/api/models/%s/tree/main" % repo)
    except Exception as e:
        print("   ERR", e)
        continue
    for it in tree:
        if it.get("type") != "file":
            continue
        name = it.get("path", "")
        size = it.get("size")
        lfs = it.get("lfs") or {}
        sha = lfs.get("oid")
        if sha:
            sha = sha.split(":")[-1]
        mb = (size / 1048576.0) if size else 0
        print("   %-92s %10.1f MB  %s" % (name, mb, (sha or "")[:16]))
    print()
