#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
验证 A（第 2 版）：用长视频 + 完整状态诊断

v1 失败原因排查：测试视频仅 3.7 秒，sleep(2) 之后可能已播完，
mpv 在文件结束后会拒绝 sub-add。
"""
import os
import sys
import time

WS = r'C:\rea-sub'
DEPS = os.path.join(WS, 'deps')
OUT = os.path.join(WS, 'out')
os.environ['PATH'] = DEPS + os.pathsep + os.environ['PATH']
sys.stdout.reconfigure(encoding='utf-8')

import mpv

VIDEO = sys.argv[1]
ASS = os.path.join(OUT, 'test_dyn.ass')

print('=' * 70)
print('验证 A（第2版）: libmpv 动态字幕')
print('=' * 70)
print('视频:', VIDEO, f'({os.path.getsize(VIDEO)/1024/1024:.1f} MB)')
print('字幕:', ASS, f'(存在={os.path.exists(ASS)})')
print()

player = mpv.MPV(vo='null', keep_open='yes', input_default_bindings='no')
# 注意：不要加 vid='no' / audio='no'，实测会让文件不完整初始化、duration 永远为 None

player.play(VIDEO)
# 不用事件 API（python-mpv 1.0.8 的事件接口与文档不符），直接轮询等待文件就绪
t0 = time.time()
ready = False
while time.time() - t0 < 30:
    d = player.duration
    if d and d > 0:
        ready = True
        break
    time.sleep(0.3)
if not ready:
    print('  !! 30 秒内文件未就绪')
    player.terminate(); sys.exit(2)
print(f'  文件已就绪，总长 {player.duration:.1f}s')
time.sleep(0.5)


def fmt(v, spec='.2f'):
    return format(v, spec) if isinstance(v, (int, float)) else 'N/A'


def state(tag):
    t = player.playback_time
    fn = player.filename
    tr = player.track_list
    subs = [x for x in tr if x.get('type') == 'sub']
    dur = player.duration
    print(f'  [{tag}] 播放位置={fmt(t)}s 总长={fmt(dur, ".1f")}s '
          f'文件={os.path.basename(str(fn)) if fn else "无"} 字幕轨={len(subs)}')
    return t, dur, subs

print('[1] 初始状态')
t, dur, subs0 = state('初始')

print('\n[2] 尝试 sub-add（命令方式）')
try:
    r = player.command('sub-add', ASS)
    print('    command 返回:', r)
except Exception as e:
    print('    command 失败:', type(e).__name__, e)

time.sleep(1.0)
t2, _, subs1 = state('sub-add后')
print(f'    字幕轨: {len(subs0)} → {len(subs1)}')

if len(subs1) <= len(subs0):
    print('\n[3] 命令方式失败，改用 python-mpv 的 sub_add() 方法')
    try:
        r = player.sub_add(ASS)
        print('    sub_add 返回:', r)
    except Exception as e:
        print('    sub_add 失败:', type(e).__name__, e)
    time.sleep(1.0)
    t3, _, subs2 = state('sub_add后')
    print(f'    字幕轨: {len(subs1)} → {len(subs2)}')
    subs1 = subs2
    t2 = t3

print('\n[4] 字幕轨详情')
for t_ in subs1:
    print('   ', {k: v for k, v in t_.items() if k in ('id', 'type', 'lang', 'title', 'external', 'codec')})

print('\n[5] 启用该字幕轨')
if subs1:
    sid = subs1[0]['id']
    player.command('set', 'sid', str(sid))
    time.sleep(0.5)
    print(f'    当前 sid={player.sid}')

print('\n[6] 播放位置是否继续推进')
p1 = player.playback_time
time.sleep(2.0)
p2 = player.playback_time
print(f'    {fmt(p1)}s → {fmt(p2)}s  ({"正常 ✓" if (p1 and p2 and p2 > p1) else "停止 ✗"})')

print('\n[7] 模拟真实用法：反复 sub-add 三个不同字幕（模拟翻译管道陆续产出）')
for i, txt in enumerate(['first chunk', 'second chunk', 'third chunk'], 1):
    path = os.path.join(OUT, f'chunk_{i}.ass')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n'
                '[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, '
                'OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, '
                'Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
                'Style: D,Microsoft YaHei,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,'
                '100,100,0,0,1,2.5,1,2,60,60,60,1\n\n'
                '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
                f'Dialogue: 0,0:00:00.00,0:01:00:00.00,D,,0,0,0,,chunk {i} loaded at t={time.strftime("%H:%M:%S")}\n')
    try:
        player.command('sub-add', path)
        n = len([x for x in player.track_list if x.get('type') == 'sub'])
        print(f'    chunk {i}: 已加载，累计字幕轨 = {n}')
    except Exception as e:
        print(f'    chunk {i}: 失败 {type(e).__name__} {e}')
    time.sleep(0.5)

final_subs = [x for x in player.track_list if x.get('type') == 'sub']
print()
print('=' * 70)
print(f'最终字幕轨数量: {len(final_subs)}')
if len(final_subs) >= 2:
    print('>>> 验证 A 通过：播放过程中可反复运行时加载字幕，无需重启播放器。')
    rc = 0
else:
    print('>>> 验证 A 失败：运行时加载未生效')
    rc = 1
player.terminate()
sys.exit(rc)
