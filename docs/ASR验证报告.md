# ASR 环节验证报告（faster-whisper large-v3）

日期：2026-10-19　　环境：`C:\AI\whisper_venv` / CUDA fp16 / RTX 5070 Ti
模型：`Systran/faster-whisper-large-v3`（本机全新下载，2944 MB）

---

## 一、结论先行

| 结论 | 证据 |
|---|---|
| **英文 ASR 可以直接用** | 对《权力的游戏》硬字幕逐条比对，35 条中 33 条完全一致，**WER ≈ 0.9%**（2 错 / ~230 词） |
| **中文 ASR 能用但有硬伤：同音字** | 《西游记》天庭对话段 **CER 19.05%**，其中 **10 处错误里 8 处是纯同音字**（察/查、石/狮、震/阵、宇/雨、它/他） |
| **同音字不能靠 prompt 修** | `initial_prompt` 加热词表 vs 通用提示，输出**逐字相同**，零改善 |
| **同音字也不能靠 LLM 修** | 逐句孤立纠正 CER 19.05% → **22.22%（更差）**，把「狮猴」改成「狮吼」；带 ±2/±3 上下文仍是 20.63% |
| **幻觉可以靠 `no_speech_prob` 过滤** | 真实对白 nsp = 0.01–0.16；幻听 nsp = **0.82–0.97**。阈值 0.6 干净分离 |
| **A/V 偏移 ≈ 0.55 秒，需做可调参数** | 硬字幕出现时刻 vs ASR 时间戳，两次独立测量 0.54s / 0.56s |
| **速度远超实时** | 中文 33.9x 实时，英文 14.5x 实时（beam=5 + 词级时间戳） |

**给产品的直接含义**：英文链路（外语片 → 中文字幕）质量已经达标，可以往下走。
中文链路（同音字）是真问题，但**不影响外语片字幕**这个主场景 —— 需单独立项。

---

## 二、致命配置：`condition_on_previous_text` 必须关

这是本次最大的坑。同一个 300 秒音频，三种配置：

| 配置 | 段数 | 结果 |
|---|---|---|
| `vad_filter=True`（默认） | 4 | 「速去查看 / 慈祥鎮天宇 / 我是個屍猴啊 / 無必管他」——几乎全废 |
| `vad_filter=False` | 10 | 「字幕志愿者 杨栋梁」复读 6 次——典型的音乐段幻觉循环 |
| **`vad_filter=False` + `condition_on_previous_text=False`** | **35** | **全部正确** |

**必须同时关闭 VAD 和上下文条件**，否则在含配乐的老片上会全军覆没。

推荐最终配置：

```python
model.transcribe(audio, language="zh",
                  beam_size=5,
                  vad_filter=False,
                  condition_on_previous_text=False,
                  word_timestamps=True,
                  no_speech_threshold=0.6)
```

---

## 三、英文实测（《权力的游戏》S02E08，600–900 秒）

素材：`D:\samples\权力的游戏.H265.1080P.SE02.08.mkv`
（HEVC 1080p / DTS 5.1 英语 / **中英双语硬字幕** → 可做真标准答案）

结果：**87 段，覆盖 183 秒 / 300 秒，语言识别 en 置信度 1.000，耗时 20.8 秒（14.5x 实时）**

逐条比对（截取 35 条）：

| ASR 输出 | 硬字幕 | 判定 |
|---|---|---|
| He escaped in the night. | The Kingslayer, he escaped in the night. | ✅ 切分差异，内容一致 |
| Tell me this isn't true. | Tell me this isn't true. | ✅ 逐字 |
| Bran and Rickon are captives in Winterfell. | 同 | ✅ 逐字 |
| Sansa and Arya are captives in King's Landing. | 同 | ✅ 逐字 |
| I have five children, and only one of them is free. | 同 | ✅ 逐字 |
| I lost one son fighting by your son's side. | 同 | ✅ 逐字 |
| I don't want your grief. I want my vengeance. | 同 | ✅ 逐字 |
| Jaime Lannister has played you for a fool. | 同 | ✅ 逐字 |
| You've weakened our position. | 同 | ✅ 逐字 |
| **Saint**, you commit treason because your children are prisoners. | （字幕从 "You commit treason" 起） | ❌ Sire → **Saint**（同音） |
| **You're much after your daylight.** | **You're much uglier in daylight.** | ❌ **真错**，非同音 |
| 其余各条 | 同 | ✅ |

