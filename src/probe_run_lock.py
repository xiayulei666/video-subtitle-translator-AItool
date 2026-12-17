# -*- coding: utf-8 -*-
"""运行锁（输出目录独占）逻辑的单元验证。

★ 为什么需要：输出目录里是固定文件名（live.ass / rt_chunk_NN.ass），
  两个实例同时跑会互相覆盖。agent 跑回归测试 + 用户在播 = 高概率撞车。
  靠 out\rt\run.lock 里的 PID 判断「有没有别的实例在用这个目录」。

⚠️ 注意：锁只对**双方都用新代码**的实例有效。
  老版本实例不写锁，新实例照样会进同一个目录。所以升级后第一个并发窗口
  仍然可能撞 —— 升级后建议手动清一次 out\rt。

跑法：python src\\probe_run_lock.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import realtime_sub as R   # noqa: E402

ok = True


def check(label, cond, extra=""):
    global ok
    print("  [%s] %s %s" % ("PASS" if cond else "FAIL", label, extra))
    if not cond:
        ok = False


def main():
    base = tempfile.mkdtemp(prefix="rtlock_")
    print("临时根目录:", base)

    print("\n1) _pid_alive")
    check("自己的 PID 判活", R._pid_alive(os.getpid()))
    check("不存在的 PID 判死", not R._pid_alive(999999))
    check("非法 PID 判死", not R._pid_alive(-1))

    print("\n2) 首次获取")
    d1, l1 = R.acquire_run_dir(base)
    check("拿到 base 本身", d1 == base, d1)
    check("锁文件已建", os.path.isfile(l1))
    check("锁里记的是本进程 PID",
          int(open(l1).read().split()[0]) == os.getpid())

    print("\n3) 第二次获取（模拟并发实例）")
    d2, l2 = R.acquire_run_dir(base)
    check("自动让到新目录", d2 != base and d2.startswith(base), d2)
    check("新目录里有锁", os.path.isfile(l2))
    check("原目录的锁没被动", int(open(l1).read().split()[0]) == os.getpid())

    print("\n4) 陈旧锁（PID 已死）应被清掉并接管同一个目录")
    stale = os.path.join(base, "run.lock")
    with open(stale, "w", encoding="utf-8") as f:
        f.write("999999 2026-01-01T00:00:00\n")
    d3, l3 = R.acquire_run_dir(base)
    check("接管了 base（清掉陈旧锁后应重试同一目录）", d3 == base, d3)
    check("锁已换成活进程",
          int(open(l3).read().split()[0]) == os.getpid())

    print("\n5) 释放")
    R.release_run_dir(l3)
    check("自己的锁已删", not os.path.isfile(l3))
    R.release_run_dir(l2)      # 同进程第二个锁，也该删
    check("同进程另一个锁也删掉", not os.path.isfile(l2))

    print("\n6) 别人的锁不能删")
    # 造一个「别的活进程」的锁：用 ping 挂着一个真进程
    import subprocess as sp
    alive = sp.Popen(["ping", "-n", "30", "127.0.0.1"],
                     stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    try:
        foreign_dir = os.path.join(base, "foreign")
        os.makedirs(foreign_dir, exist_ok=True)
        fl = os.path.join(foreign_dir, "run.lock")
        with open(fl, "w", encoding="utf-8") as f:
            f.write("%d x y\n" % alive.pid)
        check("外部进程判活", R._pid_alive(alive.pid))
        R.release_run_dir(fl)
        check("别人的锁没被删", os.path.isfile(fl))
        # 遇到活实例应当让开
        d4, l4 = R.acquire_run_dir(foreign_dir)
        check("让开了活实例的目录", d4 != foreign_dir, d4)
    finally:
        alive.kill()
        alive.wait()

    shutil.rmtree(base, ignore_errors=True)
    print("\n结论:", "全部通过" if ok else "有失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
