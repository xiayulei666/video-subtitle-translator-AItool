# -*- coding: utf-8 -*-
"""
glossary.py —— 自动生成本片「专名对照表」，并注入翻译提示词

★ 为什么需要（2026-12-12 实测）：
  换模型/加上下文/改提示词都试过了，专名还是会翻车，而且**每个模型翻得还不一样**：
      "the half-hand"   9B→半手   9B+上下文→断手   12B→半手   26B→独臂手
      "Winterfell"      9B→临冬城  12B→**温特fell（照抄英文）**
      "Ned Stark"       9B+上下文→奈德·史塔克   12B→**Ned Stark（照抄）**
      "Lord of Bones"   9B→骨头之主   26B→骨王大人
  → 指望模型自己记住专名是不行的，必须**显式给表**。

★ 但专名表本身也会**帮倒忙**（实测踩了三次坑）：
    第一版把 Cut / Already / Balling 当成专名抽出来 →
    提示词里出现「Cut -> 切」，模型把 "Cut him!" 翻成「切了他！」而不是「砍了他！」
    第二版太严，把 Winterfell / Lord of Bones 也漏了
    第三版跨逗号粘连，抽出 "Winterfell Ned Stark's" 这种垃圾
  → 所以这里的候选抽取规则是收敛出来的，**别随便放宽**。

流程：
  1. 从原文里抽候选专名（见 collect_candidates 的规则注释）
  2. 调一次 LLM 生成「英文 → 中文」对照表（带上下文语境，一次调用出全表）
  3. 翻译时把表塞进系统提示，要求"必须使用表中译名"
  4. 翻译后做兜底替换：译文里还留着英文专名的，直接换成表里的译名

用法:
  g = build_glossary(llm, segs)
  prompt = SYS.with_glossary(g)
  segs = apply_glossary(segs, g)
"""
import re

# 常见英文词（动词/形容词/副词/通用名词）——这些**不是**专名。
# ★ 不要硬编码任何可能是专名的词（winterfell / crow / bones / lord 这类）：
#   硬编码进去就等于永远抽不到它们了（实测踩过）。
_STOP = {
    # 冠词/代词/介词/连词
    "the", "a", "an", "i", "you", "he", "she", "it", "we", "they", "this",
    "that", "there", "here", "and", "but", "or", "so", "then", "now",
    "what", "who", "why", "how", "when", "where", "which", "whose",
    # 常用动词
    "come", "get", "got", "go", "going", "went", "want", "wanted", "know",
    "knows", "knew", "think", "thinks", "thought", "look", "looks",
    "looked", "say", "says", "said", "tell", "tells", "told", "let",
    "make", "makes", "made", "take", "takes", "took", "give", "gives",
    "gave", "see", "sees", "saw", "seen", "keep", "keeps", "kept", "put",
    "use", "uses", "used", "help", "helps", "helped", "wait", "waits",
    "waited", "cut", "cuts", "run", "runs", "ran", "running", "kill",
    "kills", "killed", "bring", "brings", "brought", "chop", "chops",
    "walk", "walks", "walked", "stand", "stands", "stood", "sit", "sits",
    "sat", "seem", "seems", "seemed", "become", "becomes", "became",
    "leave", "leaves", "left", "find", "finds", "found", "lose", "loses",
    "lost", "hold", "holds", "held", "hear", "hears", "heard", "feel",
    "feels", "felt", "set", "try", "tries", "tried", "ask", "asks",
    "asked", "answer", "answers", "answered", "start", "starts", "started",
    "stop", "stops", "stopped", "move", "moves", "moved", "turn", "turns",
    "turned", "call", "calls", "called", "name", "names", "named", "mean",
    "means", "meant", "happen", "happens", "happened", "sound", "sounds",
    "sounded", "cry", "cries", "cried", "scream", "screams", "screamed",
    "smile", "smiles", "smiled", "laugh", "laughs", "laughed", "sleep",
    "sleeps", "slept", "balling", "baling", "bawling", "wail", "whack",
    # 常见形容词/副词
    "already", "always", "never", "very", "too", "more", "most", "just",
    "like", "about", "after", "before", "again", "away", "back", "down",
    "first", "last", "next", "other", "another", "same", "new", "old",
    "good", "bad", "great", "small", "big", "long", "short", "little",
    "own", "only", "even", "still", "yet", "soon", "right", "true", "false",
    "sure", "real", "full", "half", "dead", "living",
    # 通用名词（句首大写会被误当专名的）
    "hand", "hands", "head", "heads", "man", "men", "woman", "women",
    "boy", "boys", "girl", "girls", "baby", "sword", "swords", "blood",
    "fire", "ice", "snow", "winter", "summer", "night", "day", "time",
    "world", "war", "army", "gold", "silver", "iron", "stone", "wall",
    "walls", "door", "gate", "throne", "castle", "city", "town", "north",
    "south", "east", "west",
}

