# -*- coding: utf-8 -*-
"""
subpipe_llm —— 翻译层（VideoLingo 三步链）

三步：Translate → Reflect → Adaptation
实测（9B Qwen6_K）：加逐句字数预算后译文时长比 0.95x，处理速度 13 倍实时。

★ 两个必踩的坑：
  1. 本机是 reasoning 模型，必须传 chat_template_kwargs={"enable_thinking": False}，
     否则思维链吃掉全部 token，延迟翻数倍。
  2. 必须做逐句字数预算（原句时长 × ZH_RATE），否则中文比英文长 1.39 倍，字幕会溢出画面。

★ LLM 纠错不进本链路：实测 9B 做孤立句级纠错 CER 从 19.05% 恶化到 22.22%
  （把"狮猴"改成"狮吼"）。这里只做翻译，不做纠错。
"""
import atexit
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

# ★ 2026-12-08：路径改走 subpipe_paths（开发模式行为不变，绿色包模式走 <root>\bin）
try:
    from subpipe_paths import LLAMA_SERVER, REALTIME_MODEL_DEFAULT as DEFAULT_MODEL
except ImportError:                                    # pragma: no cover
    LLAMA_SERVER = r"C:\AI\llama.cpp\llama.cpp-master\build\bin\Release\llama-server.exe"
    DEFAULT_MODEL = r"C:\AI\llama.cpp\model\Qwen3.8-9B-Distill-Uncensored-Heretic-Q6_K.gguf"
DEFAULT_URL = "http://127.0.0.1:8081"
ZH_RATE = 4.5          # 中文字幕语速 字/秒
MAX_ZH_CHARS = 30      # 单句硬上限，防止模型注水
HARD_CAP_LONG = 120    # 长句模式下允许的硬顶（约 4 行，1080p 下一行 30 字）
MIN_CAP_ZH = 8         # ★ 逐句预算下限：太短的句子给再小的 cap 也会把定稿截废


def log(*a):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(*a, flush=True)


# ==========================================================================
# 显存防泄漏：三层收尾
# ==========================================================================
# ★ 问题：llama-server 一旦起来就占住 ~8-9GB 显存（-ngl 99 全量上卡），
#   而它是**独立进程**——父进程 python 死了它不会跟着死。
#   实测泄漏：正常跑完 --seconds 退出后显存从 2228MiB 不降反升到 9442MiB，
#   留下一个 8.1GB 的孤儿 llama-server。根因是主线程退出时
#   后台字幕线程还在翻译（每块约 9s），daemon 线程被解释器强杀，
#   它 finally 里的 stop_server() 根本没机会执行。
#
# ★ 三层，从软到硬依次兜底：
#   L1 主线程 join 字幕线程      → 覆盖「正常退出」路径（realtime_sub 侧改）
#   L2 atexit 收尾               → 覆盖「正常退出 + 异常抛栈」路径
#   L3 Windows Job Object        → 覆盖「控制台窗口被 X 掉 / 任务管理器结束 /
#                                  崩溃」这些 finally 根本来不及跑的情况。
#                                  这是唯一能兜住硬杀的手段 —— 父进程一死，
#                                  内核关闭 job handle，所有成员进程被强制终止。

_SPAWNED = []          # 本进程拉起、尚未关闭的 Popen
_JOB_HANDLE = []       # 持有 job handle 的引用，防止被 GC 提前关闭


