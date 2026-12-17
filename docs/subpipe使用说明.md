# subpipe —— 外文影音自动中文字幕 · 一体化流水线

把 ASR → 清洗 → 三步翻译 → 字幕生成 → 播放验证串成一条命令。

日期：2026-10-19　　状态：**已通过可行性验证**（英文真实素材）

---

## 一、结论

整条链路跑通，单进程一次执行，无需人工介入。

| 指标 | 短片段（40s） | 压力测试（300s） |
|---|---|---|
| ASR 速度 | 22.7x 实时 | 15.4x 实时 |
| 翻译速度 | 4.3x 实时 | 见下 |
| **全链路** | **2.4x 实时** | **>1.5x 实时** |
| 译文对齐 | 3/3 全部 1:1 | 85 段全部校验通过 |
| 字幕时长比 | 0.66x | ~0.9x（中文比原声略短，不溢出） |

**字幕处理速度跑在播放前面，可支撑实时方案。**

---

## 二、用法

```bash
PY=C:\AI\whisper_venv\Scripts\python.exe
PIPELINE=C:\rea-sub\src\run_subpipe.py

# 最简：整片，自动识别
& $PY $PIPELINE "D:\movie.mkv"

# 片段试跑
& $PY $PIPELINE "D:\movie.mkv" --start 600 --dur 300

# 只跑 ASR 不翻译（调试）
& $PY $PIPELINE "D:\movie.mkv" --start 0 --dur 120 --no-llm

# 出完直接拉播放器看效果
& $PY $PIPELINE "D:\movie.mkv" --start 600 --dur 300 --play

# 中文单语（配音用）
& $PY $PIPELINE "D:\movie.mkv" --zh-only

# 日语音源
& $PY $PIPELINE "D:\movie.ja.mkv" --lang ja

# 手动调偏移（默认 0.55，实测值）
& $PY $PIPELINE "D:\movie.mkv" --offset 0.3
```

### 常用参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--start` / `--dur` | 整片 | 起止秒数，调试时强烈建议先切片段 |
| `--lang` | en | 源语言：en/ja/ko/es/de/fr… |
| `--offset` | 0.55 | 字幕偏移秒。ASR 时间戳偏早，需后移 |
| `--astream` / `--vstream` | 0 | 多音轨/多视频轨时选轨 |
| `--batch-secs` | 20 | 每批翻译的对白秒数，越大越快但对齐越松 |
| `--zh-only` | 关 | 只出中文字幕（配音场景） |
| `--no-karaoke` | 关 | ASS 不做逐词高亮（纯字幕场景） |
| `--no-three-step` | 关 | 只做一步翻译，快但质量低 |
| `--play` | 关 | 出完字幕拉起 libmpv 播放 |

---

## 三、可行性测试抓到的两个真 bug

这一节是本次整合最有价值的部分——**两个 bug 都不会报错，但会静默产出错误字幕**。

### Bug 1：Whisper 从句子中间切断

实测：`"you brought discord into our"` + `"camp and you did it all behind my back"` 本是一句，被切成两段。

单独翻译第 2 段的结果是：`让她日夜都有人盯着，罗布，` —— 完全驴唇不对马嘴（模型把它接上了下一句的内容）。

**修**：`merge_broken()` —— 段尾最后一个词是虚词/介词/连词/代词时，判定为「句子没说完」，与下一段合并。40s 片段合并 1 处，300s 合并 2 处。

### Bug 2：批量翻译行数错位（更危险）

模型不保证 1:1 输出行数。测试中输入 4 段，模型把第 1、2 句合并只输出了 3 行。若按下标配对：

```
输入 1: you for a fool ... discord into our
输入 2: camp and you did it all behind my back
输入 3: make sure she's guarded day and night ...
输入 4: of the Kingslayer 40 your grace ...

模型输出:
1. 你真是个蠢货，你削弱了我们的阵脚...      ← 对应 1+2 合并
2. 务必日夜派人看守她，罗布...               ← 实际对应 3
3. 四十人，陛下，再派四十人...               ← 实际对应 4
```

