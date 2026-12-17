# -*- coding: utf-8 -*-
"""Job Object 绑定失败定位探针。

逐步打印返回值 + GetLastError，并对比「设了 restype/argtypes」与「没设」的差异。
跑法：python src\\probe_job.py
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

GIB = "C:\\AI\\llama.cpp\\llama.cpp-master\\build\\bin\\Release\\llama-server.exe"
# 随便找个长命命令占位即可，这里不需要真的启动模型
SLEEPER = ["cmd", "/c", "ping -n 60 127.0.0.1 >nul"]

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9


class IO_COUNTERS(ctypes.Structure):
    # ★ 必须 6 个字段，顺序不能换。漏 2 个 TransferCount 会让结构体变成
    #   128 字节（正确 144），SetInformationJobObject 直接 ERROR_BAD_BUFFER(24)。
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


def dump_struct_size():
    print("== 结构体尺寸 ==")
    print("  BASIC_LIMIT size      =", ctypes.sizeof(JOBOBJECT_BASIC_LIMIT_INFORMATION))
    print("  EXTENDED_LIMIT size    =", ctypes.sizeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION))
    print("  (正确值应分别为 64 和 144)")
    # 顺带查父进程自己是否已经在某个 job 里
    q = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-Process -Id $PID).Parent.Id"],
        capture_output=True, text=True)
    print("  本 python pid         =", os.getpid())


def attempt(label, declare_types):
    """declare_types=True 时正确声明 restype/argtypes。"""
    print("\n== %s ==" % label)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if declare_types:
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

    proc = subprocess.Popen(SLEEPER)

    ctypes.set_last_error(0)
    h_job = k32.CreateJobObjectW(None, None)
    err = ctypes.get_last_error()
    print("  CreateJobObjectW      ->", h_job, "last_error=", err)
    if not h_job:
        print("  结论: 连 job 都建不出来")
        proc.kill()
        return

    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ctypes.set_last_error(0)
    ok = k32.SetInformationJobObject(h_job, JobObjectExtendedLimitInformation,
                                     ctypes.byref(info),
                                     ctypes.sizeof(info))
    print("  SetInformationJobObject ->", bool(ok), "last_error=", ctypes.get_last_error())
    if not ok:
        k32.CloseHandle(h_job)
        proc.kill()
        return

    print("  proc._handle          =", proc._handle, type(proc._handle).__name__)
    ctypes.set_last_error(0)
    ok2 = k32.AssignProcessToJobObject(h_job, wintypes.HANDLE(proc._handle))
    print("  AssignProcessToJobObject ->", bool(ok2), "last_error=", ctypes.get_last_error())

    if not ok2:
        # 试试是不是「父进程已在 job 中导致嵌套被拒」——查 IsProcessInJob
        k32.IsProcessInJob.restype = wintypes.BOOL
        k32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE,
                                       ctypes.POINTER(wintypes.BOOL)]
        in_job = wintypes.BOOL(0)
        k32.IsProcessInJob(proc._handle, None, ctypes.byref(in_job))
        print("  诊断: 子进程是否已在 job 中 =", bool(in_job.value))
        me = wintypes.BOOL(0)
        k32.IsProcessInJob(wintypes.HANDLE(proc._handle), None, ctypes.byref(me))
        k32.CloseHandle(h_job)
        proc.kill()
        return

    print("  结论: 绑定成功 → 现在强杀父进程(Popen 不 wait)，验证 Job 是否兜住")
    # 只关 job handle（模拟父进程死亡导致 handle 关闭）
    k32.CloseHandle(h_job)
    time.sleep(1.0)
    rc = proc.poll()
    print("  子进程 poll() =", rc, "(None=还活着, 非 None=已被 Job 杀掉)")
    if rc is None:
        print("  → Job 未生效（异常），手工清理")
        proc.kill()
        proc.wait()
    return


if __name__ == "__main__":
    print("Windows Job Object 绑定探针")
    dump_struct_size()
    attempt("A. 不声明 restype/argtypes（复现当前 bug）", declare_types=False)
    attempt("B. 正确声明 restype/argtypes（候选修法）", declare_types=True)
    print("\n完成")
