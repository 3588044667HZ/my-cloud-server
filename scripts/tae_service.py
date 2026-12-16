"""TAE 启停辅助：通过 PID 文件管理 app.py（跨平台，供 tae-config.yaml 调用）。

用法：
    python scripts/tae_service.py start    # 后台启动 app.py 并写入 PID
    python scripts/tae_service.py stop     # 停止 PID 对应进程（幂等）
    python scripts/tae_service.py status   # 查看运行状态

说明：
- stop 在进程不存在时返回 0，TAE 首次部署或重复 stop 不会阻断更新；
- 日志写入 {DATA_DIR}/server.log，PID 写入 {DATA_DIR}/server.pid；
- 仅供 TAE 热更新示例使用，生产环境建议换成 systemd / NSSM 等进程托管。
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

try:
    from config import DATA_DIR
except Exception:  # 配置损坏时退化为仓库内 data/
    DATA_DIR = os.path.join(BASE_DIR, "data")

APP_PATH = os.path.join(BASE_DIR, "app.py")
PID_FILE = os.path.join(DATA_DIR, "server.pid")
LOG_FILE = os.path.join(DATA_DIR, "server.log")
STOP_TIMEOUT = 10


def _read_pid() -> int:
    try:
        with open(PID_FILE, "r", encoding="ascii") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def _write_pid(pid: int) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(PID_FILE, "w", encoding="ascii") as f:
        f.write(str(pid))


def _remove_pid() -> None:
    try:
        os.remove(PID_FILE)
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return kernel32.GetLastError() == 5  # 拒绝访问说明进程存在
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate(pid: int) -> None:
    if os.name == "nt":
        # Windows 控制台进程无可靠优雅停止信号，直接结束进程树
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _wait_exit(pid: int, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.2)
    return not _pid_alive(pid)


def start() -> int:
    pid = _read_pid()
    if pid and _pid_alive(pid):
        print(f"服务已在运行 (pid={pid})")
        return 0
    _remove_pid()

    os.makedirs(DATA_DIR, exist_ok=True)
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with open(LOG_FILE, "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, APP_PATH],
            cwd=BASE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            **kwargs,
        )
    _write_pid(proc.pid)
    print(f"服务已启动 (pid={proc.pid}, log={LOG_FILE})")
    return 0


def stop() -> int:
    pid = _read_pid()
    if not pid or not _pid_alive(pid):
        _remove_pid()
        print("服务未运行")
        return 0

    print(f"正在停止服务 (pid={pid})…")
    _terminate(pid)
    if not _wait_exit(pid, STOP_TIMEOUT):
        print("优雅停止超时，强制结束进程")
        _kill(pid)
        _wait_exit(pid, 5)
    _remove_pid()
    print("服务已停止")
    return 0


def status() -> int:
    pid = _read_pid()
    if pid and _pid_alive(pid):
        print(f"运行中 (pid={pid})")
        return 0
    print("未运行")
    return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tae_service", description="TAE 启停辅助")
    parser.add_argument("action", choices=("start", "stop", "status"))
    args = parser.parse_args(argv)
    return {"start": start, "stop": stop, "status": status}[args.action]()


if __name__ == "__main__":
    sys.exit(main())
