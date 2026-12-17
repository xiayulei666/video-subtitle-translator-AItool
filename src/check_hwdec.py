# -*- coding: utf-8 -*-
"""前置检查：libmpv 能否真实播放（硬解 + 音频输出）。实时字幕流的地基。"""
import os
import sys
import time

WS = r'C:\rea-sub'
os.environ['PATH'] = os.path.join(WS, 'deps') + os.pathsep + os.environ['PATH']
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import mpv

VIDEO = r'D:\samples\权力的游戏.H265.1080P.SE02.08.mkv'

# ★ 这个 python-mpv 版本连续踩的坑（源码 878-881 行确认）：
#   for flag in extra_mpv_flags:  set_option_string(handle, flag, b'')
#       → 位置参数是**裸选项名**，不带 --，值恒为空(=用默认)
#   for k,v in extra_mpv_opts:    set_option_string(handle, k.replace('_','-'), str(v))
#       → kwargs 才带值，且除 log_handler/loglevel/start_event_thread 外全被当 mpv 选项
#   所以 vid='yes'（vid 是轨道ID非开关）、'--hwdec=...'（带了--）都会炸。
#   要带值一律走 kwargs：MPV(hwdec='auto-safe', ...)
p = mpv.MPV(hwdec='auto-safe', keep_open='yes',
            loglevel='warn')
log = lambda *a: print(*a, flush=True)

log('=' * 64)
log('前置检查：libmpv 硬解 + 音频')
log('=' * 64)
log('视频:', VIDEO)
p.play(VIDEO)
time.sleep(5.0)

log('')
log('播放位置: %.2fs  (%.2fs 后)' % (p.playback_time, 5.0))
log('暂停中: %s' % p.pause)

log('')
log('--- 解码信息 ---')
log('hwdec 生效: %s' % (p.hwdec_current if hasattr(p, 'hwdec_current') else 'n/a'))
try:
    log('video-params: %s' % p.video_params)
except Exception as e:
    log('video-params: %s' % e)
try:
    log('audio-params: %s' % p.audio_params)
except Exception as e:
    log('audio-params: %s' % e)
try:
    log('当前帧率: %.2f fps' % p.estimated_fps)
except Exception:
    pass

log('')
log('--- 音轨/视频轨 ---')
for t in p.track_list:
    if t.get('type') in ('video', 'audio'):
        log("  type=%-5s id=%-3s codec=%-10s selected=%s" % (
            t.get('type'), t.get('id'), t.get('codec'), t.get('selected')))

log('')
log('--- A/V 同步 ---')
try:
    d = p.avsync
    log('avsync: %s' % d)
except Exception as e:
    log('avsync: n/a (%s)' % e)

log('')
log('--- 连播 5 秒看是否真推进 ---')
p1 = p.playback_time
time.sleep(5.0)
p2 = p.playback_time
log('%.2f → %.2f  (Δ=%.2fs, 期望 ~5.0)' % (p1, p2, p2 - p1))
ok = (p2 - p1) > 4.0

log('')
if ok:
    log('>>> 通过：libmpv 可真实硬解播放，实时字幕流可行')
else:
    log('>>> 失败：播放未正常推进')

p.terminate()
sys.exit(0 if ok else 1)
