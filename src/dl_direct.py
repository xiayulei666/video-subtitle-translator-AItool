# -*- coding: utf-8 -*-
import os, sys, time, urllib.request
DEST = r"C:\AI\whisper_models\faster-whisper-large-v3"
os.makedirs(DEST, exist_ok=True)
BASE = "https://hf-mirror.com/Systran/faster-whisper-large-v3/resolve/main/"
FILES = ["config.json","preprocessor_config.json","tokenizer.json","vocabulary.json","model.bin"]
UA = {"User-Agent": "Mozilla/5.0"}

def dl(name, tries=8):
    url = BASE + name
    tgt = os.path.join(DEST, name)
    for attempt in range(1, tries+1):
        have = os.path.getsize(tgt) if os.path.exists(tgt) else 0
        req = urllib.request.Request(url, headers=dict(UA))
        mode = "wb"
        if have > 0:
            req.add_header("Range", "bytes=%d-" % have)
            mode = "ab"
        try:
            t0 = time.time(); got = have
            with urllib.request.urlopen(req, timeout=60) as r, open(tgt, mode) as f:
                total = have + int(r.headers.get("Content-Length") or 0)
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    f.write(b); got += len(b)
                    if got % (64 << 20) < (1 << 20):
                        print("  %s %.0f/%.0f MB" % (name, got/1048576, total/1048576), flush=True)
            print("OK %s %.1f MB in %.0fs" % (name, got/1048576, time.time()-t0), flush=True)
            return True
        except Exception as e:
            print("  retry %d/%d %s: %s" % (attempt, tries, name, str(e)[:120]), flush=True)
            time.sleep(min(3*attempt, 15))
    return False

allok = True
for f in FILES:
    allok &= dl(f)
print("ALL_DONE:", allok, flush=True)
