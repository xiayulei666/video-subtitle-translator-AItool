#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小诊断：libmpv 到底能不能加载并播放文件"""
import os, sys, time
WS = r'C:\rea-sub'
os.environ['PATH'] = os.path.join(WS, 'deps') + os.pathsep + os.environ['PATH']
sys.stdout.reconfigure(encoding='utf-8')
import mpv

print('python-mpv 版本:', getattr(mpv, 'MPV_VERSION_STR', '?'))
try:
    print('libmpv API 版本:', mpv.mpv_api_version())
except Exception as e:
    print('mpv_api_version() 不可用:', e)

VIDEO = os.path.join(WS, 'out', 'testsrc_180s.mp4')
print('视频存在:', os.path.exists(VIDEO), VIDEO)

print('\n--- 方案1: 默认选项 ---')
p = mpv.MPV(vo='null')
try:
    p.play(VIDEO)
    for i in range(10):
        time.sleep(0.5)
        try:
            print(f'  t={i*0.5:.1f}s filename={os.path.basename(str(p.filename))} '
                  f'duration={p.duration} time-pos={p.playback_time} '
                  f'state={p.playback_time is not None}')
        except Exception as e:
            print(f'  读属性失败: {e}')
            break
finally:
    p.terminate()

print('\n--- 方案2: 最小 MPV() ---')
p2 = mpv.MPV()
try:
    p2.command('loadfile', VIDEO, 'replace')
    time.sleep(3)
    print('  filename:', p2.filename)
    print('  duration:', p2.duration)
    print('  tracks:', len(p2.track_list))
except Exception as e:
    print('  失败:', type(e).__name__, e)
finally:
    p2.terminate()
