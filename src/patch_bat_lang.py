# -*- coding: utf-8 -*-
"""改桌面启动器：源语言从写死的 en 改成 auto（自动检测）。

★ 为什么要用 Python 字节层而不是 edit 工具 / PowerShell 管道：
  这个 .bat 必须是 CRLF + 无 BOM（cmd.exe 解析 LF-only 会闪退）。
  直接改文本容易把换行搞成 LF，或者 PowerShell 的 Set-Content 塞进 BOM。
  这里走字节层：读 bytes → 断言无 BOM / 有 CRLF → 替换 → 原样写回，绝不动换行和编码。

★ 路径注意：启动器被整理到 桌面\\AI 产品启动\\ 下了，不是桌面根目录。
"""
import os
import sys

BAT = r"C:\Desktop\AI 产品启动\实时字幕播放器.bat"

OLD_LANG = b'set "LANG=en"\r\n'
NEW_LANG = b'set "LANG=auto"\r\n'

OLD_HINT = (
    b"echo   First run loads models, please wait ~30 seconds.\r\n"
)
NEW_HINT = (
    b"echo   First run loads models, please wait ~30 seconds.\r\n"
    b"echo   Source language is detected automatically:\r\n"
    b"echo     Chinese movie  -> Chinese subtitles only\r\n"
    b"echo     Other language  -> original + Chinese subtitles\r\n"
)


def main():
    if not os.path.isfile(BAT):
        print("NOT FOUND:", BAT)
        return 1
    with open(BAT, "rb") as f:
        data = f.read()

    assert not data.startswith(b"\xef\xbb\xbf"), "BOM found - unexpected"
    assert b"\r\n" in data, "no CRLF found - unexpected"
    print("before: CRLF=%d  bare LF=%d  bytes=%d"
          % (data.count(b"\r\n"), data.count(b"\n"), len(data)))

    n = 0
    if OLD_LANG in data:
        data = data.replace(OLD_LANG, NEW_LANG, 1)
        n += 1
        print("  patched: LANG=en -> LANG=auto")
    else:
        print("  LANG line: already patched or not found")

    if OLD_HINT in data:
        data = data.replace(OLD_HINT, NEW_HINT, 1)
        n += 1
        print("  patched: added language-mode hint")
    else:
        print("  hint: already patched or not found")

    with open(BAT, "wb") as f:
        f.write(data)

    crlf = data.count(b"\r\n")
    lf = data.count(b"\n")
    print("after : CRLF=%d  bare LF=%d  bytes=%d" % (crlf, lf, len(data)))
    print("OK - CRLF intact:", crlf == lf,
          "| BOM free:", not data.startswith(b"\xef\xbb\xbf"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
