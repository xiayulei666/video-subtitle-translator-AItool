"""实测：ctranslate2 加载包目录 dll 时跳过 torch 那几个，GPU ASR 还能不能跑。
不改文件，用 ctypes.CDLL 包装器模拟补丁。
用法: python probe_ct2_notorch.py <ct2测试目录> <模型目录> <wav>
"""
import ctypes
import os
import sys

ct2_test_dir = sys.argv[1]
model_dir = sys.argv[2]
wav = sys.argv[3]

SKIP = {'shm.dll', 'torch_python.dll', 'torch_cuda.dll', 'torch_cpu.dll',
        'torch.dll', 'torch_global_deps.dll'}
_real_cdll = ctypes.CDLL


def _cdll(name, *a, **kw):
    base = os.path.basename(str(name)).lower()
    if base in SKIP:
        print('  [skip dl]', base)
        return None
    return _real_cdll(name, *a, **kw)


ctypes.CDLL = _cdll

sys.path.insert(0, ct2_test_dir)
import ctranslate2  # noqa: E402

print('ctranslate2', ctranslate2.__version__, 'from', os.path.dirname(ctranslate2.__file__))
d = os.path.dirname(ctranslate2.__file__)
print('torch_cuda.dll 在否:', os.path.exists(os.path.join(d, 'torch_cuda.dll')))

from faster_whisper import WhisperModel  # noqa: E402

print('--- 加载模型 device=cuda compute_type=float16 ---', flush=True)
m = WhisperModel(model_dir, device='cuda', compute_type='float16')
print('--- 模型加载成功，开始转写 ---', flush=True)
segs, info = m.transcribe(wav, language='en', beam_size=1)
texts = [(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segs]
print('段数', len(texts))
for t in texts:
    print(t)
print('RESULT_OK')
