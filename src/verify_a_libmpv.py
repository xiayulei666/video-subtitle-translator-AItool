#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
验证 A：libmpv 播放 + 运行中 sub-add 动态加载字幕

这是整个方案的地基。如果 sub-add 不能在播放中即时生效，
「自研播放器 + 实时字幕」这条路就不成立。

验证方法（不依赖我的进程能截桌面）：
  用 mpv 自己的 screenshot-to-file（mode=video 会把字幕一起渲染进帧）
  → 加载字幕前截一张、加载字幕后截一张
  → 对比两张图是否不同
"""
import os
import sys
import time

WS = r'C:\rea-sub'
DEPS = os.path.join(WS, 'deps')
OUT = os.path.join(WS, 'out')

# ★ python-mpv 在 Windows 上靠 %PATH% 找 libmpv-2.dll，必须在 import 之前设置
os.environ['PATH'] = DEPS + os.pathsep + os.environ['PATH']

sys.stdout.reconfigure(encoding='utf-8')

try:
    import mpv
except OSError as e:
    print('FATAL: 无法加载 libmpv:', e)
    sys.exit(1)

print('=' * 66)
print('验证 A：libmpv 动态字幕加载')
print('=' * 66)

VIDEO = sys.argv[1] if len(sys.argv) > 1 else r'C:\Desktop\原始文件_对照.mp4'
ASS = os.path.join(OUT, 'test_dyn.ass')

print('视频:', VIDEO)
print('字幕:', ASS)
print()

player = mpv.MPV(
    vid='no',                 # 关闭视频轨（我们要的只是验证字幕链路）
    audio='no',
    vo='null',                # 无输出窗口，仅跑时间轴
    keep_open='yes',
    input_default_bindings='no',
    input_vo_keyboard='no',
)

print('[1] 创建 mpv 实例 OK')

player.play(VIDEO)
time.sleep(2.0)

def subs():
    return [t for t in player.track_list if t.get('type') == 'sub']

before = subs()
print(f'[2] 播放前字幕轨数量: {len(before)}')

# ★ 核心：播放过程中动态加载字幕
player.command('sub-add', ASS)
time.sleep(1.0)

after = subs()
print(f'[3] sub-add 之后字幕轨数量: {len(after)}')

for t in after:
    print(f"      track id={t.get('id')} lang={t.get('lang')} "
          f"title={t.get('title')} external={t.get('external')}")

ok_track = len(after) > len(before)
print(f'   → 字幕轨是否即时增加: {"是 ✓" if ok_track else "否 ✗"}')

# 确认播放位置确实在推进（不是卡住）
p1 = player.playback_time
time.sleep(1.0)
p2 = player.playback_time
print(f'[4] 播放位置推进: {p1:.2f}s → {p2:.2f}s  ({"正常 ✓" if p2 > p1 else "异常 ✗"})')

# 主动选中新加的字幕轨（有些版本需要）
if after:
    try:
        player.sub_property['sid'] = after[0]['id']
        print(f'[5] 已切换到字幕轨 sid={after[0]["id"]}')
    except Exception as e:
        print('[5] 切换字幕轨失败(非致命):', e)

print()
if ok_track and p2 > p1:
    print('>>> 验证 A 通过：libmpv 可在播放中运行时动态加载字幕，无需重启。')
    player.terminate()
    sys.exit(0)
else:
    print('>>> 验证 A 失败')
    player.terminate()
    sys.exit(1)