# 虚词：出现在专名片段里不打断片段
_GLUE = {"of", "the", "de", "von", "van", "der", "del", "di", "da"}

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def collect_candidates(texts, min_len=2, max_len=4):
    """从原文抽候选专名。返回按出现次数排序的列表。

    ★ 2026-12-12 规则（四次实测踩坑后收敛，别随便放宽）：
      1. 先按 **标点 [.!?;,] 切小句** —— 否则 "..., Winterfell, Ned Stark's son."
         会被连成一个 "Winterfell Ned Stark's" 片段（实测踩过）。
      2. **单个**首字母大写的词：不在通用词表里，且不是小句的第一个词
         （英语句首的普通词也会大写，这是第一版最大的误报来源：
          曾把 Cut / Already / Balling 全当成专名）。
      3. **多词**片段：实词必须首字母大写；of/the 等虚词不打断；
         起始词即使是普通词（Lord / King…）也允许，但后面必须接**大写实词**
         （这样 "Lord of Bones" 能抽到，而 "cut him" 不会）。
      4. 长片段优先：长短语在时，短词不再单独出现
         （"Lord of Bones" 在，就不要单独的 "Bones"）。
    """
    from collections import Counter
    c = Counter()
    for t in texts:
        for piece in re.split(r"[.!?;,]+", t):
            words = _WORD_RE.findall(piece)
            if not words:
                continue
            for wi, w in enumerate(words):
                if not w[:1].isupper():
                    continue
                low = w.lower()
                has_tick = ("'" in w) or ("’" in w)
                # 所有格（Stark's）去掉 's 再入库：
                #   否则译名会变成「奈德·史塔克的」，整句就废了（实测踩过）
                base = w
                if low.endswith("'s") or low.endswith("’s"):
                    base = w[:-2]
                # ---- 单个词 ----
                #   撇号词只认所有格（Stark's），其它（Don't）一律排除
                single_ok = (not has_tick) or low.endswith("'s")
                if single_ok and low not in _STOP and (wi > 0 or wi == len(words) - 1):
                    c[base] += 1
                # ---- 多词片段 ----
                for ln in range(2, max_len + 1):
                    if wi + ln > len(words):
                        break
                    fragw = [x[:-2] if (x.lower().endswith("'s")
                                        or x.lower().endswith("’s")) else x
                             for x in words[wi:wi + ln]]
                    ok = True
                    for k, x in enumerate(fragw):
                        xl = x.lower()
                        if k > 0 and xl in _GLUE:
                            continue
                        if ("'" in x or "’" in x):
                            ok = False
                            break
                        if not x[:1].isupper():
                            ok = False
                            break
                    if not ok:
                        break
                    # 起始词是通用词时，后面必须接大写实词
                    if low in _STOP:
                        tail = [x for x in fragw[1:] if x.lower() not in _GLUE]
                        if not tail or not any(x[:1].isupper() for x in tail):
                            break
                    c[" ".join(fragw)] += 1
    # 长短语优先：删掉被更长片段包含的短词
    items = sorted(c.items(), key=lambda kv: (-len(kv[0]), -kv[1], kv[0]))
    keep = []
    for g, n in items:
        if any(g != k and g in k for k, _ in keep):
            continue
        keep.append((g, n))
    keep.sort(key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))
    return [g for g, n in keep]


SYS_GLOSSARY = (
    '你是影视字幕的术语编辑。下面是本片可能出现的人名、地名、称号、绰号等专名，'
    '请给出它们在**中文字幕里的标准译法**。\n'
    '规则：\n'
    '1. 逐行输出「英文名 -> 中文译名」，一行一个，不要编号，不要解释。\n'
    '2. **只列专名**。普通动词/名词（cut / already / hand / son 之类）一个都不要列。\n'
    '3. 译名要符合中文影视圈的习惯（地名用通行译法、人名用常见音译）。\n'
    '4. 称号/绰号保留"专名感"，不要翻译成普通名词，也不要拆成碎片'
    '（"Lord of Bones" 是一个整体，不要单独列 "Bones"）。\n'
    '5. 只输出确实存在的专名，不要编造。\n'
    '6. 最多输出 30 行。\n'
    '7. ★ 如果这个专名在中文影视圈**已有通行译名**（观众一眼认得的那种），'
    '一律用通行译名，不要自创、不要意译。\n'
    '8. ★ 同一个词的不同形式**分别处理**：指的是人还是群体，译法不同。\n'
    '   例如 "Crow"（人名绰号）和 "Crows"（组织/群体）译法不一样，别混用。'
)