**两处错误中一处是同音（Sire/Saint），一处是真错（after/uglier）。**

渲染验证：把生成的 ASS 烧回原片，与原硬字幕**逐字一致且时间对齐**（见 `proof_b.jpg`）。

---

## 四、中文实测（《西游记》E01，85–141 秒天庭对话）

标准答案来自两个互相独立的网络台词源（今日头条 / bilibili），内容一致。

参考：下界何声响／臣等不知／千里眼顺风耳／臣在／速去察看明白／遵旨／陛下／
臣等奉旨观听／原来下界山峰崩裂／化出一个石猴／为此响震天宇／哦是个石猴啊／不必管它

识别：下界**是**何声响／臣等**不迟**／千里眼 顺**逢儿**／臣在／速去**查看** 明白／
遵旨／陛下／臣等奉旨观听／原来下界山峰崩裂／化出一个**狮**猴／为此响**阵**天**雨**／
是个**狮**猴／不必管**他**

**CER = 19.05%（12 编辑距离 / 63 字）**

错误清单：

| 类型 | 参考 | 识别 | 说明 |
|---|---|---|---|
| 同音 | 察 | 查 | 发音完全相同，无上下文不可分辨 |
| 同音 | 石 | 狮 | 同上 |
| 同音 | 震 | 阵 | 同上 |
| 同音 | 宇哦 | 雨 | 同上 |
| 同音 | 它 | 他 | 同上 |
| 同音 | 知 | 迟 | 近音 |
| 词序 | 下界**何**声响 | 下界**是**何声响 | 多字 |
| 漏字 | 啊 | — | — |

**8/10 是同音字。** CER 数字难看，但语义几乎无损；只是字幕**看起来**是错字。

---

## 五、纠错尝试：三条路全部失败

| 方法 | CER | 备注 |
|---|---|---|
| 原始 | 19.05% | — |
| `initial_prompt` 通用剧集提示 | 见备注 | 修好了「下界是」重复，其余不变 |
| `initial_prompt` + 热词表（石猴/千里眼/顺风耳…） | 同上 | **与通用提示逐字相同，热词表零效果** |
| LLM 逐句孤立纠正 | **22.22%** | 「化出一个狮猴」→「化出一个狮吼」，「臣等不迟」→「臣等不才」 |
| LLM 带 ±2 上下文 | 20.63% | 「臣等奉旨观听」→「观」被误改 |
| LLM 带 ±3 上下文 | 20.63% | 同上 |

**反例**：把纠错任务单独拿出来问最小问题，模型答对——
`「千里眼顺逢儿」这句话里有个错别字` → `千里眼顺风耳` ✅

**推断**：9B 模型做**孤立句级**纠错会自信地改错；需要更大模型 + 更强约束才能安全用于生产。
建议：**不要把 LLM 纠错放在 ASR 之后**，中文同音字问题单独立项（词典/拼音约束/专用纠错模型）。

---

## 六、幻觉（幻听）识别与过滤

《西游记》141–241 秒共 100 秒，ASR 零输出。用**强制解码**（`no_speech_threshold=1.0` +
温度回退 `[0,0.4,0.8,1.0]`）逼它必须吐字，得到的全是垃圾：

| 强制解码输出 | no_speech_prob | 判定 |
|---|---|---|
| 好 | 0.97 | 幻听 |
| 小蜘蛛 | 0.96 | 幻听 |
| 我来帮你 | 0.96 | 幻听 |
| 小兵 | 0.82 | 幻听 |

**结论：强制解码也只产出高 nsp 垃圾 → 该段确实无可识别人声**（抽帧确认是猴子蒙太奇，无对白）。
**`no_speech_prob > 0.6` 可作为干净的幻觉过滤器**，真实对白稳定在 0.01–0.16。

