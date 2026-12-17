# -*- coding: utf-8 -*-
import os, time
os.environ["HF_HUB_DISABLE_XET"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
os.environ.pop("HF_HUB_ENABLE_HF_TRANSFER", None)
from huggingface_hub import snapshot_download
t0=time.time()
p = snapshot_download("Systran/faster-whisper-large-v3",
                      cache_dir=r"C:\AI\whisper_models\hub",
                      allow_patterns=["config.json","model.bin","preprocessor_config.json","tokenizer.json","vocabulary.json"],
                      max_workers=2, etag_timeout=30)
print("SNAPSHOT_PATH:", p, flush=True)
tot=0
for root,d,fs in os.walk(p):
    for f in fs:
        fp=os.path.join(root,f); tot+=os.path.getsize(fp)
print("TOTAL %.2f GB in %.0fs" % (tot/1073741824, time.time()-t0), flush=True)
