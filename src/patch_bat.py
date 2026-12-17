# -*- coding: utf-8 -*-
"""给桌面启动器补播放控制提示。

★ 为什么要用 Python 而不是 edit 工具 / PowerShell 管道：
  这个 .bat 必须是 CRLF + 无 BOM（cmd.exe 解析 LF-only 会闪退）。
  直接改文本容易把换行搞成 LF，或者 PowerShell 的 Set-Content 塞进 BOM。
  这里走字节层：读 bytes → 断言 CRLF → 替换 → 原样写回，绝不动换行和编码。
"""
import sys

BAT = r"C:\Desktop\实时字幕播放器.bat"

OLD = (
    b"echo   First run loads models, please wait ~30 seconds.\r\n"
    b"echo   Close window or press Ctrl+C to stop.\r\n"
)
NEW = (
    b"echo   First run loads models, please wait ~30 seconds.\r\n"
    b"echo.\r\n"
    b"echo   Controls:\r\n"
    b"echo     Mouse  - move to bottom of video for the control bar\r\n"
    b"echo              drag progress bar / volume / pause / fullscreen\r\n"
    b"echo     Keys   - SPACE pause   LEFT-RIGHT seek   UP-DOWN volume\r\n"
    b"echo              F fullscreen   Q quit\r\n"
    b"echo.\r\n"
    b"echo   Press Q (or close the video window) to stop.\r\n"
)

with open(BAT, "rb") as f:
    data = f.read()

assert not data.startswith(b"\xef\xbb\xbf"), "BOM found - unexpected"
assert b"\r\n" in data, "no CRLF found - unexpected"
crlf = data.count(b"\r\n")
lf = data.count(b"\n")
print("before: CRLF=%d  bare LF=%d  bytes=%d" % (crlf, lf, len(data)))

if OLD not in data:
    print("PATTERN NOT FOUND - nothing changed")
    sys.exit(2)

data = data.replace(OLD, NEW, 1)

with open(BAT, "wb") as f:
    f.write(data)

crlf = data.count(b"\r\n")
lf = data.count(b"\n")
print("after : CRLF=%d  bare LF=%d  bytes=%d" % (crlf, lf, len(data)))
print("OK - CRLF intact:", crlf == lf, "| BOM free:", not data.startswith(b"\xef\xbb\xbf"))
