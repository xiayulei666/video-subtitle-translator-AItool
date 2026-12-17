# realtime_sub —— 实时字幕流播放器

在播放过程中，字幕由后台线程边算边推，实时显示在画面上。

日期：2026-10-19　　状态：**已通过生产模式验证**（真实播放器 + 真实素材）

> **2026-10-19 更新**：
> 1. 补齐播放器标准交互（拖进度 / 调音量 / 暂停 / 全屏 / 键盘快捷键），全部走 mpv 内置 OSC，不自研 UI。
> 2. **修掉「后台一直在生成字幕，播放器却几乎全程没字幕」这个严重 bug** —— 根因见第五节，是 mpv 字幕轨模型被误解了。

---

## 一、结论

**实时成立。** 12 个字幕块全部在播放到达前就位，最小就位余量 **+4.6 秒**，平均 **+122.7 秒**。

| 指标 | 实测 |
|---|---|
| 后台处理吞吐 | **2.11x 实时**（300s 素材 / 15 块 / 75 段 / 142.2s） |
| 硬解 | D3D11VA 生效（HEVC 1080p，DTS 5.1） |
| A/V 同步误差 | 3.3 微秒 |
| 字幕就位余量 | 平均 +122.7s，**最小 +4.6s**，12/12 块全部赶上 |
| 播放器交互 | OSC + 键盘快捷键选项回读确认生效；关窗口自动退出 |
| **字幕显示正确率** | 抽样 14 个时间点 **13 个有字幕**，唯一空点经核对是真实无人说话；台词覆盖率 **88.6%** |
| 重载闪烁 | **0**（2 秒内 40 次采样，重载全程字幕未消失） |

---

## 二、实时是怎么做到的

不是「边播边算完再显示」，而是**跑赢播放**：

```
播放器播放 ──────────────────────────►
           ↑                      ↑
      字幕流铺设（后台线程）        │
      块00 █ 块01 █ 块02 █ ...     │
           ↑ 处理速度 2.11x > 播放 1.0x
      所以字幕永远提前就位
```

块长 20s，每块处理耗时约 9s，**余量约 11s**。实测余量从 +4.6s 一路增长到 +109s——因为铺设速度比播放快约 2 倍，字幕会越铺越超前。**这意味着即使中途某块变慢（如对白密集段），前面的余量也能吸收抖动。**

### 核心指标：就位余量

```
margin = 块尾时间 - 播放器当前位置
  正值 = 字幕已备好但还没播到 → 提前就位（实时成立）
  负值 = 已播过块尾 → 追不上（需提速 / 缩短块）
```

这是判断实时是否成立的**唯一有效指标**。每块处理完成后打印，退出时汇总到 `latency.json`。

---

## 三、用法

```powershell
PY=C:\AI\whisper_venv\Scripts\python.exe
RT=C:\rea-sub\src\realtime_sub.py

# 最简：播放整片，实时出中文字幕
& $PY $RT "D:\movie.mkv"

# 从指定位置播（调试必用，避免处理整片）
& $PY $RT "D:\movie.mkv" --playhead 600 --stop-at 900 --no-audio --seconds 120

# 静默测试吞吐（不开播放器窗口）
& $PY $RT "D:\movie.mkv" --playhead 600 --stop-at 900 --dry-run
```

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--playhead` | 0 | 从第几秒开始播 |
| `--stop-at` | 整片 | 后台流处理到第几秒就停。**调试必用**，否则会处理整片 |
| `--chunk` | 20 | 块长（秒）。越大越省调用但越晚见到第一行字幕 |
| `--offset` | 0.55 | 字幕偏移（实测 ASR 偏早） |
| `--no-audio` | 关 | 静默测试，只要字幕流 |
| `--seconds` | 无限制 | 播 N 秒后自动退（自动化测试用） |
| `--dry-run` | 关 | 不播，只测后台吞吐 |
| `--zh-only` | 关 | 只出中文字幕 |

### 播放控制

播放器有**完整的标准交互**，不需要额外做任何事——全部由 mpv 内置能力提供（不自研 UI）：

| 操作 | 方式 |
|---|---|
| 进度条 / 音量 / 暂停 / 全屏 | **鼠标**移到画面底部，OSC 控制条自动出现 |
| 暂停 / 播放 | `空格` |
| 快退快进 5 秒 | `←` `→`（长按连续跳） |
| 音量增减 | `↑` `↓` |
| 全屏 | `F` |
| 逐帧前进 | `.` |
| 退出 | `Q`，或直接关掉视频窗口 |
| 调节字幕早晚 | `[` `]` |

实现方式（`realtime_sub.py` 的 `Player.__init__`）：

```python
kw = dict(
    keep_open="yes", hwdec="auto-safe", loglevel="warn",
    osc="yes",                    # ★ 鼠标控制条：进度/音量/暂停/全屏
    osd_level=2,                  # 音量/暂停的状态反馈文字
    input_cursor="yes",           # libmpv 窗口显示鼠标指针（默认不显示）
    input_default_bindings="yes", # 键盘快捷键
    input_vo_keyboard="yes",      # 窗口非活动时也响应按键
)
```

启动时会回读一次选项值做自检（日志里的 `[播放器] 交互选项已生效`），确认这些名字真的被 mpv 接收了——**选项名写错 mpv 是静默忽略的，不会报错**，所以这个自检不能省：

```
[播放器] 交互选项已生效: {"osc": true, "input-cursor": true,
 "input-default-bindings": true, "input-vo-keyboard": true, "osd-level": 2}