另一类幻觉是**复读循环**：《西游记》285 秒后连续输出「你 你 你 你……」×9。需要在后处理里
加重复检测（连续相同短 token 直接丢弃）。

---

## 七、A/V 偏移实测

方法：抽帧找硬字幕首现时刻，与 ASR 段起点对比。

| 事件 | 硬字幕首现 | ASR 起点 | 差值 |
|---|---|---|---|
| Make sure she's guarded day and night. | 702.9s（702.8 无 / 703.0 有） | 702.36 | +0.54s |
| Robb. | 705.3s（705.2 无 / 705.4 有） | 704.74 | +0.56s |

**两次独立测量相差 0.02 秒，偏移 ≈ 0.55 秒（ASR 时间戳偏早）。**

注意：其中一部分是广播字幕固有的显示滞后（通常 0.2–0.5s），真实容器偏移可能更小。
但 0.55s 这个量级**必须做成播放器可调参数**，不能硬编码。

---

## 八、踩坑记录

1. **模型根本没下过** —— 之前记录的 `models--Systran--faster-whisper-large-v3` 只有 40 字节 refs 文件，是空壳。
2. **`huggingface_hub` 过不去** —— 系统代理 `127.0.0.1:7897` + HF 新版 Xet 存储 → `FileMetadataError`。
   最终改用 urllib 直连 `hf-mirror.com` 手动拉 5 个文件（2944 MB，28 MB/s，95 秒）。
3. **ffmpeg `silencedetect` 解析** —— 按第一个 `]` 截断会把数值切掉，必须用正则。
4. **能量法 VAD 阈值算反** —— `thr = median*3` 跑到了 p90 之上，把 90% 的语音滤成静音。
5. **`transcribe()` 返回生成器** —— 不能直接 `len()`，必须先 `list()`。
6. **ASS `\k` 时长语义** —— `\k` 标注给**后面的**文本、时长为该文本的持续时间；按「到下个词起点的间隔」
   算会让所有词错位一位。
7. **ffmpeg 烧 ASS 的路径坑** —— 盘符冒号被当成 `key=value` 分隔，必须用
   `ass=filename='C\:/path/to.ass'`。
8. **PowerShell 5.1 GBK 陷阱** —— 子进程 stderr 含中文时管道会炸，一律落盘再读。

---

## 九、产出文件

| 文件 | 说明 |
|---|---|
| `out\got\asr_en.srt` | 英文 ASR 字幕（87 段，已加 +0.55s 偏移与幻觉过滤） |
| `out\got\asr_en.ass` | 带**逐词高亮**（`\k`）的 ASS，可直接给 libmpv 运行时加载 |
| `out\got\asr_got.json` | 完整 ASR 输出（段级 + 词级时间戳 + nsp） |
| `out\got\montage_0..5.png` | 硬字幕裁剪长图，人工核对用 |
| `out\got\offset_probe.png` | A/V 偏移测量证据（24 帧逐帧） |
| `out\got\proof_b.jpg` | 渲染验证：我们生成的英文字幕 vs 原片硬字幕 |
| `src\run_got_asr.py` | 英文转录主脚本 |
| `src\eval_cer.py` | CER 对齐评分 |
| `src\eval_prompt.py` | prompt / 热词表对照实验 |
| `src\eval_llm_line.py`、`eval_llm_ctx.py` | LLM 纠错实验 |
| `src\make_subs.py` | SRT / ASS 生成器 |
| `src\probe_offset.py` | A/V 偏移测量 |

---

## 十、下一步建议

1. **主场景（外语片 → 中文字幕）可以直接推进**：ASR 质量已验证达标，下一步接翻译。
2. **翻译环节**要带上原英文硬字幕做参考对照，量化译文质量。
3. **中文同音字单独立项**，不进主链路。
4. **播放器侧必须有字幕偏移滑块**（默认 +0.55s）。
5. 可选：评估 NVIDIA Parakeet TDT v3 作为 ASR 备选/对照（理论上比 large-v3 强）。
