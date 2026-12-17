import json, urllib.request, sys
sys.stdout.reconfigure(encoding="utf-8")
URL="http://127.0.0.1:8081/v1/chat/completions"
MODEL="Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf"

def go(tag, body):
    req=urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=180) as r: d=json.loads(r.read().decode())
    c=d["choices"][0]
    txt=(c["message"].get("content") or "")
    rc=(c["message"].get("reasoning_content") or "")
    print(f"[{tag}] finish={c.get('finish_reason')} content={len(txt)}字 reasoning={len(rc)}字")
    if txt: print("   ->", txt[:180].replace("\n"," / "))
    return d

base={"model":MODEL,"messages":[{"role":"user","content":"把 \"Good morning, my friend.\" 译成中文，只输出译文"}],
      "max_tokens":300,"temperature":0.3}

go("A 不关thinking", dict(base))
go("B enable_thinking=false", dict(base, chat_template_kwargs={"enable_thinking":False}))