```

**关窗口 = 退出程序。** 有 OSC 后用户能自己关掉视频窗口，主循环必须跟着结束，否则窗口没了、黑窗还在、后台线程还在白算字幕。

---

## 四、关键设计

### 1. 不等待，连续铺设

后台线程**无条件连续处理**下一块，处理完再判断赶没赶上。主动等待会让线程空转、反而拖慢铺设速度——实测吞吐 2.11x 本来就够跑赢播放，不需要等。

### 2. 跳过已播过的块

拖动进度条或起播点靠后时，直接跳过播放器位置之后的块。否则会白算一堆没人看的字幕，越拖越落后。

### 3. 播放器容错

`add_sub` 全程包 try/except——`--seconds` 到时或用户关窗口后播放器已关，后台线程继续推送会抛 `ShutdownError`，必须吞掉否则整轮崩。（实测踩到过，已修。）

### 4. 播放器关闭后立刻收手（否则核心指标会被造假）

```python
if self.player is not None and not self.player.alive:
    break        # 放弃当前块，不再算也不再记
```

`Player.pos` 把异常吞成 `0.0`。播放器一关，正在处理的那块算完时 `margin = 块尾 - 0.0` 会得到 **+660s / +680s** 这种假数字，把「就位余量」这个判断实时是否成立的唯一指标直接污染。

实测踩到过：日志最后一行是 `[块03] ... 播放=0.0s 就位余量=+680.0s ... sid=None` —— 数字好看，但整段统计是假的。**加了 alive 检查后这个问题消失。**

---

## 五、踩坑记录

### ★★★ 头号坑：每块 `sub-add` 成新轨 + 切 `sid` = 几乎全程没字幕

**症状**：后台日志一路刷「已加载(sid=1/2/3/4)」，素材也确认生成了字幕，**但播放器上几乎全程没有字幕**，偶尔闪出几句。

**根因**：原实现每处理完一块就 `sub-add` 一个 ASS 文件（= 一条独立字幕轨），然后把 `sid` 切到最新那条。
但 **mpv 同一时刻只渲染 `sid` 指向的那一条轨**：

```
播放头走到 610s（属于块00 的 600-620s）
  此时 sid 已被切到块03（660-680s）
  → 块03 里没有 610s 的字幕 → 画面空白
```

越往后越糟：`sid` 永远指向最新加载的那块，而你人往往还在前一块的时间里。**跟男声女声没有任何关系**——
一开始怀疑「女声识别不出来」是错的方向，ASR 一直抓得好好的（见下方对照）。

**诊断方法（以后遇到「生成了但没显示」，先查这个）**：查 libmpv 的 `sub-text` 属性——它就是**此刻真正渲染出来的那行字幕**。日志说「已加载」只证明文件写出来了，不证明画面上有。

对照实测（`logs\diag_sid2.log`）：

| 场景 | `sub-text` |
|---|---|
| 4 块都加载完，sid=4（块03 = 660–680s），查 t=608/612/625/632/645/652 | **全部为空** |
| 同上，查 t=665 / t=672（落在块03 区间内） | 有字幕 |
| 把 sid 钉回块00，查 t=610 | `是弑君者！The Kingslayer.` —— 内容一直在，只是没被选中 |

**修法**：所有块累积进**同一个** `live.ass`，用 `sub-reload` 重载同一条轨，`sid` 恒定不变。

```python
# ✓ 现在这样写
head, body = split_ass(ass_path)      # 拆出 ASS 头和 Dialogue 行
self._body.extend(body)
write_live_atomic(self._head + self._body)   # 先写 .writing 再 os.replace
if self._sid is None:
    self.p.command("sub-add", live_ass)     # 只建一次轨
    self._sid = ...
    self.p.command("set", "sid", str(self._sid))