def build_glossary(llm, segs, max_terms=30, votes=1):
    """调 LLM 生成专名对照表。失败返回空表（不影响主流程）。

    ★ votes>1（2026-12-12 新增）：多次独立生成 + **多数票**。
      实测同一份原文、同一模型，两次生成的表不一样：
          第 1 次：Winterfell→临冬城, Lord of Bones→骸骨之主
          第 2 次：Winterfell→冬堡  , Lord of Bones→骸骨之王
      单次生成的译名会飘，飘到「冬堡」这种不统一的译名就会把整片字幕带偏。
      投票后取出现次数最多的译名；票数并列时取**第一次生成**的结果
      （第一次用的是模型最自然的直译直觉）。
      成本：votes 次 LLM 调用（每次约 2~4 秒），只在本片开头做一次。
      默认 votes=1 = 老行为。
    """
    if votes > 1:
        tables = []
        for _ in range(votes):
            g = _build_glossary_once(llm, segs, max_terms)
            if g:
                tables.append(g)
        if not tables:
            return {}
        merged = {}
        keys = []
        for g in tables:
            for k in g:
                if k not in keys:
                    keys.append(k)
        for k in keys:
            c = {}
            for g in tables:
                v = g.get(k)
                if v:
                    c[v] = c.get(v, 0) + 1
            if not c:
                continue
            best = max(c.items(), key=lambda kv: (kv[1], -_first_index(tables, kv[0])))
            merged[k] = best[0]
        return merged
    return _build_glossary_once(llm, segs, max_terms)


def _first_index(tables, value):
    """某个译名第一次出现的序号（票数并列时用它决定取哪个）。"""
    for i, g in enumerate(tables):
        if value in g.values():
            return i
    return 99


def _build_glossary_once(llm, segs, max_terms=30):
    texts = [s.text if hasattr(s, "text") else str(s) for s in segs]
    cands = collect_candidates(texts)[:max_terms * 2]
    if not cands:
        return {}
    ctx = "\n".join("- " + t for t in texts[:40])
    body = ("本片对白片段（节选，用于判断语境）：\n%s\n\n\n"
            "请为下面这些候选词中的**专名**给出中文字幕译名（普通词直接跳过）：\n%s"
            % (ctx, "\n".join("- " + c for c in cands[:max_terms * 2])))
    try:
        out = llm.chat(SYS_GLOSSARY, body, max_tokens=900)
    except Exception:
        return {}
    if not out:
        return {}
    g = {}
    for line in out.splitlines():
        line = line.strip()
        if not line or "->" not in line:
            continue
        k, v = line.split("->", 1)
        k = k.strip().strip("-*0123456789. ").strip()
        v = v.strip().strip("。.，,、\"'").strip()
        if not k or not v or len(v) > 24:
            continue
        # ★ 后置过滤：源词是常见英文词 → 不可能是专名，直接丢
        if k.lower() in _STOP:
            continue
        g[k] = v
    # ★ 再丢一次：长短语在时，短词不再单独出现（避免 "Bones" 污染 "Lord of Bones"）
    keys = sorted(g.keys(), key=lambda x: -len(x))
    out_g = {}
    for k in keys:
        if any(k != k2 and k in k2 for k2 in g):
            continue
        out_g[k] = g[k]
    return out_g


def glossary_block(g):
    """把词表渲染成提示词里的一段。"""
    if not g:
        return ""
    lines = ["\n\n★ 本片专名对照表（译文中**必须**使用右边的译名，不要照抄英文）："]
    for k, v in g.items():
        lines.append("- %s -> %s" % (k, v))
    return "\n".join(lines)


def apply_glossary(segs, g):
    """兜底：译文里还留着英文专名的，直接换掉。返回替换次数。"""
    if not g:
        return 0
    n = 0
    items = sorted(g.items(), key=lambda kv: -len(kv[0]))
    for s in segs:
        zh = getattr(s, "zh", "") or ""
        if not zh:
            continue
        for k, v in items:
            if re.search(r"[A-Za-z]", k) and k in zh:
                zh = zh.replace(k, v)
                n += 1
        s.zh = zh
    return n
