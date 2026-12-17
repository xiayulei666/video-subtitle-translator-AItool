"""查 hf-mirror 上两个模型仓库的文件清单（名字 / 大小 / sha256）。"""
import json
import os
import sys
import urllib.request

PROXY = os.environ.get("XYL_PROXY", "http://127.0.0.1:7897").strip()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))

REPOS = [
    "Systran/faster-whisper-large-v3",
    "mradermacher/Qwen3.8-9B-Distill-uncensored-heretic-GGUF",
    "petruhonk/Qwen3.8-9B-Distill-uncensored-heretic-GGUF",
    "ge525/Qwen3.8-9B-Distill-uncensored-heretic-Q4_K_M-GGUF",
    "nuofang/Qwen3.8-9B-Distill-uncensored-heretic-GGUF",
    "Atomic-Germ/Qwen3.8-9B-Distill-uncensored-heretic-GGUF",
    "985love211/Qwen3.8-9B-Distill-uncensored-heretic-GGUF",
]


def api(repo):
    url = "https://hf-mirror.com/api/models/" + repo
    try:
        with opener.open(url, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"__err__": str(e)}


for repo in REPOS:
    d = api(repo)
    if "__err__" in d:
        print("== %s -> ERROR %s" % (repo, d["__err__"][:120]))
        continue
    sibs = d.get("siblings") or []
    print("== %s  (gated=%s, files=%d)" % (repo, d.get("gated"), len(sibs)))
    for s in sibs:
        n = s.get("rfilename", "")
        if n.endswith(".gguf") or "faster-whisper" in repo:
            print("   %-90s %s" % (n, s.get("size")))
    print()
