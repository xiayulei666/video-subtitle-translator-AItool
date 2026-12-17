@echo off
chcp 65001 >nul
title Real-Time Subtitle Player - NET
setlocal

set "PY=C:\AI\whisper_venv\Scripts\python.exe"
set "NET=C:\rea-sub\net\net_sub.py"
set "LANG=auto"
set "OFFSET=0.55"

set "VIDEO=%~1"

if not exist "%PY%" goto NOPY
if not exist "%NET%" goto NORT

echo.
echo ============================================================
echo   Real-Time Subtitle Player  (NET version)
echo ============================================================
if "%VIDEO%"=="" goto NOVIDEO
echo   Source: %VIDEO%
goto SHOWINFO

:NOVIDEO
echo   Source: from clipboard ^(or paste when asked^)

:SHOWINFO
echo   Lang  : %LANG% (auto-detect)    Sub-delay: +%OFFSET%s
echo.
echo   Source language is detected automatically:
echo     Chinese movie  -> Chinese subtitles only
echo     Other language  -> original + Chinese subtitles
echo.
echo   First run loads models, please wait ~30 seconds.
echo.
echo   Controls:
echo     Mouse  - move to bottom of video for the control bar
echo              drag progress bar / volume / pause / fullscreen
echo     Keys   - SPACE pause   LEFT-RIGHT seek   UP-DOWN volume
echo              F fullscreen   Q quit
echo.
echo   Press Q (or close the video window) to stop.
echo ============================================================
echo.

REM ★★ 这里用 goto 而不是 if/else 括号块 ——
REM   cmd 解析 if/else 块时会对块内每行做括号配对，路径里的右括号
REM   （例如 "xxx(1).mp4"）会让块提前结束，剩余部分被当成命令，
REM   报 "_LTX.mp4 was unexpected at this time." 然后窗口一闪而过。
REM   goto 是行式跳转，没有这个问题。

if "%VIDEO%"=="" goto RUN_NOSRC
"%PY%" "%NET%" "%VIDEO%" --lang %LANG% --offset %OFFSET% --chunk 20
goto DONE

:RUN_NOSRC
"%PY%" "%NET%" --lang %LANG% --offset %OFFSET% --chunk 20

:DONE
echo.
echo Exited. Subtitles saved to: rea-sub\out\net\
pause
exit /b 0

:NOPY
echo [ERROR] Python not found: %PY%
pause
exit /b 1

:NORT
echo [ERROR] Script not found: %NET%
pause
exit /b 1
