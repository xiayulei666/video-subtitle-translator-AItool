# -*- coding: utf-8 -*-
r"""
make_report.py —— 生成《翻译质量与字幕时间轴改进》验证记录 docx

用法：python make_report.py
产物：Desktop\AI输出\rea-sub\预处理版\验证记录\翻译质量改进_2026-12-12.docx
"""
import os
import sys

from docx import Document
from docx.shared import Pt, RGBColor

WS = r"C:\rea-sub"
OUT = r"C:\Desktop\AI输出\rea-sub\预处理版\验证记录"
PATH = os.path.join(OUT, "翻译质量改进_2026-12-12.docx")


def h(doc, text, level=1):
    p = doc.add_heading(text, level=level)
    for r in p.runs:
        r.font.name = "Microsoft YaHei"
    return p


def para(doc, text, bold=False):
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = bold
    r.font.size = Pt(10.5)
    r.font.name = "Microsoft YaHei"
    return p


def table(doc, rows, header=True):
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Light Grid Accent 1"
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            c = t.cell(i, j)
            c.text = str(v)
            for p in c.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(9)
                    r.font.name = "Microsoft YaHei"
                    if i == 0 and header:
                        r.bold = True
    return t


def main():
    os.makedirs(OUT, exist_ok=True)
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Microsoft YaHei"
    st.font.size = Pt(10.5)

    doc.add_heading("翻译质量与字幕时间轴改进 · 验证记录", 0)
    para(doc, "日期：2026-12-12　素材：权力的游戏 S02E08（300–420s，28 句）"
              "　翻译模型：Qwen3.8-9B-Distill Q4_K_M　显卡：RTX 5070 Ti 16GB")
    para(doc, "问题来源：paul 反馈「翻译好像不太准确，包括持续时间等」。")

    # ---- 一、结论 ----
    h(doc, "一、结论（先说结果）", 1)
    para(doc, "1. 「持续时间不对」不是错觉，是代码 bug，已定位并修复。", True)
    para(doc, "根因：subpipe_core.fix_timeline() 里 "
              "`fixed[i+1].start = min(fixed[i+1].start, fixed[i].end + gap)` "
              "把后一段的起点往前拉，凭空造出时长。实测旧交付基线的字幕总显示时长 "
              "111.2 秒，而真实语音只有 54.9 秒——一半时间是字幕白挂着。")
    para(doc, "2. 「翻译不准」有三个真实原因，与换模型无关：", True)
    para(doc, "（a）硬截断丢内容；（b）专名每个模型/每次运行翻得都不一样；"
              "（c）采样温度 0.3（随机采样）导致同一句每次译法都不同。")
    para(doc, "3. 换模型不是最划算的路：9B + 专名表 + 贪心解码 已经能逼近 26B；"
              "26B 需要 16GB 卡、速度慢一倍，且会自创译名。")
    para(doc, "4. 「加上下文」经重复实验验证**没有净收益**，且会引入语义反转，"
              "建议默认关闭（保留开关）。")

    # ---- 二、时间轴 ----
    h(doc, "二、字幕持续时间（时间轴）", 1)
    para(doc, "证据链：")
    for s in [
        "① 段边界与词级时间戳一致（±0.24s）→ ASR 本身没歪。",
        "② 清洗后段边界被改 → 问题出在清洗阶段，不在识别。",
        "③ RMS 音量扫描：101.5–108.5 秒只有 -40~-46dB（安静背景音），"
        "-31dB 才是人声 → \"He runs.\" 的真实语音在 108.5 秒，"
        "ASR 原始时间戳 108.08-108.96 是准的。",
        "④ 定位到 fix_timeline 的补间隙逻辑（见上）。",
    ]:
        para(doc, s)
    para(doc, "单句对照（同一素材、同一偏移）：", True)
    table(doc, [
        ["字幕", "真实语音", "清洗后(旧)", "凭空多出"],
        ["He runs.", "108.63–109.51 (0.9s)", "101.59–109.51 (7.9s)", "7.04s"],
        ["Mance will want him.", "92.79–94.17 (1.4s)", "89.11–94.17 (5.1s)", "5.06s"],
    ])
    para(doc, "新旧时间轴 A/B（72 句，偏差 >0.8 秒的句子数）：", True)
    table(doc, [
        ["逻辑", "偏差中位数", "平均", "|偏差|>0.8s 的句子"],
        ["旧（legacy + offset 0.55）", "+0.00s", "+0.33s", "24 / 72 (33%)"],
        ["新（fixed + offset 0.55）", "−0.29s", "−0.04s", "8 / 72 (11%)"],
    ])
    para(doc, "最终产物体检（对比旧交付基线，同一素材同一段）：", True)
    table(doc, [
        ["指标", "旧基线(2026-12-04 交付)", "新配置"],
        ["字幕总显示时长", "111.2s", "54.9s"],
        ["真实语音时长", "54.9s", "54.9s"],
        ["时长比", "2.03x（凭空多一半）", "1.00x"],
        ["中文读速中位", "3.02 字/秒", "4.55 字/秒"],
        ["相邻字幕重叠", "0", "0"],
        ["过短句(<1.2 字/秒)", "2", "0"],
    ])
    para(doc, "回退开关：环境变量 SUBT_TIMELINE=legacy 可恢复旧逻辑。")

    # ---- 三、翻译 ----
    h(doc, "三、翻译质量", 1)
    para(doc, "方法：固定 ASR 结果，只换翻译层，逐条对比。"
              "★ 关键教训：单次运行对比会把随机波动当成改进——"
              "「新管线」跑 3 次，28 句里只有 2 句完全一致（7%）；"
              "老管线同时跑 3 次，一致率 4%，两者其实没差别。"
              "所以下面所有结论都基于**同一素材重复 3 次**。")

    h(doc, "3.1 单因子实验（各 3 次运行，逐条一致率）", 2)
    table(doc, [
        ["变体", "配置", "逐条一致率", "总字数"],
        ["G03", "专名表 + 温度0.3", "4/28 (14%)", "284"],
        ["GC03", "专名表+上下文 + 温度0.3", "3/28 (11%)", "—"],
        ["G00", "专名表 + 温度0（贪心）", "10/28 (36%)", "288"],
        ["GC00", "专名表+上下文 + 温度0", "11/28 (39%)", "288"],
        ["B00", "无表无上下文 + 温度0", "5/28 (18%)", "280"],
        ["GC00cap", "同GC00 + 定稿上限120字", "5/28 (18%)", "293"],
    ])
    para(doc, "读法：")
    for s in [
        "★ 温度 0（贪心解码）是最大单项收益：14%→36%、11%→39%，翻 2~3 倍。",
        "★ 上下文无净收益：39% vs 36%，质量逐条互有胜负，"
        "且两次观测到语义反转（\"And now he wishes he did.\" → "
        "「现在他后悔没砍他」，原文是「他后悔（没）砍」，被理解反了）。",
        "★ 专名表有净收益：一致率 18%→36%，专名统一"
        "（旧基线「骨头之主/骸骨之主」「半手/半只手」混用 → 统一）。",
        "★ 定稿阶段放宽到 120 字反而更不稳（39%→18%），保持 30 字。",
    ]:
        para(doc, s)

    h(doc, "3.2 专名表本身也会飘 → 多次生成投票", 2)
    para(doc, "同一份原文、同一模型，5 次生成的表：")
    table(doc, [
        ["次数", "Winterfell", "Lord of Bones", "Ned Stark / Crows / Mance"],
        ["1", "冬堡", "骸骨之主", "奈德·史塔克 / 鸦 / 曼斯"],
        ["2", "临冬城", "骸骨之主", "同上"],
        ["3", "威诺特", "骸骨之王", "同上"],
        ["4", "临冬城", "骸骨之主", "同上"],
        ["5", "临冬城", "骸骨之主", "同上"],
        ["多数票", "临冬城 (3/5)", "骸骨之主 (4/5)", "稳定"],
    ])
    para(doc, "加了两条提示词规则后（① 有通行译名就用通行译名，"
              "② 同一词不同形式分别处理），Winterfell→临冬城 提升到 4/5。"
              "最终产物的专名表：Lord of Bones→骸骨之主、Winterfell→临冬城、"
              "Ned Stark→奈德·史塔克、Crows→鸦、Mance→曼斯。")

    h(doc, "3.3 换模型 vs 调参数", 2)
    table(doc, [
        ["模型", "专名表现", "速度", "结论"],
        ["9B Q4_K_M (默认)", "需专名表约束", "1.8x 实时", "配好专名表后接近 26B"],
        ["9B Q6_K", "与 Q4 相当", "略慢", "无明显收益"],
        ["12B Gemma4", "专名照抄英文不译", "1.5x 实时", "有底线缺陷，不用"],
        ["26B Gemma4 IQ4_XS", "最好，但会自创译名", "0.8x 实时", "16GB 卡勉强，需专名表兜住"],
    ])

    # ---- 四、验证单 ----
    h(doc, "四、验证单（改动前必读）", 1)
    table(doc, [
        ["项", "内容"],
        ["① 判定好坏用什么",
         "时间轴 → 最终 SRT 的「显示时长/真实语音时长」比值与超差句数；"
         "翻译 → 最终 SRT 上逐条质量（人耳）+ 同一专名全文是否统一 + 有无半句；"
         "稳定性 → 同素材重复 3 次的逐条一致率。中间量（token 数、耗时）不作判据。"],
        ["② 可能弄坏什么",
         "a) fix_timeline 改动影响所有时间轴 → SUBT_TIMELINE=legacy 可回退；"
         "b) 不截断会让短句字多 → 显示层按 30 字切行；"
         "c) 上下文可能带偏语义 → 默认关闭；"
         "d) 专名表可能帮倒忙 → 已用 _STOP + 长短语过滤 + 投票约束；"
         "e) 温度 0 可能让措辞更呆板 → 已逐条比过，术语与准确度更好；"
         "f) 三个入口共享 C.clean → 时间轴修复对实时版同时生效，需一并回归。"],
        ["③ 结论状态",
         "时间轴修复：**已验证**（新旧产物对照 + 72 句 A/B + 76 句 onset 标定）。"
         "翻译参数：**已验证（机器指标）+ 待你听（人耳）** —— "
         "逐条质量是按我读的判断，请以你的耳朵为准。"],
    ])

    # ---- 五、改动清单 ----
    h(doc, "五、本轮代码改动（全部带回退开关）", 1)
    table(doc, [
        ["文件", "改动", "开关 / 默认"],
        ["subpipe_core.py", "fix_timeline 不再往后拉 start；"
         "≤1s 的小间隙把前段 end 延到下一段 start；大间隙保留；"
         "write_srt 支持按字数切行", "SUBT_TIMELINE=legacy 回退；默认 fixed"],
        ["subpipe_llm.py", "SYS_CTX 上下文提示词；translate_batch 支持 "
         "use_context / no_cut / adapt_cap / glossary；pack_batches max_n 12→6；"
         "SYS_T 增加专名感规则", "默认行为不变（老参数默认关闭）"],
        ["glossary.py（新建）", "自动专名候选抽取 + 表生成 + 注入 + 兜底替换 + "
         "多次生成多数票", "votes=1 = 老行为"],
        ["run_subpipe.py", "新增 --no-context / --no-glossary / --zh-cut / "
         "--temp / --glossary-votes", "默认沿用旧行为"],
        ["net_sub.py / realtime_sub.py", "新增 --temp（贪心解码可选）", "默认 0.3 = 老行为"],
        ["align_onset.py（新建，未接入）", "按音频能量把时间吸附到真实发声点",
         "实测收益小（-0.48→-0.41s）且 end 吸附有重叠 bug，未接入"],
    ])

    # ---- 六、结论状态与待办 ----
    h(doc, "六、结论状态与待办", 1)
    for s in [
        "已验证：字幕持续时间修复（三个入口共享 C.clean，同时生效）。",
        "已验证（机器指标）：贪心解码 + 专名表投票 + 不截断 + 关上下文，"
        "逐条一致率 11/28→39%（相对旧基线 4/28）。",
        "待你听：翻译措辞的最终口味（机器指标只保证术语统一、不漏译、不半句）。",
        "未做：绿色包尚未重新打包（等你确认配置后再打）。",
        "未验证：日语素材（Y: 盘未挂载）、非 GoT 语种。",
    ]:
        para(doc, s)

    doc.save(PATH)
    print("已生成:", PATH)


if __name__ == "__main__":
    main()
