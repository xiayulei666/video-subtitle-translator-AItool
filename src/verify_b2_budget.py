#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
验证 B 的追加：译文超长问题能否用「逐句字数预算」工程化解决。

上一步实测：5 句对白原文 15.2s，译文 95 字 → 需 21.1s，时长比 1.39x。
本脚本给每一句计算  中文字数上限 = 原句时长 × 4.5 字/秒，硬塞进 prompt。
"""
import json, time, urllib.request, sys
sys.stdout.reconfigure(encoding='utf-8')
URL = 'http://127.0.0.1:8081/v1/chat/completions'
MODEL = 'Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf'
RATE = 4.5          # 中文字幕语速 字/秒


def sec(ts):
    h, m, s = ts.split(':')
    return int(h) * 3600 + int(m) * 60 + float(s)


def chat(system, user, max_tokens=700):
    body = {'model': MODEL,
            'messages': [{'role': 'system', 'content': system},
                         {'role': 'user', 'content': user}],
            'temperature': 0.25, 'max_tokens': max_tokens,
            'chat_template_kwargs': {'enable_thinking': False}}
    req = urllib.request.Request(URL, json.dumps(body, ensure_ascii=False).encode(),
                                 {'Content-Type': 'application/json'})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.loads(r.read().decode())
    return (d['choices'][0]['message'].get('content') or '').strip(), time.time() - t0


SCENE = [
    ("00:00:01.20", "00:00:04.10",
     "Look, I don't want to get into a whole thing here, but honestly? "
     "If you're going to back out, you gotta back out now."),
    ("00:00:04.30", "00:00:07.00",
     "I'm telling you, this is the last chance. My cousin Viktor said he "
     "can get us the tickets, but only if we pay before midnight."),
    ("00:00:07.20", "00:00:09.60", "And if we don't?"),
    ("00:00:09.80", "00:00:14.50",
     "Then we're screwed, that's what happens. Look, just give me the money "
     "and stop being so paranoid about everything, alright?"),
    ("00:00:14.70", "00:00:17.20", "Fine. But I'm keeping the receipt."),
]

print('=' * 74)
print('验证 B2：带字数预算的翻译（工程化压缩）')
print('=' * 74 + '\n')

# 为每句算字数预算
rows = []
for i, (a, b, src) in enumerate(SCENE):
    d = sec(b) - sec(a)
    budget = max(4, int(d * RATE))
    rows.append((i + 1, a, b, d, budget, src))
    print(f'  第{i+1}句  时长 {d:.1f}s  →  字数上限 {budget} 字')

spec = '\n'.join(
    f'第{i}句 | 上限{budget}字 | 时长{d:.1f}s | 原文: {src}'
    for i, a, b, d, budget, src in rows)

SYS = ('你是影视字幕定稿。逐句把英文对白译成中文口语字幕。\n'
       '【硬性约束】\n'
       '1. 每句字数不得超过给定上限——超了观众来不及读，这是字幕的硬性规范\n'
       f'2. 中文语速按 {RATE} 字/秒 计，上限是硬红线\n'
       '3. 宁可省字也不能超；信息可以压缩，语气不能丢\n'
       '4. 口语自然，不要翻译腔\n'
       '5. 只输出译文，每行一句，格式：编号|译文\n')

t0 = time.time()
out, dt = chat(SYS, spec)
total = time.time() - t0

print(f'\n【带预算的译文】  ⏱ {dt:.1f}s')
print(out)

lines = {}
for ln in out.split('\n'):
    if '|' in ln:
        k, _, v = ln.partition('|')
        if k.strip().isdigit():
            lines[int(k.strip())] = v.strip()

print('\n' + '=' * 74)
print('逐句核对：是否都在字数预算内')
print('=' * 74)
ok = 0
zh_total = 0
for i, a, b, d, budget, src in rows:
    t = lines.get(i, '')
    n = len(''.join(ch for ch in t if '\u4e00' <= ch <= '\u9fff'))
    zh_total += n
    good = n <= budget
    ok += good
    print(f'  第{i}句  {n:>3}字 / 上限{budget}字  {"✓ 合规" if good else "✗ 超了"}   {t}')

src_secs = sum(r[3] for r in rows)
zh_secs = zh_total / RATE
print(f'\n  合规率     : {ok}/{len(rows)}')
print(f'  原文时长   : {src_secs:.1f}s')
print(f'  译文字数   : {zh_total} 字 → 需要 {zh_secs:.1f}s')
print(f'  时长比     : {zh_secs/src_secs:.2f}x')
print(f'  处理耗时   : {total:.1f}s  → 比素材快 {src_secs/total:.1f} 倍')
if zh_secs <= src_secs * 1.05:
    print('\n  判定：字幕能装进时间窗 ✓  工程化压缩有效')
else:
    print('\n  判定：仍超窗，需要更激进的压缩或允许轻微重叠')

json.dump({'budgeted': out, 'per_line': lines,
           'metrics': {'ok': ok, 'zh_chars': zh_total, 'src_secs': src_secs,
                       'zh_secs': zh_secs, 'ratio': zh_secs / src_secs,
                       'process_secs': total}},
          open(r'C:\rea-sub\out\translate_budgeted.json', 'w',
               encoding='utf-8'), ensure_ascii=False, indent=2)