else:
    self.p.command("sub-reload", str(self._sid))   # 只重载，不新增轨、不动 sid
```

三个必须做对的细节：

1. **原子写**。mpv 随时可能读这个文件，直接覆盖会让它读到半截文件、整轨解析失败（表现为字幕整块消失）。
   `os.replace` 在 Windows 上是原子替换，mpv 只能看到完整版本。
2. **`split_ass` 的断点要用「第一行 `Dialogue:`」找，不能找 `[Events]` 段的 `Format` 行**——
   那行内容是 `Format: Layer, Start, End, ... Text`，**里面没有 "Dialogue" 字样**。按它判断会永远匹配不上，
   `body` 恒为空，症状是「累计 0 条」，看起来像累积方案没生效，其实是解析器写错了。（这个也踩过。）
3. **别被探针骗**。第一版验收每点只读一次 `sub-text`、只等 0.8s，把「画面还没解出来」误判成「字幕缺失」，
   t=638 / t=678 两个明明有台词的点被误报为空。**每点连读 3 次（0.4s / 1.0s / 1.8s）取非空**才靠谱。

**修完实测**（`logs\probe_live2.log`、`logs\rt_verify.log`）：

| 抽样 | 结果 |
|---|---|
| 4 块累积后查 8 个时间点 | **8/8 全有字幕**，字幕轨始终为 1 |
| 真实跑 5 块 / 33 段，抽样 14 个点 | **13/14 有字幕**，唯一空点 t=618 经核对是真实静默（上一句字幕 617.23 结束，下一句 622.49 才开始） |
| 台词覆盖率 | 607.5–698.9s 区间内 **88.6%** |
| 重载闪烁 | 2 秒内 40 次采样，**0 次变空**——`sub-reload` 对用户不可见 |

### 次号坑：判断播放器是否已关，只能用 `core_shutdown`

加了 OSC 后需要判断「用户是不是关窗口了」。第一版写的是读 `osd_level` 属性，**实测会误判**：

```python
# ✗ 会被后台线程的并发属性读误判成「已关闭」，播放到一半自己退出
#   （连 --seconds 上限都没来得及触发，日志里就出现"检测到播放器已关闭"）
@property
def alive(self):
    try:
        self.p.osd_level       # 主线程和后台线程同时读 mpv 属性，会串
        return True
    except Exception:
        return False

# ✓ python-mpv 专门提供的标志位：事件线程在 MPV_EVENT_SHUTDOWN 时置位
#   纯内存读，不走 IPC，跨线程无竞态，而且永不抛异常
@property
def alive(self):
    return not self.p.core_shutdown
```

两条关闭路径都实测过（`logs\probe_alive5.log`）：

| 场景 | `core_shutdown` |
|---|---|
| 刚创建句柄 | `False` |
| 已 loadfile 正在播 | `False` |
| `terminate()` | `True` |
| `quit` 命令（= 用户按 Q / 关窗口） | `True` |

同一份探针还证实：**属性读（`osd_level`）在句柄死后会抛 `ShutdownError`，活着时正常返回**——
所以属性读本身不是不能用，是**并发读**不可靠。

### 第三个坑：核心指标会被造假

`Player.pos` 把异常吞成 `0.0`。播放器一关，正在处理的那块算完时 `margin = 块尾 - 0.0` 会得到
**+660s / +680s** 这种假数字，把「就位余量」这个判断实时是否成立的唯一指标直接污染。

实测踩到过：日志最后一行是 `[块03] ... 播放=0.0s 就位余量=+680.0s ... sid=None` —— 数字好看，整段统计是假的。
修法见第四节第 4 条。

### 第四个坑：`loadfile` 后不能立刻 `seek`

```python
# ✗ 报错 Error running mpv command (-12)：那一刻文件还没解码就绪
player.command('loadfile', video); player.seek(600, reference='absolute')