def _win_kill_on_close_job(proc):
    """把进程放进「父进程一死就一起死」的 Windows Job Object。返回是否成功。

    用 JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE：最后一个 job handle 关闭时，
    内核会强制终止 job 内所有进程。Windows 8+ 支持嵌套 job，
    所以父进程自己已经在别的 job 里也能赋值成功。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 必须显式声明：64 位下 handle 是 64 位，默认按 c_int(32 位) 返回会被截断
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class IO_COUNTERS(ctypes.Structure):
            # ★ 必须 6 个字段且顺序不能变。
            #   只写 4 个（漏 ReadTransferCount / WriteTransferCount）时结构体只有
            #   128 字节，正确值是 144，SetInformationJobObject 会直接失败并报
            #   last_error=24（ERROR_BAD_BUFFER）。实测踩过，别再删字段。
            _fields_ = [(n, ctypes.c_ulonglong) for n in
                        ("ReadOperationCount", "WriteOperationCount",
                         "OtherOperationCount", "ReadTransferCount",
                         "WriteTransferCount", "OtherTransferCount")]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
        JobObjectExtendedLimitInformation = 9

        h_job = k32.CreateJobObjectW(None, None)
        if not h_job:
            log("  [llm] Job Object 建失败 err=%d" % ctypes.get_last_error())
            return False
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = k32.SetInformationJobObject(
            h_job, JobObjectExtendedLimitInformation,
            ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            # err=24 (ERROR_BAD_BUFFER) 几乎都是结构体尺寸/字段顺序写错
            log("  [llm] Job Object 设置失败 err=%d（结构体 %d 字节，正确 144）"
                % (ctypes.get_last_error(), ctypes.sizeof(info)))
            k32.CloseHandle(h_job)
            return False
        # Popen 的 Windows 句柄存在 _handle（CPython 各版本都是这个名字）
        if not k32.AssignProcessToJobObject(h_job, wintypes.HANDLE(proc._handle)):
            log("  [llm] Job Object 绑定失败 err=%d（可能父进程已在不支持嵌套的 job 中）"
                % ctypes.get_last_error())
            k32.CloseHandle(h_job)
            return False
        _JOB_HANDLE.append(h_job)      # 必须持有，否则 handle 被 GC 关掉就白设了
        return True
    except Exception as e:
        log("  [llm] Job Object 异常: %s" % e)
        return False


def _atexit_cleanup():
    """解释器退出时（含未捕获异常）收掉所有本进程拉起的 llama-server。"""
    for p in list(_SPAWNED):
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except Exception:
                    p.kill()
        except Exception:
            pass


atexit.register(_atexit_cleanup)


# ==========================================================================
# LLM 服务生命周期
# ==========================================================================
def server_alive(url=DEFAULT_URL, timeout=2.0):
    """探活。已有实例就直接复用，不重复拉起（重复拉起会抢显存）。"""
    try:
        req = urllib.request.Request(url + "/health", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def start_server(model=DEFAULT_MODEL, url=DEFAULT_URL, port=None, ngl=99,
                ctx=8192, wait=180, logfile=None, cache_reuse=0):
    """
    拉起 llama-server 并等就绪。返回 (是否由本进程启动, Popen 或 None)。

    必须在调用方 finally 里 stop_server 收尾，否则显存一直被占，
    会和 ASR / 硬解抢资源（实测 27B multilingual 占 11.7GB 会与 DXVA 硬解冲突）。

    ★ cache_reuse：2026-12-04 加，**默认关闭（0）**。
      起因是显存曲线里还有一层 1.5~6 秒周期、约 1.2GB 的小幅波动，
      怀疑是 llama-server 每次请求重新分配 KV 缓存（ctx=8192 的 9B 约 1.2GB）。
      本机 llama.cpp 确实支持 --cache-reuse N（"min chunk size to attempt
      reusing from the cache via KV shifting"）。
      ★ 但**它的帮助文本只说"尝试复用缓存"，没有任何证据表明它能阻止
        llama-server 向 CUDA 反复申请/释放显存**，而且 KV shifting 理论上
        可能影响输出。所以**默认不开**，要单独 A/B 采样验证过再决定。
      调用方显式传 cache_reuse=512 才会启用。
    """
    if server_alive(url):
        # ★ 复用的实例不是本进程拉起的，不归我们关（关了会打断别人的任务）。
        #   但要提醒用户：退出后显存不会自己降下来。
        log(f"  [llm] 复用已在运行的实例 {url}（非本次启动，退出时不会关闭它）")
        return False, None

    port = port or int(url.rsplit(":", 1)[1])
    cmd = [LLAMA_SERVER, "-m", model, "-ngl", str(ngl), "-c", str(ctx),
           "--port", str(port), "--no-warmup"]
    if cache_reuse:
        cmd += ["--cache-reuse", str(int(cache_reuse))]
    log("  [llm] 启动: " + " ".join(cmd[-8:]))
    # ★ 2026-12-08：日志目录可能不存在。
    #   绿色包里 logs\ 是空目录，zip 存空目录很容易丢（或者被人手动删了），
    #   实测踩到：FileNotFoundError: ...\logs\llm_xxx.log → 整个任务 rc=1 失败。
    #   所以这里先确保目录存在。
    if logfile:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(logfile)), exist_ok=True)
        except OSError:
            pass
    out_h = open(logfile, "w", encoding="utf-8", errors="replace") if logfile else subprocess.DEVNULL
    p = subprocess.Popen(cmd, stdout=out_h, stderr=subprocess.STDOUT,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    # ★ 立刻挂进 kill-on-close job：这样哪怕父进程被硬杀（关控制台 / 任务管理器），
    #   这 8GB 显存的进程也会被内核一起收掉，不会变孤儿。
    if _win_kill_on_close_job(p):
        log("  [llm] 已绑定 kill-on-close Job（父进程异常退出会连它一起收）")
    else:
        log("  [llm] 警告：Job Object 绑定失败，只能靠 stop_server + atexit 收尾")
    _SPAWNED.append(p)

    t0 = time.time()
    while time.time() - t0 < wait:
        if p.poll() is not None:
            raise RuntimeError("llama-server 启动即退出，见 " + str(logfile))
        if server_alive(url):
            log("  [llm] 就绪，耗时 %.1fs" % (time.time() - t0))
            return True, p
        time.sleep(1.0)
    p.terminate()
    raise RuntimeError(f"llama-server {wait}s 内未就绪")


def stop_server(p):
    """收尾。务必在 finally 调用，否则显存不释放。

    ★ 光靠 finally 不够：主线程可能在字幕线程还在翻译时就退出了，
      daemon 线程被强杀、finally 根本不执行（实测泄漏 7.2GB）。
      所以还有 atexit 兜底 + Job Object 兜硬杀。
    """
    if p is None:
        return
    try:
        if p in _SPAWNED:
            _SPAWNED.remove(p)
    except Exception:
        pass
    try:
        if p.poll() is not None:
            return
    except Exception:
        return
    log("  [llm] 关闭 llama-server …")
    try:
        p.terminate()
        p.wait(timeout=20)
    except Exception:
        try:
            p.kill()
            p.wait(timeout=5)
        except Exception:
            pass
    log("  [llm] 已关闭")


# ==========================================================================
# 调用
# ==========================================================================
class LLM:
    def __init__(self, url=DEFAULT_URL, model_name=None, temperature=0.3):
        self.url = url.rstrip("/") + "/v1/chat/completions"
        self.model = model_name or "local"
        self.temperature = temperature
        self.calls = 0
        self.secs = 0.0

    def chat(self, system, user, max_tokens=800, retries=2):
        body = dict(model=self.model, temperature=self.temperature,
                    max_tokens=max_tokens,
                    # ★ 必传：否则 reasoning 模型先吐思维链，token 全被吃掉
                    chat_template_kwargs={"enable_thinking": False},
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}])
        last = None
        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(
                    self.url, json.dumps(body).encode("utf-8"),
                    {"Content-Type": "application/json"})
                t0 = time.time()
                with urllib.request.urlopen(req, timeout=300) as r:
                    d = json.loads(r.read().decode("utf-8"))
                self.calls += 1
                self.secs += time.time() - t0
                return d["choices"][0]["message"].get("content", "").strip()
            except Exception as e:          # 网络抖动重试
                last = e
                time.sleep(2 + attempt * 3)
        raise RuntimeError("LLM 调用失败: %s" % last)


# ==========================================================================
# 三步链
# ==========================================================================
SYS_T = ('你是专业的影视字幕翻译。把外语对白译成自然口语化的中文。\n'
         '要求：口语、简洁、有画面感，不要书面语，不要翻译腔。\n'
         '专有名词、称号、绰号保留"专名感"，不要翻译成普通名词。\n'
         '每行一句，编号与原文对应，不要合并、不要拆分、不要加解释。')

SYS_R = ('你是资深字幕审校。指出下面译文的问题：机翻腔、翻译腔、不够口语、'
         '语气不对、冗长、超出画面时长。逐条列出，一行一条，不超过 10 条。不要重写。')

SYS_A = ('你是最终的影视字幕定稿人。基于原文、审校意见和已有初译，产出最终中文字幕。\n'
         '硬性要求：\n'
         '- 每行一句，编号与原文对应\n'
         '- 口语自然，像真人说话，保留原文情绪和语气强度\n'
         '- 短的答句就译短，绝不注水\n'
         '- 单行不超过 {cap} 字\n'
         '- 人名地名用统一译法\n'
         '- 只输出最终字幕文本')


def _numbered(lines):
    return "\n".join("%d. %s" % (i + 1, t) for i, t in enumerate(lines))


def _parse_numbered(txt, n):
    """
    从模型输出里按编号取行。模型经常不守格式，必须容错。

    ★ 关键：行数必须等于 n。返回 (列表, ok)。
      可行性测试踩过的坑 —— 模型把 4 句合并输出 3 行，若直接把第 2 行塞给第 2 段，
      会造成**静默错位**：后面每段都对应错一句，但译文看着都通顺，不检查发现不了。
      所以这里只做解析，行数校验在 align_lines() 里做，校验不过就重试。
    """
    out = {}
    for line in txt.split("\n"):
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^\s*(?:\d+[\.、)）]|[-*])\s*(.+)$", line)
        if m:
            try:
                idx = int(re.match(r"^\s*(\d+)", line).group(1))
            except Exception:
                idx = len(out) + 1
            out[idx] = m.group(1).strip()
    if not out:                       # 完全没编号 → 按行序兜底
        cand = [l.strip() for l in txt.split("\n") if l.strip()]
        for i, c in enumerate(cand[:n]):
            out[i + 1] = c
    res = [out.get(i, "") for i in range(1, n + 1)]
    return res, (len(res) == n and all(x for x in res))


def align_lines(draft, srcs):
    """
    ★ 行数与原文段数不一致时的重试策略。

    模型偶尔会合并/拆分句（例如把 "…our" + "camp…" 当一句）。按比例对齐是错的，
    后面会整体错位。这里只接受严格 1:1；对不上就把原文拼起来重跑一次强制翻译，
    仍对不上则**逐句单独翻**（最慢但最稳）。
    """
    n = len(srcs)
    got = [d for d in draft if d]
    if len(got) == n:
        return draft, "1:1"
    return None, "mismatch:%d/%d" % (len(got), n)


def _budget_ok(text, cap):
    """逐句字数预算：原句时长 × ZH_RATE，并受 MAX_ZH_CHARS 硬顶。"""
    return len(_zh_only(text)) <= cap


def _zh_only(s):
    return "".join(ch for ch in s if "\u4e00" <= ch <= "\u9fff")


def _trim_to_budget(text, cap):
    """
    超预算时截断到标点边界（不硬切半句）。

    ★ 陷阱：短句的 cap = 时长 × 4.5 会小到离谱。
      实测 "Forty, Your Grace."（1.06s → cap 4 字）被截成「四十个，」，
      把 "Your Grace"（陛下）整段丢了——比不截还糟。
      因此 cap 有 MIN_CAP_ZH 下限，且截断只在**逗号级**边界发生。
    """
    if _budget_ok(text, cap):
        return text
    for i in range(len(text) - 1, 0, -1):
        if text[i] in "，。！？、,.!? ":
            cut = text[:i + 1]
            if _budget_ok(cut, cap):
                return cut
    return text[:cap]


SYS_T_STRICT = ('你是专业的影视字幕翻译。把外语对白译成自然口语化的中文。\n'
                '★ 铁律：输入有 {n} 行，输出必须**恰好 {n} 行**，编号 1 到 {n}，'
                '**绝对不许合并行、不许拆分行、不许漏行**。一行对一句。\n'
                '要求：口语、简洁、有画面感，不要书面语，不要翻译腔。')

SYS_T_ONE = ('你是专业的影视字幕翻译。把这句外语对白译成自然口语化的中文。\n'
             '只输出译文本身，不要编号、不要引号、不要解释。')

# ★ 2026-12-12 新增：带上下文的提示词。
#   实测（GoT 300-420s，28 句，9B Q4_K_M）：
#     无上下文时 3 句被硬截断（"Don't die here alone." → 只剩「跟我回家，」），
#     加上"Knows all about where the Crows are..."整句错译。
#     给了上下文之后这 3 处截断全部消失，整句错译也修好了。
SYS_CTX = ('你是专业的影视字幕翻译。把外语对白译成自然口语化的中文。\n'
           '规则：\n'
           '1. 会给你【上文】【下文】，它们只是让你理解说话人、代词和前后关系，'
           '**不要翻译它们**，只输出【待译】部分的译文。\n'
           '2. 译文要完整：原文说了什么就译什么，不要漏译，也不要添加原文没有的意思。\n'
           '3. 专有名词、称号、绰号保留"专名感"，不要翻译成普通名词。\n'
           '4. 口语、简洁，不要书面语，不要翻译腔。\n'
           '5. 只输出【待译】部分的译文，一行一句，编号与【待译】的行号对应。')


def _strict_sys(n):
    return SYS_T_STRICT.format(n=n)


def translate_batch(llm, segs, three_step=True, async_polish=False, keep_long=False,
                    use_context=False, all_segs=None, glossary=None,
                    before=1, after=1, no_cut=False, adapt_cap=None):
    """
    对一批 segs 做三步链翻译，就地回填 seg.zh 与 seg.zh_tr。

    ★ 对齐纪律（可行性测试踩出来的坑）：
      模型不保证 1:1 输出行数。若行数对不上而直接按下标配对，会造成**静默错位**
      —— 第 2 段的译文实际是第 3 段的，但两段读起来都通顺，肉眼很难发现。
      因此：解析后强制校验行数；对不上 → 加强制 1:1 重试 → 仍对不上 → 逐句单翻兜底。
      绝不接受"错位但看着通顺"的结果。

    ★ async_polish=True（快路径，网络版用）：
      只做 Translate 就立刻回填上屏，Reflect/Adaptation 交给 polish_batch 后台跑。
      原因：实测三步串行时 Reflect 要 1.4~3.1s（且随句长增长），是延迟大头。
      快路径把上屏延迟压到 1 秒内，润色完再替换。
      默认 False → 行为与原来完全一致。

    ★ keep_long=True（长句模式，网络版用）：
      不再用 MAX_ZH_CHARS=30 硬截译文，改为按「时长 × 语速」给预算（硬顶 120）。
      原因：实测 20 秒英文句子初译 49 字、30 秒的 66 字，硬截到 30 会丢 40~55% 内容。
      完整译文由 write_ass(split_long=True) 在**显示层**切成多条，单行宽度不失控。
      默认 False → 行为与原来完全一致。

    ★ use_context=True（2026-12-12 新增）：
      给每批带上前后各 before/after 句作为语境（用「·」标记，模型不翻译它们）。
      实测收益（GoT 300-420s / 9B Q4_K_M）：
        硬截断 3 处 → 0 处；整句错译（"Knows all about where the Crows are"）
        从「他在打什么算盘？」变成「他知道乌鸦在哪，也知道他们在谋划什么。」
      ⚠ 副作用：上下文会让模型重新"直译"专名（the half-hand → 断手），
        所以**必须配合 glossary 专名表**一起用。
      需要 all_segs（全量 segs）才能取到批外的上下文。

    ★ no_cut=True（2026-12-12 新增）：
      不再把译文硬截到「语音时长 × 4.5 字」。实测硬截会丢内容
      （"Don't die here alone." 被砍成「跟我回家，」）。
      改成完整保留译文，由**显示层**（write_ass/write_srt）切行。

    ★ glossary（2026-12-12 新增）：{英文: 中文} 专名表，注入提示词并做兜底替换。
    """
    n = len(segs)
    if n == 0:
        return []
    # ★ 2026-12-12：adapt_cap —— 定稿（Adaptation）阶段提示词里的字数上限。
    #   默认沿用老行为：keep_long 时 HARD_CAP_LONG，否则 MAX_ZH_CHARS(30)。
    #   ★ 发现的坑：no_cut=True 只放宽了**最后一道** _trim_to_budget，
    #     但 Adapt 阶段的提示词仍写着「单行不超过 30 字」→ 模型在定稿时
    #     主动压缩/截断内容，no_cut 的收益被这一句抵消掉。
    #   实验用开关（默认 None = 老行为），实测见 out/exp_temp/。
    if adapt_cap is not None:
        prompt_cap = int(adapt_cap)
    else:
        prompt_cap = HARD_CAP_LONG if keep_long else MAX_ZH_CHARS

    srcs = [s.text for s in segs]
    src = _numbered(srcs)

    # ---- 组装提示词：上下文 + 专名表 ----
    sys_prompt = SYS_CTX if use_context else SYS_T
    body = ""
    if use_context and all_segs is not None:
        ids = {id(x): i for i, x in enumerate(all_segs)}
        i0 = ids.get(id(segs[0]), 0)
        i1 = ids.get(id(segs[-1]), i0)
        pre = [all_segs[i].text for i in range(i0 - before, i0) if i >= 0]
        post = [all_segs[i].text for i in range(i1 + 1, i1 + 1 + after)
                if i < len(all_segs)]
        parts = []
        if pre:
            parts.append("【上文（仅供理解，不要翻译）】\n" +
                         "\n".join("· " + t for t in pre))
        parts.append("【待译】\n" + src)
        if post:
            parts.append("【下文（仅供理解，不要翻译）】\n" +
                         "\n".join("· " + t for t in post))
        body = "\n\n".join(parts)
    else:
        body = "把下面 %d 句对白译成中文，每行一句，编号对应：\n\n%s" % (n, src)

    if glossary:
        try:
            from glossary import glossary_block
            sys_prompt = sys_prompt + glossary_block(glossary)
        except Exception:
            pass

    draft = None
    how = "—"

    # ---- 步骤 1：Translate（先常规，失败再上强制）----
    t1 = llm.chat(sys_prompt, body)
    cand, ok = _parse_numbered(t1, n)
    if ok:
        draft, how = cand, "1:1"
    else:
        t1b = llm.chat(_strict_sys(n) + (glossary_block(glossary) if glossary else ""),
                       "把下面 %d 行对白逐行译成中文，**必须恰好输出 %d 行**，编号 1 到 %d：\n\n%s"
                       % (n, n, n, src))
        cand2, ok2 = _parse_numbered(t1b, n)
        if ok2:
            draft, how = cand2, "1:1-retry"
        else:
            draft, how = None, "mismatch"

    # ---- 步骤 2/3：Reflect + Adaptation（async_polish 时跳过，交给后台）----
    gblock = ""
    if glossary:
        try:
            from glossary import glossary_block
            gblock = glossary_block(glossary)
        except Exception:
            gblock = ""
    final = None
    if async_polish and draft:
        # ★ 快路径：只出初译，立刻上屏。Reflect/Adaptation 由 polish_batch 后台跑。
        final = draft
        how = how + "+fast"
    elif three_step and draft:
        reflect = ""
        if n > 1:
            try:
                reflect = llm.chat(SYS_R + gblock,
                                  "原文：\n%s\n\n译文：\n%s" % (src, _numbered(draft)))
            except Exception:
                reflect = ""
        cap = prompt_cap
        out3 = llm.chat(SYS_A.format(cap=cap) + gblock,
                        "原文：\n%s\n\n审校意见：\n%s\n\n初译：\n%s"
                        % (src, reflect, _numbered(draft)))
        cand3, ok3 = _parse_numbered(out3, n)
        if ok3:
            final = cand3
            how += "+adapt"
        # 对不上就退回初译（初译已经通过 1:1 校验），绝不接受错位的定稿
        else:
            final = draft
            how += "+adapt_mismatch→draft"
    elif draft:
        final = draft
    else:
        # 三次都拿不到 1:1 → 逐句单翻，最稳
        final = []
        for s in segs:
            try:
                final.append(llm.chat(SYS_T_ONE, s.text, max_tokens=120) or "")
            except Exception:
                final.append("")
        how = "per_line_fallback"

    # ---- 回填 + 逐句预算 ----
    for i, s in enumerate(segs):
        dur = max(0.5, s.end - s.start)
        # 逐句预算：原句时长 × 字/秒，并受硬顶/下限约束
        # ★ 下限很关键：1 秒的短句 cap 只有 4 字，"Forty, Your Grace." 会被截成
        #   「四十个，」把敬称丢掉——那是负优化，宁可让它略长也不能丢内容。
        #
        # ★ 2026-12-12：no_cut=True 时**不截断**。
        #   实测硬截会丢内容（"Don't die here alone." 被砍成「跟我回家，」），
        #   完整译文交给显示层切行（write_ass/write_srt 的 split_long）。
        if no_cut:
            cap = HARD_CAP_LONG
        elif keep_long:
            cap = int(min(HARD_CAP_LONG, max(MIN_CAP_ZH, dur * ZH_RATE)))
        else:
            cap = int(min(MAX_ZH_CHARS, max(MIN_CAP_ZH, dur * ZH_RATE)))
        raw = (final[i] if i < len(final) else "") or ""
        raw = raw.strip()
        # ★ 未润色、未截断的初译存一份：polish_batch 要用它做审校输入
        s.zh_draft = (draft[i] if (draft and i < len(draft)) else "") or ""
        if not raw:
            s.zh = s.text                                     # 翻译失败 → 退回原文，绝不产出空字幕
            s.zh_tr = how + "|fallback_empty"
        else:
            fixed = _trim_to_budget(raw, cap)
            s.zh = fixed
            s.zh_tr = how + ("|budget_cut" if fixed != raw else "|final")
    return final


def polish_batch(llm, segs, three_step=True):
    """
    润色阶段：拿初译（seg.zh_draft）做 Reflect + Adaptation，产出更自然的定稿。

    ★ 为什么要单独拆出来：
      三步链串行时字幕要等最慢的 Reflect（实测 1.4~3.1s，且随句长增长）才上屏。
      拆成「Translate 先上屏 → 后台润色 → 回来替换」后，上屏延迟降到 1 秒内。

    ★ 幂等：已 polished 过的不再重复处理。
    ★ 失败不降级：润色失败保留初译，绝不产出空字幕。
    返回本次润色条数。
    """
    todo = [s for s in segs if s.zh_draft and "polished" not in (s.zh_tr or "")]
    if not todo:
        return 0
    n = len(todo)
    src = _numbered([s.text for s in todo])
    drafts = _numbered([s.zh_draft for s in todo])
    reflect = ""
    if three_step and n > 1:
        try:
            reflect = llm.chat(SYS_R, "原文：\n%s\n\n译文：\n%s" % (src, drafts))
        except Exception:
            reflect = ""
    cand3 = []
    try:
        out3 = llm.chat(SYS_A.format(cap=MAX_ZH_CHARS),
                        "原文：\n%s\n\n审校意见：\n%s\n\n初译：\n%s"
                        % (src, reflect, drafts))
        cand3, _ok3 = _parse_numbered(out3, n)
    except Exception:
        cand3 = []
    for i, s in enumerate(todo):
        raw = (cand3[i] if i < len(cand3) else "") or ""
        base = (s.zh_tr or "").split("|")[0]
        if not raw.strip():
            s.zh_tr = base + "|polish_fail"     # 保留初译，不清空
            continue
        raw = raw.strip()
        dur = max(0.5, s.end - s.start)
        cap = int(min(MAX_ZH_CHARS, max(MIN_CAP_ZH, dur * ZH_RATE)))
        fixed = _trim_to_budget(raw, cap)
        s.zh = fixed
        s.zh_tr = base + "|polished" + ("|budget_cut" if fixed != raw else "")
    return len(todo)


def pack_batches(segs, max_secs=20.0, max_n=6):
    """
    按累计时长打包。一批 ≈ 20s 对白 / 最多 6 句。

    为什么必须分批而不是一次全丢进去：
      - 上下文太长会超出 ctx，模型开始漏行
      - 20s 对白 ≈ 87 段里的一小段，够快（13 倍实时），又不至于让模型失焦

    ★ 2026-12-12：max_n 从 12 降到 6。
      原因：带上下文翻译时，每批前后各带 1 句语境，
      批次太大 → "上文/下文"离目标句太远，等于没有上下文。
      实测耗时没变（9B 翻译 28 句：12 句一批 9.8s，3 句一批 10.1s）。
    """
    batches, cur, acc = [], [], 0.0
    for s in segs:
        dur = s.end - s.start
        if cur and (acc + dur > max_secs or len(cur) >= max_n):
            batches.append(cur)
            cur, acc = [], 0.0
        cur.append(s)
        acc += dur
    if cur:
        batches.append(cur)
    return batches
