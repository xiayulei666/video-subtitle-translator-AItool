#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断：为什么模型返回空内容"""
import json, urllib.request, sys
sys.stdout.reconfigure(encoding='utf-8')
URL = 'http://127.0.0.1:8081/v1/chat/completions'
MODEL = 'Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf'


def raw(body):
    req = urllib.request.Request(URL, json.dumps(body).encode(), {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


print('=== 测试1: 最简 chat ===')
try:
    d = raw({'model': MODEL, 'messages': [{'role': 'user', 'content': '用中文说一句话：你好'}],
             'max_tokens': 100})
    ch = d['choices'][0]
    print('  finish_reason:', ch.get('finish_reason'))
    print('  content:', repr(ch['message']['content'])[:200])
    print('  usage:', d.get('usage'))
except Exception as e:
    print('  失败:', e)

print('\n=== 测试2: 带 system ===')
try:
    d = raw({'model': MODEL,
             'messages': [{'role': 'system', 'content': '你是翻译助手'},
                          {'role': 'user', 'content': '把 "hello world" 译成中文'}],
             'max_tokens': 100, 'temperature': 0.3})
    print('  finish_reason:', d['choices'][0].get('finish_reason'))
    print('  content:', repr(d['choices'][0]['message']['content'])[:200])
    print('  usage:', d.get('usage'))
except Exception as e:
    print('  失败:', e)

print('\n=== 测试3: 原始 /completion（非 chat）===')
try:
    req = urllib.request.Request('http://127.0.0.1:8081/completion',
                                 json.dumps({'prompt': 'Translate to Chinese: Good morning, my friend.',
                                            'n_predict': 60}).encode(),
                                 {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read().decode())
    print('  content:', repr(d.get('content'))[:250])
except Exception as e:
    print('  失败:', e)

print('\n=== 测试4: 服务器加载的参数 ===')
try:
    req = urllib.request.Request('http://127.0.0.1:8081/props', headers={'User-Agent': 'x'})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode())
    for k in ('model_path', 'chat_template', 'n_ctx'):
        print(f'  {k}:', str(d.get(k))[:200])
except Exception as e:
    print('  失败:', e)