按位置硬配 → **第 2 段拿到第 3 段的译文，第 3 段拿到第 4 段，第 4 段拿空**。

**为什么危险**：错位后每段译文单独读都通顺，肉眼扫一遍很难发现。只有把中英对照才看得出。

**修**：强制 1:1 对齐三级降级——
1. 常规翻译 → 校验行数
2. 行数不符 → 加强制提示（「必须恰好输出 N 行，不许合并」）重试
3. 仍不符 → 定稿退回已校验的初译（不是错位的定稿）
4. 三次都不行 → **逐句单翻**兜底

每段的 `zh_tr` 字段记录走了哪条路，排查时直接看：
- `1:1+adapt|final` —— 一次成功，最优
- `1:1-retry+adapt|final` —— 强制重试后成功
- `per_line_fallback|final` —— 逐句兜底，慢但稳
- `|fallback_empty` —— 翻译失败退回原文（不会出现空字幕）

---

## 四、架构

```
run_subpipe.py          CLI 入口，编排五个阶段
  ├─ subpipe_core.py     ffmpeg / ASR / 清洗 / 字幕生成（无 LLM 依赖，可单独跑）
  └─ subpipe_llm.py      llama-server 生命周期 + 三步翻译 + 分批 + 对齐校验
```

### 清洗流水线（步骤 3，按序）

| 规则 | 作用 | 实测依据 |
|---|---|---|
| `drop_hallucination` | nsp ≥ 0.6 丢弃 | 真实对白 0.01–0.16，幻听 0.82–0.97 |
| `drop_repeat_loop` | 「你 你 你……」复读循环丢弃 | 《西游记》285s 实测 |
| `drop_adjacent_dup` | 相邻段近乎重复丢弃 | ASR 偶发切分重叠 |
| `merge_broken` | 断句合并 | ★ 本轮新增 |
| `fix_timeline` | 重叠截断 / 补 40ms 间隙 | 防 ASS 闪烁 |
| `apply_offset` | 整体平移 +0.55s | 两次测量 0.54/0.56 |

---

## 五、已知限制

1. **中文同音字无解** —— 属 ASR 问题不进本链路（详见 `ASR验证报告.md`）。外语片场景不受影响。
2. **9B 模型术语偶有偏差** —— 实测「Kingslayer」译作「杀国王」（应为「弑君者」）。换 27B multilingual 会好，但占 11.7GB 会与硬解冲突。
3. **LLM 服务会被本进程拉起/关闭** —— 好处是不留显存占用，坏处是每跑一次有 ~3.5s 启动开销。已有实例会自动复用。
4. **ASS 在 PotPlayer 的渲染未验证** —— libmpv 路径已验证，PotPlayer 需关 DXVA 才能确认。
5. **字幕偏移必须可调** —— 0.55s 含广播字幕固有的 0.2–0.5s 显示滞后，不同片源真实值不同，不能硬编码。

---

## 六、产物

| 文件 | 说明 |
|---|---|
| `out\<name>.srt` | 双语字幕（中文在上，英文在下） |
| `out\<name>.ass` | 带逐词高亮（`\k`），可直接给 libmpv 运行时加载 |
| `out\<name>.json` | 完整中间数据（段级 + 词级时间戳 + nsp + 译文过程标记） |
| `out\work_<name>\audio.wav` | 中间音频，可删 |

---

## 七、ASR 参数（不要随便改）

```python
model.transcribe(audio, language="zh",
                  beam_size=5,
                  vad_filter=False,                # 开 → 300s 只出 4 段，全废
                  condition_on_previous_text=False,# 不关 → 复读幻觉循环
                  word_timestamps=True,
                  no_speech_threshold=0.6)
```

实测三配置对照见 `ASR验证报告.md` 第二节。**`condition_on_previous_text` 是最大的坑**。
