#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
验证 B+C：VideoLingo 的 3 步翻译（Translate → Reflect → Adaptation）在本地 9B 模型上
            效果如何，以及速度是否支撑「实时」。

测试素材选自真实电影对白，覆盖这些难点：
  - 习语/俚语
  - 长句（考验时间窗溢出）
  - 专有名词
  - 快速口语对话
"""
import json, time, urllib.request, sys

URL = 'http://127.0.0.1:8081/v1/chat/completions'
MODEL = 'Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf'
sys.stdout.reconfigure(encoding='utf-8')


def chat(system, user, max_tokens=600):
    body = {
        'model': MODEL,
        'messages': [{'role': 'system', 'content': system},
                     {'role': 'user', 'content': user}],
        'temperature': 0.3,
        'max_tokens': max_tokens,
        # ★ 关键：本机模型是 reasoning 模型，默认先输出思维链，
        #   会吃掉全部 token 且让延迟翻数倍。实时场景必须关闭。
        'chat_template_kwargs': {'enable_thinking': False},
    }
    req = urllib.request.Request(URL, json.dumps(body).encode('utf-8'),
                                 {'Content-Type': 'application/json'})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.loads(r.read().decode('utf-8'))
    ch = d['choices'][0]
    txt = ch['message'].get('content') or ''
    rc = ch['message'].get('reasoning_content') or ''
    if rc:
        print(f'    [警告] 产生了 {len(rc)} 字思维链未关闭', file=sys.stderr)
    return txt.strip(), time.time() - t0


# ---------------- 真实电影对白片段（3 句，含上下文） ----------------
SCENE = [
    ("00:00:01.20", "00:00:04.10",
     "Look, I don't want to get into a whole thing here, but honestly? "
     "If you're going to back out, you gotta back out now."),
    ("00:00:04.30", "00:00:07.00",
     "I'm telling you, this is the last chance. My cousin Viktor said he "
     "can get us the tickets, but only if we pay before midnight."),
    ("00:00:07.20", "00:00:09.60",
     "And if we don't?"),
    ("00:00:09.80", "00:00:14.50",
     "Then we're screwed, that's what happens. Look, just give me the money "
     "and stop being so paranoid about everything, alright?"),
    ("00:00:14.70", "00:00:17.20",
     "Fine. But I'm keeping the receipt."),
]

print('=' * 74)
print('验证 B+C：3 步翻译（本地 9B）')
print('=' * 74)
print(f'模型: {MODEL}')
print(f'素材: {len(SCENE)} 句真实电影对白（含习语、长句、专有名词、快速对答）\n')

# ---------------- 步骤 1: Translate ----------------
SYS_T = ('你是专业的影视字幕翻译。把英文电影对白译成自然口语化的中文。\n'
         '要求：口语、简洁、有画面感，不要书面语，不要翻译腔。\n'
         '只输出译文，不要解释。')
num = '\n'.join(f'{i+1}. {t[2]}' for i, t in enumerate(SCENE))
t1, d1 = chat(SYS_T, f'把下面 5 句对白译成中文，每行一句，编号对应：\n\n{num}')
print('【步骤1 Translate 初译】')
print(t1)
print(f'  ⏱ {d1:.1f}s\n')

# ---------------- 步骤 2: Reflect ----------------
SYS_R = ('你是资深字幕审校。指出下面译文的问题：机翻腔、翻译腔、不够口语、'
         '语气不对、冗长。只列问题，不要重写。最多 5 条。')
t2, d2 = chat(SYS_R, f'原文：\n{num}\n\n译文：\n{t1}')
print('【步骤2 Reflect 反思】')
print(t2[:600])
print(f'  ⏱ {d2:.1f}s\n')

# ---------------- 步骤 3: Adaptation ----------------
SYS_A = ('你是最终的影视字幕定稿人。基于原文、审校意见和已有译文，'
         '产出最终中文译文。\n要求：\n'
         '- 口语自然，像真人说话\n'
         '- 保留原文的情绪和语气强度\n'
         '- 短的答句就译短，不要注水\n'
         '- 长句控制在 20 字以内\n'
         '- 人名地名用统一译法\n'
         '只输出最终译文，每行一句，编号对应。')
t3, d3 = chat(SYS_A, f'原文：\n{num}\n\n审校意见：\n{t2}\n\n初译：\n{t1}')
print('【步骤3 Adaptation 定稿】')
print(t3)
print(f'  ⏱ {d3:.1f}s\n')

# ---------------- 时长分析：这是「实时」承诺的关键 ----------------
print('=' * 74)
print('时长分析（决定能否实时播放）')
print('=' * 74)


def sec(ts):
    h, m, s = ts.split(':')
    return int(h) * 3600 + int(m) * 60 + float(s)


zh_rate = 4.5   # 中文字幕语速 字/秒
final_lines = [l for l in t3.split('\n') if l.strip() and l[0].isdigit()]
zh_chars = sum(len(''.join(ch for ch in l if '\u4e00' <= ch <= '\u9fff')) for l in final_lines)
src_secs = sum(sec(b) - sec(a) for a, b, _ in SCENE)
zh_secs = zh_chars / zh_rate
total = d1 + d2 + d3

print(f'  原文总时长   : {src_secs:.1f}s')
print(f'  译文总字数   : {zh_chars} 字')
print(f'  译文字幕时长 : {zh_secs:.1f}s  (按 {zh_rate} 字/秒)')
print(f'  时长比       : {zh_secs/src_secs:.2f}x   (< 1 说明中文比原文短)')
print()
print(f'  3 步处理耗时 : {total:.1f}s')
print(f'  处理 / 素材  : {total/src_secs:.3f}x  → 比实时快 {src_secs/total:.1f} 倍')
print()
if src_secs / total > 3:
    print('  判定：处理速度远超实时 ✓（字幕会跑在播放前面）')
else:
    print('  判定：处理速度不够，需要分块或换更快的模型')

with open(r'C:\rea-sub\out\translate_bench.json', 'w',
          encoding='utf-8') as f:
    json.dump({'scene': SCENE, 'translate': t1, 'reflect': t2, 'adaptation': t3,
               'timings': {'translate': d1, 'reflect': d2, 'adaptation': d3},
               'metrics': {'src_secs': src_secs, 'zh_chars': zh_chars,
                           'zh_secs': zh_secs, 'total': total}}, f,
              ensure_ascii=False, indent=2)
print('\n结果已存: out/translate_bench.json')
