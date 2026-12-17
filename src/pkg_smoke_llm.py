"""用包内自带的一切验证翻译链路（llama-server + gguf 翻译）。
用法: python pkg_smoke_llm.py <包根目录>
"""
import os
import sys
import time

root = sys.argv[1]
sys.path.insert(0, os.path.join(root, "src"))

import subpipe_paths as P          # noqa: E402
import subpipe_llm as L            # noqa: E402

print("模式:", "绿色包" if P.PACKAGED else "开发模式")
print("模型:", L.DEFAULT_MODEL)
print("llama-server:", L.LLAMA_SERVER)
assert P.PACKAGED, "不是绿色包模式，测试无意义"

t0 = time.time()
own, proc = L.start_server()
print("server 启动耗时 %.1fs own=%s" % (time.time() - t0, own))

try:
    llm = L.LLM(url=L.DEFAULT_URL)
    t1 = time.time()
    out = llm.chat("You are a subtitle translator. Translate to Chinese.",
                   "Come home with me. Don't die here alone.")
    print("chat 耗时 %.1fs" % (time.time() - t1))
    print("输出:", repr(out))
finally:
    L.stop_server(proc)
    print("server 已停")
print("SMOKE_OK")
