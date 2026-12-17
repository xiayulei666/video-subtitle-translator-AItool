# -*- coding: utf-8 -*-
"""读剪贴板第一行（给 bat 用）。

★ 为什么需要这个：
  ① CloudDrive / RaiDrive 这类**用户态虚拟盘**，在资源管理器里把文件拖到
     .bat 上时，Shell 经常**不传参**（拖放数据是虚拟的），表现为「拖了没反应」。
  ② 从浏览器里往 .bat 拖 **m3u8 链接**（文本）更是拖不动 ——
     Windows 只把「文件」当参数传，文本不会。

  所以改成：复制链接 → 双击 bat → 自动读剪贴板。比拖拽稳得多。

用法：
  python src\\get_clip.py            # 有内容就打印第一行，没内容打印空
  python src\\get_clip.py --pick     # 没有就弹 tkinter 输入框让用户粘贴
"""
import sys


def read_clip():
    """优先用 PowerShell 的 Get-Clipboard（Windows 自带，最稳）。"""
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "try { (Get-Clipboard -Raw) } catch { '' }"],
            capture_output=True, text=True, timeout=8)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def read_clip_tk():
    """tkinter 版（Get-Clipboard 不可用时的兜底）。"""
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        r.clipboard_clear()
        r.clipboard_get()
        v = r.clipboard_get()
        r.destroy()
        return (v or "").strip()
    except Exception:
        return ""


def pick():
    """弹个输入框让用户粘贴。返回输入的文本。"""
    try:
        import tkinter as tk
        root = tk.Tk()
        root.title("实时字幕播放器 - 选择片源")
        root.geometry("760x150")
        root.resizable(False, False)
        tk.Label(root, text="粘贴视频文件路径或 m3u8 链接：").pack(pady=(14, 6))
        ent = tk.Entry(root, width=88, font=("Consolas", 11))
        ent.pack(padx=16)
        ent.insert(0, read_clip() or read_clip_tk())
        ent.select_range(0, "end")
        ent.focus_set()
        val = {"s": ""}

        def ok():
            val["s"] = ent.get().strip()
            root.destroy()
        b = tk.Button(root, text="开始", command=ok, width=12)
        b.pack(pady=12)
        root.bind("<Return>", lambda e: ok())
        root.mainloop()
        return val["s"]
    except Exception:
        return ""


def _pick_line(text):
    r"""从剪贴板多行文本里挑出**像路径/URL**的那一行。

    ★ 为什么不能直接取第一行：
      剪贴板里常常是别的多行内容（聊天记录、文档片段…），
      取第一行会拿它当路径去跑，报一堆看不懂的错。
      只认这两种形状：
        · 含 "://" 的 URL
        · 第二个字符是冒号且含反斜杠的盘符路径（如 Y:\...\x.mp4）
    """
    lines = [l.strip().strip('"') for l in (text or "").splitlines() if l.strip()]
    for l in lines:
        if "://" in l:
            return l
    for l in lines:
        if len(l) > 2 and l[1] == ":" and ("\\" in l or "/" in l):
            return l
    return ""


if __name__ == "__main__":
    if "--pick" in sys.argv:
        v = pick()
    else:
        v = _pick_line(read_clip() or read_clip_tk())
    sys.stdout.write(v or "")