# ✓ 用 loadfile 的 start 选项直接带起点
player.loadfile(video, 'replace', start='600.000')
```

同样的 -12 也会出现在 **loadfile 之后马上 `sub-add`**：要等 `time_pos` 不为 None 再加载字幕轨。

### 第五个坑：mpv 参数的反直觉写法

这个 python-mpv 版本（`mpv.py` 878-881 行）有两个反直觉设计：

```python
for flag in extra_mpv_flags:  set_option_string(handle, flag, b'')
    # 位置参数是**裸选项名**，不带 --，值恒为空(=用默认)
for k,v in extra_mpv_opts:    set_option_string(handle, k.replace('_','-'), str(v))
    # kwargs 才带值，且**除 log_handler/loglevel/start_event_thread 外全部当 mpv 选项**
```

因此：

| 错误写法 | 报错 | 原因 |
|---|---|---|
| `MPV(vid='yes', audio='yes')` | Invalid value | `vid`/`audio` 是**轨道 ID** 不是开关 |
| `MPV(mpv_args=['--hwdec=auto-safe'])` | option does not exist | 没有 `mpv_args` 这个参数 |
| `MPV('--hwdec=auto-safe')` | option does not exist | 位置参数不能带 `--` |
| `MPV(input_default_bindings='no')` | option does not exist | 该 kwarg 会被当 mpv 选项 |

**正确写法**：`MPV(keep_open='yes', hwdec='auto-safe', loglevel='warn')`。

还有两条命令签名约束：

```python
# ✗ 不能混用位置参数和关键字
h.command("seek", "610", reference="absolute")

# ✓ 关键字形式里 mpv 不接受 options，别混着给
h.command("loadfile", url=video, flags="replace", start="600.000")   # -4 Invalid value
h.command("loadfile", video, "replace")                              # ✓ 要用 options 就走方法 loadfile()
```

---

## 六、已知限制

1. **首块有约 4.6~12 秒窗口余量** —— 起播瞬间字幕还没铺完。要消掉这段空白，可预铺：先在后台处理第 0 块再开始播放。（待拍板）
2. **LLM 服务首次启动 +3.5s** —— 有余量时可吸收；余量耗尽时建议先预热。若 8081 端口已有正确的 llama-server 实例，程序会直接复用（日志显示「复用已在运行的实例」），这 3.5s 直接省掉。
3. **拖动进度条后旧字幕轨仍在** —— 字幕流会跳块追随新位置，但此前已 `sub-add` 的字幕轨不会移除，所以回看已播区间仍能看到当时的字幕（这其实是好事）。字幕偏移可用 `[` `]` 实时微调。
4. **显存**：ASR（约 3GB）+ LLM（9B 约 6GB）+ 硬解同时占用，实测 16GB 5070 Ti 够用。

---

## 七、产物

| 文件 | 说明 |
|---|---|
| `out\rt\live.ass` | **累积字幕文件**（唯一字幕轨，内容 = 已生成的全部块） |
| `out\rt\rt_chunk_NN.ass` | 每块一份 ASS 快照，便于单块排查 |
| `out\rt\latency.json` | 每块的就位余量统计（判断实时是否成立的依据） |
| `out\rt\rt_wav\chunk_NN.wav` | 中间音频，可删 |
| `logs\diag_sid2.log` | sid 抢轨导致字幕缺失的证据 |
| `logs\probe_live2.log` | 累积单轨方案生效的证据（8/8 有字幕） |
| `logs\probe_flicker.log` | 重载无闪烁的证据（40 次采样 0 次变空） |
| `logs\check_gaps2.log` | 台词覆盖率 88.6% 的统计 |

### 排查「生成了但没显示」

按这个顺序查，**不要一上来就怀疑 ASR**：

1. `sub-text` 此刻有值吗？（`logs\` 下探针脚本可直接复用）
2. 有台词的时间点却查不到 → 查 `sid` 指向哪条轨、那条轨覆盖哪段时间（`diag_sid.py`）
3. `sub-text` 稳定为空 → 查字幕文件里那段到底有没有（`check_gaps.py` 能把区间打出来）
4. 文件里有、画面上没有 → 才去查 libmpv 的轨管理和渲染

---

## 八、下一步建议

1. **预铺消除首块空白** —— 起播前先处理第 0 块再 play，用户零感知等待。（待拍板）
2. **打包成桌面 GUI** —— 目前是「拖视频到 bat 上」，已有完整播放控制；GUI 的价值主要在「选文件 + 显示进度 + 调字幕偏移」，不是播放器本身（OSC 已经够用）。
3. **与离线 subpipe 二选一模式** —— 已铺好的块落盘，整片跑完就是完整字幕文件，可直接分发。
